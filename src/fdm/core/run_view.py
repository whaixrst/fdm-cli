"""Human-facing Run visibility. No external engines, no inferred printability.

The structured JSON output is a read-only projection of saved Run records.
Artifact existence and hashes are checked for display; this is NOT fdm validate.
"""
from datetime import datetime

from . import common as C
from .artifact import safe, sha
from .v3 import stage_order, is_v3


BLOCKER_HELP = {
    'no_safe_geometry_operator': 'No supported automatic geometry operator matches this mesh.',
    'unsupported_or_unmeasured_source': 'Model structure or manufacturing measurements are outside the supported scope.',
    'degenerate_geometry': 'Degenerate geometry must be reviewed before automatic modification.',
    'invalid_source_scale': 'Cannot determine a trustworthy model-to-mm scale.',
}
STATUS = {
    'pending': 'PENDING', 'running': 'RUNNING', 'awaiting_review': 'REVIEW',
    'done': 'DONE', 'approved': 'APPROVED', 'failed': 'FAILED', 'skipped': 'SKIPPED',
}


def duration_text(rec):
    start, finish = rec.get('started_at'), rec.get('finished_at')
    if not (isinstance(start, str) and isinstance(finish, str)):
        return None
    try:
        secs = (datetime.fromisoformat(finish) - datetime.fromisoformat(start)).total_seconds()
    except ValueError:
        return None
    return f'{secs:.1f}s' if secs >= 0 else None


def bytes_text(value):
    if not isinstance(value, int):
        return '?'
    if value < 1024:
        return str(value) + ' B'
    if value < 1024 * 1024:
        return f'{value / 1024:.1f} KiB'
    return f'{value / (1024 * 1024):.1f} MiB'


def source_mesh_stage(pipe):
    """The one stage whose declared output is the source GLB."""
    found = []
    for name, cfg in pipe.get('stages', {}).items():
        for output in cfg.get('outputs') or []:
            if (isinstance(output, dict) and output.get('role') == 'source-mesh'
                    and output.get('path') == 'source.glb'):
                found.append(name)
    if len(found) != 1:
        raise ValueError('Pipeline must declare exactly one source-mesh output named source.glb')
    return found[0]


def plan_detail(run, manifest, pipe):
    for stage, cfg in pipe['stages'].items():
        if cfg.get('kind') != 'dfam' or cfg.get('operation') not in ('plan_v2', 'plan'):
            continue
        record = manifest['stages'].get(stage, {})
        if record.get('status') not in ('done', 'approved'):
            continue
        outputs = cfg.get('outputs', []) if is_v3(pipe) else []
        name = next((item['path'] for item in outputs
                     if item.get('role') == 'manufacturing-plan'), 'manufacturing-plan.json')
        path = safe(run / stage, name)
        if not path.is_file():
            return {'stage': stage, 'unavailable': 'Manufacturing plan artifact is missing'}
        saved = next((x for x in record.get('typed_artifacts', [])
                      if x.get('path') == name), None)
        if saved and sha(path) != saved.get('sha256'):
            return {'stage': stage, 'unavailable': 'Manufacturing plan SHA-256 mismatch'}
        try:
            value = C.load(path)
        except (ValueError, OSError) as exc:
            return {'stage': stage, 'unavailable': str(exc)}
        return {'stage': stage, 'path': str(path),
                'decision': value.get('decision'),
                'operations': [x.get('kind', str(x)) if isinstance(x, dict) else str(x)
                               for x in value.get('operations', [])],
                'blockers': value.get('blockers', []),
                'reason': value.get('reason', '')}
    return None


def analysis_detail(run, manifest, pipe):
    for stage, cfg in pipe['stages'].items():
        if cfg.get('kind') != 'dfam' or cfg.get('operation') != 'analyze':
            continue
        record = manifest['stages'].get(stage, {})
        if record.get('status') not in ('done', 'approved'):
            continue
        output = next((x for x in cfg.get('outputs', []) if x.get('role') == 'geometry-report'), None)
        path = safe(run / stage, output['path']) if output else run / stage / 'analysis.json'
        if not path.is_file():
            return None
        saved = next((x for x in record.get('typed_artifacts', [])
                      if x.get('path') == path.name), None)
        if saved and sha(path) != saved.get('sha256'):
            return None
        try:
            value = C.load(path)
        except (ValueError, OSError):
            return None
        return {'stage': stage, 'path': str(path), 'summary': value.get('summary', {}),
                'manufacturability': {
                    'dimensions_mm': value.get('manufacturability', {}).get('dimensions_mm'),
                    'overhang_area_ratio': value.get('manufacturability', {}).get('overhang', {}).get('area_ratio'),
                    'min_opposing_surface_mm': value.get('manufacturability', {}).get('wall_samples', {}).get('min_opposing_surface_mm'),
                }, 'limits': 'Geometry metrics are estimates, not print certification.'}
    return None


