"""Blender headless process integration."""
from pathlib import Path
from ...core.artifact import safe
from ...core.runtime import location
from ...core.process import log_command
from ..base import EngineAdapter

class BlenderAdapter(EngineAdapter):
    def execute(self, context):
        w,r,s,c,cfg = context.workspace,context.run,context.stage,context.options,context.config
        timeout=context.timeout
        exe=location(w,cfg['blender_exe'])
        source=location(w,c['input'])
        out=safe(r/s,c.get('output','mesh.glb'))
        worker=Path(__file__).with_name('worker.py')
        log_command([str(exe),'--background','--factory-startup','--python-exit-code','1','--python',str(worker),'--',str(source),str(out),str(r/s/'mesh-report.json')],r,s,timeout)
