"""Choose a new reference project's workflow before its first Run."""
from . import common as C
from .artifact import safe
from .pipeline import default_pipeline, pipeline_filename, validate_pipeline
from .runtime import lock
from .session import runs
from .templates import template_json

TEMPLATES = {'manual': 'operators', 'comfy': 'auto-generation'}


def _template(mode):
    return template_json('workspace', f'workflows/pipelines/{TEMPLATES[mode]}.v3.json')


def template(root, mode):
    if mode == 'workspace':
        return None
    if not isinstance(mode, str) or mode not in TEMPLATES:
        raise ValueError('请选择有效的建模流程')
    pipe = _template(mode)
    if mode == 'comfy':
        try:
            validate_pipeline(root, pipe, 'reconstruction')
        except (ValueError, OSError) as exc:
            raise ValueError('请先注册兼容的 Pixal3D 四视图工作流。' + str(exc)) from exc
    return pipe


def current(project):
    """Show the selector only for managed projects with a recognized configuration."""
    design = C.load(safe(project, 'design.json'))
    if (design.get('reference_setup') is not True or design.get('route') != 'reconstruction'
            or design.get('text_kind')):
        return None
    try:
        path = safe(project, 'pipeline.json')
        if not path.exists():
            return 'workspace'
        pipe = C.load(path)
    except (OSError, ValueError):
        return None
    return next((mode for mode in TEMPLATES if pipe == _template(mode)), None)


def choose(root, project, mode, expected):
    with lock(root):
        if runs(project):
            raise ValueError('项目已有版本，不能在准备素材时切换流程')
        active = current(project)
        if active is None or active != expected:
            raise ValueError('当前流程不可在此修改或已变化，请刷新后重试')
        pipe = template(root, mode)
        path = safe(project, 'pipeline.json')
        if pipe is None:
            source = safe(root, 'workflows/pipelines/' + pipeline_filename('reconstruction'))
            validate_pipeline(root, C.load(source) if source.exists() else default_pipeline('reconstruction'),
                              'reconstruction')
            path.unlink(missing_ok=True)
        elif mode != active:
            C.dump(path, pipe)
    return mode
