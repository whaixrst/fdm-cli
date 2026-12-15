"""File-backed pipeline runner. No implicit approvals or printer submission."""
import argparse, contextlib, hashlib, json, os, re, shutil, subprocess, sys, time, zipfile, struct
from pathlib import Path
from uuid import uuid4
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.parse import urlencode, quote
from xml.etree import ElementTree as ET
from . import cli as C

S=C.STAGES
ALIASES={s.split('_',1)[1]:s for s in S}
MODELS={'.glb','.stl','.obj','.3mf','.blend','.ply'}
def now(): return datetime.now(timezone.utc).isoformat()
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()
def stage(s):
    s=ALIASES.get(s,s)
    if s not in S: raise ValueError('Unknown stage: '+s)
    return s
def safe(base, name):
    p=(base/name).resolve()
    if not p.is_relative_to(base.resolve()): raise ValueError('Path escapes directory: '+str(name))
    return p
def files(p): return sorted(x for x in p.rglob('*') if x.is_file() and not x.is_symlink())
def entries(r,s):
    return [{'path':x.relative_to(r).as_posix(),'sha256':sha(x),'bytes':x.stat().st_size} for x in files(r/s)]
def default_pipeline(route):
    out={s:{'kind':'manual','description':s} for s in S}
    out[S[0]]={'kind':'manual','description':'Approved references, front/left/back/right'} if route!='parametric' else {'kind':'skip','reason':'Parametric design does not need views'}
    out[S[1]]={'kind':'manual','description':'Generate GLB using ComfyUI or model via Agent; configure comfy/command adapter for automation'}
    out[S[2]]={'kind':'manual','description':'Repair/inspect geometry; optional blender adapter'}
    out[S[3]]={'kind':'manual','description':'Semantic color mapping; import mesh and palette report'} if route!='parametric' else {'kind':'skip','reason':'Single-material parametric default; change if needed'}
    out[S[4]]={'kind':'skip','reason':'No separate parts planned; override for assemblies'}
    out[S[5]]={'kind':'manual','description':'Save configured Bambu Studio project 3MF'}
    out[S[6]]={'kind':'bambu','input':'{run}/06_package/model.3mf','output':'sliced.3mf','timeout':1800}
    out[S[7]]={'kind':'manual','description':'Import review evidence; user approves appearance, palette, supports and print settings'}
    return {'schema':'fdm.pipeline.v2','route':route,'stages':out}
def install_templates(w):
    for route in C.ROUTES:
        p=w/'workflows/pipelines'/f'{route}.v2.json'
        C.create(p,json.dumps(default_pipeline(route),ensure_ascii=False,indent=2)+'\n')
    C.create(w/'docs/fdm-workflow.md','''# FDM workflow\nUse fdm plan PROJECT, fdm new-run PROJECT, fdm run PROJECT --run ID.\nManual stages require fdm import and fdm approve. Review must be human-approved.\nUse fdm validate, compare, slice and release. See distribution README for adapter config.\n''')
    C.create(w/'workflows/comfyui/adapter.example.json',json.dumps({'kind':'comfy','workflow':'workflows/comfyui/pixal.api.json','uploads':{'12.inputs.image':'{run}/01_views/front.png'},'patches':{},'output_nodes':['99'],'local_outputs':[],'timeout':1800},indent=2)+'\n')
    C.create(w/'skills/fdm/SKILL.md','''---\nname: fdm\ndescription: Produce versioned FDM models using local AI engines and quality gates.\n---\nRead workspace and project AGENTS.md; inspect fdm doctor and fdm plan. Create a run, execute with fdm run, import manually generated artifacts when blocked. Never invent node IDs or approve for the user. Check fdm validate and user review before fdm release.\n''')
