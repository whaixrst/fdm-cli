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
from .compatibility import check_server
from .output_contract import validate_bindings, resolve_aliases

def registered_uploads(w,r,s,c,m):
    """Registered inputs are immutable reference snapshots or prior approved outputs."""
    allowed = {item['path']: item['sha256'] for item in m.get('inputs', [])}
    order=list(m['stages'])
    for previous in order[:order.index(s)]:
        rec = m['stages'][previous]
        if rec['status'] in ('done', 'approved'):
            allowed.update({item['path']: item['sha256'] for item in rec['artifacts']})
    result = {}
    for target, value in c.get('uploads', {}).items():
        candidate = location(w,value)
        try:
            rel = candidate.relative_to(r)
        except ValueError:
            # Normalize equivalent parent paths, but verify links using safe().
            try:
                rel = candidate.relative_to(r.resolve())
            except ValueError:
                raise ValueError('Registered image must be in Run inputs or earlier approved stages') from None
        path = safe(r,rel)
        if rel.as_posix() not in allowed or sha(path) != allowed[rel.as_posix()]:
            raise ValueError('Registered image is not an unchanged snapshotted/approved artifact: '+rel.as_posix())
        result[target] = path
    return result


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
        registered=c.get('workflow_registry')
        if registered:
            inputs=registered_uploads(w,r,s,c,m)
            report=check_server(base,d,registered['contract'],patches=c.get('patches',{}),uploads=c.get('uploads',{}))
            C.dump(r/('preflight.'+s+'.json'),report)
            event('comfy.preflight',stage=s,workflow_ref=registered['ref'],ok=report['ok'],issue_count=len(report['issues']),warning_count=len(report['warnings']))
            if not report['ok']:
                raise ValueError('ComfyUI workflow preflight failed: '+'; '.join(report['issues']))
        else:
            inputs={k:location(w,v) for k,v in c.get('uploads',{}).items()}
        for k,v in c.get('patches',{}).items():
            patch(d,k,v)
        for k,path in inputs.items():
            patch(d,k,upload(base,path))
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
        print('  ComfyUI: task accepted; waiting for inference (prompt=' + pid[:12] + '...)', flush=True)
    deadline=time.monotonic()+timeout
    started_poll=time.monotonic()
    poll=0
    while time.monotonic()<deadline:
        poll+=1
        h=jreq(base,'/history/'+quote(pid,safe='')).get(pid)
        event('comfy.poll',level='DEBUG',stage=s,prompt_id=pid,attempt=poll,history_available=bool(h))
        if poll % 10 == 0 and not h:
            print(f'  ComfyUI: still running ({int(time.monotonic()-started_poll)}s elapsed; {poll} checks)', flush=True)
        if h:
            C.dump(r/('history.'+s+'.json'),h)
            st=h.get('status',{})
            if st.get('status_str')!='success' or not st.get('completed'):
                raise ValueError('ComfyUI execution failed; inspect history; use new run')
            event('comfy.execution.completed',stage=s,prompt_id=pid,poll_count=poll)
            print('  ComfyUI: inference completed; collecting model files...', flush=True)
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
    registered=c.get('workflow_registry')
    if registered:
        missing=[str(node) for node in nodes if not any(k[0]==str(node) for k in outputs)]
        if missing:
            raise ValueError('Registered output nodes returned no files: '+', '.join(missing))
    mapping = validate_bindings(c, c.get('outputs'), nodes)
    aliases = resolve_aliases(outputs, mapping)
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
        if key in aliases:
            name = aliases[key]
        elif counts[name.casefold()]>1:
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
    if registered:
        extensions={dest.suffix.lower() for dest in expected}
        required=set(registered['contract']['outputs'].get('required_extensions',[]))
        if required-extensions:
            raise ValueError('Registered workflow missing required output extensions: '+', '.join(sorted(required-extensions)))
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

    @staticmethod
    def validate_stage(options):
        validate_bindings(options, options.get('outputs'))

    def execute(self, context):
        c=context
        comfy(c.workspace,c.run,c.stage,c.options,c.config,c.manifest)
