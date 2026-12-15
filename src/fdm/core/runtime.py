"""Run locking, snapshot verification and execution context helpers."""
import contextlib, os
from datetime import datetime, timezone
from pathlib import Path
from . import common as C
from .artifact import safe, sha

def now(): return datetime.now(timezone.utc).isoformat()
def get(a):
    w=C.workspace(); p=C.project(w,a.project)
    if not a.run: raise ValueError('Specify --run ID (see fdm status)')
    r=safe(p/'runs',a.run)
    if r.parent != (p/'runs').resolve() or not (r/'manifest.json').exists(): raise ValueError('Run not found')
    m=C.load(r/'manifest.json')
    if not (r/'pipeline.snapshot.json').exists(): raise ValueError('Legacy run: create a fresh run with fdm new-run; prior data is preserved')
    if sha(r/'pipeline.snapshot.json')!=m['pipeline_sha256'] or sha(r/'design.snapshot.json')!=m['design_sha256']: raise ValueError('Run snapshots modified; create a new run')
    for v in m.get('inputs',[]):
        if sha(safe(r,v['path']))!=v['sha256']: raise ValueError('Run input changed: '+v['path'])
    return w,p,r,m,C.load(r/'pipeline.snapshot.json')
@contextlib.contextmanager
def lock(w):
    p=w/'runtime/fdm.lock'; p.parent.mkdir(parents=True,exist_ok=True)
    try: fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError: raise ValueError(f'Workspace locked: {p}. Remove only after verifying no runner/engine job is active.')
    try:
        with os.fdopen(fd,'w') as f: f.write(str(os.getpid()))
        yield
    finally: p.unlink(missing_ok=True)
def config(w):
    p=w/'config.local.json'; return C.load(p) if p.exists() else C.load(w/'config.local.example.json')
def ctx(w,p,r,s):
    return {'workspace':str(w),'project':str(p),'run':str(r),'stage':str(r/s),'inputs':str(r/'inputs'),'run_id':r.name}
def expand(v,c):
    if isinstance(v,str):
        for k,x in c.items(): v=v.replace('{'+k+'}',x)
        return v
    if isinstance(v,list): return [expand(x,c) for x in v]
    if isinstance(v,dict): return {k:expand(x,c) for k,x in v.items()}
    return v
def location(w,v):
    p=Path(os.path.expandvars(v)).expanduser(); return p if p.is_absolute() else w/p
def save(r,m):
    m['updated_at']=now(); C.dump(r/'manifest.json',m)