def run_snapshot(run, manifest, pipe, *, verify_artifacts=True):
    order = stage_order(pipe)
    stages = []
    completed = 0
    for i, stage in enumerate(order, 1):
        rec = manifest['stages'][stage]
        status = rec.get('status', 'pending')
        if status in ('done', 'approved', 'skipped'):
            completed += 1
        artifacts = []
        for art in rec.get('artifacts', []):
            rel = art.get('path')
            if not isinstance(rel, str):
                continue
            # Artifact manifest paths are relative to the Run root, not to stage.
            path = safe(run, rel)
            present = path.is_file() and path.stat().st_size == art.get('bytes')
            valid = (sha(path) == art.get('sha256') if verify_artifacts else None) if present else False
            artifacts.append({'path': rel, 'bytes': art.get('bytes'), 'sha256': art.get('sha256'),
                              'valid': valid})
        stages.append({'number': i, 'id': stage, 'status': status, 'artifacts': artifacts,
                       'duration': duration_text(rec),
                       'error': rec.get('error'), 'approval': rec.get('approval')})
    plan = plan_detail(run, manifest, pipe)
    # A live/failed/manual stage is more urgent than a previously completed
    # planner. Show the real stage position rather than masking failures.
    current = next((s['id'] for s in stages if s['status'] == 'failed'), None)
    if current is None:
        current = next((s['id'] for s in stages if s['status'] == 'running'), None)
    if current is None:
        current = next((s['id'] for s in stages if s['status'] == 'awaiting_review'), None)
    if current is None and plan and plan.get('decision') == 'manual_required':
        current = plan['stage']
    if current is None:
        current = next((s['id'] for s in stages
                        if s['status'] not in ('done', 'approved', 'skipped')), None)
    return {
        'schema': 'fdm.run.report.v1',
        'run_id': manifest['id'], 'project': manifest.get('project'),
        'run_dir': str(run), 'status': manifest.get('status'),
        'completed': completed, 'total': len(order),
        'current_stage': current,
        'stages': stages, 'analysis': analysis_detail(run, manifest, pipe),
        'plan': plan,
        'log_dir': str(run / 'logs'),
        'limits': 'Display summary; use fdm validate for validation, and inspect actual geometry/slicer preview.',
    }


def print_plan(plan):
    if not plan:
        return
    if plan.get('unavailable'):
        print('  PLAN WARNING: ' + plan['unavailable'])
        return
    print('  Decision: ' + str(plan['decision']))
    if plan['operations']:
        print('  Proposed operators: ' + ', '.join(plan['operations']))
    for blocker in plan['blockers']:
        print('  BLOCKER: ' + blocker + ' - ' + BLOCKER_HELP.get(blocker, 'Requires manual investigation.'))
    if plan['decision'] == 'manual_required':
        print('  ACTION: Manual geometry review required; automatic manufacture is NOT available.')


def print_analysis(analysis):
    if not analysis:
        return
    summary = analysis.get('summary', {})
    names = (('objects', 'objects'), ('faces', 'faces'),
             ('components', 'components'), ('boundary_edges', 'boundary edges'),
             ('non_manifold_edges', 'non-manifold edges'), ('degenerate_faces', 'degenerate faces'))
    metrics = [f'{label}={summary[key]}' for key, label in names if key in summary]
    if metrics:
        print('  Geometry: ' + ', '.join(metrics))
    print('  NOTE: Geometry screening is not proof of visual fidelity or printability.')


def print_progress_table(data):
    """Show every stage and highlight the effective current stage."""
    current=data.get('current_stage')
    print(f"\nSTAGES  {data['completed']}/{data['total']} completed | Current: {current or 'complete'}")
    print('       STAGE                 STATE              OUTPUTS')
    print('  ' + '-'*62)
    for row in data['stages']:
        mark='>>' if row['id']==current else '  '
        state=STATUS.get(row['status'],str(row['status']).upper())
        if (row['id']==current and row['id']==(data.get('plan') or {}).get('stage')
                and data['plan'].get('decision')=='manual_required'):
            state='MANUAL REQUIRED'
        duration='  '+row['duration'] if row.get('duration') else ''
        print(f"  {mark} {row['number']:02}/{data['total']:02}  {row['id']:<21} {state:<18} {len(row['artifacts'])}{duration}")
    print('  ' + '-'*62)


def print_report(data, next_step=None):
    print('\nFDM RUN REPORT')
    print('  Project: ' + str(data['project']))
    print('  Run: ' + data['run_id'])
    print(f"  Progress: {data['completed']}/{data['total']} stages | Run state: {data['status']}")
    print('  Current: ' + (str(data['current_stage']) if data['current_stage'] else 'All stages complete'))
    print('  Run files: ' + data['run_dir'])
    print_progress_table(data)
    print('\nSTAGE ARTIFACTS / ERRORS')
    for stage in data['stages']:
        for art in stage['artifacts']:
            validity = '' if art['valid'] else ' [CHANGED / MISSING]'
            print('  ' + art['path'] + ' (' + bytes_text(art['bytes']) + ')' + validity)
        if stage['error']:
            print('  ' + stage['id'] + ': ERROR ' + str(stage['error']))
    if data['analysis']:
        print('\nANALYSIS')
        print_analysis(data['analysis'])
    if data['plan']:
        print('\nMANUFACTURING PLAN')
        print_plan(data['plan'])
    if next_step:
        print('\nNEXT STEP')
        print('  ' + str(next_step['action']) + ': ' + str(next_step['reason']))
    print('\n  Logs: ' + data['log_dir'])
    print('  Reminder: fdm validate checks release evidence; it does not certify a physical print.')


def print_stage_start(stage, number, total, adapter):
    print(f'\n[{number:02}/{total:02}] {stage.upper()} | RUNNING ({adapter})', flush=True)


def print_stage_done(stage, run, manifest, pipe, duration_ms):
    rec = manifest['stages'][stage]
    print(f'[{stage.upper()}] DONE | {duration_ms / 1000:.1f}s')
    for artifact in rec.get('artifacts', []):
        print('  OUTPUT: ' + str(run / artifact['path']) +
              ' (' + bytes_text(artifact.get('bytes')) + ')')
    if stage == 'analyze':
        print_analysis(analysis_detail(run, manifest, pipe))
    plan = plan_detail(run, manifest, pipe) if stage == 'plan' else None
    if plan:
        print_plan(plan)
    return bool(plan and plan.get('decision') == 'manual_required')
