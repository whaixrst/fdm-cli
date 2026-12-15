"""Pipeline templates, route resolution, and reproducible snapshots."""
import json, shutil
from . import common as C
from .artifact import files, sha
from .runtime import location
from ..adapters.base import ADAPTER_KINDS
S=C.STAGES
ALIASES={s.split("_",1)[1]:s for s in S}

def stage(s):
    s=ALIASES.get(s,s)
    if s not in S: raise ValueError('Unknown stage: '+s)
    return s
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
        if c.get('kind') not in ADAPTER_KINDS: raise ValueError('Unknown adapter: '+s)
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
