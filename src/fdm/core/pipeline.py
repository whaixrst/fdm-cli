"""Pipeline templates, route resolution, and reproducible snapshots."""
import shutil
from . import common as C
from .artifact import files, sha, reject_link
from .runtime import location
from .templates import template_json, install_file
from .references import validate_frozen_references
from ..adapters.base import ADAPTER_KINDS, timeout_seconds
from .v3 import is_v3, validate_pipeline as validate_v3
from ..adapters.comfyui.registry import compile_stage
S=C.STAGES
ALIASES={s.split("_",1)[1]:s for s in S}

def stage(s):
    s=ALIASES.get(s,s)
    if s not in S:
        raise ValueError('Unknown stage: '+s)
    return s
def pipeline_filename(route):
    return f'{route}.v3.json' if route == 'recolor' else f'{route}.v2.json'

def default_pipeline(route):
    if route not in C.ROUTES:
        raise ValueError('Unknown route: '+route)
    return template_json('workspace', 'workflows/pipelines/'+pipeline_filename(route))


def standard_recolor(pipe):
    """Accept exactly the current template or its pre-material-audit snapshot."""
    current = default_pipeline('recolor')
    if pipe == current:
        return True
    del current['stages']['slice-audit']['material_policy']
    return pipe == current


def install_templates(w):
    names = ['workflows/pipelines/'+pipeline_filename(route) for route in C.ROUTES]
    names += ['docs/fdm-workflow.md', 'workflows/comfyui/adapter.example.json', 'skills/fdm/SKILL.md']
    for name in names:
        install_file('workspace', name, w/name)

def pipeline(w,p,route, *, resolve_comfy=False):
    f=p/'pipeline.json'
    if (route == 'parametric' and not f.exists() and (p/'design.json').is_file()
            and C.load(p/'design.json').get('text_kind') == 'engineering'):
        return validate_pipeline(w, template_json('workspace', 'workflows/pipelines/reducer.v3.json'), route)
    f=f if f.exists() else w/'workflows/pipelines'/pipeline_filename(route)
    d=C.load(f) if f.exists() else default_pipeline(route)
    return validate_pipeline(w,d,route, resolve_comfy=resolve_comfy)


def resolved_pipeline(w, p, route):
    return pipeline(w, p, route, resolve_comfy=True)


def equal_size_option(config):
    if 'equal_size_refs' in config and (config['kind'] != 'comfy' or type(config['equal_size_refs']) is not bool):
        raise ValueError('equal_size_refs is a boolean ComfyUI stage option')


def validate_pipeline(w,d,route, *, resolve_comfy=False):
    if isinstance(d,dict) and is_v3(d):
        result=validate_v3(d,route)
        for name,c in result['stages'].items():
            equal_size_option(c)
            if c['kind']=='comfy' and 'workflow_ref' in c:
                compiled = compile_stage(w,c)
                if resolve_comfy:
                    result['stages'][name] = compiled
        return result
    if route == 'recolor':
        raise ValueError('Recolor requires Pipeline v3')
    if not isinstance(d,dict) or d.get('schema')!='fdm.pipeline.v2' or d.get('route')!=route or not isinstance(d.get('stages'),dict) or set(d['stages'])!=set(S):
        raise ValueError('Pipeline schema/route/stages mismatch')
    if 'release_grade' in d:
        raise ValueError('Explicit release_grade requires Pipeline v3')
    for s,c in d['stages'].items():
        if not isinstance(c,dict) or not isinstance(c.get('kind'),str) or c['kind'] not in ADAPTER_KINDS:
            raise ValueError('Unknown adapter: '+s)
        if c['kind'] in ('cad', 'silhouette', 'assembly'):
            raise ValueError(c['kind'] + ' requires Pipeline v3')
        equal_size_option(c)
        if 'timeout' in c:
            timeout_seconds(c)
        if 'workflow_ref' in c:
            if c['kind'] != 'comfy':
                raise ValueError(s+' workflow_ref requires the comfy adapter')
            c = compile_stage(w,c)
            if resolve_comfy:
                d['stages'][s] = c
        elif any(key in c for key in ('bindings','workflow_registry_sha256','workflow_registry')):
            raise ValueError(s+' registry options require workflow_ref')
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

def snapshot(w, p, r, *, pipe=None, manifest=None):
    m = manifest if manifest is not None else C.load(r/'manifest.json')
    d = pipe if pipe is not None else resolved_pipeline(w, p, m['route'])
    for s,c in d['stages'].items():
        if c['kind']=='comfy':
            source=location(w,c['workflow'])
            reject_link(source)
            expected=c.get('workflow_sha256')
            dest=r/'workflow-sources'/(s+'.json')
            dest.parent.mkdir(exist_ok=True)
            shutil.copy2(source,dest)
            digest=sha(dest)
            if expected is not None and expected!=digest:
                raise ValueError('Workflow changed during snapshot: '+s)
            c['workflow']='{run}/workflow-sources/'+s+'.json'
            c['workflow_sha256']=digest
    C.dump(r/'pipeline.snapshot.json',d)
    refs=r/'inputs'
    refs.mkdir(exist_ok=True)
    for x in files(p/'references'):
        dest=refs/x.relative_to(p/'references')
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(x,dest)
    validate_frozen_references(d, refs)
    m['inputs']=[{'path':x.relative_to(r).as_posix(),'sha256':sha(x)} for x in files(refs)]
    m['pipeline_sha256']=sha(r/'pipeline.snapshot.json')
    C.dump(r/'manifest.json',m)
