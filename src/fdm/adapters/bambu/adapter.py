"""Bambu Studio CLI integration; requires a configured native project."""
from pathlib import Path

from ...core.artifact import resolve_input, safe, sha
from ...core.runtime import location
from ...core.process import log_command
from ...validators.structure import check_file
from ...slicing.provenance import make_receipt, sliced_output
from ..base import EngineAdapter

class BambuAdapter(EngineAdapter):
    def execute(self, context):
        w,r,s,c,cfg = context.workspace,context.run,context.stage,context.options,context.config
        timeout=context.timeout
        exe=location(w,cfg['bambu_studio_exe'])
        typed = context.manifest.get('schema') == 'fdm.run.v2'
        if typed:
            source, proof = resolve_input(r, context.manifest, c.get('inputs', []), 'bambu-project')
            if 'input' in c and Path(c['input']) != source:
                raise ValueError('Bambu input path conflicts with the verified Run artifact')
            out = safe(r/s, sliced_output(c))
            out.parent.mkdir(parents=True, exist_ok=True)
        else:
            source=location(w,c['input'])
            out=safe(r/s,c.get('output','sliced.3mf'))
        if not source.is_file():
            raise ValueError('Missing Bambu project 3MF: '+str(source))
        if not check_file(source,package=True)['ok']:
            raise ValueError('Input is not a Bambu project with settings; use Studio to save project')
        log_command([str(exe),'--slice','0','--export-3mf',str(out),str(source)],r,s,timeout)
        if typed:
            if sha(source) != proof['sha256']:
                raise ValueError('Bambu input changed during slicing')
            if not out.is_file():
                raise ValueError('Bambu Studio did not produce the declared sliced-project')
            context.manifest['stages'][s]['slicer_receipt'] = make_receipt(r, proof, s, out)
