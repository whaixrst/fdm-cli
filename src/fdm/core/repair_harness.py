"""AI geometry-repair harness: brief, candidate evaluation and promotion.

The harness never edits a historical Run. It exposes machine-readable repair
requirements, runs the same Blender analysis profile and plan_v2 gate on a
candidate GLB, records texture/material preservation and optional previews,
and can promote a passing candidate to the project repaired-source path for
the existing ``fdm repair`` successor-Run flow (which still waits for human
confirmation).
"""
import hashlib
import json
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from . import common as C
from .artifact import reject_link, safe, sha
from .diagnostics import event
from .geometry_repair import REPAIR_MAX_BYTES, _validate_glb, source_digest
from .pipeline import pipeline
from .runtime import config, load_run, location, read_run
from .run_view import analysis_detail, plan_detail, source_mesh_stage
from ..dfam.manufacturability import inspect_risks, profile_config
from ..dfam.plan_v2 import make_plan_v2, unchanged_blockers

SCHEMA = 'fdm.repair-harness.v1'
MIN_GLB_BYTES = 20
_PREVIEW_NOTE = 'Preview paths are cached offline renders; first render may take seconds.'


def _repair_chain_sources(project, manifest):
    used = {}
    visited = set()
    run_id = manifest.get('id')
    current = manifest
    while isinstance(current, dict) and isinstance(run_id, str) and run_id not in visited:
        visited.add(run_id)
        digest = source_digest(current)
        if isinstance(digest, str):
            used.setdefault(digest, run_id)
        link = current.get('geometry_repair')
        if not isinstance(link, dict) or not isinstance(link.get('predecessor'), str):
            break
        run_id = link['predecessor']
        try:
            _, current = read_run(project, run_id)
        except (ValueError, KeyError, OSError):
            break
    return used


def _glb_fingerprint(path):
    path = Path(path)
    size = path.stat().st_size
    with path.open('rb') as stream:
        header = stream.read(12)
        if len(header) != 12:
            raise ValueError('GLB header is incomplete')
        magic, version, length = struct.unpack('<4sII', header)
        if magic != b'glTF' or version != 2 or length != size:
            raise ValueError('Invalid GLB header or size')
        chunk_len, chunk_type = struct.unpack('<I4s', stream.read(8))
        if chunk_type != b'JSON' or chunk_len > size - 20:
            raise ValueError('Invalid GLB JSON chunk')
        document = json.loads(stream.read(chunk_len))
        rest = stream.read()
    images = []
    if rest:
        if len(rest) < 8:
            raise ValueError('GLB binary chunk header is incomplete')
        bin_len, bin_type = struct.unpack('<I4s', rest[:8])
        if bin_type != b'BIN\x00' or bin_len > len(rest) - 8:
            raise ValueError('Invalid GLB binary chunk')
        blob = rest[8:8 + bin_len]
        for image in document.get('images', []):
            if not isinstance(image, dict) or 'bufferView' not in image:
                continue
            view = document['bufferViews'][image['bufferView']]
            data = blob[view.get('byteOffset', 0):view.get('byteOffset', 0) + view.get('byteLength', 0)]
            images.append({'mime': image.get('mimeType'), 'bytes': len(data),
                           'sha256': hashlib.sha256(data).hexdigest()})
    attributes = set()
    primitive_count = 0
    for mesh in document.get('meshes', []):
        for primitive in mesh.get('primitives', []) if isinstance(mesh, dict) else []:
            primitive_count += 1
            attributes.update((primitive.get('attributes') or {}).keys())
    return {
        'bytes': size,
        'meshes': len(document.get('meshes', [])),
        'nodes': len(document.get('nodes', [])),
        'materials': len(document.get('materials', [])),
        'material_names': sorted(str(item.get('name', '')) for item in document.get('materials', [])
                                 if isinstance(item, dict)),
        'textures': len(document.get('textures', [])),
        'images': sorted(images, key=lambda item: (item['mime'] or '', item['bytes'], item['sha256'])),
        'primitives': primitive_count,
        'attributes': sorted(attributes),
        'has_uv': 'TEXCOORD_0' in attributes,
    }


