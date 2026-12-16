"""Project and run creation, status queries."""
import hashlib
import shutil
from datetime import datetime, timezone
from uuid import uuid4
from .common import slug, workspace, project, dump, load
from .templates import template_text, template_json, install_file
from .diagnostics import bind_run, event

PROJECT_AGENT = template_text('project', 'AGENTS.md')

def new(a):
    w=workspace()
    series=slug(a.series)
    name=slug(a.name)
    p=w/'projects'/series/name
    if p.exists():
        raise ValueError(f'Project directory already exists: {p}')
    p.mkdir(parents=True)
    for d in ('references/original','references/views','assets/approved','runs','releases','notes'):
        (p/d).mkdir(parents=True)
    data = template_json('project', 'design.json')
    data.update(id=f'{series}/{name}', title=a.title or name, route=a.route)
    dump(p/'design.json', data)
    install_file('project', 'AGENTS.md', p/'AGENTS.md')
    from .session import ensure
    ensure(p)
    event('project.created',project_id=f'{series}/{name}',route=a.route)
    print(f'Created {series}/{name}: {p}')

def new_run(a):
    w=workspace()
    p=project(w,a.project)
    design=load(p/'design.json')
    from .pipeline import pipeline
    from .v3 import is_v3, stage_order
    route=a.route or design['route']
    pipe=pipeline(w,p,route)
    names=stage_order(pipe)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid4().hex[:8]
    r=p/'runs'/stamp
    r.mkdir(parents=True)
    for stage in names:
        (r/stage).mkdir()
    shutil.copy2(p/'design.json',r/'design.snapshot.json')
    dump(r/'manifest.json',{'schema':'fdm.run.v2' if is_v3(pipe) else 'fdm.run.v1','id':stamp,'project':a.project,'route':route,'status':'created','created_at':datetime.now(timezone.utc).isoformat(),'design_sha256':hashlib.sha256((r/'design.snapshot.json').read_bytes()).hexdigest(),'stages':{s:{'status':'pending','artifacts':[]} for s in names}})
    from .pipeline import snapshot
    try:
        snapshot(w,p,r)
    except Exception:
        shutil.rmtree(r)
        raise
    bind_run(r)
    from .session import record_new_run
    record_new_run(p,r.name)
    event('run.created',route=a.route or design['route'])
    print(f'Run created: {r}')
    return r

def status(a):
    w=workspace()
    items=[project(w,a.project)] if a.project else sorted(x.parent for x in (w/'projects').glob('*/*/design.json'))
    if not items:
        print('No projects.')
        return
    for p in items:
        d=load(p/'design.json')
        runs=sorted((p/'runs').glob('*/manifest.json'),reverse=True)
        print(f"{d['id']}  route={d['route']}  runs={len(runs)}")
        if runs:
            from .session import ensure
            selected = ensure(p).get('active_run')
            chosen = p / 'runs' / selected / 'manifest.json' if selected else runs[0]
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
