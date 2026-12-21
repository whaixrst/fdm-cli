"""Load the project's repaired source mesh into the current Run (in-place iteration).

A repair replaces the source stage GLB inside the same Run: the previous source
and all downstream stage outputs are archived under ``repair-history/`` and the
downstream stages are reset to pending so analyze/plan run again. This module
does not approve the mesh, resume analysis, or start manufacture.
"""
import copy
import os
import shutil
import tempfile
from pathlib import Path

from . import common as C
from .artifact import entries, reject_link, safe, sha
from .pipeline_refresh import write_refreshed_snapshot
from .run_view import plan_detail, source_mesh_stage
from .runtime import load_run, lock, now, read_run, save
from .changes import scope

SCHEMA = 'fdm.geometry-repair.v1'
MIN_GLB_BYTES = 20
REPAIR_MAX_BYTES = 256 * 1024 * 1024
_MANUFACTURE_CLOSED = frozenset(('done', 'approved', 'running'))


def _glb_files(folder):
    if not folder.exists():
        return []
    reject_link(folder)
    if not folder.is_dir():
        return []
    found = []
    for child in folder.iterdir():
        reject_link(child)
        if child.is_file() and child.suffix.lower() == '.glb':
            found.append(child)
    return sorted(found, key=lambda item: item.name)


def default_repaired_source(project):
    """The repaired GLB candidate the flow should load, without asking for a file choice."""
    project = Path(project)
    preferred = project / 'assets' / 'repaired' / 'source.glb'
    reject_link(preferred)
    if preferred.is_file():
        return preferred
    repaired = _glb_files(project / 'assets' / 'repaired')
    if len(repaired) > 1:
        raise ValueError('assets/repaired contains more than one GLB; keep source.glb')
    if len(repaired) == 1:
        return repaired[0]
    legacy = _glb_files(project / 'assets' / 'manual-repair')
    if len(legacy) > 1:
        raise ValueError('assets/manual-repair contains more than one GLB')
    if len(legacy) == 1:
        return legacy[0]
    return None


def candidate_source(project):
    """Return (path, sha256) for the auto-detected repaired candidate GLB."""
    found = default_repaired_source(Path(project))
    if found is None:
        raise ValueError('No repaired GLB candidate found at assets/repaired/source.glb')
    path = _validate_glb(found)
    return path, sha(path)


def source_digest(manifest):
    """Recorded source GLB digest of a Run manifest, if any."""
    for record in manifest.get('stages', {}).values():
        if not isinstance(record, dict):
            continue
        for item in record.get('typed_artifacts') or []:
            if (isinstance(item, dict) and item.get('role') == 'source-mesh'
                    and isinstance(item.get('sha256'), str)):
                return item['sha256']
        for item in record.get('artifacts') or []:
            if (isinstance(item, dict) and isinstance(item.get('path'), str)
                    and item['path'].endswith('/source.glb')
                    and isinstance(item.get('sha256'), str)):
                return item['sha256']
    return None


def _history_digests(manifest, run_id):
    found = {}
    for entry in manifest.get('repair_history') or []:
        if not isinstance(entry, dict):
            continue
        for key in ('source_sha256', 'previous_source_sha256'):
            digest = entry.get(key)
            if isinstance(digest, str):
                found.setdefault(digest, run_id)
    return found


def _repair_chain_sources(project, manifest):
    """Map source digests already used by this Run, its history and legacy predecessors."""
    used = {}
    visited = set()
    run_id = manifest.get('id') if isinstance(manifest, dict) else None
    current = manifest
    while isinstance(current, dict) and isinstance(run_id, str) and run_id not in visited:
        visited.add(run_id)
        used.update({key: value for key, value in _history_digests(current, run_id).items()
                     if key not in used})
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


def repaired_source_info(project, source_sha256=None):
    """Locator for the dashboard; hashes the mesh only when comparing with a Run source."""
    try:
        found = default_repaired_source(project)
    except ValueError as exc:
        return {'available': False, 'path': 'assets/repaired/source.glb', 'reason': str(exc)}
    if found is None:
        return {'available': False, 'path': 'assets/repaired/source.glb',
                'reason': 'Repaired GLB is not in the project yet'}
    try:
        path = _validate_glb(found)
    except ValueError as exc:
        return {'available': False, 'path': found.relative_to(project).as_posix(), 'reason': str(exc)}
    result = {'available': True, 'path': path.relative_to(project).as_posix(),
              'bytes': path.stat().st_size}
    if isinstance(source_sha256, str) and source_sha256:
        result['sha256'] = sha(path)
        result['matches_source'] = result['sha256'] == source_sha256
    return result


def _validate_glb(path):
    path = Path(path)
    reject_link(path)
    if not path.is_file():
        raise ValueError('Repair accepts an existing regular GLB file')
    size = path.stat().st_size
    if size < MIN_GLB_BYTES or size > REPAIR_MAX_BYTES:
        raise ValueError('GLB must be between 20 bytes and 256 MiB')
    with path.open('rb') as stream:
        magic = stream.read(4)
    if magic != b'glTF':
        raise ValueError('Repair file is not a GLB')
    return path


def _manufacture_open(manifest, pipe):
    for name, cfg in pipe['stages'].items():
        if cfg.get('kind') == 'dfam' and cfg.get('operation') in ('manufacture', 'manufacture_v2'):
            status = manifest['stages'][name]['status']
            if status in _MANUFACTURE_CLOSED:
                raise ValueError(
                    'Manufacture is ' + status +
                    '; a repaired source can be submitted only while manufacture is pending or failed')