def pipeline(w,p,route):
    f=p/'pipeline.json'; f=f if f.exists() else w/'workflows/pipelines'/f'{route}.v2.json'
    d=C.load(f) if f.exists() else default_pipeline(route)
    if d.get('schema')!='fdm.pipeline.v2' or d.get('route')!=route or set(d['stages'])!=set(S): raise ValueError('Pipeline schema/route/stages mismatch')
    for s,c in d['stages'].items():
        if c.get('kind') not in ('manual','skip','command','comfy','blender','bambu'): raise ValueError('Unknown adapter: '+s)
        if c['kind']=='skip' and s in (S[1],S[5],S[6],S[7]): raise ValueError('Required stage cannot be skipped: '+s)
    if d['stages'][S[7]]['kind']!='manual': raise ValueError('Final review must be manual')
    return d

def snapshot(w,p,r):
    m=C.load(r/'manifest.json'); d=pipeline(w,p,m['route'])
    for s,c in d['stages'].items():
        if c['kind']=='comfy':
            source=location(w,c['workflow']); dest=r/'workflow-sources'/(s+'.json'); dest.parent.mkdir(exist_ok=True); shutil.copy2(source,dest); c['workflow']='{run}/workflow-sources/'+s+'.json'; c['workflow_sha256']=sha(dest)
    C.dump(r/'pipeline.snapshot.json',d)
    refs=r/'inputs'; refs.mkdir(exist_ok=True)
    for x in files(p/'references'):
        dest=refs/x.relative_to(p/'references'); dest.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(x,dest)
    m['inputs']=[{'path':x.relative_to(r).as_posix(),'sha256':sha(x)} for x in files(refs)]
    m['pipeline_sha256']=sha(r/'pipeline.snapshot.json'); C.dump(r/'manifest.json',m)
def get(a):
    w=C.workspace(); p=C.project(w,a.project)
    if not a.run: raise ValueError('Specify --run ID (see fdm status)')
    r=safe(p/'runs',a.run)
    if r.parent != (p/'runs').resolve() or not (r/'manifest.json').exists(): raise ValueError('Run not found')
    m=C.load(r/'manifest.json')
    if not (r/'pipeline.snapshot.json').exists(): raise ValueError('Legacy run: create a fresh run with fdm new-run; prior data is preserved')
    if sha(r/'pipeline.snapshot.json')!=m['pipeline_sha256'] or sha(r/'design.snapshot.json')!=m['design_sha256']: raise ValueError('Run snapshots modified; create a new run')
    for v in m.get('inputs',[]):
        if sha(safe(r,v['path']))!=v['sha256']: raise ValueError('Run input changed: '+v['path'])
    return w,p,r,m,C.load(r/'pipeline.snapshot.json')
@contextlib.contextmanager
def lock(w):
    p=w/'runtime/fdm.lock'; p.parent.mkdir(parents=True,exist_ok=True)
    try: fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError: raise ValueError(f'Workspace locked: {p}. Remove only after verifying no runner/engine job is active.')
    try:
        with os.fdopen(fd,'w') as f: f.write(str(os.getpid()))
        yield
    finally: p.unlink(missing_ok=True)
def config(w):
    p=w/'config.local.json'; return C.load(p) if p.exists() else C.load(w/'config.local.example.json')
def ctx(w,p,r,s):
    return {'workspace':str(w),'project':str(p),'run':str(r),'stage':str(r/s),'inputs':str(r/'inputs'),'run_id':r.name}
def expand(v,c):
    if isinstance(v,str):
        for k,x in c.items(): v=v.replace('{'+k+'}',x)
        return v
    if isinstance(v,list): return [expand(x,c) for x in v]
    if isinstance(v,dict): return {k:expand(x,c) for k,x in v.items()}
    return v
def location(w,v):
    p=Path(os.path.expandvars(v)).expanduser(); return p if p.is_absolute() else w/p
def checked_artifacts(r,s,values):
    if not values: raise ValueError('No artifacts for '+s)
    if entries(r,s)!=values: raise ValueError('Artifacts changed after completion: '+s+'; create a new run')
