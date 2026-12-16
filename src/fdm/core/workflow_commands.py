"""CLI management for versioned ComfyUI workflows."""
import json
from pathlib import Path

from . import common as C
from .artifact import safe
from .diagnostics import event
from .runtime import config, lock
from ..adapters.comfyui import registry as R
from ..adapters.comfyui.compatibility import check_server


def output(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def inspect(args):
    graph = R.api_graph(Path(args.api))
    output({'format': 'comfyui-api', 'node_count': len(graph),
            'nodes': [{'id': k, 'class_type': v['class_type'], 'inputs': sorted(v['inputs'])} for k, v in graph.items()]})


def register(args):
    root = C.workspace()
    with lock(root):
        record = R.register(root, args.ref, args.api, args.contract, args.ui)
        event('workflow.registered', workflow_ref=args.ref, metadata_sha256=record['metadata_sha256'])
    output(R.public_record(record))


def list_workflows(args):
    root = C.workspace()
    with lock(root):
        output(R.list_versions(root))


def show(args):
    root = C.workspace()
    with lock(root):
        output(R.public_record(R.load_registered(root, args.ref)))


def check(args):
    root = C.workspace()
    with lock(root):
        rec = R.load_registered(root, args.ref)
        result = {'ref': args.ref, 'ok': True, 'mode': 'offline', 'metadata_sha256': rec['metadata_sha256']}
        options = None
        if args.bindings:
            options = R.compile_stage(root, {'kind': 'comfy', 'workflow_ref': args.ref,
                                             'bindings': C.load(Path(args.bindings))})
        if not args.offline:
            kwargs = {'patches': options['patches'], 'uploads': options['uploads']} if options else {}
            result.update(check_server(config(root)['comfyui_url'], rec['graph'], rec['contract'], **kwargs))
            result['mode'] = 'server-catalog'
        event('workflow.checked', workflow_ref=args.ref, ok=result['ok'], mode=result['mode'])
    output(result)
    if not result['ok']:
        raise ValueError('Workflow environment check failed; see report')


def bind(args):
    from .pipeline import pipeline, validate_pipeline
    from .v3 import stage_name, is_v3
    root = C.workspace()
    with lock(root):
        p = C.project(root, args.project)
        safe(root, p.relative_to(root))
        route = C.load(safe(p, 'design.json'))['route']
        data = pipeline(root, p, route)
        target = stage_name(data, args.stage)
        if target == ('review' if is_v3(data) else C.STAGES[-1]):
            raise ValueError('Final review must remain manual')
        rec = R.load_registered(root, args.ref)
        values = C.load(Path(args.bindings)) if args.bindings else {}
        options = {'kind': 'comfy', 'workflow_ref': args.ref,
                   'workflow_registry_sha256': rec['metadata_sha256'], 'bindings': values,
                   'timeout': args.timeout}
        R.compile_stage(root, options)
        # v3 stages carry dependencies, typed output contracts and gates;
        # a workflow binding changes the engine, not the stage's business contract.
        data['stages'][target] = {**data['stages'][target], **options} if is_v3(data) else options
        validate_pipeline(root, data, route)
        C.dump(safe(p, 'pipeline.json'), data)
        event('workflow.bound', workflow_ref=args.ref, stage=target, project_id=args.project)
    output({'project': args.project, 'stage': target, 'workflow_ref': args.ref,
            'pipeline': str(p/'pipeline.json'), 'note': 'Create a new run; existing run snapshots are unchanged.'})


def add_commands(sp):
    p = sp.add_parser('workflow', help='Register, inspect, verify and bind ComfyUI workflows')
    sub = p.add_subparsers(dest='workflow_cmd', required=True)
    command = sub.add_parser('inspect', help='Inspect an API JSON without executing it')
    command.add_argument('api')
    command.set_defaults(fn=inspect)
    command = sub.add_parser('register', help='Register an immutable NAME@VERSION')
    command.add_argument('ref')
    command.add_argument('--api', required=True)
    command.add_argument('--contract', required=True)
    command.add_argument('--ui')
    command.set_defaults(fn=register)
    command = sub.add_parser('list', help='List registered versions and integrity status')
    command.set_defaults(fn=list_workflows)
    command = sub.add_parser('show', help='Show metadata and named input/output contract')
    command.add_argument('ref')
    command.set_defaults(fn=show)
    command = sub.add_parser('check', help='Check integrity and ComfyUI node catalog without submitting')
    command.add_argument('ref')
    command.add_argument('--offline', action='store_true')
    command.add_argument('--bindings')
    command.set_defaults(fn=check)
    command = sub.add_parser('bind', help='Bind a version and named inputs to a project stage')
    command.add_argument('project')
    command.add_argument('stage')
    command.add_argument('ref')
    command.add_argument('--bindings')
    command.add_argument('--timeout', type=int, default=1800)
    command.set_defaults(fn=bind)
    import argparse
    for command in sub.choices.values():
        command.add_argument('--verbose', action='store_true', default=argparse.SUPPRESS)