def _require_manual_plan(run, manifest, pipe, *, allow_completed=False):
    plan = plan_detail(run, manifest, pipe)
    decision = None if not plan or plan.get('unavailable') else plan.get('decision')
    if decision == 'manual_required':
        _manufacture_open(manifest, pipe)
    elif allow_completed and decision == 'no_change':
        # Explicit human-confirmed source refinement after a passing Run:
        # refuse only while a stage is actively running or submission state is uncertain.
        for name, record in manifest['stages'].items():
            status = record.get('status')
            if status == 'running':
                raise ValueError('Stage is running; wait before replacing the source: ' + name)
            if record.get('prompt_id') or record.get('submission_uncertain'):
                raise ValueError('ComfyUI job state is uncertain; inspect before replacing the source: ' + name)
    else:
        raise ValueError('Repair requires a completed plan with decision manual_required' +
                         (' or no_change' if allow_completed else ''))
    return plan


def _source_digest(run, stage):
    path = run / stage / 'source.glb'
    if not path.is_file():
        return None
    return sha(path)


def _archive_stage(run, archive_root, stage):
    source = safe(run, stage)
    if not source.exists():
        return
    reject_link(source)
    if not source.is_dir():
        raise ValueError('Stage path is not a directory: ' + stage)
    destination = safe(archive_root, stage)
    destination.mkdir(parents=True, exist_ok=True)
    for child in sorted(source.iterdir()):
        reject_link(child)
        if child.is_dir():
            for nested in child.rglob('*'):
                reject_link(nested)
        shutil.move(str(child), str(destination / child.name))


def submit_repaired_source(workspace, project_id, run_id, glb_path=None, *, allow_completed=False):
    """Load the repaired GLB into the current Run and reset downstream stages.

    With no path, use the project's auto-detected repaired GLB. The previous
    source, pipeline snapshot (when refreshed) and downstream outputs are
    archived under ``repair-history`` and recorded in the manifest. Does not
    approve the new source or run stages.
    """
    from .session import append_event, project_update
    if glb_path is None:
        glb_path = default_repaired_source(C.project(workspace, project_id))
        if glb_path is None:
            raise ValueError('No repaired GLB at assets/repaired/source.glb')
    path = _validate_glb(glb_path)
    with lock(workspace):
        project = C.project(workspace, project_id)
        run, manifest, pipe = load_run(project, run_id)
        _require_manual_plan(run, manifest, pipe, allow_completed=allow_completed)
        digest = sha(path)
        used = _repair_chain_sources(project, manifest)
        if digest in used:
            raise ValueError(
                'Repaired GLB matches the source already recorded in run ' + used[digest] +
                '; change the geometry before loading another repair')
        old_source_sha = None
        attempt = len(manifest.get('repair_history') or []) + 1
        while True:
            archive_rel = 'repair-history/attempt-{:03d}'.format(attempt)
            archive_root = safe(run, archive_rel)
            if not archive_root.exists():
                break
            attempt += 1
        with tempfile.TemporaryDirectory(prefix='fdm-repair-') as folder:
            staged = Path(folder) / 'source.glb'
            shutil.copyfile(path, staged)
            if sha(staged) != digest:
                raise ValueError('Repair file changed while it was being loaded')
            archive_root.mkdir(parents=True)
            # Refresh the frozen Pipeline from the current project config, keeping
            # the previous snapshot in the attempt archive.
            stage = source_mesh_stage(pipe)
            _, affected = scope(pipe, stage)
            preserve = {key: config for key, config in pipe['stages'].items()
                        if key not in affected}
            _, previous_pipeline_sha = write_refreshed_snapshot(
                workspace, project, run, manifest, archive_root, preserve=preserve, check_structure=True)
            downstream = affected[1:]
            old_source_sha = _source_digest(run, stage) or source_digest(manifest)
            previous_stages = {}
            previous_stages[stage] = copy.deepcopy(manifest['stages'][stage])
            _archive_stage(run, archive_root, stage)
            target_dir = safe(run, stage)
            target_dir.mkdir(parents=True, exist_ok=True)
            pending = safe(target_dir, '.source.glb.tmp')
            try:
                shutil.copyfile(staged, pending)
                if sha(pending) != digest:
                    raise ValueError('Staged repair source does not match its digest')
                os.replace(pending, safe(target_dir, 'source.glb'))
            finally:
                pending.unlink(missing_ok=True)
            manifest['stages'][stage] = {
                'status': 'awaiting_review',
                'artifacts': entries(run, stage),
                'manual_override': True,
                'imported_at': now(),
                'last_import_files': {'source.glb': digest},
            }
            for name in downstream:
                previous_stages[name] = copy.deepcopy(manifest['stages'].get(name, {}))
                _archive_stage(run, archive_root, name)
                safe(run, name).mkdir(parents=True, exist_ok=True)
                manifest['stages'][name] = {'status': 'pending', 'artifacts': []}
            history = manifest.setdefault('repair_history', [])
            history.append({
                'attempt': attempt,
                'at': now(),
                'stage': stage,
                'source_sha256': digest,
                'previous_source_sha256': old_source_sha,
                'previous_pipeline_sha256': previous_pipeline_sha,
                'pipeline_sha256': manifest.get('pipeline_sha256'),
                'origin': str(path),
                'archived': archive_rel,
                'previous_stages': previous_stages,
            })
            manifest['status'] = 'blocked'
            save(run, manifest)
        project_update(append_event, project, 'repair_loaded', run_id=run.name,
                       attempt=attempt, source_sha256=digest,
                       previous_source_sha256=old_source_sha)
        return {'schema': SCHEMA, 'run_id': run.name, 'source_stage': stage,
                'source_sha256': digest, 'stage_status': 'awaiting_review',
                'approved': False, 'attempt': attempt, 'archived': archive_rel}