def require_previous(r,m,s):
    for k in S[:S.index(s)]:
        v=m['stages'][k]
        if v['status']=='skipped': continue
        if v['status'] not in ('done','approved'): raise ValueError('Prior stage incomplete: '+k)
        checked_artifacts(r,k,v['artifacts'])
def save(r,m):
    m['updated_at']=now(); C.dump(r/'manifest.json',m)
def log_command(argv,r,s,timeout):
    logs=r/'logs'; logs.mkdir(exist_ok=True)
    with (logs/(s+'.log')).open('a',encoding='utf-8') as f:
        f.write(json.dumps(argv,ensure_ascii=False)+'\n'); f.flush()
        subprocess.run(argv,cwd=r/s,stdout=f,stderr=subprocess.STDOUT,timeout=timeout,check=True,shell=False)
def req(base,path,data=None,headers=None):
    if isinstance(data,dict): data=json.dumps(data).encode(); headers={'Content-Type':'application/json'}
    with urlopen(Request(base.rstrip('/')+path,data=data,headers=headers or {}),timeout=60) as res: return res.read()
def jreq(*args,**kw): return json.loads(req(*args,**kw))
def upload(base,p):
    b='fdm'+uuid4().hex; name=uuid4().hex+p.suffix.lower(); data=(f'--{b}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n').encode()+p.read_bytes()+f'\r\n--{b}--\r\n'.encode()
    o=jreq(base,'/upload/image',data,{'Content-Type':'multipart/form-data; boundary='+b}); return '/'.join(filter(None,[o.get('subfolder'),o['name']]))
def patch(d,key,v):
    node,sep,field=key.partition('.inputs.')
    if not sep or field not in d[node]['inputs']: raise ValueError('Unknown workflow binding '+key)
    d[node]['inputs'][field]=v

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

def run_adapter(w,p,r,m,s,c):
    cfg=config(w); c=expand(c,ctx(w,p,r,s)); kind=c['kind']; timeout=int(c.get('timeout',1800))
    if kind=='command':
        argv=c['argv'];
        if not isinstance(argv,list) or not argv or not all(isinstance(v,str) for v in argv): raise ValueError('command argv must be a list of strings')
        log_command(argv,r,s,timeout)
    elif kind=='comfy': comfy(w,r,s,c,cfg,m)
    elif kind=='blender':
        exe=location(w,cfg['blender_exe']); source=location(w,c['input']); out=safe(r/s,c.get('output','mesh.glb'))
        worker=Path(__file__).with_name('blender_worker.py')
        log_command([str(exe),'--background','--factory-startup','--python-exit-code','1','--python',str(worker),'--',str(source),str(out),str(r/s/'mesh-report.json')],r,s,timeout)
    elif kind=='bambu':
        exe=location(w,cfg['bambu_studio_exe']); source=location(w,c['input']); out=safe(r/s,c.get('output','sliced.3mf'))
        if not source.is_file(): raise ValueError('Missing Bambu project 3MF: '+str(source))
        if not check_file(source,package=True)['ok']: raise ValueError('Input is not a Bambu project with settings; use Studio to save project')
        log_command([str(exe),'--slice','0','--export-3mf',str(out),str(source)],r,s,timeout)
    else: raise ValueError('Not executable: '+kind)

