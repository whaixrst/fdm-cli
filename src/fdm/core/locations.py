"""Local directory preferences. Never take external write paths from a project."""
from pathlib import Path
from types import SimpleNamespace

from . import common as C
from .artifact import reject_link, safe


def preferences():
    return Path.home() / '.fdm' / 'workbench.json'


def project_id(ident):
    parts = ident.split('/') if isinstance(ident, str) else ()
    if len(parts) != 2:
        raise ValueError('Project ID must be SERIES/SLUG.')
    return '/'.join(C.slug(part) for part in parts)


def _absolute_strings(paths):
    return all(isinstance(p, str) and Path(p).is_absolute() for p in paths)


def settings():
    path = preferences()
    if not path.is_file():
        return {'projects': {}, 'project_directories': {}}
    data = C.load(path)
    if (not isinstance(data, dict) or not isinstance(data.get('projects'), dict)
            or not _absolute_strings([data.get('workspace'), *data['projects'], *data['projects'].values()])):
        raise ValueError(f'目录设置无效，请检查 {path}')
    directories = data.setdefault('project_directories', {})
    try:
        if (not isinstance(directories, dict) or not _absolute_strings(directories)
                or not all(isinstance(rows, dict) and _absolute_strings(rows.values()) for rows in directories.values())):
            raise ValueError()
        for rows in directories.values():
            for ident in rows:
                project_id(ident)
    except ValueError as exc:
        raise ValueError(f'项目保存位置设置无效，请检查 {path}') from exc
    return data


def directory_lock():
    from .runtime import lock
    return lock(preferences().parent / 'locations')


def projects_dir(root, config=None):
    """The former collection, if configured, for compatibility with older clients."""
    config = settings() if config is None else config
    return Path(config['projects'].get(str(root), root/'projects'))


def _unlinked(path):
    if '..' in path.parts:
        raise ValueError('请输入不含上级跳转的目录路径')
    for part in (path, *path.parents):
        reject_link(part)
    return path


def _registrations(config):
    for root, rows in config['project_directories'].items():
        for ident, path in rows.items():
            yield Path(root), ident, Path(path)


def _registered_project(path, ident):
    _unlinked(path)
    marker = safe(path, 'design.json')
    data = C.load(marker) if marker.is_file() else None
    if not isinstance(data, dict) or data.get('id') != ident:
        raise ValueError(f'项目 {ident} 的保存位置不可用，请检查 {path}')
    return path


def _collections(root, config):
    return dict.fromkeys((projects_dir(root, config), root/'projects'))


def find_project(root, ident):
    ident = project_id(ident)
    config = settings()
    registered = config['project_directories'].get(str(root), {}).get(ident)
    if registered:
        return _registered_project(Path(registered), ident)
    for collection in _collections(root, config):
        try:
            _unlinked(collection)
        except (OSError, ValueError):
            if collection == root/'projects':
                raise
            continue
        path = safe(collection, ident)
        if safe(path, 'design.json').is_file():
            return path
    raise ValueError(f'Project not found: {ident}')


def project_paths(root):
    config = settings()
    registered = config['project_directories'].get(str(root), {})
    found = {}
    for collection in _collections(root, config):
        try:
            _unlinked(collection)
            for marker in collection.glob('*/*/design.json'):
                relative = marker.parent.relative_to(collection)
                try:
                    ident = project_id(relative.as_posix())
                    if ident not in registered and ident not in found and safe(collection, relative/'design.json').is_file():
                        found[ident] = marker.parent
                except (ValueError, OSError):
                    continue
        except (ValueError, OSError):
            continue
    for ident, path in registered.items():
        try:
            found[ident] = _registered_project(Path(path), ident)
        except (ValueError, OSError):
            continue
    return [found[ident] for ident in sorted(found)]


def owner(directory):
    config = settings()
    for root, ident, path in _registrations(config):
        if directory.is_relative_to(path):
            _registered_project(path, ident)
            return root
    for workspace, projects in config['projects'].items():
        if directory.is_relative_to(Path(projects)):
            _unlinked(Path(projects))
            return Path(workspace)
    return None


def validate_workspace(root):
    marker = safe(root, 'workspace.json')
    data = C.load(marker) if marker.is_file() else None
    if not isinstance(data, dict) or data.get('schema') not in ('fdm.workspace.v1', 'printforge.workspace.v1'):
        raise ValueError(f'无效的 FDM 工作空间 {root}')
    return root


def startup():
    try:
        root = C.workspace()
    except ValueError:
        saved = settings().get('workspace')
        if not saved:
            return None
        root = validate_workspace(Path(saved))
    return root


