"""Project and run creation, status queries."""
from contextlib import nullcontext
import re
import shutil
import stat
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from . import locations
from .common import slug, workspace, project, dump, load
from .artifact import safe, sha
from .runtime import lock, now
from .templates import template_text, template_json, install_file
from .diagnostics import bind_run, event

PROJECT_AGENT = template_text('project', 'AGENTS.md')
REQUEST_ID = re.compile(r'[0-9a-f]{32}')

def new(a):
    w = workspace()
    p = create_project(w, a)
    print(f'Created {a.series}/{a.name}: {p}')


def create_project(w, a, *, pipeline=None, directory=None, reference_setup=False):
    """Create a project without starting a run or changing workspace defaults."""
    from .dialogue import clean_text, seed
    kind = getattr(a, 'text_kind', None)
    brief = getattr(a, 'brief', None)
    route = a.route
    if kind is not None:
        if kind not in ('art', 'engineering', 'organizer', 'planetary', 'mechanical') or route != 'reconstruction' or pipeline is not None:
            raise ValueError('Invalid text project type or conflicting route')
        route = 'parametric' if kind == 'engineering' else 'reconstruction'
        brief = clean_text(brief)
        if kind in ('art', 'organizer', 'planetary', 'mechanical'):
            pipeline = template_json('workspace', 'workflows/pipelines/operators.v3.json')
    elif brief is not None:
        brief = clean_text(brief)
    series, name = slug(a.series), slug(a.name)
    ident = f'{series}/{name}'
    custom = isinstance(directory, str) and bool(directory.strip())
    with locations.directory_lock() if custom else nullcontext(), lock(w):
        config = locations.settings()
        p, external = locations.project_destination(w, ident, directory, config)
        p.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='.fdm-project-', dir=p.parent) as staging:
            # The temp directory owns the scaffold until the final rename.
            proposal = Path(staging)/'project'
            _scaffold(proposal, ident, a.title or name, route, kind, brief, pipeline, seed, reference_setup)
            _publish_project(w, ident, p, proposal, config if external else None)
    event('project.created',project_id=ident,route=route)
    return p


def _scaffold(p, ident, title, route, kind, brief, pipeline, seed, reference_setup):
    from .session import ensure

    for d in ('references/original','references/views','assets/approved','runs','releases','notes'):
        (p/d).mkdir(parents=True)
    data = template_json('project', 'design.json')
    data.update(id=ident, title=title, route=route)
    if kind:
        data['text_kind'] = kind
    if brief:
        data['brief'] = brief
    if reference_setup:
        data['reference_setup'] = True
    if pipeline is not None:
        dump(p/'pipeline.json', pipeline)
    dump(p/'design.json', data)
    install_file('project', 'AGENTS.md', p/'AGENTS.md')
    ensure(p)
    if brief:
        seed(p, brief)


def _publish_project(w, ident, path, draft, config):
    # Record the external path first so a crash cannot hide a published project.
    # A failed rename restores the previous registration, if it changed.
    added = False
    if config is not None:
        config.setdefault('workspace', str(w))
        rows = config['project_directories'].setdefault(str(w), {})
        if ident not in rows:
            rows[ident] = str(path)
            dump(locations.preferences(), config)
            added = True
    empty_mode = None
    try:
        if path.exists():
            mode = stat.S_IMODE(path.stat().st_mode)
            draft.chmod(mode)
            path.rmdir()  # Refuse to remove data if the empty directory has changed.
            empty_mode = mode
        draft.rename(path)
    except Exception:
        if added:
            del rows[ident]
            dump(locations.preferences(), config)
        if empty_mode is not None and not path.exists():
            path.mkdir(mode=empty_mode, exist_ok=True)
        raise

def new_run(a):
    r = create_run(workspace(), a.project, a.route, request_id=getattr(a, 'request_id', None))
    bind_run(r)
    print(f'Run created: {r}')
    return r


