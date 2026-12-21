"""Project design checkpoints. A checkpoint never authorizes execution or release."""
import json
import re
import shutil
from uuid import uuid4

from . import common as C
from .artifact import checked_artifacts, files, safe, sha
from .runtime import load_run, lock, now
from .session import append_event, ensure, paths, project_update
from .stage_transactions import pending_transactions
from .v3 import is_v3, stage_order, verify_saved_outputs
from ..validators.frozen_evidence import SNAPSHOTS, check_snapshots, verify_frozen_evidence
from ..validators.structure import check_stage

VERSION_ID = re.compile(r'[0-9a-f]{64}')


def _directory(project, version):
    if not isinstance(version, str) or not VERSION_ID.fullmatch(version):
        raise ValueError('Expected a full design version SHA-256')
    return safe(project, 'versions/' + version)


def _inventory(root, manifest, pipe):
    """Only finalized stages can supply checkpoint artifacts."""
    if pending_transactions(root):
        raise ValueError('Recover interrupted stage commits before saving')
    order = stage_order(pipe)
    if manifest["route"] != pipe["route"]:
        raise ValueError("Route does not match the frozen pipeline")
    if set(order) != set(manifest['stages']):
        raise ValueError('Stage inventory mismatch')
    check_snapshots(root, manifest)
    items = [name for name, _ in SNAPSHOTS]
    items.extend(row['path'] for row in verify_frozen_evidence(root, manifest, pipe))
    completed = []
    for stage in order:
        if is_v3(pipe):
            C.slug(stage)
        record = manifest['stages'][stage]
        status = record['status']
        config = pipe['stages'][stage]
        if record.get('submission_uncertain') or status in ('failed', 'running'):
            raise ValueError('Resolve interrupted stage before saving: ' + stage)
        if status in ('pending', 'awaiting_review', 'skipped'):
            if status == 'skipped' and config['kind'] != 'skip':
                raise ValueError('Undeclared skip: ' + stage)
            if record.get('artifacts') or files(safe(root, stage)):
                raise ValueError('Unconfirmed files at stage: ' + stage)
            continue
        if status not in ('done', 'approved') or config['kind'] == 'skip':
            raise ValueError('Invalid checkpoint stage: ' + stage)
        if config['kind'] == 'manual' and status != 'approved':
            raise ValueError('Missing manual approval: ' + stage)
        if status == 'approved':
            approval = record.get('approval') or {}
            if (not isinstance(approval, dict) or type(record.get('manual_override')) is not bool
                    or record.get('error')
                    or any(not isinstance(approval.get(k), str) or not approval[k].strip()
                           for k in ('by', 'note'))):
                raise ValueError('Invalid approval: ' + stage)
        parents = config['depends_on'] if is_v3(pipe) else order[:order.index(stage)]
        if any(manifest['stages'][key]['status'] not in ('done', 'approved', 'skipped')
               for key in parents):
            raise ValueError('Incomplete checkpoint dependency: ' + stage)
        checked_artifacts(root, stage, record['artifacts'])
        if is_v3(pipe):
            verify_saved_outputs(root, stage, config, record)
        else:
            check_stage(root, stage)
        items.extend(row['path'] for row in record['artifacts'])
        completed.append(stage)
    if not completed:
        raise ValueError('No completed artifacts to save')
    return items


def _read(project, root, version):
    path = safe(root, 'manifest.json')
    if sha(path) != version:
        raise ValueError('Design version manifest changed')
    manifest = C.load(path)
    if manifest['project'] != C.load(safe(project, 'design.json'))['id']:
        raise ValueError('Design version belongs to another project')
    pipe = C.load(safe(root, 'pipeline.snapshot.json'))
    expected = set(_inventory(root, manifest, pipe)) | {'manifest.json'}
    if {p.relative_to(root).as_posix() for p in files(root)} != expected:
        raise ValueError('Unexpected design version files')
    return root, manifest, pipe


def read_version(project, version):
    return _read(project, _directory(project, version), version)


def summary(root, manifest):
    return {'version': root.name, 'run_id': manifest['id'], 'route': manifest['route'],
            'parent_version': (manifest.get('recolor_base') or {}).get('version'),
            'run_updated_at': manifest.get('updated_at', manifest['created_at']),
            'stages': [k for k, v in manifest['stages'].items()
                       if v['status'] in ('done', 'approved')]}


