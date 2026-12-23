"""Run locking, snapshot verification and execution context helpers."""
import contextlib
from contextvars import ContextVar
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from . import common as C
from .artifact import safe, sha
from .diagnostics import bind_run, event
from urllib.parse import urlsplit

_held_workspace = ContextVar('held_workspace', default=None)


class WorkspaceLocked(ValueError):
    """Another Workspace writer holds the operation lock."""


def now():
    return datetime.now(timezone.utc).isoformat()


def read_run(project, run_id):
    """Load a published Run's manifest, never a staging directory."""
    if not isinstance(run_id, str) or not run_id:
        raise ValueError('Specify --run ID (see fdm status)')
    if run_id.startswith('.'):
        raise ValueError('Run not found')
    r = safe(project, 'runs/' + run_id)
    path = safe(r, 'manifest.json')
    if r.parent != project / 'runs' or r.name != run_id or not path.is_file():
        raise ValueError('Run not found')
    from .run_update import PENDING, recover
    if safe(r, PENDING).exists():
        from .locations import owner
        workspace = owner(project.parents[1]) or project.parents[2]
        with contextlib.nullcontext() if _held_workspace.get() == workspace.resolve() else lock(workspace):
            recover(r, save)
    return r, C.load(path)


def load_run(project, run_id, *, verify_inputs=True):
    r, m = read_run(project, run_id)
    if not (r/'pipeline.snapshot.json').exists():
        raise ValueError('Legacy run: create a fresh run with fdm new-run; prior data is preserved')
    if sha(safe(r,'pipeline.snapshot.json'))!=m['pipeline_sha256'] or sha(safe(r,'design.snapshot.json'))!=m['design_sha256']:
        raise ValueError('Run snapshots modified; create a new run')
    if verify_inputs:
        for v in m.get('inputs',[]):
            if sha(safe(r,v['path']))!=v['sha256']:
                raise ValueError('Run input changed: '+v['path'])
    return r, m, C.load(safe(r, 'pipeline.snapshot.json'))


def get(a, *, verify_inputs=True, workspace=None):
    w = workspace or C.workspace()
    p=C.project(w,a.project)
    r, m, pipe = load_run(p, a.run, verify_inputs=verify_inputs)
    bind_run(r)
    event('run.loaded',status=m['status'],route=m['route'])
    return w,p,r,m,pipe


@contextlib.contextmanager
def lock(w):
    p=safe(w, 'runtime/fdm.lock')
    p.parent.mkdir(parents=True,exist_ok=True)
    try:
        fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError:
        event('lock.conflict', level='WARNING')
        raise WorkspaceLocked(f'Workspace locked: {p}. Retry when the operation finishes; remove a stale lock only after verifying no writer/engine job is active.') from None
    acquired = time.monotonic()
    try:
        with os.fdopen(fd,'w') as f:
            f.write(str(os.getpid()))
        event('lock.acquired',level='DEBUG')
        token = _held_workspace.set(w.resolve())
        try:
            yield
        finally:
            _held_workspace.reset(token)
    finally:
        p.unlink(missing_ok=True)
        event('lock.released', level='DEBUG', duration_ms=round((time.monotonic()-acquired)*1000))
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
    from .session import project_update, record_run_state
    project_update(record_run_state, r, m)
