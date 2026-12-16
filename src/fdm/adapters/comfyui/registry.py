"""Immutable, workspace-local ComfyUI API workflow versions and named contracts."""
import json
import math
import re
import shutil
from pathlib import Path, PurePosixPath
from uuid import uuid4

from ...core import common as C
from ...core.artifact import reject_link, safe, sha
from ...core.runtime import now
from .output_contract import validate_bindings

ROOT = 'workflows/comfyui/registry'
SCHEMA = 'fdm.comfy.contract.v1'
METADATA = 'fdm.comfy.registry.v1'
VERSION = re.compile(r'(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)', re.ASCII)
OUTPUT_ID = re.compile(r'[A-Za-z0-9_-]+', re.ASCII)


def parse_ref(ref):
    if not isinstance(ref, str):
        raise ValueError('Workflow ref must be NAME@MAJOR.MINOR.PATCH')
    name, sep, version = ref.partition('@')
    if not sep or not VERSION.fullmatch(version):
        raise ValueError('Workflow ref must be NAME@MAJOR.MINOR.PATCH')
    return C.slug(name), version


def directory(root, ref):
    name, version = parse_ref(ref)
    return safe(root, f'{ROOT}/{name}/{version}')


def api_graph(path):
    reject_link(path)
    if not path.is_file():
        raise ValueError('API workflow file not found: '+str(path))
    graph = C.load(path)
    if (not isinstance(graph, dict) or not graph
            or not all(isinstance(k, str) and k and isinstance(n, dict)
                       and isinstance(n.get('class_type'), str) and n['class_type'].strip()
                       and isinstance(n.get('inputs'), dict) for k, n in graph.items())):
        raise ValueError('Expected ComfyUI API-format JSON (node ID -> class_type/inputs), not a UI graph')
    json.dumps(graph, allow_nan=False)
    return graph


def target_field(graph, target):
    if not isinstance(target, str):
        raise ValueError('Binding target must be NODE.inputs.FIELD')
    node, sep, field = target.partition('.inputs.')
    if not sep or not field or node not in graph or field not in graph[node]['inputs']:
        raise ValueError('Unknown workflow binding: '+target)
    current = graph[node]['inputs'][field]
    if isinstance(current, list) and len(current) == 2 and isinstance(current[0], str) and type(current[1]) is int:
        raise ValueError('Cannot bind a node connection: '+target)
    return node, field


def check_value(name, spec, value):
    if spec['kind'] == 'image':
        valid = isinstance(value, str) and bool(value.strip())
    elif spec['type'] == 'integer':
        valid = type(value) is int
    elif spec['type'] == 'number':
        valid = type(value) in (int, float) and (type(value) is int or math.isfinite(value))
    elif spec['type'] == 'boolean':
        valid = type(value) is bool
    else:
        valid = isinstance(value, str)
    if not valid:
        raise ValueError('Invalid binding value for '+name)


def validate_contract(graph, contract):
    if (not isinstance(contract, dict) or contract.get('schema') != SCHEMA
            or set(contract) - {'schema', 'description', 'inputs', 'outputs'}
            or not isinstance(contract.get('inputs'), dict)
            or not isinstance(contract.get('outputs'), dict)):
        raise ValueError('Invalid workflow contract schema')
    if 'description' in contract and not isinstance(contract['description'], str):
        raise ValueError('Contract description must be a string')
    targets = set()
    for name, spec in contract['inputs'].items():
        C.slug(name)
        if not isinstance(spec, dict) or spec.get('kind') not in ('image', 'value'):
            raise ValueError('Invalid input contract: '+name)
        allowed = {'kind', 'target', 'type', 'default'} if spec['kind'] == 'value' else {'kind', 'target'}
        if set(spec) - allowed:
            raise ValueError('Unknown input contract field: '+name)
        target = spec.get('target')
        node, field = target_field(graph, target)
        if (node, field) in targets:
            raise ValueError('Duplicate workflow binding target: '+target)
        targets.add((node, field))
        if spec['kind'] == 'value' and spec.get('type') not in ('integer', 'number', 'boolean', 'string'):
            raise ValueError('Invalid value type: '+name)
        if 'default' in spec:
            check_value(name, spec, spec['default'])
    outputs = contract['outputs']
    if set(outputs) - {'nodes', 'local_files', 'required_extensions'}:
        raise ValueError('Unknown output contract field')
    nodes = outputs.get('nodes', [])
    paths = outputs.get('local_files', [])
    extensions = outputs.get('required_extensions', [])
    if not isinstance(nodes, list) or any(not isinstance(n, str) or not OUTPUT_ID.fullmatch(n) or n not in graph for n in nodes):
        raise ValueError('Output nodes must be existing API node IDs safe for cross-platform filenames')
    if len(set(nodes)) != len(nodes):
        raise ValueError('Duplicate output node')
    if not isinstance(paths, list) or any(not isinstance(p, str) or not p.strip() for p in paths):
        raise ValueError('local_files must be a list of paths')
    for path in paths:
        parsed = PurePosixPath(path.replace(chr(92), '/'))
        if '{run_id}' not in parsed.parts and parsed.stem != '{run_id}':
            raise ValueError('local_files requires an exact {run_id} path component or filename stem')
    if len(set(paths)) != len(paths) or not (nodes or paths):
        raise ValueError('Declare unique output nodes or local_files')
    if not isinstance(extensions, list) or any(not isinstance(x, str) or not re.fullmatch(r'\.[a-z0-9]+', x) for x in extensions):
        raise ValueError('required_extensions must contain lowercase extensions such as .glb')
    if len(set(extensions)) != len(extensions):
        raise ValueError('Duplicate required extension')
    json.dumps(contract, allow_nan=False)