def check_file(p,package=False,sliced=False):
    result={'file':str(p.name),'ok':False,'detail':'','bytes':p.stat().st_size}
    try:
        ext=p.suffix.lower()
        if result['bytes']==0: raise ValueError('empty file')
        if ext=='.glb':
            with p.open('rb') as f:
                magic,ver,length=struct.unpack('<4sII',f.read(12)); n,tag=struct.unpack('<I4s',f.read(8))
                if magic!=b'glTF' or ver!=2 or length!=result['bytes'] or tag!=b'JSON' or n>length-20: raise ValueError('invalid GLB header')
                d=json.loads(f.read(n));
                if not d.get('meshes'): raise ValueError('GLB has no meshes')
                result['meshes']=len(d['meshes'])
        elif ext=='.3mf':
            with zipfile.ZipFile(p) as z:
                if z.testzip(): raise ValueError('ZIP CRC failure')
                names=z.namelist(); models=[n for n in names if n.lower().endswith('.model')]
                if '[Content_Types].xml' not in names or not models: raise ValueError('missing 3MF model/content types')
                roots=[ET.fromstring(z.read(n)) for n in models]
                if not any(root.findall('.//{*}triangle') for root in roots): raise ValueError('3MF contains no mesh triangles')
                if not any(root.findall('.//{*}item') for root in roots): raise ValueError('3MF contains no build items')
                if package:
                    if not {'Metadata/project_settings.config','Metadata/model_settings.config'}<=set(names): raise ValueError('missing Bambu project settings')
                    json.loads(z.read('Metadata/project_settings.config')); ET.fromstring(z.read('Metadata/model_settings.config'))
                if sliced and not any(n.lower().endswith('.gcode') and z.getinfo(n).file_size>0 for n in names): raise ValueError('no embedded G-code')
        elif ext=='.stl':
            with p.open('rb') as f:
                h=f.read(84)
                binary=len(h)==84 and 84+50*struct.unpack('<I',h[80:84])[0]==result['bytes'] and struct.unpack('<I',h[80:84])[0]>0
                if not binary:
                    f.seek(0); text=f.read().decode('ascii');
                    if not text.lstrip().lower().startswith('solid') or 'facet normal' not in text.lower() or 'endsolid' not in text.lower(): raise ValueError('invalid STL envelope')
        elif ext=='.obj':
            with p.open(encoding='utf-8',errors='replace') as f:
                v=face=0
                for line in f:
                    v+=line.lstrip().startswith('v '); face+=line.lstrip().startswith('f ')
                if v<3 or not face: raise ValueError('OBJ has no geometry')
        elif ext=='.json': C.load(p)
        elif ext=='.png':
            with p.open('rb') as f:
                if f.read(8)!=b'\x89PNG\r\n\x1a\n': raise ValueError('invalid PNG signature')
        result.update(ok=True,detail='structural check only')
    except (ValueError,OSError,struct.error,zipfile.BadZipFile,ET.ParseError) as e: result['detail']=str(e)
    return result

def check_stage(r,s):
    fs=files(r/s)
    if not fs: raise ValueError('No stage outputs: '+s)
    if s in (S[1],S[2],S[3],S[4]) and not any(x.suffix.lower() in MODELS for x in fs): raise ValueError('Stage requires a mesh/model: '+s)
    if s in (S[5],S[6]) and not any(x.suffix.lower()=='.3mf' for x in fs): raise ValueError('Stage requires a 3MF: '+s)
    if s==S[0] and not any(x.suffix.lower() in ('.png','.jpg','.jpeg','.webp') for x in fs): raise ValueError('Views require images')
    reports=[check_file(x,package=s==S[5] and x.suffix.lower()=='.3mf',sliced=s==S[6] and x.suffix.lower()=='.3mf') for x in fs]
    bad=[x for x in reports if not x['ok']]
    if bad: raise ValueError('Invalid output: '+json.dumps(bad,ensure_ascii=False))
    return reports

def plan(a):
    w=C.workspace(); p=C.project(w,a.project); d=C.load(p/'design.json'); pipe=pipeline(w,p,d['route'])
    print(json.dumps({'project':a.project,'design':d,'pipeline':pipe},ensure_ascii=False,indent=2))
