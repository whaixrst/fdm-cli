"""Refresh a frozen Run Pipeline for stages that have not produced evidence yet.

The Run keeps its identity, frozen design, source and completed/approved stage
evidence. Only stage options of ``failed`` or ``pending`` stages may change;
DAG wiring, inputs, outputs and adapter kind stay fixed. The previous snapshot
and ComfyUI workflow copies are archived under ``pipeline-history/`` so the
change stays auditable. This module never approves or executes a stage.
"""
import copy
import shutil

from . import common as C
from .artifact import safe, sha
from .pipeline import resolved_pipeline
from .runtime import load_run, location, lock, now, save
from .stage_transactions import recover_transactions

SCHEMA = 'fdm.pipeline-refresh.v1'
_STRUCTURAL = ('kind', 'depends_on', 'inputs', 'outputs')
_REFRESHABLE = ('failed', 'pending')


def _pipeline_for_refresh(workspace, project, run, manifest):
    # Choosing a draft explicitly forks into a standalone operators graph.
    # The active project's generation engine may use a different graph.
    if manifest.get('candidate_id') or manifest.get('assembly_base'):
        return C.load(safe(run, 'pipeline.snapshot.json'))
    return resolved_pipeline(workspace, project, manifest['route'])


def write_refreshed_snapshot(workspace, project, run, manifest, archive_root, *, preserve=None, check_structure=False):
    """Freeze the project's current Pipeline into this Run, archiving the previous snapshot.

    Stage inventory must stay identical; structural Pipeline changes need a new Run.
    ``preserve`` keeps frozen old configs for stages that are not being refreshed.
    """
    previous_hash = manifest.get('pipeline_sha256')
    new_pipe = _pipeline_for_refresh(workspace, project, run, manifest)
    if set(new_pipe['stages']) != set(manifest['stages']):
        raise ValueError('Pipeline stage inventory changed; create a new Run instead')
    if check_structure:
        # Validate the merged graph before touching the archived evidence.
        frozen = C.load(safe(run, 'pipeline.snapshot.json'))
        for name, config in new_pipe['stages'].items():
            previous = frozen['stages'][name]
            if any(config.get(key) != previous.get(key) for key in _STRUCTURAL):
                raise ValueError('Pipeline structural change requires a new Run: ' + name)
    snapshot_path = safe(run, 'pipeline.snapshot.json')
    old_snapshot = snapshot_path.read_bytes() if snapshot_path.is_file() else None
    if old_snapshot is not None:
        (archive_root / 'pipeline.snapshot.json').write_bytes(old_snapshot)
    workflow_dir = safe(run, 'workflow-sources')
    if workflow_dir.is_dir() and any(workflow_dir.iterdir()):
        destination = archive_root / 'workflow-sources'
        destination.mkdir(parents=True, exist_ok=True)
        for child in sorted(workflow_dir.iterdir()):
            if child.is_symlink() or not child.is_file():
                raise ValueError('Unexpected workflow source entry: ' + child.name)
            shutil.move(str(child), str(destination / child.name))
    for name, config in new_pipe['stages'].items():
        if name in (preserve or {}):
            old_config = copy.deepcopy(preserve[name])
            new_pipe['stages'][name] = old_config
            config = old_config
            if config.get('kind') == 'comfy':
                archived = archive_root / 'workflow-sources' / (name + '.json')
                if not archived.is_file() or sha(archived) != config.get('workflow_sha256'):
                    raise ValueError('Frozen workflow copy is missing or changed: ' + name)
                destination = safe(run, 'workflow-sources/' + name + '.json')
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(archived, destination)
            continue
        if config.get('kind') != 'comfy':
            continue
        source = location(workspace, config['workflow'])
        if source.is_symlink():
            raise ValueError('Registered ComfyUI workflow is a link: ' + name)
        if not source.is_file():
            raise ValueError('Registered ComfyUI workflow is missing: ' + name)
        destination = safe(run, 'workflow-sources/' + name + '.json')
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        digest = sha(destination)
        if config.get('workflow_sha256') not in (None, digest):
            raise ValueError('Workflow changed after registration: ' + name)
        config['workflow'] = '{run}/workflow-sources/' + name + '.json'
        config['workflow_sha256'] = digest
    C.dump(snapshot_path, new_pipe)
    manifest['pipeline_sha256'] = sha(snapshot_path)
    return new_pipe, previous_hash