def _run_analyze(workspace, candidate, output, profile):
    settings = config(Path(workspace))
    configured = settings.get('blender_exe', '')
    exe = location(Path(workspace), configured) if configured else None
    if exe is None or not exe.is_file():
        raise ValueError('Configured blender_exe is missing; repair evaluation needs the DFAM analyzer')
    worker = Path(__file__).resolve().parent.parent / 'dfam' / 'blender_worker.py'
    if not worker.is_file():
        raise ValueError('Packaged DFAM Blender worker is missing')
    result = subprocess.run(
        [str(exe), '--background', '--factory-startup', '--python-exit-code', '1',
         '--python', str(worker), '--', 'analyze', str(candidate), str(output),
         json.dumps(profile, sort_keys=True)],
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=3600)
    if result.returncode != 0 or not Path(output).is_file():
        tail = ' '.join((result.stderr or result.stdout or '').split())[-400:]
        raise ValueError('Repair analysis failed: ' + (tail or 'exit code ' + str(result.returncode)))


def repair_brief(workspace, project_id, run_id):
    """Machine-readable requirements and current gate state for AI repair."""
    w = Path(workspace)
    project = C.project(w, project_id)
    design = C.load(safe(project, 'design.json'))
    run, manifest, run_pipe = load_run(project, run_id)
    source_stage = source_mesh_stage(run_pipe)
    plan = plan_detail(run, manifest, run_pipe)
    analysis = analysis_detail(run, manifest, run_pipe)
    current_pipe = pipeline(w, project, design['route'])
    analyze_cfg = current_pipe['stages'].get('analyze', {})
    plan_cfg = current_pipe['stages'].get('plan', {})
    profile = analyze_cfg.get('manufacturability')
    try:
        repaired = safe(project, 'assets/repaired/source.glb')
        repaired_info = {'path': 'assets/repaired/source.glb', 'exists': repaired.is_file(),
                         'bytes': repaired.stat().st_size if repaired.is_file() else None}
    except ValueError:
        repaired_info = {'path': 'assets/repaired/source.glb', 'exists': False, 'bytes': None}
    return {
        'schema': SCHEMA,
        'project': project_id,
        'run_id': run_id,
        'run_status': manifest.get('status'),
        'source': {'stage': source_stage, 'path': str(run / source_stage / 'source.glb'),
                   'sha256': source_digest(manifest)},
        'plan': plan,
        'analysis': analysis,
        'profile': profile,
        'plan_policy': plan_cfg.get('policy'),
        'operator_policy': plan_cfg.get('operator_policy'),
        'allow_no_change': bool((plan_cfg.get('operator_policy') or {}).get('allow_no_change')),
        'design': design,
        'repair_chain_sources': _repair_chain_sources(project, manifest),
        'repaired_source_path': repaired_info['path'],
        'repaired_source_exists': repaired_info['exists'],
        'workflow': [
            'Read design.json constraints, profile thresholds, plan blockers and analysis metrics.',
            'Write a Blender/Python repair script that produces a candidate GLB; never edit the source Run.',
            'Evaluate: fdm repair-eval PROJECT --run RUN CANDIDATE.glb --render',
            'Iterate until ready=true: closed single shell, sampled wall >= min_wall_mm, downward area ratio <= max_downward_area_ratio, textures/UV/materials preserved, and plan decision no_change or execute_reviewed.',
            'Promote a passing candidate: fdm repair-eval PROJECT --run RUN CANDIDATE.glb --promote',
            'Load into a successor Run: fdm repair PROJECT --run RUN',
            'A human confirms the rendered source preview in the Workbench before any manufacture.',
        ],
        'limits': 'Screening metrics are sampled proxies, not a printability certificate; human confirmation remains mandatory.',
    }


