"""Bambu Studio CLI integration; requires a configured native project."""
from ...core.artifact import safe
from ...core.runtime import location
from ...core.process import log_command
from ...validators.structure import check_file
from ..base import EngineAdapter

class BambuAdapter(EngineAdapter):
    def execute(self, context):
        w,r,s,c,cfg = context.workspace,context.run,context.stage,context.options,context.config
        timeout=context.timeout
        exe=location(w,cfg['bambu_studio_exe'])
        source=location(w,c['input'])
        out=safe(r/s,c.get('output','sliced.3mf'))
        if not source.is_file():
            raise ValueError('Missing Bambu project 3MF: '+str(source))
        if not check_file(source,package=True)['ok']:
            raise ValueError('Input is not a Bambu project with settings; use Studio to save project')
        log_command([str(exe),'--slice','0','--export-3mf',str(out),str(source)],r,s,timeout)
