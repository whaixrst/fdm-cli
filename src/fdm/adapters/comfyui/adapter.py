"""ComfyUI submission, persistent prompt IDs, polling, and artifact retrieval."""
import shutil
import time
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode, quote
from uuid import uuid4
from ...core import common as C
from ...core.artifact import safe, sha, files
from ...core.runtime import location, save
from ...core.diagnostics import event
from ..base import EngineAdapter, timeout_seconds
from .client import req, jreq, upload, not_sent
from .workflow import patch

def comfy(w,r,s,c,cfg,m):
    base=cfg['comfyui_url']
    timeout=timeout_seconds(c)
    rec=m['stages'][s]
    if rec.get('prompt_id'):
        if rec.get('comfyui_url')!=base:
            raise ValueError('ComfyUI endpoint changed since submission')
        pid=rec['prompt_id']
        event('comfy.resume',stage=s,prompt_id=pid)
    else:
        if rec.get('submission_uncertain'):
            raise ValueError('Previous submission outcome unknown; inspect ComfyUI queue, then use new run')
        source=location(w,c['workflow'])
        if c.get('workflow_sha256') and sha(source)!=c['workflow_sha256']:
            raise ValueError('Workflow snapshot modified')
        d=C.load(source)
        if not d or not all(isinstance(n,dict) and 'class_type' in n and 'inputs' in n for n in d.values()):
            raise ValueError('ComfyUI requires API-format workflow JSON, not UI graph')
        event('comfy.workflow.loaded',stage=s,node_count=len(d),workflow_sha256=sha(source),patch_count=len(c.get('patches',{})),upload_count=len(c.get('uploads',{})))
        for k,v in c.get('patches',{}).items():
            patch(d,k,v)
        for k,v in c.get('uploads',{}).items():
            patch(d,k,upload(base,location(w,v)))
        C.dump(r/('prompt.'+s+'.json'),d)
        rec['submission_uncertain']=True
        save(r,m)
        event('comfy.submit.started',stage=s)
        try:
            res=jreq(base,'/prompt',{'prompt':d,'client_id':uuid4().hex})
        except OSError as exc:
            if not_sent(exc):
                rec['submission_uncertain']=False
                save(r,m)
                event('comfy.submit.not_sent',level='WARNING',stage=s)
            else:
                event('comfy.submit.uncertain',level='WARNING',stage=s)
            raise
        pid=res['prompt_id']
        if not isinstance(pid,str) or not pid.strip():
            raise ValueError('ComfyUI returned invalid prompt_id; submission uncertain')
        rec['prompt_id']=pid
        rec['comfyui_url']=base
        rec['submission_uncertain']=False
        save(r,m)
        event('comfy.submit.accepted',stage=s,prompt_id=pid)
    deadline=time.monotonic()+timeout
    poll=0
    while time.monotonic()<deadline:
        poll+=1
        h=jreq(base,'/history/'+quote(pid,safe='')).get(pid)
        event('comfy.poll',level='DEBUG',stage=s,prompt_id=pid,attempt=poll,history_available=bool(h))
        if h:
            C.dump(r/('history.'+s+'.json'),h)
            st=h.get('status',{})
            if st.get('status_str')!='success' or not st.get('completed'):
                raise ValueError('ComfyUI execution failed; inspect history; use new run')
            event('comfy.execution.completed',stage=s,prompt_id=pid,poll_count=poll)
            break
        time.sleep(2)
    else:
        raise TimeoutError('ComfyUI polling timed out; resume reuses prompt_id; do not submit duplicate')
    nodes=c.get('output_nodes',[])
    if not nodes and not c.get('local_outputs'):
        raise ValueError('Declare output_nodes or local_outputs')
    # Plan all destinations before writing. Preserve the old node-name filename
    # for unique outputs; namespace actual collisions with a deterministic digest.
    outputs={}
    for node in nodes:
        for records in h.get('outputs',{}).get(str(node),{}).values():
            if not isinstance(records,list):
                continue
            for item in records:
                if not isinstance(item,dict) or 'filename' not in item:
                    continue
                filename=item['filename']
                if not isinstance(filename,str) or not filename or filename in ('.','..') or '/' in filename or chr(92) in filename:
                    raise ValueError('Invalid output filename')
                query={k:item[k] for k in ('filename','subfolder','type') if k in item}
                key=(str(node),json.dumps(query,sort_keys=True))
                outputs[key]=(str(node)+'-'+filename,query)
    counts={}
    for name,_ in outputs.values():
        counts[name.casefold()]=counts.get(name.casefold(),0)+1
    planned={}
    def add(name,source,query=None):
        dest=safe(r/s,name)
        key=name.casefold()
        if key in planned:
            raise ValueError('Output filename collision: '+name)
        planned[key]=(dest,source,query)
    for key,(name,query) in sorted(outputs.items()):
        if counts[name.casefold()]>1:
            p=Path(name)
            digest=hashlib.sha256(repr(key).encode()).hexdigest()[:16]
            name=p.stem+'-'+digest+p.suffix
        add(name,None,query)
    for item in c.get('local_outputs',[]):
        src=location(w,item).resolve()
        if r.name not in src.parts and src.stem!=r.name:
            raise ValueError('local_outputs requires an exact run ID directory or filename stem')
        if not src.is_file():
            raise ValueError('Missing local output: '+str(src))
        add(src.name,src)
    if not planned:
        raise ValueError('ComfyUI returned no declared outputs')
    expected={dest for dest,_,_ in planned.values()}
    if any(path not in expected for path in files(r/s)):
        raise ValueError('Untracked ComfyUI stage outputs; inspect them before resuming')
    for dest,src,query in planned.values():
        # Atomic replace supports resume after an interrupted download.
        temp=safe(r/s,'.fdm-download-'+uuid4().hex)
        try:
            if src is None:
                temp.write_bytes(req(base,'/view?'+urlencode(query)))
            else:
                shutil.copy2(src,temp)
            temp.replace(dest)
            event('comfy.output.saved',stage=s,prompt_id=pid,artifact=dest.name,bytes=dest.stat().st_size,source='http' if src is None else 'local')
        finally:
            temp.unlink(missing_ok=True)

class ComfyUIAdapter(EngineAdapter):
    reusable_submission = True

    def execute(self, context):
        c=context
        comfy(c.workspace,c.run,c.stage,c.options,c.config,c.manifest)