def evaluate_repair_candidate(workspace, project_id, run_id, candidate, *, render=False,
                              promote=False, analyze_runner=None):
    w = Path(workspace)
    project = C.project(w, project_id)
    design = C.load(safe(project, 'design.json'))
    run, manifest, run_pipe = load_run(project, run_id)
    plan = plan_detail(run, manifest, run_pipe)
    if not plan or plan.get('unavailable') or plan.get('decision') != 'manual_required':
        raise ValueError('Repair evaluation requires a completed plan with decision manual_required')
    source_stage = source_mesh_stage(run_pipe)
    candidate = Path(candidate).expanduser().absolute()
    _validate_glb(candidate)
    size = candidate.stat().st_size
    if size < MIN_GLB_BYTES or size > REPAIR_MAX_BYTES:
        raise ValueError('Candidate GLB must be between 20 bytes and 256 MiB')
    digest = sha(candidate)
    chain = _repair_chain_sources(project, manifest)
    if digest in chain:
        raise ValueError('Candidate matches the source already recorded in run ' +
                         chain[digest] + '; change the geometry before evaluating again')
    current_pipe = pipeline(w, project, design['route'])
    analyze_cfg = current_pipe['stages'].get('analyze', {})
    plan_cfg = current_pipe['stages'].get('plan', {})
    profile = profile_config(analyze_cfg.get('manufacturability'))
    if profile is None:
        raise ValueError('The project analyze stage must declare a manufacturability profile')
    policy = plan_cfg.get('policy')
    options = plan_cfg.get('operator_policy') or {}
    runner = analyze_runner or (lambda candidate_path, output_path, settings: _run_analyze(
        w, candidate_path, output_path, settings))
    source_file = run / source_stage / 'source.glb'
    source_sha = source_digest(manifest)
    with tempfile.TemporaryDirectory(prefix='fdm-repair-eval-') as folder:
        analysis_path = Path(folder) / 'analysis.json'
        runner(candidate, analysis_path, profile)
        analysis = C.load(analysis_path)
        if analysis.get('source_sha256') != digest:
            raise ValueError('Repair analysis does not describe the candidate GLB')
        analysis_sha = sha(analysis_path)
        try:
            simulated = make_plan_v2(analysis, digest, analysis_sha, policy, options)
            simulated_error = None
        except ValueError as exc:
            simulated = None
            simulated_error = str(exc)
        try:
            screen_blockers = unchanged_blockers(analysis, profile)
        except (ValueError, KeyError, TypeError) as exc:
            screen_blockers = ['screen_evaluation_error: ' + str(exc)]
        try:
            risks = inspect_risks(analysis, profile)
        except (ValueError, KeyError, TypeError) as exc:
            risks = [{'kind': 'incomplete_analysis', 'evidence': {'reason': str(exc)},
                      'status': 'requires_review'}]
        fidelity = _fidelity(source_file, source_sha, candidate, digest, analysis)
        warnings = list(fidelity['issues'])
        if simulated_error:
            warnings.append('plan_simulation_error: ' + simulated_error)
        ready = bool(simulated and simulated['decision'] in ('no_change', 'execute_reviewed')
                     and not screen_blockers and not fidelity['blocking_issues'])
        folder_out = safe(project, 'assets/repair-harness/' + digest)
        folder_out.mkdir(parents=True, exist_ok=True)
        C.dump(folder_out / 'analysis.json', analysis)
        report = {
            'schema': SCHEMA,
            'project': project_id,
            'run_id': run_id,
            'candidate': {'path': str(candidate), 'sha256': digest, 'bytes': size},
            'source': {'path': str(source_file), 'sha256': source_sha},
            'ready': ready,
            'plan': simulated,
            'simulated_plan_error': simulated_error,
            'screen_blockers': screen_blockers,
            'risks': risks,
            'summary': analysis.get('summary'),
            'manufacturability': {
                'dimensions_mm': analysis.get('manufacturability', {}).get('dimensions_mm'),
                'overhang': analysis.get('manufacturability', {}).get('overhang'),
                'wall_samples': analysis.get('manufacturability', {}).get('wall_samples'),
            },
            'profile': profile,
            'fidelity': fidelity,
            'warnings': warnings,
            'report_path': str(folder_out / 'evaluation.json'),
            'limits': 'Sampled screening and structural/texture preservation checks only; human review is still required.',
        }
        if render:
            try:
                from ..web.preview import glb_views
                views = glb_views(w, candidate, digest)
                report['previews'] = {name: str(path) for name, path in views.items()}
                if source_sha:
                    try:
                        source_views = glb_views(w, source_file, source_sha)
                        report['source_previews'] = {name: str(path) for name, path in source_views.items()}
                    except (ValueError, OSError) as exc:
                        report['source_preview_error'] = str(exc)
                report['preview_note'] = _PREVIEW_NOTE
            except (ValueError, OSError) as exc:
                report['preview_error'] = str(exc)
        C.dump(folder_out / 'evaluation.json', report)
        if promote:
            if not ready:
                raise ValueError('Candidate is not ready to promote: ' +
                                 ', '.join(screen_blockers or warnings or
                                           [(simulated or {}).get('decision', 'unknown')]))
            target = safe(project, 'assets/repaired/source.glb')
            target.parent.mkdir(parents=True, exist_ok=True)
            staged = target.with_name(target.name + '.promote.tmp')
            try:
                shutil.copyfile(candidate, staged)
                if sha(staged) != digest:
                    raise ValueError('Candidate changed while promoting')
                staged.replace(target)
            finally:
                staged.unlink(missing_ok=True)
            report['promoted_path'] = target.relative_to(project).as_posix()
            C.dump(folder_out / 'evaluation.json', report)
        event('repair.harness.evaluated', project=project_id, run_id=run_id,
              candidate_sha256=digest, ready=ready, promoted=bool(promote))
        return report


