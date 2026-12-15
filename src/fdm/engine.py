"""Compatibility exports for v0.2 callers. Implementation lives in focused modules.
Patch/test the owning module, not this facade. CLI and on-disk formats are unchanged.
"""
from .core.artifact import sha, safe, files, entries, checked_artifacts, require_previous
from .core.runtime import now, get, lock, config, ctx, expand, location, save
from .core.pipeline import S, ALIASES, stage, default_pipeline, install_templates, pipeline, snapshot
from .core.process import log_command
from .adapters.comfyui.client import req, jreq, upload
from .adapters.comfyui.workflow import patch
from .adapters.comfyui.adapter import comfy
from .adapters.registry import run_adapter
from .validators.structure import MODELS, check_file, check_stage
from .validators.gate import report, validate
from .core.execution import execute, import_artifacts, approve
from .core.release import compare, release
from .core.commands import plan, register

__all__ = [
    'sha',
    'safe',
    'files',
    'entries',
    'checked_artifacts',
    'require_previous',
    'now',
    'get',
    'lock',
    'config',
    'ctx',
    'expand',
    'location',
    'save',
    'S',
    'ALIASES',
    'stage',
    'default_pipeline',
    'install_templates',
    'pipeline',
    'snapshot',
    'log_command',
    'req',
    'jreq',
    'upload',
    'patch',
    'comfy',
    'run_adapter',
    'MODELS',
    'check_file',
    'check_stage',
    'report',
    'validate',
    'execute',
    'import_artifacts',
    'approve',
    'compare',
    'release',
    'plan',
    'register',
]