def save_version(workspace, ident, run_id, digest):
    with lock(workspace):
        project = C.project(workspace, ident)
        dest = _directory(project, digest)
        if dest.exists():
            root, manifest, _ = read_version(project, digest)
            if manifest['id'] != run_id:
                raise ValueError('Version already belongs to another Run')
            return summary(root, manifest)
        run, manifest, pipe = load_run(project, run_id)
        if sha(safe(run, 'manifest.json')) != digest or manifest['id'] != run_id:
            raise ValueError('Run changed since preview; repeat impact')
        items = _inventory(run, manifest, pipe)
        temp = safe(dest.parent, '.staging-' + uuid4().hex)
        temp.mkdir(parents=True)
        try:
            for name in ['manifest.json', *items]:
                target = safe(temp, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(safe(run, name), target)
            _read(project, temp, digest)
            temp.rename(dest)
        finally:
            if temp.exists():
                shutil.rmtree(temp)
        project_update(append_event, project, 'version_saved', version=digest, run_id=run_id)
        return summary(dest, manifest)


def list_versions(project):
    state = ensure(project, persist=False)
    folder = safe(project, 'versions')
    rows = []
    for path in sorted(folder.glob('*')):
        if not VERSION_ID.fullmatch(path.name):
            continue
        try:
            manifest_path = safe(_directory(project, path.name), 'manifest.json')
            if sha(manifest_path) != path.name:
                raise ValueError('Manifest digest mismatch')
            rows.append(summary(path, C.load(manifest_path)))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            rows.append({'version': path.name, 'error': str(exc)})
    return {'selected_version': state.get('selected_version'),
            'revision': state.get('version_revision', 0), 'versions': rows}


def restore_version(workspace, ident, version, expected_revision):
    with lock(workspace):
        project = C.project(workspace, ident)
        state = ensure(project, persist=False)
        revision = state.get('version_revision', 0)
        if type(expected_revision) is not int or expected_revision != revision:
            raise ValueError('Design selection changed; refresh the version list')
        root, manifest, _ = read_version(project, version)
        previous = state.get('selected_version')
        if previous != version:
            revision += 1
            state.update(selected_version=version, version_revision=revision, updated_at=now())
            C.dump(paths(project)[1], state)
            project_update(append_event, project, 'version_restored', version=version,
                           previous=previous, revision=revision)
        return {**summary(root, manifest), 'revision': revision, 'path': str(root)}


def fork_version(workspace, ident, version, request_id):
    from .project import create_run
    if not request_id:
        raise ValueError('Request ID is required')
    _directory(C.project(workspace, ident), version)
    return create_run(workspace, ident, 'recolor', request_id=request_id,
                      recolor_base={'version': version})


def command(args):
    workspace = C.workspace()
    project = C.project(workspace, args.project)
    if args.operation == 'save':
        result = save_version(workspace, args.project, args.run, args.base_sha256)
    elif args.operation == 'list':
        result = list_versions(project)
    elif args.operation == 'restore':
        result = restore_version(workspace, args.project, args.version, args.revision)
    elif args.operation == 'verify':
        root, manifest, _ = read_version(project, args.version)
        result = {**summary(root, manifest), 'path': str(root), 'integrity_verified': True}
    else:
        run = fork_version(workspace, args.project, args.version, args.request_id)
        result = {'run_id': run.name, 'parent_version': args.version}
    print(json.dumps({'schema': 'fdm.version.v1', **result}, ensure_ascii=False, indent=2))


def register(sp):
    parser = sp.add_parser('version', help='Save and select design snapshots independently of Runs')
    parser.add_argument('project')
    parser.set_defaults(fn=command)
    actions = parser.add_subparsers(dest='operation', required=True)
    save = actions.add_parser('save', help='Save verified completed outputs without selecting them')
    save.add_argument('--run', required=True)
    save.add_argument('--base-sha256', required=True, help='Manifest digest from impact')
    actions.add_parser('list', help='List snapshots and current selection revision')
    for operation in ('verify', 'restore', 'fork-recolor'):
        action = actions.add_parser(operation)
        action.add_argument('version')
        if operation == 'restore':
            action.add_argument('--revision', type=int, required=True, help='Revision from version list')
        if operation == 'fork-recolor':
            action.add_argument('--request-id', required=True)
