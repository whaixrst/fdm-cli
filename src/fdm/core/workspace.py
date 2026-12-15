"""Workspace initialization and diagnostics."""
import os, shutil, subprocess, sys
from pathlib import Path
from urllib.request import urlopen
from .common import dump, load, workspace
from .templates import template_text, template_json, install_tree

ROOT_AGENT = template_text('workspace', 'AGENTS.md')

def init(a):
    w=Path(a.path).expanduser().resolve()
    w.mkdir(parents=True,exist_ok=True)
    if (w/'workspace.json').exists():
        if load(w/'workspace.json').get('schema') not in ('fdm.workspace.v1','printforge.workspace.v1'):
            raise ValueError('Existing workspace.json is not a FDM workspace; refusing overwrite.')
    else:
        data = template_json('workspace', 'workspace.json')
        data['name'] = w.name
        dump(w/'workspace.json', data)
    for d in ('projects','profiles/printers','profiles/filaments','workflows/comfyui','workflows/pipelines','scripts/blender','scripts/validators','skills/fdm','docs','runtime/logs','runtime/cache'):
        (w/d).mkdir(parents=True,exist_ok=True)
    install_tree('workspace', w)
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
