"""Opt-in real-engine acceptance tests, isolated from production projects."""
import json
from pathlib import Path
from uuid import uuid4

from .artifact import safe
from .common import dump, workspace
from .diagnostics import bind_run, event, error_fields
from .runtime import lock, now, config
from ..adapters.registry import run_adapter
from ..validators.structure import check_stage

# Closed cube, eight vertices and twelve triangles. No AI-generated quality claim.
CUBE = '''v 0 0 0
v 1 0 0
v 1 1 0
v 0 1 0
v 0 0 1
v 1 0 1
v 1 1 1
v 0 1 1
f 1 3 2
f 1 4 3
f 5 6 7
f 5 7 8
f 1 2 6
f 1 6 5
f 2 3 7
f 2 7 6
f 3 4 8
f 3 8 7
f 4 1 5
f 4 5 8
'''


def smoke(args):
    root = workspace()
    if args.timeout <= 0:
        raise ValueError('timeout must be positive')
    if not (args.blender or args.bambu_project or args.comfy_workflow):
        raise ValueError('Choose --blender, --bambu-project or --comfy-workflow')
    if (args.output_node or args.upload) and not args.comfy_workflow:
        raise ValueError('--output-node/--upload require --comfy-workflow')
    if args.comfy_workflow and not args.output_node:
        raise ValueError('--comfy-workflow requires at least one --output-node')
    uploads = {}
    for binding in args.upload:
        key, sep, path = binding.partition('=')
        if not sep or not key or not path or key in uploads:
            raise ValueError('Use unique --upload NODE.inputs.FIELD=FILE bindings')
        uploads[key] = str(Path(path).resolve(strict=True))
    tasks = {}
    if args.comfy_workflow:
        tasks['02_geometry'] = {'kind':'comfy','workflow':str(Path(args.comfy_workflow).resolve(strict=True)),
                                'output_nodes':args.output_node,'uploads':uploads,'timeout':args.timeout}
    if args.blender:
        tasks['03_mesh'] = {'kind':'blender','output':'mesh.glb','timeout':args.timeout}
    if args.bambu_project:
        tasks['07_slice'] = {'kind':'bambu','input':str(Path(args.bambu_project).resolve(strict=True)),
                             'output':'sliced.3mf','timeout':args.timeout}
    with lock(root):
        config(root)
        run = safe(root, 'runtime/smoke/'+uuid4().hex)
        run.mkdir(parents=True)
        bind_run(run)
        manifest = {'id':run.name, 'kind':'real_engine_smoke', 'started_at':now(), 'stages':{s:{'status':'pending'} for s in tasks}}
        dump(run/'manifest.json',manifest)
        if args.blender:
            source = run/'cube.obj'
            source.write_text(CUBE,encoding='utf-8')
            tasks['03_mesh']['input'] = str(source)
        results = {}
        for stage, options in tasks.items():
            (run/stage).mkdir()
            record = manifest['stages'][stage]
            record['status'] = 'running'
            dump(run/'manifest.json',manifest)
            event('smoke.started',stage=stage,adapter=options['kind'])
            try:
                run_adapter(root,root,run,manifest,stage,options)
                checks = check_stage(run,stage)
                record['status'] = 'done'
                results[stage] = {'ok':True,'adapter':options['kind'],'checks':checks}
            except Exception as exc:
                record['status'] = 'failed'
                results[stage] = {'ok':False,'adapter':options['kind'],**error_fields(exc)}
            dump(run/'manifest.json',manifest)
            event('smoke.completed',stage=stage,ok=results[stage]['ok'])
        report = {'kind':'real_engine_smoke','run_id':run.name,'ok':all(x['ok'] for x in results.values()),
                  'results':results,'printer_submission':False,'limits':'Adapter integration and structural checks; not a model likeness or physical print test.'}
        dump(run/'smoke-report.json',report)
        print(json.dumps({'report':str(run/'smoke-report.json'),**report},ensure_ascii=False,indent=2))
        if not report['ok']:
            raise ValueError('Engine smoke test failed; see '+str(run/'smoke-report.json'))
