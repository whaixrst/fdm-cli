"""Shared constants and filesystem primitives; no CLI or engine dependencies."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
import re
from pathlib import Path
from uuid import uuid4

STAGES = ('01_views','02_geometry','03_mesh','04_palette','05_parts','06_package','07_slice','08_review')
ROUTES = ('reconstruction','parametric','hybrid','recolor')
def dump(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    # Atomic replacement within the same directory.
    tmp = p.with_name(p.name + '.' + uuid4().hex + '.tmp')
    try:
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
        tmp.replace(p)
    finally:
        tmp.unlink(missing_ok=True)


def create_json_exclusive(p, obj):
    """Publish initial JSON only if absent, without exposing partial bytes."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + '.' + uuid4().hex + '.tmp')
    try:
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        try:
            os.link(tmp, p)
        except FileExistsError:
            pass
    finally:
        tmp.unlink(missing_ok=True)

def load(p):
    return json.loads(p.read_text(encoding='utf-8'))

def create(p, content):
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        p.write_text(content, encoding='utf-8')

def slug(s):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,62}', s) or s.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]}:
        raise ValueError('Use a Windows-safe lowercase slug (a-z, 0-9, hyphen).')
    return s


_active_root = ContextVar('fdm_workspace', default=None)


@contextmanager
def use_workspace(root):
    token = _active_root.set(root)
    try:
        yield
    finally:
        _active_root.reset(token)


def workspace():
    from .locations import validate_workspace, settings
    if _active_root.get() is not None:
        return _active_root.get()
    for p in (Path.cwd(), *Path.cwd().parents):
        if (p/'workspace.json').is_file():
            return validate_workspace(p)
    for root, projects in settings()['projects'].items():
        if Path.cwd().is_relative_to(Path(projects)):
            return validate_workspace(Path(root))
    raise ValueError('No FDM workspace found; run fdm init first.')

def project(w, ident):
    parts=ident.split('/')
    if len(parts)!=2:
        raise ValueError('Project ID must be SERIES/SLUG.')
    from .artifact import safe
    from .locations import projects_dir
    p = safe(projects_dir(w), Path(slug(parts[0])) / slug(parts[1]))
    if not safe(p, 'design.json').is_file():
        raise ValueError(f'Project not found: {ident}')
    return p
