"""Pipeline templates, route resolution, and reproducible snapshots."""
import shutil
from . import common as C
from .artifact import files, sha
from .runtime import location
from .templates import template_json, install_file
from ..adapters.base import ADAPTER_KINDS, timeout_seconds
S=C.STAGES
ALIASES={s.split("_",1)[1]:s for s in S}

def stage(s):
    s=ALIASES.get(s,s)
    if s not in S:
        raise ValueError('Unknown stage: '+s)
    return s
def default_pipeline(route):
    if route not in C.ROUTES:
        raise ValueError('Unknown route: '+route)
    return template_json('workspace', f'workflows/pipelines/{route}.v2.json')

def install_templates(w):
    names = [f'workflows/pipelines/{route}.v2.json' for route in C.ROUTES]
    names += ['docs/fdm-workflow.md', 'workflows/comfyui/adapter.example.json', 'skills/fdm/SKILL.md']
    for name in names:
        install_file('workspace', name, w/name)

def pipeline(w,p,route):
    f=p/'pipeline.json'
    f=f if f.exists() else w/'workflows/pipelines'/f'{route}.v2.json'
    d=C.load(f) if f.exists() else default_pipeline(route)
    if not isinstance(d,dict) or d.get('schema')!='fdm.pipeline.v2' or d.get('route')!=route or not isinstance(d.get('stages'),dict) or set(d['stages'])!=set(S):
        raise ValueError('Pipeline schema/route/stages mismatch')
    for s,c in d['stages'].items():
        if not isinstance(c,dict) or not isinstance(c.get('kind'),str) or c['kind'] not in ADAPTER_KINDS:
            raise ValueError('Unknown adapter: '+s)
        if 'timeout' in c:
            timeout_seconds(c)
        for key in {'command':('argv',),'comfy':('workflow',),'blender':('input',),'bambu':('input',)}.get(c['kind'],()):
            if key not in c:
                raise ValueError(s+' requires '+key)
        for key in ('input','output','workflow','reason'):
            if key in c and (not isinstance(c[key],str) or not c[key].strip()):
                raise ValueError(s+' '+key+' must be a nonempty string')
        if c['kind']=='skip' and not c.get('reason'):
            raise ValueError(s+' requires skip reason')
        for key in ('argv','local_outputs','output_nodes'):
            if key in c and (not isinstance(c[key],list) or any(not isinstance(x,(str,int) if key=='output_nodes' else str) for x in c[key])):
                raise ValueError(s+' '+key+' must be a list of valid values')
        for key in ('uploads','patches'):
            if key in c and not isinstance(c[key],dict):
                raise ValueError(s+' '+key+' must be an object')
        if any(not isinstance(x,str) for x in c.get('uploads',{}).values()):
            raise ValueError(s+' uploads paths must be strings')
        if c['kind']=='skip' and s in (S[1],S[5],S[6],S[7]):
            raise ValueError('Required stage cannot be skipped: '+s)
    if d['stages'][S[7]]['kind']!='manual':
        raise ValueError('Final review must be manual')
    return d

def snapshot(w,p,r):
    m=C.load(r/'manifest.json')
    d=pipeline(w,p,m['route'])
    for s,c in d['stages'].items():
        if c['kind']=='comfy':
            source=location(w,c['workflow'])
            dest=r/'workflow-sources'/(s+'.json')
            dest.parent.mkdir(exist_ok=True)
            shutil.copy2(source,dest)
            c['workflow']='{run}/workflow-sources/'+s+'.json'
            c['workflow_sha256']=sha(dest)
    C.dump(r/'pipeline.snapshot.json',d)
    refs=r/'inputs'
    refs.mkdir(exist_ok=True)
    for x in files(p/'references'):
        dest=refs/x.relative_to(p/'references')
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(x,dest)
    m['inputs']=[{'path':x.relative_to(r).as_posix(),'sha256':sha(x)} for x in files(refs)]
    m['pipeline_sha256']=sha(r/'pipeline.snapshot.json')
    C.dump(r/'manifest.json',m)