def execute(a,only=None):
    w=C.workspace()
    with lock(w):
        w,p,r,m,pipe=get(a)
        limit=S.index(stage(only or a.until)) if (only or getattr(a,'until',None)) else len(S)-1
        for s in S[:limit+1]:
            rec=m['stages'][s]; c=pipe['stages'][s]; kind=c['kind']; status=rec['status']
            if status in ('done','approved'):
                checked_artifacts(r,s,rec['artifacts']); continue
            if status=='skipped': continue
            require_previous(r,m,s)
            if kind=='skip':
                rec.update(status='skipped',reason=c['reason']); save(r,m); continue
            if kind=='manual':
                rec['status']='awaiting_review'; m['status']='blocked'; save(r,m)
                print(f'WAIT {s}: {c.get("description", "manual stage")}; fdm import / approve'); return
            if status in ('running','failed') and kind!='comfy':
                if not getattr(a,'retry',False): raise ValueError('External stage interrupted/failed; verify it stopped, then resume --retry or create new run')
                archive=r/'attempts'/s/(uuid4().hex); archive.parent.mkdir(parents=True,exist_ok=True); (r/s).rename(archive); (r/s).mkdir(); rec.setdefault('attempts',[]).append({'archive':archive.relative_to(r).as_posix(),'error':rec.get('error'),'at':now()}); save(r,m)
            if status=='awaiting_review': print('WAIT '+s+' (manual override; approve)'); return
            rec.update(status='running',started_at=now()); m['status']='running'; save(r,m)
            try:
                run_adapter(w,p,r,m,s,c); check_stage(r,s); rec.update(status='done',artifacts=entries(r,s),finished_at=now()); rec.pop('error',None); save(r,m)
                print('DONE '+s)
            except Exception as e:
                rec.update(status='failed',error=str(e)); m['status']='failed'; save(r,m); raise
        m['status']='completed' if all(v['status'] in ('done','approved','skipped') for v in m['stages'].values()) else 'paused'; save(r,m); print(m['status'])
def import_artifacts(a):
    w=C.workspace()
    with lock(w):
        w,p,r,m,pipe=get(a); s=stage(a.stage); rec=m['stages'][s]; require_previous(r,m,s)
        if rec['status'] in ('done','approved','skipped','running'): raise ValueError('Stage immutable or running; create new run')
        if rec.get('prompt_id') or rec.get('submission_uncertain'): raise ValueError('Comfy job may still exist; inspect and create new run before manual override')
        paths=[Path(v).resolve() for v in a.files]
        if any(not v.is_file() for v in paths): raise ValueError('Import accepts existing files only')
        names=[v.name.casefold() for v in paths]
        if len(set(names))!=len(names) or any((r/s/v.name).exists() for v in paths): raise ValueError('Import would overwrite artifacts; use new names/run')
        for v in paths: shutil.copy2(v,safe(r/s,v.name))
        rec.update(status='awaiting_review',artifacts=entries(r,s),manual_override=pipe['stages'][s]['kind']!='manual'); m['status']='blocked'; save(r,m); print('Imported; explicit approval required: '+s)
def approve(a):
    w=C.workspace()
    with lock(w):
        w,p,r,m,pipe=get(a); s=stage(a.stage); rec=m['stages'][s]; require_previous(r,m,s)
        if rec['status'] in ('done','approved','skipped','running'): raise ValueError('Stage immutable or running')
        if rec.get('prompt_id') or rec.get('submission_uncertain'): raise ValueError('Comfy job may still exist; inspect and create a new run')
        if not a.note.strip(): raise ValueError('Human review note required')
        check_stage(r,s); rec.update(status='approved',artifacts=entries(r,s),approval={'by':a.by,'note':a.note,'at':now()}); m['status']='completed' if all(v['status'] in ('done','approved','skipped') for v in m['stages'].values()) else 'paused'; save(r,m); print('Approved '+s)
