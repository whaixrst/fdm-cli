"""Artifact paths, content hashes, and immutable completed stages."""
import hashlib
import stat
from pathlib import Path
from .common import STAGES as S


def reject_link(p):
    """Reject symlinks and Windows reparse points, including dangling links."""
    try:
        info = p.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ValueError('Linked path is not allowed: '+str(p))


def sha(p):
    reject_link(p)
    h = hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda: f.read(1024*1024), b''):
            h.update(b)
    return h.hexdigest()


def safe(base, name):
    name = Path(name)
    if name.is_absolute() or name.drive or '..' in name.parts:
        raise ValueError('Path escapes directory: '+str(name))
    reject_link(base)
    p = base
    for part in name.parts:
        p = p/part
        reject_link(p)
    if not p.resolve().is_relative_to(base.resolve()):
        raise ValueError('Path escapes directory: '+str(name))
    return p


def files(p):
    reject_link(p)
    result = []
    if not p.exists():
        return result
    if not p.is_dir():
        raise ValueError('Expected artifact directory: '+str(p))
    for child in p.iterdir():
        reject_link(child)
        if child.is_dir():
            result.extend(files(child))
        elif child.is_file():
            result.append(child)
        else:
            raise ValueError('Unsupported artifact file: '+str(child))
    return sorted(result)


def entries(r,s):
    return [{'path':x.relative_to(r).as_posix(),'sha256':sha(x),'bytes':x.stat().st_size} for x in files(r/s)]


def checked_artifacts(r,s,values):
    if not values:
        raise ValueError('No artifacts for '+s)
    if entries(r,s)!=values:
        raise ValueError('Artifacts changed after import/completion: '+s+'; create a new run')


def require_previous(r,m,s):
    for k in S[:S.index(s)]:
        v=m['stages'][k]
        if v['status']=='skipped':
            continue
        if v['status'] not in ('done','approved'):
            raise ValueError('Prior stage incomplete: '+k)
        checked_artifacts(r,k,v['artifacts'])
