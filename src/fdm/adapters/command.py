"""Extension point for deterministic external scripts."""
from .base import EngineAdapter
from ..core.process import log_command

class CommandAdapter(EngineAdapter):
    def execute(self, context):
        c,r,s,timeout=context.options,context.run,context.stage,context.timeout
        argv=c['argv']
        if not isinstance(argv,list) or not argv or not all(isinstance(v,str) for v in argv):
            raise ValueError('command argv must be a list of strings')
        log_command(argv,r,s,timeout)
