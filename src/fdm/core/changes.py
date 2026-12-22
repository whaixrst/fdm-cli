"""Read-only dependency analysis and explicit recolor branches."""
import json

from . import common as C
from .delivery_policy import check_completion
from .artifact import checked_artifacts, safe, sha
from .runtime import load_run
from .v3 import is_v3, stage_name, stage_order, verify_saved_outputs


def scope(pipe, name):
    """Declared edges only. Unaffected stages are not a cache authorization."""
    stage = stage_name(pipe, name)
    order = stage_order(pipe)
    if not is_v3(pipe):
        index = order.index(stage)
        return order[:index + 1], order[index:]
    parents = {}
    for key, config in pipe['stages'].items():
        parents[key] = set(config['depends_on']) | {
            item['from_stage'] for item in config.get('inputs', [])}
    ancestors = {stage}
    affected = {stage}
    for key in reversed(order):
        if key in ancestors:
            ancestors.update(parents[key])
    for key in order:
        if parents[key] & affected:
            affected.add(key)
    return ([key for key in order if key in ancestors],
            [key for key in order if key in affected])


def preview(project, run_id, name):
    from .runtime import read_run
    folder, _ = read_run(project, run_id)
    digest = sha(safe(folder, 'manifest.json'))
    run, manifest, pipe = load_run(project, run_id)
    target = stage_name(pipe, name)
    selected, affected = scope(pipe, target)
    outside = [key for key in stage_order(pipe) if key not in affected]
    for key in selected:
        record = manifest['stages'][key]
        if record['status'] in ('done', 'approved'):
            checked_artifacts(run, key, record['artifacts'])
            if is_v3(pipe):
                verify_saved_outputs(run, key, pipe['stages'][key], record)
    if sha(safe(run, 'manifest.json')) != digest:
        raise ValueError('Run changed during impact analysis; try again')
    return {'schema': 'fdm.impact.v1', 'run_id': run_id, 'stage': target,
            'base_sha256': digest,
            'target_order': selected, 'affected': affected,
            'outside_graph_impact': outside,
            'manual_stages': [key for key in affected if pipe['stages'][key]['kind'] == 'manual'],
            'statuses': {key: manifest['stages'][key]['status'] for key in stage_order(pipe)}}


def impact_command(args):
    project = C.project(C.workspace(), args.project)
    print(json.dumps(preview(project, args.run, args.stage), indent=2))


def fork_recolor(workspace, project_id, run_id, digest, request_id, *, painted=False):
    from .project import create_run
    if not request_id or not isinstance(digest, str) or not isinstance(run_id, str):
        raise ValueError('A request ID, Run ID and base SHA-256 are required')
    base = {'run_id': run_id, 'sha256': digest}
    if type(painted) is not bool:
        raise ValueError('Invalid painted option')
    if painted:
        base['painted'] = True
    return create_run(workspace, project_id, 'recolor', request_id=request_id, recolor_base=base)


def fork_command(args):
    run = fork_recolor(C.workspace(), args.project, args.run, args.base_sha256, args.request_id, painted=args.painted)
    print(json.dumps({'schema': 'fdm.recolor.fork.v1', 'run_id': run.name,
                      'parent_run': args.run, 'request_id': args.request_id}))


def load_recolor_base(project, base):
    from .pipeline import default_pipeline
    if 'version' in base:
        from .versions import read_version
        parent, old, pipe = read_version(project, base['version'])
    else:
        parent, old, pipe = load_run(project, base['run_id'])
        if sha(safe(parent, 'manifest.json')) != base['sha256']:
            raise ValueError('Base Run changed; repeat impact before branching')
    if old['route'] != 'recolor' or pipe != default_pipeline('recolor'):
        raise ValueError('Only the standard recolor pipeline supports branching')
    record = old['stages']['source']
    if record['status'] != 'approved':
        raise ValueError('Recolor branch requires an approved source')
    check_completion(pipe, 'source', record)
    checked_artifacts(parent, 'source', record['artifacts'])
    verify_saved_outputs(parent, 'source', pipe['stages']['source'], record)
    if base.get('painted'):
        from ..adapters.recolor import verify_color_result
        for key, status in [('color-plan', 'approved'), ('recolor', 'done')]:
            item = old['stages'][key]
            if item['status'] != status or item.get('manual_override'):
                raise ValueError('Branch requires a finished paint result')
            check_completion(pipe, key, item)
            checked_artifacts(parent, key, item['artifacts'])
            verify_saved_outputs(parent, key, pipe['stages'][key], item)
        verify_color_result(parent, old, parent/'source/source.3mf', parent/'color-plan/color-plan.json',
                            parent/'recolor/model.3mf', parent/'recolor/color-report.json')
    return parent, old, pipe


def freeze_recolor(parent, old, pipe, staging, manifest, base):
    """Stage a fresh manual import, never copy an approval or a slice receipt."""
    from shutil import copyfile
    from .artifact import entries
    from .runtime import now
    from ..validators.frozen_evidence import SNAPSHOTS, frozen_evidence

    def copy_checked(name, digest, destination=None):
        dest = safe(staging, destination or name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        copyfile(safe(parent, name), dest)
        if sha(dest) != digest:
            raise ValueError('Frozen file changed while copying: ' + name)

    for name, key in SNAPSHOTS:
        copy_checked(name, old[key])
        manifest[key] = old[key]
    (staging / 'inputs').mkdir()
    for item in frozen_evidence(old, pipe):
        copy_checked(item['path'], item['sha256'])
    manifest['inputs'] = old['inputs']
    stage = 'recolor' if base.get('painted') else 'source'
    source_path = 'recolor/model.3mf' if base.get('painted') else 'source/source.3mf'
    digest = next(row['sha256'] for row in old['stages'][stage]['artifacts'] if row['path'] == source_path)
    copy_checked(source_path, digest, 'source/source.3mf')
    manifest['stages']['source'].update(
        status='awaiting_review', artifacts=entries(staging, 'source'),
        manual_override=False, imported_at=now(), last_import_files={'source.3mf': digest})
    _, affected = scope(pipe, 'color-plan')
    manifest.update(status='blocked', recolor_base=base, change_set={
        'schema': 'fdm.change.v1', 'operation': 'recolor',
        'request_id': manifest['creation_request_id'], 'base': base,
        'parent_run': old['id'], 'source_sha256': digest, 'parent_artifact': source_path,
        'preserve': ['source-project', 'geometry', 'frozen-references'],
        'affected': affected, 'requires_review': ['source', 'color-plan', 'review'],
    })
    if base.get('painted'):
        manifest['change_set']['parent_plan_sha256'] = next(
            row['sha256'] for row in old['stages']['color-plan']['artifacts']
            if row['path'] == 'color-plan/color-plan.json')
    C.dump(staging / 'manifest.json', manifest)
