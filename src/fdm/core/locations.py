"""Local directory preferences. Never take external write paths from a project."""
from pathlib import Path
from types import SimpleNamespace

from . import common as C
from .artifact import safe


def preferences():
    return Path.home() / '.fdm' / 'workbench.json'


def settings():
    path = preferences()
    if not path.is_file():
        return {'projects': {}}
    data = C.load(path)
    if (not isinstance(data, dict) or not isinstance(data.get('projects'), dict)
            or not all(isinstance(p, str) and Path(p).is_absolute()
                       for p in [data.get('workspace'), *data['projects'], *data['projects'].values()])):
        raise ValueError(f'目录设置无效，请检查 {path}')
    return data


def projects_dir(root):
    custom = settings()['projects'].get(str(root))
    if not custom:
        return safe(root, 'projects')
    path = Path(custom)
    if not path.is_dir() or path.resolve() != path:
        raise ValueError(f'项目目录不可用，请检查 {path}')
    return path


def owner(directory):
    for workspace, projects in settings()['projects'].items():
        if directory == Path(projects):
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
    projects_dir(root)
    return root


def absolute(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('请输入目录的绝对路径')
    path = Path(value.strip()).expanduser()
    if not path.is_absolute():
        raise ValueError('请输入目录的绝对路径')
    try:
        return path.resolve()
    except RuntimeError as exc:
        raise ValueError('无法解析目录，请检查符号链接') from exc


def configure(payload):
    from .runtime import lock
    from .workspace import init

    if not isinstance(payload, dict):
        raise ValueError('目录设置无效')
    root = absolute(payload.get('workspace'))
    config = settings()
    mapping = config['projects']
    custom = payload.get('projects', '')
    if not isinstance(custom, str):
        raise ValueError('请输入项目目录路径')
    custom = custom.strip() or mapping.get(str(root))
    projects = absolute(custom) if custom else root / 'projects'
    if any(root.is_relative_to(Path(p)) for p in mapping.values()):
        raise ValueError('工作空间不能建在项目目录内')
    existing = safe(root, 'workspace.json').is_file()
    if existing:
        validate_workspace(root)
    elif root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError('请选用空目录或已有 FDM 工作空间，避免覆盖其他文件')
    if projects != root / 'projects':
        if root.is_relative_to(projects) or projects.is_relative_to(root):
            raise ValueError('自定义项目目录应独立于工作空间，或使用默认的 projects 子目录')
        if any((p / 'workspace.json').exists() for p in (projects, *projects.parents)):
            raise ValueError('项目目录已在其他工作空间内')
        if any(Path(w) != root and (projects.is_relative_to(Path(p)) or Path(p).is_relative_to(projects))
               for w, p in mapping.items()):
            raise ValueError('项目目录已关联其他工作空间')
        if projects.exists() and (not projects.is_dir() or
                                  (any(projects.iterdir()) and not any(projects.glob('*/*/design.json')))):
            raise ValueError('请选择空目录或包含 系列/项目/design.json 的项目根目录')
        mapping[str(root)] = str(projects)
    else:
        default = safe(root, 'projects')
        if default.exists() and not default.is_dir():
            raise ValueError('默认项目路径不是目录')
        mapping.pop(str(root), None)
    if not existing:
        init(SimpleNamespace(path=root))
    with lock(root):
        projects.mkdir(parents=True, exist_ok=True)
        config['workspace'] = str(root)
        C.dump(preferences(), config)
    return root
