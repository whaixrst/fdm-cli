"""ComfyUI submission, persistent prompt IDs, polling, and artifact retrieval."""
import shutil, time
from pathlib import Path
from urllib.parse import urlencode, quote
from uuid import uuid4
from ...core import common as C
from ...core.artifact import safe, sha
from ...core.runtime import location, save
from ..base import EngineAdapter
from .client import req, jreq, upload
from .workflow import patch

def comfy(w,r,s,c,cfg,m):
    base=cfg['comfyui_url']; timeout=int(c.get('timeout',1800)); rec=m['stages'][s]
    if rec.get('prompt_id'):
        if rec.get('comfyui_url')!=base: raise ValueError('ComfyUI endpoint changed since submission')
        pid=rec['prompt_id']
    else:
        if rec.get('submission_uncertain'): raise ValueError('Previous submission outcome unknown; inspect ComfyUI queue, then use new run')
        source=location(w,c['workflow'])
        if c.get('workflow_sha256') and sha(source)!=c['workflow_sha256']: raise ValueError('Workflow snapshot modified')
        d=C.load(source)
        if not d or not all(isinstance(n,dict) and 'class_type' in n and 'inputs' in n for n in d.values()): raise ValueError('ComfyUI requires API-format workflow JSON, not UI graph')
        for k,v in c.get('patches',{}).items(): patch(d,k,v)
        for k,v in c.get('uploads',{}).items(): patch(d,k,upload(base,location(w,v)))
        C.dump(r/('prompt.'+s+'.json'),d)
        rec['submission_uncertain']=True; save(r,m)
        res=jreq(base,'/prompt',{'prompt':d,'client_id':uuid4().hex}); pid=res['prompt_id']; rec['prompt_id']=pid; rec['comfyui_url']=base; rec['submission_uncertain']=False; save(r,m)
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        h=jreq(base,'/history/'+quote(pid,safe='')).get(pid)
        if h:
            C.dump(r/('history.'+s+'.json'),h)
            st=h.get('status',{})
            if st.get('status_str')!='success' or not st.get('completed'): raise ValueError('ComfyUI execution failed; inspect history; use new run')
            break
        time.sleep(2)
    else: raise TimeoutError('ComfyUI polling timed out; resume reuses prompt_id; do not submit duplicate')
    nodes=c.get('output_nodes',[])
    if not nodes and not c.get('local_outputs'): raise ValueError('Declare output_nodes or local_outputs')
    for node in nodes:
        for records in h.get('outputs',{}).get(str(node),{}).values():
            if not isinstance(records,list): continue
            for item in records:
                if not isinstance(item,dict) or 'filename' not in item: continue
                filename=Path(item['filename']).name
                if not filename or filename in ('.','..'): raise ValueError('Invalid output filename')
                dest=safe(r/s,str(node)+'-'+filename)
                dest.write_bytes(req(base,'/view?'+urlencode({k:item[k] for k in ('filename','subfolder','type') if k in item})))
    for item in c.get('local_outputs',[]):
        # Exact paths only. Require an explicit run-specific filename; no newest-file heuristic.
        src=location(w,item)
        if r.name not in str(src): raise ValueError('local_outputs must contain unique run ID to avoid stale results')
        shutil.copy2(src,safe(r/s,src.name))

class ComfyUIAdapter(EngineAdapter):
    reusable_submission = True

    def execute(self, context):
        c=context
        comfy(c.workspace,c.run,c.stage,c.options,c.config,c.manifest)