def register(root, ref, api, contract_file, ui=None):
    name, version = parse_ref(ref)
    dest = directory(root, ref)
    if dest.exists():
        raise ValueError('Workflow version already exists; register a new version')
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = safe(dest.parent, '.register-'+uuid4().hex)
    temp.mkdir()
    try:
        sources = {'api.json': Path(api), 'contract.json': Path(contract_file)}
        if ui is not None:
            sources['ui.json'] = Path(ui)
        for filename, source in sources.items():
            reject_link(source)
            if not source.is_file():
                raise ValueError('Missing workflow source: '+str(source))
            shutil.copy2(source, temp/filename)
        graph = api_graph(temp/'api.json')
        contract = C.load(temp/'contract.json')
        validate_contract(graph, contract)
        if ui is not None:
            ui_data = C.load(temp/'ui.json')
            if not isinstance(ui_data, dict) or not isinstance(ui_data.get('nodes'), list):
                raise ValueError('Optional UI workflow must be a UI-format graph with nodes')
        metadata = {'schema': METADATA, 'ref': ref, 'name': name, 'version': version,
                    'registered_at': now(), 'hashes': {f: sha(temp/f) for f in sources}}
        C.dump(temp/'metadata.json', metadata)
        if dest.exists():
            raise ValueError('Workflow version already exists')
        temp.rename(dest)
    finally:
        if temp.exists():
            shutil.rmtree(temp)
    return load_registered(root, ref)


def load_registered(root, ref):
    dest = directory(root, ref)
    meta_path = safe(dest, 'metadata.json')
    if not meta_path.is_file():
        raise ValueError('Workflow not registered: '+ref)
    metadata = C.load(meta_path)
    name, version = parse_ref(ref)
    if (not isinstance(metadata, dict) or metadata.get('schema') != METADATA
            or (metadata.get('ref'), metadata.get('name'), metadata.get('version')) != (ref, name, version)):
        raise ValueError('Invalid registry metadata: '+ref)
    hashes = metadata.get('hashes')
    if not isinstance(hashes, dict) or set(hashes) not in ({'api.json', 'contract.json'}, {'api.json', 'contract.json', 'ui.json'}):
        raise ValueError('Invalid registry file list: '+ref)
    for filename, digest in hashes.items():
        path = safe(dest, filename)
        if not path.is_file() or sha(path) != digest:
            raise ValueError('Registered workflow modified: '+ref+'/'+filename)
    graph = api_graph(safe(dest, 'api.json'))
    contract = C.load(safe(dest, 'contract.json'))
    validate_contract(graph, contract)
    return {'ref': ref, 'directory': dest, 'metadata': metadata, 'metadata_sha256': sha(meta_path),
            'graph': graph, 'contract': contract}


def list_versions(root):
    base = safe(root, ROOT)
    if not base.exists():
        return []
    refs = []
    for name in sorted(base.iterdir()):
        reject_link(name)
        if not name.is_dir():
            continue
        for version in sorted(name.iterdir()):
            reject_link(version)
            if version.is_dir() and VERSION.fullmatch(version.name):
                ref = name.name+'@'+version.name
                try:
                    record = load_registered(root, ref)
                    refs.append({'ref': ref, 'ok': True, 'hashes': record['metadata']['hashes']})
                except (OSError, ValueError) as exc:
                    refs.append({'ref': ref, 'ok': False, 'error': str(exc)})
    return refs


def compile_stage(root, options):
    """Translate named bindings into the existing low-level ComfyUI adapter interface."""
    if any(key in options for key in ('workflow', 'uploads', 'patches', 'output_nodes', 'local_outputs', 'workflow_sha256', 'workflow_registry')):
        raise ValueError('Registry stages cannot mix workflow_ref with raw workflow options')
    ref = options['workflow_ref']
    rec = load_registered(root, ref)
    expected = options.get('workflow_registry_sha256')
    if expected is not None and expected != rec['metadata_sha256']:
        raise ValueError('Pinned registry metadata changed: '+ref)
    supplied = options.get('bindings', {})
    specs = rec['contract']['inputs']
    if not isinstance(supplied, dict) or set(supplied) - set(specs):
        raise ValueError('Unknown or malformed named workflow bindings')
    uploads = {}
    patches = {}
    for name, spec in specs.items():
        if name in supplied:
            value = supplied[name]
        elif 'default' in spec:
            value = spec['default']
        else:
            raise ValueError('Missing required workflow binding: '+name)
        check_value(name, spec, value)
        target = spec['target']
        if spec['kind'] == 'image':
            uploads[target] = value
        else:
            patches[target] = value
    result = {k: v for k, v in options.items() if k not in ('workflow_ref', 'bindings', 'workflow_registry_sha256')}
    outputs = rec['contract']['outputs']
    validate_bindings(options, options.get('outputs'), outputs.get('nodes', []))
    result.update(workflow=str(rec['directory']/'api.json'), uploads=uploads, patches=patches,
                  output_nodes=outputs.get('nodes', []), local_outputs=outputs.get('local_files', []),
                  workflow_sha256=rec['metadata']['hashes']['api.json'],
                  workflow_registry={'ref': ref, 'metadata_sha256': rec['metadata_sha256'],
                                     'hashes': rec['metadata']['hashes'], 'contract': rec['contract']})
    return result


def public_record(rec):
    return {'ref': rec['ref'], 'metadata': rec['metadata'], 'metadata_sha256': rec['metadata_sha256'],
            'contract': rec['contract']}
