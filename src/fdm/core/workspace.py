"""Workspace initialization and diagnostics."""
import json, os, shutil, subprocess, sys
from pathlib import Path
from urllib.request import urlopen
from .common import create, dump, load, workspace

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
    from .pipeline import install_templates
    install_templates(w)
    print(f'Workspace ready: {w}')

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
