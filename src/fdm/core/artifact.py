"""Artifact paths, content hashes, and immutable completed stages."""
import hashlib
from .common import STAGES as S

def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()
def safe(base, name):
    p=(base/name).resolve()
    if not p.is_relative_to(base.resolve()): raise ValueError('Path escapes directory: '+str(name))
    return p
def files(p): return sorted(x for x in p.rglob('*') if x.is_file() and not x.is_symlink())
def entries(r,s):
    return [{'path':x.relative_to(r).as_posix(),'sha256':sha(x),'bytes':x.stat().st_size} for x in files(r/s)]
def checked_artifacts(r,s,values):
    if not values: raise ValueError('No artifacts for '+s)
    if entries(r,s)!=values: raise ValueError('Artifacts changed after completion: '+s+'; create a new run')
def require_previous(r,m,s):
    for k in S[:S.index(s)]:
        v=m['stages'][k]
        if v['status']=='skipped': continue
        if v['status'] not in ('done','approved'): raise ValueError('Prior stage incomplete: '+k)
        checked_artifacts(r,k,v['artifacts'])
