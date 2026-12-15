"""Project and run creation, status queries."""
import hashlib
import shutil
from datetime import datetime, timezone
from uuid import uuid4
from .common import STAGES, slug, workspace, project, dump, load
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
    event('project.created',project_id=f'{series}/{name}',route=a.route)
    print(f'Created {series}/{name}: {p}')

def new_run(a):
    w=workspace()
    p=project(w,a.project)
    design=load(p/'design.json')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid4().hex[:8]
    r=p/'runs'/stamp
    r.mkdir(parents=True)
    for stage in STAGES:
        (r/stage).mkdir()
    shutil.copy2(p/'design.json',r/'design.snapshot.json')
    dump(r/'manifest.json',{'schema':'fdm.run.v1','id':stamp,'project':a.project,'route':a.route or design['route'],'status':'created','created_at':datetime.now(timezone.utc).isoformat(),'design_sha256':hashlib.sha256((r/'design.snapshot.json').read_bytes()).hexdigest(),'stages':{s:{'status':'pending','artifacts':[]} for s in STAGES}})
    from .pipeline import snapshot
    try:
        snapshot(w,p,r)
    except Exception:
        shutil.rmtree(r)
        raise
    bind_run(r)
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
            m=load(runs[0])
            print(f"  latest={m['id']}  status={m['status']}")
            for s,v in m['stages'].items():
                print(f"  {s}: {v['status']} ({len(v['artifacts'])} artifacts)")