def _fidelity(source_file, source_sha, candidate, candidate_sha, analysis):
    issues, blocking = [], []
    try:
        before = _glb_fingerprint(source_file)
        after = _glb_fingerprint(candidate)
    except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        message = 'GLB fingerprint unavailable: ' + str(exc)
        return {'issues': [message], 'blocking_issues': [message]}
    textures_preserved = before['images'] == after['images']
    materials_preserved = before['materials'] == after['materials']
    uv_preserved = bool(before['has_uv'] == after['has_uv'])
    if not textures_preserved:
        blocking.append('texture_bytes_changed_or_dropped')
    if not materials_preserved:
        blocking.append('material_count_changed')
    if not uv_preserved:
        blocking.append('uv_attribute_changed')
    source_dims = analysis.get('manufacturability', {}).get('dimensions_mm')
    source_scan = None
    try:
        source_analysis_path = Path(source_file).parents[1] / 'analyze' / 'analysis.json'
        if source_analysis_path.is_file():
            source_scan = C.load(source_analysis_path)
    except (ValueError, OSError):
        source_scan = None
    source_dims_original = ((source_scan or {}).get('manufacturability') or {}).get('dimensions_mm')
    dims_delta = None
    if (isinstance(source_dims, list) and len(source_dims) == 3
            and isinstance(source_dims_original, list) and len(source_dims_original) == 3):
        ratios = []
        for old, new in zip(source_dims_original, source_dims):
            if isinstance(old, (int, float)) and old:
                ratios.append(abs(new - old) / old)
        dims_delta = round(max(ratios), 4) if ratios else None
        if dims_delta is not None and dims_delta > 0.10:
            issues.append('dimensions_changed_by_{:.1%}'.format(dims_delta))
    for key in ('meshes', 'nodes', 'primitives', 'textures', 'materials'):
        if before[key] != after[key]:
            issues.append('{}: {} -> {}'.format(key, before[key], after[key]))
    return {
        'source': before,
        'candidate': after,
        'textures_preserved': textures_preserved,
        'materials_preserved': materials_preserved,
        'uv_preserved': uv_preserved,
        'dimensions_mm_source': source_dims_original,
        'dimensions_mm_candidate': source_dims,
        'dimension_change_ratio': dims_delta,
        'issues': issues,
        'blocking_issues': blocking,
    }
