"""Adapter dispatch; manual and skip are pipeline control states, not external engines."""
from .assembly import AssemblyAdapter
from .silhouette import SilhouetteAdapter
from .base import AdapterContext
from .cad import CADAdapter
from .comfyui.adapter import ComfyUIAdapter
from .blender.adapter import BlenderAdapter
from .bambu.adapter import BambuAdapter
from .command import CommandAdapter
from .dfam import DFAMAdapter
from .parts import PartsAdapter
from .slicer_audit import SlicerAuditAdapter
from .recolor import RecolorAdapter
from ..core.runtime import config, ctx, expand
from ..core.diagnostics import event, stage_scope

ADAPTERS = {'assembly':AssemblyAdapter(), 'silhouette':SilhouetteAdapter(), 'cad':CADAdapter(), 'comfy':ComfyUIAdapter(), 'blender':BlenderAdapter(), 'bambu':BambuAdapter(), 'command':CommandAdapter(), 'dfam':DFAMAdapter(), 'parts':PartsAdapter(), 'slice-audit':SlicerAuditAdapter(), 'recolor':RecolorAdapter()}

def get_adapter(kind):
    try:
        return ADAPTERS[kind]
    except KeyError:
        raise ValueError('Not executable: '+kind) from None

def run_adapter(w,p,r,m,s,c):
    options=expand(c,ctx(w,p,r,s))
    adapter=get_adapter(options['kind'])
    context=AdapterContext(w,p,r,s,options,config(w),m)
    event('adapter.dispatch',stage=s,adapter=options['kind'],timeout_seconds=context.timeout)
    with stage_scope(s):
        if adapter.reusable_submission and m['stages'][s].get('prompt_id'):
            adapter.resume(context)
        else:
            adapter.execute(context)
