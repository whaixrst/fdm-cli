"""Run locking, snapshot verification and execution context helpers."""
import contextlib
import os
from datetime import datetime, timezone
from pathlib import Path
from . import common as C
from .artifact import safe, sha
from .diagnostics import bind_run, event
from urllib.parse import urlsplit

def now():
    return datetime.now(timezone.utc).isoformat()
def get(a):
    w=C.workspace()
    p=C.project(w,a.project)
    if not a.run:
        raise ValueError('Specify --run ID (see fdm status)')
    safe(w,p.relative_to(w))
    r=safe(p,'runs/'+a.run)
    if r.parent.resolve() != (p/'runs').resolve() or not (r/'manifest.json').exists():
        raise ValueError('Run not found')
    m=C.load(safe(r,'manifest.json'))
    if not (r/'pipeline.snapshot.json').exists():
        raise ValueError('Legacy run: create a fresh run with fdm new-run; prior data is preserved')
    if sha(safe(r,'pipeline.snapshot.json'))!=m['pipeline_sha256'] or sha(safe(r,'design.snapshot.json'))!=m['design_sha256']:
        raise ValueError('Run snapshots modified; create a new run')
    for v in m.get('inputs',[]):
        if sha(safe(r,v['path']))!=v['sha256']:
            raise ValueError('Run input changed: '+v['path'])
    bind_run(r)
    event('run.loaded',status=m['status'],route=m['route'])
    return w,p,r,m,C.load(r/'pipeline.snapshot.json')
@contextlib.contextmanager
def lock(w):
    p=w/'runtime/fdm.lock'
    p.parent.mkdir(parents=True,exist_ok=True)
    try:
        fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError:
        raise ValueError(f'Workspace locked: {p}. Remove only after verifying no runner/engine job is active.')
    try:
        with os.fdopen(fd,'w') as f:
            f.write(str(os.getpid()))
        event('lock.acquired',level='DEBUG')
        yield
    finally:
        p.unlink(missing_ok=True)
        event('lock.released',level='DEBUG')
def config(w):
    p=w/'config.local.json'
    data=C.load(p) if p.exists() else C.load(w/'config.local.example.json')
    if not isinstance(data,dict):
        raise ValueError('config.local.json must be a JSON object')
    for key in ('comfyui_url','comfyui_dir','blender_exe','bambu_studio_exe'):
        if key in data and not isinstance(data[key],str):
            raise ValueError('config.local.json '+key+' must be a string')
    if 'comfyui_url' in data:
        url=urlsplit(data['comfyui_url'])
        if url.scheme not in ('http','https') or not url.hostname:
            raise ValueError('config.local.json comfyui_url must be an HTTP(S) URL')
    from .log_policy import LogPolicy
    LogPolicy.from_config(w)
    return data
def ctx(w,p,r,s):
    return {'workspace':str(w),'project':str(p),'run':str(r),'stage':str(r/s),'inputs':str(r/'inputs'),'run_id':r.name}
def expand(v,c):
    if isinstance(v,str):
        for k,x in c.items():
            v=v.replace('{'+k+'}',x)
        return v
    if isinstance(v,list):
        return [expand(x,c) for x in v]
    if isinstance(v,dict):
        return {k:expand(x,c) for k,x in v.items()}
    return v
def location(w,v):
    p=Path(os.path.expandvars(v)).expanduser()
    return p if p.is_absolute() else w/p
def save(r,m):
    m['updated_at']=now()
    C.dump(r/'manifest.json',m)
    from .session import record_run_state
    record_run_state(r,m)