def report(r,m):
    issues=[]; checks={}
    for s,v in m['stages'].items():
        if v['status']=='skipped': continue
        if v['status'] not in ('done','approved'): issues.append(s+': '+v['status']); continue
        try: checked_artifacts(r,s,v['artifacts']); checks[s]=check_stage(r,s)
        except (ValueError,OSError) as e: issues.append(s+': '+str(e))
    if m['stages'][S[-1]]['status']!='approved': issues.append('Final human review missing')
    return {'run':m['id'],'ok':not issues,'issues':issues,'checks':checks,'limits':'Structural checks only; not a proof of watertightness, likeness, material mapping, or printability.'}
def validate(a):
    w=C.workspace()
    with lock(w):
        _,_,r,m,_=get(a); d=report(r,m); C.dump(r/'validation.json',d); print(json.dumps(d,ensure_ascii=False,indent=2))
        if not d['ok']: raise ValueError('Validation incomplete or failed')
def compare(a):
    w,p,r,m,_=get(a); other=argparse.Namespace(project=a.project,run=a.other); _,_,q,n,_=get(other)
    print(json.dumps({'left':m['id'],'right':n['id'],'design_equal':m['design_sha256']==n['design_sha256'],'pipeline_equal':m['pipeline_sha256']==n['pipeline_sha256'],'stages':{s:{'left_status':m['stages'][s]['status'],'right_status':n['stages'][s]['status'],'left_artifacts':m['stages'][s]['artifacts'],'right_artifacts':n['stages'][s]['artifacts'],'same':m['stages'][s]['artifacts']==n['stages'][s]['artifacts']} for s in S},'note':'Hash/size/status comparison; visual likeness not scored'},ensure_ascii=False,indent=2))
def release(a):
    w=C.workspace()
    with lock(w):
        w,p,r,m,_=get(a); d=report(r,m)
        if not d['ok']: raise ValueError('Release blocked: '+str(d['issues']))
        if not re.fullmatch(r'v\d+\.\d+(?:\.\d+)?',a.version): raise ValueError('Use version v1.0 or v1.0.0')
        dest=p/'releases'/a.version
        if dest.exists(): raise ValueError('Release exists; never overwrite')
        tmp=dest.with_name('.tmp-'+uuid4().hex); tmp.mkdir(parents=True)
        try:
            for s in S:
                if m['stages'][s]['status']!='skipped': shutil.copytree(r/s,tmp/s)
            for name in ('manifest.json','design.snapshot.json','pipeline.snapshot.json'): shutil.copy2(r/name,tmp/name)
            C.dump(tmp/'validation.json',d); C.dump(tmp/'release.json',{'version':a.version,'run':m['id'],'at':now(),'printer_submission':False}); tmp.rename(dest)
        finally:
            if tmp.exists(): shutil.rmtree(tmp)
        print('Released: '+str(dest))
def register(sp):
    p=sp.add_parser('plan',help='Show design and resolved route plan'); p.add_argument('project'); p.set_defaults(fn=plan)
    def cmd(name,fn,help):
        p=sp.add_parser(name,help=help); p.add_argument('project'); p.add_argument('--run',required=True); p.set_defaults(fn=fn); return p
    for name in ('run','resume'):
        p=cmd(name,execute,'Execute pending stages; stop at manual gates'); p.add_argument('--until',choices=list(ALIASES)+list(S)); p.add_argument('--retry',action='store_true',help='Retry failed external command after verifying it stopped; archives partial outputs')
    cmd('slice',lambda a:execute(a,only=S[6]),'Run through slicing; respects preceding gates')
    p=cmd('import',import_artifacts,'Import manual outputs'); p.add_argument('stage'); p.add_argument('files',nargs='+')
    p=cmd('approve',approve,'Record actual human review'); p.add_argument('stage'); p.add_argument('--by',required=True); p.add_argument('--note',required=True)
    cmd('validate',validate,'Check hashes and artifact structure')
    p=cmd('compare',compare,'Compare two runs'); p.add_argument('--other',required=True)
    p=cmd('release',release,'Publish immutable reviewed run'); p.add_argument('--version',required=True)
