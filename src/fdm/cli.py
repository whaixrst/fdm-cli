import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid4

STAGES = ('01_views','02_geometry','03_mesh','04_palette','05_parts','06_package','07_slice','08_review')
ROUTES = ('reconstruction','parametric','hybrid')
ROOT_AGENT = '''# FDM workspace rules
- Read the target project's AGENTS.md and design.json before making changes.
- Use `fdm new-run SERIES/SLUG` before producing artifacts. Keep original references immutable.
- Never overwrite an earlier run or release; do not promote unreviewed artifacts.
- Use configured adapters; do not assume drive letters or install/replace engines without permission.
- Serialize GPU-intensive stages on the local GPU. Record model/checkpoint/workflow versions, seeds, and inputs.
- Preserve the high-quality textured GLB and use derived assets for physical printing.
- Do not silently lower fidelity, change silhouette, or merge color regions. Report deviations and blockers.
- Distinguish geometry validity, likeness, palette fidelity, and slice feasibility. Human review is required before sending a print.
- Run fdm plan, run, validate and release. Never approve on behalf of the user. Do not claim manual stages are automated.
'''
PROJECT_AGENT = '''# Project rules
Read design.json and references before work. Project-specific appearance and manufacturing constraints belong here.
Do not change the requested pose, dimensions, color boundaries or part structure without recording the change.
Use a new run for experiments and revisions; keep source references unchanged.
Record approved artifacts explicitly; no generated file is automatically approved.
'''

