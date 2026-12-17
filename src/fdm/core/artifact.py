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


def resolve_input(run, manifest, bindings, role):
    """Resolve a unique typed input and record the exact verified bytes."""
    matches = [binding for binding in bindings if binding['role'] == role]
    if len(matches) != 1:
        raise ValueError('Expected one declared input for role: ' + role)
    stage = matches[0]['from_stage']
    record = manifest['stages'][stage]
    if record['status'] not in ('done', 'approved'):
        raise ValueError('Input stage incomplete: ' + stage)
    matches = [item for item in record.get('typed_artifacts', []) if item['role'] == role]
    if len(matches) != 1:
        raise ValueError('Expected one saved artifact for role: ' + role)
    item = matches[0]
    path = safe(safe(run, stage), item['path'])
    proof = {'from_stage': stage, 'role': role, 'path': path.relative_to(run).as_posix(),
             'sha256': item['sha256'], 'bytes': item['bytes']}
    if (not path.is_file() or path.stat().st_size != proof['bytes'] or sha(path) != proof['sha256']
            or {key: proof[key] for key in ('path', 'sha256', 'bytes')} not in record['artifacts']):
        raise ValueError('Input artifact is missing or changed: ' + role)
    return path, proof


def require_previous(r,m,s):
    for k in S[:S.index(s)]:
        v=m['stages'][k]
        if v['status']=='skipped':
            continue
        if v['status'] not in ('done','approved'):
            raise ValueError('Prior stage incomplete: '+k)
        checked_artifacts(r,k,v['artifacts'])
