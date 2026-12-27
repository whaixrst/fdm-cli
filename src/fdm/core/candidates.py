"""Project-local draft library. Only explicit selection creates a manufacturing Run."""
import json
from pathlib import Path
import re
import shutil
import tempfile

from . import common as C
from .delivery_policy import check_completion
from .artifact import checked_artifacts, entries, safe, sha
from .runtime import load_run, lock, now
from .templates import template_json
from ..adapters.base import AdapterContext
from ..adapters.registry import get_adapter
from ..adapters.silhouette import check_views, masks, save_mesh
from ..validators.appearance import MAX_BYTES, compare, read_mesh, smooth

KEY = re.compile('[a-f0-9]{64}')
ROOT = 'assets/candidates'
SCHEMA = 'fdm.candidate.v1'


def read(project, key, *, verify=True):
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise ValueError('Expected a candidate SHA-256')
    folder = safe(project, ROOT+'/'+key)
    receipt = safe(folder, 'candidate.json')
    if sha(receipt) != key:
        raise ValueError('Candidate manifest changed')
    data = C.load(receipt)
    if data['schema'] != SCHEMA or data['project'] != C.load(safe(project, 'design.json'))['id']:
        raise ValueError('Candidate does not belong to this project')
    if verify:
        for name, digest in data['files'].items():
            if sha(safe(folder, name)) != digest:
                raise ValueError('Candidate file changed: '+name)
    return folder, data


def inventory(project):
    root = safe(project, ROOT)
    if not root.exists():
        return []
    rows = []
    for key in sorted(x.name for x in root.iterdir() if KEY.fullmatch(x.name)):
        try:
            _, data = read(project, key, verify=False)
            rows.append(dict(data, id=key))
        except (ValueError, KeyError, OSError):
            rows.append({'id': key, 'invalid': True})
    return rows


def create(workspace, ident, *, engine, views=None, depth=None, parent=None, top=None,
           run_id=None, external=None):
    with lock(workspace):
        project = C.project(workspace, ident)
        design = C.load(safe(project, 'design.json'))
        if design['route'] != 'reconstruction' or design.get('text_kind'):
            raise ValueError('需要参考图建模项目')
        root = safe(project, ROOT)
        root.mkdir(parents=True, exist_ok=True)
        origin = {'engine': engine}
        refs = safe(project, 'references')
        model = None
        frozen = None
        if engine == 'smooth':
            base, prior = read(project, parent)
            if prior["origin"].get("palette"):
                raise ValueError("已配色候选不可直接平滑，请保留面色")
            if not prior['registered']:
                raise ValueError('局部平滑仅支持本地轮廓候选')
            refs = safe(base, 'inputs')
            design = C.load(safe(base, 'design.json'))
            frozen = prior['files']
            views = prior['views']
            origin.update(parent=parent, source_sha256=prior['files']['source.glb'])
        elif engine == 'run':
            run, manifest, pipe = load_run(project, run_id)
            stage = pipe['stages'].get('generate', {})
            record = manifest['stages'].get('generate', {})
            if record.get('status') not in ('done', 'approved'):
                raise ValueError('需要已完成或已审核的 generate 阶段')
            from .v3 import verify_saved_outputs
            check_completion(pipe, 'generate', record)
            checked_artifacts(run, 'generate', record['artifacts'])
            verify_saved_outputs(run, 'generate', stage, record)
            frozen = {x['path']: x['sha256'] for x in manifest['inputs']}
            model = safe(run, 'generate/source.glb')
            refs = safe(run, 'inputs')
            design = C.load(safe(run, 'design.snapshot.json'))
            origin.update(run=run_id, adapter=stage['kind'], workflow=stage.get('workflow_ref'),
                          manual_override=record.get('manual_override', False),
                          pipeline_sha256=manifest['pipeline_sha256'], source_sha256=sha(model))
        elif engine == 'external' and external is not None:
            model = Path(external).absolute()
            if not model.is_file() or model.stat().st_size > MAX_BYTES:
                raise ValueError('Expected a GLB file up to 64 MiB')
            origin.update(filename=model.name, source_sha256=sha(model))
        elif engine not in ('extrude', 'hull'):
            raise ValueError('Unknown candidate engine')
        views = sorted(check_views(views))
        with tempfile.TemporaryDirectory(dir=root) as temp:
            staging = Path(temp)
            folder = staging / 'draft'
            folder.mkdir()
            inputs = folder / 'inputs'
            (inputs / 'original').mkdir(parents=True)
            files = ['source.glb', 'design.json']
            C.dump(folder / 'design.json', design)
            for view in views:
                name = 'original/'+view+'.png'
                image = safe(refs, name)
                if not image.is_file():
                    raise ValueError('缺少参考图 '+name)
                if image.stat().st_size > 32 * 1024 * 1024:
                    raise ValueError('Reference image exceeds 32 MiB')
                shutil.copyfile(image, inputs / name)
                if frozen is not None and sha(inputs / name) != frozen.get('inputs/'+name):
                    raise ValueError('Reference missing from frozen evidence or changed: '+name)
                files.extend(['inputs/'+name, view+'.png'])
            outlines = masks(inputs, views)
            path = folder / 'source.glb'
            protected = None
            if model is not None:
                if model.stat().st_size > MAX_BYTES:
                    raise ValueError('Candidate exceeds 64 MiB')
                shutil.copyfile(model, path)
                if sha(path) != origin['source_sha256']:
                    raise ValueError('Source model changed during copy')
            elif engine == 'smooth':
                old, faces = read_mesh(safe(base, 'source.glb'))
                updated, protected, info = smooth(old, faces, top)
                save_mesh(path, updated, faces)
                origin.update(info)
            else:
                options = dict(operation=engine, views=views)
                if engine == 'extrude':
                    options['depth'] = origin['depth'] = depth
                get_adapter('silhouette').execute(AdapterContext(
                    workspace, project, folder, '.', options, {}, {}))
            vertices, indices = read_mesh(path)
            if protected is not None:
                if (indices.tobytes() != faces.tobytes() or vertices.shape != old.shape
                        or vertices[protected].tobytes() != old[protected].tobytes()):
                    raise ValueError('Local edit changed protected geometry or topology')
                origin['protected_changes'] = 0
            quality = compare(folder, vertices, indices, outlines, registered=model is None)
            record = dict(schema=SCHEMA, project=ident, origin=origin, views=views,
                          registered=model is None, quality=quality,
                          files={name: sha(folder / name) for name in files})
            C.dump(folder / 'candidate.json', record)
            key = sha(folder / 'candidate.json')
            target = safe(root, key)
            if target.exists():
                read(project, key)
            else:
                folder.rename(target)
            return dict(record, id=key)