def dump(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    # Atomic replacement within the same directory.
    tmp = p.with_name(p.name + '.' + uuid4().hex + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    tmp.replace(p)

def load(p):
    return json.loads(p.read_text(encoding='utf-8'))

def create(p, content):
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        p.write_text(content, encoding='utf-8')

def slug(s):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,62}', s) or s.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*[f'COM{i}' for i in range(1,10)],*[f'LPT{i}' for i in range(1,10)]}:
        raise ValueError('Use a Windows-safe lowercase slug (a-z, 0-9, hyphen).')
    return s

def workspace():
    for p in (Path.cwd(), *Path.cwd().parents):
        if (p/'workspace.json').is_file():
            if load(p/'workspace.json').get('schema') not in ('fdm.workspace.v1','printforge.workspace.v1'):
                raise ValueError('Unsupported workspace.json schema.')
            return p
    raise ValueError('No FDM workspace found; run fdm init first.')

def project(w, ident):
    parts=ident.split('/')
    if len(parts)!=2:
        raise ValueError('Project ID must be SERIES/SLUG.')
    p=w/'projects'/slug(parts[0])/slug(parts[1])
    if not (p/'design.json').is_file():
        raise ValueError(f'Project not found: {ident}')
    return p

def init(a):
    w=Path(a.path).expanduser().resolve()
    w.mkdir(parents=True,exist_ok=True)
    if (w/'workspace.json').exists():
        if load(w/'workspace.json').get('schema') not in ('fdm.workspace.v1','printforge.workspace.v1'):
            raise ValueError('Existing workspace.json is not a FDM workspace; refusing overwrite.')
    else:
        dump(w/'workspace.json', {'schema':'fdm.workspace.v1','name':w.name,'gpu_slots':1,'default_profile':'local-16gb'})
    for d in ('projects','profiles/printers','profiles/filaments','workflows/comfyui','workflows/pipelines','scripts/blender','scripts/validators','skills/fdm','docs','runtime/logs','runtime/cache'):
        (w/d).mkdir(parents=True,exist_ok=True)
    create(w/'AGENTS.md',ROOT_AGENT)
    create(w/'.gitignore','/runtime/\n/config.local.json\n/projects/**/runs/\n/projects/**/references/\n/projects/**/assets/\n/projects/**/releases/\n*.tmp\n__pycache__/\n')
    create(w/'config.local.example.json',json.dumps({'comfyui_url':'http://127.0.0.1:8188','comfyui_dir':'','blender_exe':'','bambu_studio_exe':''},indent=2)+'\n')
    create(w/'profiles/printers/p3c.example.json',json.dumps({'printer':'P3C','nozzle_mm':0.4,'physical_tool_count':None,'profile_verified':False,'note':'Fill from your actual Bambu Studio profile; do not assume available color channels.'},indent=2)+'\n')
    create(w/'profiles/filaments/inventory.example.json',json.dumps({'filaments':[],'note':'Record brand, SKU, material, measured/nominal color and stock; use only verified spool/tool assignments.'},indent=2)+'\n')
    create(w/'skills/fdm/SKILL.md','---\nname: fdm\ndescription: Manage a local AI 3D printing workspace.\n---\nRead workspace and project AGENTS.md. Run `fdm --help`, `fdm status`, and `fdm doctor` to inspect state. Use `fdm new-run SERIES/SLUG` to create an experiment. Read docs/fdm-workflow.md. Use fdm plan/run/import/approve/validate/release; ask user for visual approvals.\n')
    create(w/'workflows/comfyui/README.md','# Workflow registry\nStore API-format JSON, corresponding UI-format JSON, node mapping, versions and expected outputs here.\n')
    from .engine import install_templates
    install_templates(w)
    print(f'Workspace ready: {w}')

def new(a):
    w=workspace(); series=slug(a.series); name=slug(a.name); p=w/'projects'/series/name
    if p.exists(): raise ValueError(f'Project directory already exists: {p}')
    p.mkdir(parents=True)
    for d in ('references/original','references/views','assets/approved','runs','releases','notes'):
        (p/d).mkdir(parents=True)
    dump(p/'design.json',{'schema':'fdm.design.v1','id':f'{series}/{name}','title':a.title or name,'route':a.route,'revision':1,'target_height_mm':None,'nozzle_mm':0.4,'palette':[],'max_material_channels':None,'acceptance':{'likeness':'human review','geometry':'closed printable solids','palette':'human review + slicer preview','slice':'human review'},'constraints':[]})
    create(p/'AGENTS.md',PROJECT_AGENT)
    print(f'Created {series}/{name}: {p}')

def new_run(a):
    w=workspace(); p=project(w,a.project); design=load(p/'design.json')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid4().hex[:8]
    r=p/'runs'/stamp; r.mkdir(parents=True)
    for stage in STAGES: (r/stage).mkdir()
    shutil.copy2(p/'design.json',r/'design.snapshot.json')
    dump(r/'manifest.json',{'schema':'fdm.run.v1','id':stamp,'project':a.project,'route':a.route or design['route'],'status':'created','created_at':datetime.now(timezone.utc).isoformat(),'design_sha256':hashlib.sha256((r/'design.snapshot.json').read_bytes()).hexdigest(),'stages':{s:{'status':'pending','artifacts':[]} for s in STAGES}})
    from .engine import snapshot
    try: snapshot(w,p,r)
    except Exception:
        shutil.rmtree(r)
        raise
    print(f'Run created: {r}')
    return r

def status(a):
    w=workspace()
    items=[project(w,a.project)] if a.project else sorted(x.parent for x in (w/'projects').glob('*/*/design.json'))
    if not items: print('No projects.'); return
    for p in items:
        d=load(p/'design.json'); runs=sorted((p/'runs').glob('*/manifest.json'),reverse=True)
        print(f"{d['id']}  route={d['route']}  runs={len(runs)}")
        if runs:
            m=load(runs[0]); print(f"  latest={m['id']}  status={m['status']}")
            for s,v in m['stages'].items(): print(f"  {s}: {v['status']} ({len(v['artifacts'])} artifacts)")

def doctor(a):
    w=workspace(); cfg=w/'config.local.json'; conf=load(cfg) if cfg.exists() else load(w/'config.local.example.json')
    print(f'Workspace: {w}\nPython: {sys.version.split()[0]}\nLocal config: {cfg if cfg.exists() else "not configured; copy config.local.example.json"}')
    for k in ('comfyui_dir','blender_exe','bambu_studio_exe'):
        v=conf.get(k,''); p=Path(os.path.expandvars(v)).expanduser() if v else None
        if p and not p.is_absolute(): p=w/p
        ok=p and (p.is_dir() if k=='comfyui_dir' else p.is_file())
        print(f'{k}: {"OK " + str(p) if ok else "not configured or not found"}')
    try:
        with urlopen(conf['comfyui_url'].rstrip('/')+'/system_stats',timeout=3) as response:
            print(f'ComfyUI API: HTTP {response.status}')
    except Exception as e: print(f'ComfyUI API: unavailable ({e})')
    gpu=shutil.which('nvidia-smi')
    if gpu:
        try:
            out=subprocess.run([gpu,'--query-gpu=name,memory.total,memory.free,driver_version','--format=csv'],capture_output=True,text=True,timeout=5,check=True)
            print(out.stdout.strip())
        except (OSError,subprocess.SubprocessError) as e: print(f'GPU probe failed: {e}')
    else: print('nvidia-smi not found on PATH')
    print('Doctor is diagnostic only; it does not verify node compatibility or slicing.')

def main(argv=None):
    ap=argparse.ArgumentParser(prog='fdm',description='AI FDM production workbench')
    from . import __version__
    ap.add_argument('--version',action='version',version='fdm '+__version__)
    sp=ap.add_subparsers(dest='cmd',required=True)
    p=sp.add_parser('init',help='Initialize workspace without overwriting existing files'); p.add_argument('path',nargs='?',default='.'); p.set_defaults(fn=init)
    p=sp.add_parser('new',help='Create a model project'); p.add_argument('name'); p.add_argument('--series',default='misc'); p.add_argument('--title'); p.add_argument('--route',choices=ROUTES,default='reconstruction'); p.set_defaults(fn=new)
    p=sp.add_parser('new-run',help='Create a versioned run and design snapshot'); p.add_argument('project'); p.add_argument('--route',choices=ROUTES); p.set_defaults(fn=new_run)
    p=sp.add_parser('status',help='List projects and latest run'); p.add_argument('project',nargs='?'); p.set_defaults(fn=status)
    p=sp.add_parser('doctor',help='Check configured tools and local GPU'); p.set_defaults(fn=doctor)
    from .engine import register
    register(sp)
    args=ap.parse_args(argv)
    try: args.fn(args)
    except (ValueError,OSError,KeyError,subprocess.SubprocessError,RuntimeError) as e: ap.exit(1,f'Error: {e}\n')
    return 0

if __name__=='__main__': raise SystemExit(main())