def create_run(w, ident, route=None, *, request_id=None, locked=False, recolor_base=None,
               cad_request=None, cad_parent=None, cad_confirmation=None, candidate_id=None,
               assembly_base=None, spatial_edit=None, edited_mesh=None, agent_design=None,
               expected_reference_mode=None):
    """Freeze once under the same writer lock used by reference uploads.

    The lock is not reentrant. Pass locked=True only when the caller already
    holds it; the default still acquires the lock.
    """
    from .pipeline import resolved_pipeline, snapshot
    from .session import project_update, record_new_run, runs
    from .v3 import is_v3, stage_order

    if request_id is not None and (not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id)):
        raise ValueError('Request ID must be 32 lowercase hexadecimal characters')

    def publish():
        p = project(w, ident)
        if expected_reference_mode is not None:
            from .reference_intake import current
            if expected_reference_mode != current(p):
                raise ValueError('建模流程已变化，请刷新后重新选择')
        from .cad import prepare, available
        design = load(safe(p, 'design.json'))
        if assembly_base is not None and (not isinstance(assembly_base, dict) or design['route'] != 'reconstruction'
                                          or any(x is not None for x in (candidate_id, recolor_base, route, cad_request))):
            raise ValueError('Invalid assembly base')
        if candidate_id is not None and (design['route'] != 'reconstruction' or design.get('text_kind')
                                         or recolor_base or route is not None or cad_request is not None):
            raise ValueError('Select candidates only in reference projects')
        if design.get('text_kind') in ('organizer','planetary','mechanical') and not (agent_design or edited_mesh or assembly_base):
            raise ValueError('请通过 fdm harness 核对并确认设计')
        spec = None
        if design.get('text_kind') == 'engineering':
            if route not in (None, 'parametric') or recolor_base or cad_request is None:
                raise ValueError('请通过 fdm cad 核对尺寸后使用 --create 创建工程版本')
            spec = prepare(p, cad_request, cad_parent)
            if cad_confirmation is not None and spec != cad_confirmation:
                raise ValueError('参数或基线已变化，请重新预览')
        elif cad_request is not None or cad_parent is not None:
            raise ValueError('需要工程类文字建模项目')
        if request_id:
            for path in reversed(runs(p)):
                old = load(path)
                if old.get('creation_request_id') == request_id:
                    if old.get('spatial_edit') != spatial_edit:
                        raise ValueError('Different spatial edit for this request')
                    if old.get('requested_route') != route:
                        raise ValueError('Request ID already used with a different route')
                    if old.get('assembly_base') != assembly_base:
                        raise ValueError('Request ID already used with a different assembly plan')
                    if old.get('candidate_id') != candidate_id or old.get('recolor_base') != recolor_base:
                        raise ValueError('Request ID already used with a different base')
                    if spec is not None and load(safe(path.parent, 'design.snapshot.json')).get('cad') != spec:
                        raise ValueError('Request ID already used with different parameters')
                    return path.parent
        if spec and not available():
            raise ValueError('请安装工程建模依赖 pip install "fdm-workbench[cad]"')
        parent = safe(p, 'runs')
        parent.mkdir(exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid4().hex[:8]
        r = safe(parent, stamp)
        # Below runs/ for same-volume atomic rename, but never one of the
        # directly addressable Run directories, even after process death.
        staging = safe(parent, '.staging/' + stamp)
        staging.mkdir(parents=True)
        try:
            design_path = staging / 'design.snapshot.json'
            if assembly_base is not None:
                from . import assembly
                pipe = assembly.freeze(w, p, assembly_base, staging)
                selected = 'reconstruction'
                design_hash = sha(design_path)
            elif candidate_id is not None:
                from .candidates import freeze, selected_manifest
                pipe = freeze(p, candidate_id, staging)
                selected = 'reconstruction'
                design_hash = sha(design_path)
            elif recolor_base is None:
                if spec:
                    dump(design_path, dict(design, cad=spec))
                else:
                    shutil.copy2(safe(p, 'design.json'), design_path)
                selected = route or load(design_path)['route']
                pipe = resolved_pipeline(w, p, selected)
                if spec and pipe != template_json('workspace', 'workflows/pipelines/reducer.v3.json'):
                    raise ValueError('工程文字建模仅支持标准变径转接头流程')
                design_hash = sha(design_path)
            else:
                from .changes import load_recolor_base, freeze_recolor
                base_run, old, pipe = load_recolor_base(p, recolor_base)
                selected = 'recolor'
                design_hash = old['design_sha256']
            organizer_size = None
            if agent_design:
                from . import harness
                organizer_size = harness.configure(pipe, agent_design[1])
            elif edited_mesh and design.get('text_kind') in ('organizer','planetary','mechanical'):
                from .runtime import load_run
                _, parent_manifest, pipe = load_run(p, spatial_edit['parent'])
                organizer_size = parent_manifest.get('organizer_size_mm')
            names = stage_order(pipe)
            for stage in names:
                safe(staging, stage).mkdir(exist_ok=True)
            manifest = {'schema': 'fdm.run.v2' if is_v3(pipe) else 'fdm.run.v1',
                        'id': stamp, 'project': ident, 'route': selected, 'status': 'created',
                        'created_at': now(), 'design_sha256': design_hash,
                        'stages': {s: {'status': 'pending', 'artifacts': []} for s in names}}
            if organizer_size:
                manifest['organizer_size_mm'] = organizer_size
            if spatial_edit:
                manifest['spatial_edit'] = spatial_edit
            if spec:
                manifest['change_set'] = dict(schema='fdm.change.v1', operation='cad',
                                              parent_run=cad_parent, changed=spec['changed'],
                                              affected=names, requires_review=['review'])
            if request_id:
                manifest.update(creation_request_id=request_id, requested_route=route)
            if assembly_base is not None:
                assembly.publish(staging, manifest, assembly_base)
            elif candidate_id is not None:
                selected_manifest(staging, manifest, candidate_id)
            elif recolor_base is None:
                snapshot(w, p, staging, pipe=pipe, manifest=manifest)
            else:
                freeze_recolor(base_run, old, pipe, staging, manifest, recolor_base)
            if edited_mesh is not None:
                from .spatial import stage_mesh
                stage_mesh(p, staging, manifest, edited_mesh)
            if agent_design:
                harness.stage(staging, manifest, *agent_design)
            staging.rename(r)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
            try:
                staging.parent.rmdir()
            except OSError:
                pass  # Preserve abandoned staging directories after a hard stop.
        project_update(record_new_run, p, r.name)
        event('run.created', route=selected, run_id=r.name)
        return r

    if locked:
        return publish()
    with lock(w):
        return publish()

def status(a):
    w=workspace()
    items=[project(w,a.project)] if a.project else locations.project_paths(w)
    if not items:
        print('No projects.')
        return
    for p in items:
        d=load(p/'design.json')
        from .session import ensure, runs
        found = runs(p)
        print(f"{d['id']}  route={d['route']}  runs={len(found)}")
        if found:
            selected = ensure(p, found=found).get('active_run')
            chosen = p / 'runs' / selected / 'manifest.json' if selected else found[-1]
            if not chosen.is_file():
                raise ValueError('Project session points to a missing Run')
            m=load(chosen)
            print(f"  active={m['id']}  status={m['status']}")
            from .run_view import run_snapshot, plan_detail, print_plan
            pipe = load(chosen.parent / 'pipeline.snapshot.json')
            view = run_snapshot(chosen.parent, m, pipe)
            print(f"  Progress: {view['completed']}/{view['total']} stages")
            for row in view['stages']:
                print(f"  {row['number']:02}/{view['total']:02} {row['id']}: {row['status']} ({len(row['artifacts'])} artifacts)")
            plan = plan_detail(chosen.parent, m, pipe)
            if plan and plan.get('decision') == 'manual_required':
                print_plan(plan)
            print('  Detailed report: fdm report ' + d['id'] + ' --run ' + m['id'])