def _changed_stages(old_pipe, new_pipe, manifest, *, strict):
    if set(new_pipe['stages']) != set(old_pipe['stages']):
        raise ValueError('Pipeline stage inventory changed; create a new Run instead')
    old_top = {key: value for key, value in old_pipe.items() if key != 'stages'}
    new_top = {key: value for key, value in new_pipe.items() if key != 'stages'}
    if old_top != new_top:
        raise ValueError('Pipeline-level settings changed; create a new Run instead')
    changed, preserve = [], {}
    for name, old_config in old_pipe['stages'].items():
        new_config = copy.deepcopy(new_pipe['stages'][name])
        if (old_config.get('kind') == 'comfy' and new_config.get('kind') == 'comfy'
                and old_config.get('workflow_sha256') == new_config.get('workflow_sha256')):
            # resolved_pipeline points at the workspace workflow; the frozen
            # snapshot points at the identical Run copy.
            if 'workflow' in old_config:
                new_config['workflow'] = old_config['workflow']
        if new_config == old_config:
            continue
        status = manifest['stages'][name]['status']
        if status not in _REFRESHABLE:
            if not strict and status in ('done', 'approved', 'running', 'awaiting_review'):
                # A later Run stage retry must not adopt project drift for
                # stages whose frozen evidence already exists.
                preserve[name] = copy.deepcopy(old_config)
                continue
            raise ValueError(
                'Pipeline stage is ' + status +
                '; create a new Run instead of changing its frozen configuration: ' + name)
        for key in _STRUCTURAL:
            if new_config.get(key) != old_config.get(key):
                raise ValueError(
                    'Pipeline stage structural change requires a new Run: ' + name + ' (' + key + ')')
        changed.append(name)
    return changed, preserve


def _refresh_locked(workspace, project, run, manifest, pipe, *, reason, allow_no_change, strict=True):
    new_pipe = _pipeline_for_refresh(workspace, project, run, manifest)
    changed, preserve = _changed_stages(pipe, new_pipe, manifest, strict=strict)
    if not changed:
        if allow_no_change:
            return None
        raise ValueError('Project pipeline matches the Run snapshot; nothing to refresh')
    previous_hash = manifest.get('pipeline_sha256')
    previous_configs = {name: copy.deepcopy(pipe['stages'][name]) for name in changed}
    attempt = len(manifest.get('pipeline_history') or []) + 1
    while True:
        archive_rel = 'pipeline-history/attempt-{:03d}'.format(attempt)
        archive_root = safe(run, archive_rel)
        if not archive_root.exists():
            break
        attempt += 1
    archive_root.mkdir(parents=True)
    new_pipe, returned_previous = write_refreshed_snapshot(
        workspace, project, run, manifest, archive_root, preserve=preserve)
    if returned_previous != previous_hash:
        raise ValueError('Pipeline snapshot changed while refreshing the Run')
    history = manifest.setdefault('pipeline_history', [])
    history.append({
        'attempt': attempt,
        'at': now(),
        'reason': reason or 'project pipeline updated',
        'archived': archive_rel,
        'previous_pipeline_sha256': previous_hash,
        'pipeline_sha256': manifest.get('pipeline_sha256'),
        'changed_stages': changed,
        'previous_stage_configs': previous_configs,
    })
    save(run, manifest)
    return {
        'schema': SCHEMA,
        'run_id': run.name,
        'attempt': attempt,
        'changed_stages': changed,
        'previous_pipeline_sha256': previous_hash,
        'pipeline_sha256': manifest.get('pipeline_sha256'),
        'archived': archive_rel,
        'stages': {name: manifest['stages'][name]['status'] for name in changed},
    }


def refresh_run_pipeline_locked(workspace, project, run, manifest, pipe, *, reason=None):
    """Refresh in place while the caller already holds the workspace lock."""
    from .session import append_event, project_update
    recover_transactions(run, manifest)
    result = _refresh_locked(workspace, project, run, manifest, pipe,
                             reason=reason, allow_no_change=True, strict=False)
    if result is not None:
        project_update(append_event, project, 'pipeline_refreshed', run_id=run.name,
                       attempt=result['attempt'], changed_stages=result['changed_stages'])
    return result


def refresh_run_pipeline(workspace, project_id, run_id, *, reason=None):
    """Refresh changed failed/pending stage options in place; fail if unchanged."""
    from .session import append_event, project_update
    with lock(workspace):
        project = C.project(workspace, project_id)
        run, manifest, pipe = load_run(project, run_id)
        recover_transactions(run, manifest)
        result = _refresh_locked(workspace, project, run, manifest, pipe,
                                 reason=reason, allow_no_change=False, strict=True)
        project_update(append_event, project, 'pipeline_refreshed', run_id=run.name,
                       attempt=result['attempt'], changed_stages=result['changed_stages'])
        return result


def refresh_run_pipeline_if_needed(workspace, project_id, run_id, *, reason=None):
    """Refresh changed failed/pending stage options; return None when unchanged."""
    with lock(workspace):
        project = C.project(workspace, project_id)
        run, manifest, pipe = load_run(project, run_id)
        return refresh_run_pipeline_locked(
            workspace, project, run, manifest, pipe, reason=reason)