def freeze(project, key, staging):
    base, record = read(project, key)
    check_views(record['views'])
    for name in ['design.json', 'source.glb']+['inputs/original/'+v+'.png' for v in record['views']]:
        dest = {'design.json': 'design.snapshot.json', 'source.glb': 'generate/source.glb'}.get(name, name)
        path = safe(staging, dest)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(safe(base, name), path)
        if sha(path) != record['files'][name]:
            raise ValueError('Candidate changed while selecting')
    from .v3 import validate_pipeline
    pipe = validate_pipeline(template_json('workspace', 'workflows/pipelines/operators.v3.json'), 'reconstruction')
    if record['origin'].get('base'):
        size = record['origin']['base']['size_mm']
        pipe['stages']['analyze']['manufacturability']['target_max_dimension_mm'] = size
        pipe['stages']['plan']['policy']['manufacturability']['target_max_dimension_mm'] = size
    C.dump(staging / 'pipeline.snapshot.json', pipe)
    C.dump(staging / 'inputs/candidate.json', record)
    if sha(staging / 'inputs/candidate.json') != key:
        raise ValueError('Invalid candidate receipt')
    return pipe


def selected_manifest(staging, manifest, key):
    manifest.update(candidate_id=key, status='blocked', pipeline_sha256=sha(staging / 'pipeline.snapshot.json'),
                    inputs=[dict(path=x['path'], sha256=x['sha256']) for x in entries(staging, 'inputs')])
    artifacts = entries(staging, 'generate')
    manifest['stages']['generate'].update(status='awaiting_review', artifacts=artifacts, manual_override=False,
                                         imported_at=now(), last_import_files={'source.glb': artifacts[0]['sha256']})

    C.dump(staging / 'manifest.json', manifest)


def command(args):
    from .project import create_run
    w = C.workspace()
    p = C.project(w, args.project)
    if args.action == 'list':
        result = inventory(p)
    elif args.action == 'select':
        run = create_run(w, args.project, candidate_id=args.id, request_id=args.request_id)
        result = {'run_id': run.name, 'candidate': args.id}
    else:
        result = create(w, args.project, **{k: getattr(args, k, None)
                        for k in ('engine', 'views', 'depth', 'parent', 'top', 'run_id', 'external')})
    print(json.dumps(result, ensure_ascii=False, indent=2))


def register(sp):
    p = sp.add_parser('candidate', help='Compare reference-based GLB drafts before selecting a Run')
    p.add_argument('project')
    p.set_defaults(fn=command)
    actions = p.add_subparsers(dest='action', required=True)
    actions.add_parser('list')
    for engine in ('extrude', 'hull', 'run', 'external'):
        item = actions.add_parser(engine)
        item.set_defaults(engine=engine)
        item.add_argument('--views', nargs='+', required=True)
        if engine == 'extrude':
            item.add_argument('--depth', type=float, required=True, help='Fraction of reference width')
        if engine == 'run':
            item.add_argument('--run', dest='run_id', required=True)
        if engine == 'external':
            item.add_argument('external')
    edit = actions.add_parser('smooth')
    edit.set_defaults(engine='smooth')
    edit.add_argument('parent')
    edit.add_argument('--top', type=int, required=True)
    select = actions.add_parser('select')
    select.add_argument('id')
    select.add_argument('--request-id')