def absolute(value, *, allow_links=True):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('请输入目录的绝对路径')
    path = Path(value.strip()).expanduser()
    if not path.is_absolute():
        raise ValueError('请输入目录的绝对路径')
    try:
        return path.resolve() if allow_links else _unlinked(path).resolve()
    except RuntimeError as exc:
        raise ValueError('无法解析目录，请检查符号链接') from exc


def _overlap(first, second):
    return first.is_relative_to(second) or second.is_relative_to(first)


def project_destination(root, ident, directory, config):
    """Resolve a creation target without touching project files."""
    if directory is not None and not isinstance(directory, str):
        raise ValueError('请输入项目保存位置的绝对路径')
    default = root/'projects'/ident
    legacy = projects_dir(root, config)
    explicit = bool(directory and directory.strip())
    if explicit:
        path = absolute(directory, allow_links=False)
    elif directory is None:
        path = safe(_unlinked(legacy), ident)
    else:
        path = safe(root, Path('projects')/ident)
    external = explicit and path != default
    previous = config['project_directories'].get(str(root), {}).get(ident)
    if previous and (not external or path != Path(previous)):
        raise ValueError('该项目编号已存在，请更换项目编号')
    for collection in _collections(root, config):
        peer = collection/ident
        if peer != path and (peer.exists() or peer.is_symlink()):
            raise ValueError('该项目编号已存在，请更换项目编号')
    if external:
        if (any(_overlap(path, other) for other in (root, preferences().parent))
                or any((ancestor/marker).exists() for ancestor in (path, *path.parents)
                       for marker in ('workspace.json', 'design.json'))):
            raise ValueError('请选用工作空间外的独立项目目录，或留空使用默认位置')
        if (any(_overlap(path, Path(other)) for other in config['projects'].values())
                or any(_overlap(path, other) for w, key, other in _registrations(config)
                       if (w, key) != (root, ident))):
            raise ValueError('此位置与已有项目目录重叠，请选择其他位置')
        if not path.parent.is_dir():
            raise ValueError('上一级目录不存在，请检查项目保存位置')
    elif directory is None and legacy != root/'projects' and not legacy.is_dir():
        raise ValueError(f'原项目目录不可用，请检查 {legacy}')
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise ValueError(f'请选择新目录或空目录：{path}')
    return path, external


def configure(payload):
    from .runtime import lock
    from .workspace import init

    if not isinstance(payload, dict):
        raise ValueError('目录设置无效')
    root = absolute(payload.get('workspace'))
    with directory_lock():
        config = settings()
        mapping = config['projects']
        if (any(root.is_relative_to(Path(p)) for p in mapping.values())
                or any(root.is_relative_to(path) for _, _, path in _registrations(config))):
            raise ValueError('工作空间不能建在项目目录内')
        existing = safe(root, 'workspace.json').is_file()
        if existing:
            validate_workspace(root)
        elif root.exists() and (not root.is_dir() or any(root.iterdir())):
            raise ValueError('请选用空目录或已有 FDM 工作空间，避免覆盖其他文件')
        legacy = _legacy_collection(payload, root, config)
        if not existing:
            init(SimpleNamespace(path=root))
        with lock(root):
            if legacy:
                legacy.mkdir(parents=True, exist_ok=True)
            config['workspace'] = str(root)
            C.dump(preferences(), config)
    return root


def _legacy_collection(payload, root, config):
    # Older clients sent a shared collection in the workspace setup request.
    if 'projects' not in payload:
        return None
    mapping = config['projects']
    custom = payload['projects']
    if not isinstance(custom, str):
        raise ValueError('请输入项目目录路径')
    custom = custom.strip() or mapping.get(str(root))
    projects = absolute(custom) if custom else root/'projects'
    if projects != root/'projects':
        if root.is_relative_to(projects) or projects.is_relative_to(root):
            raise ValueError('自定义项目目录应独立于工作空间，或使用默认的 projects 子目录')
        if any((p / 'workspace.json').exists() for p in (projects, *projects.parents)):
            raise ValueError('项目目录已在其他工作空间内')
        if any(Path(w) != root and (projects.is_relative_to(Path(p)) or Path(p).is_relative_to(projects))
               for w, p in mapping.items()):
            raise ValueError('项目目录已关联其他工作空间')
        if any(_overlap(projects, path) for _, _, path in _registrations(config)):
            raise ValueError('此位置与已有项目目录重叠，请选择其他位置')
        if projects.exists() and (not projects.is_dir() or
                                  (any(projects.iterdir()) and not any(projects.glob('*/*/design.json')))):
            raise ValueError('请选择空目录或包含 系列/项目/design.json 的项目根目录')
        mapping[str(root)] = str(projects)
        return projects
    mapping.pop(str(root), None)
    return None
