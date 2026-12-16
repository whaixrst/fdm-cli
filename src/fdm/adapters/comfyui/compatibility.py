"""Read-only ComfyUI node/catalog compatibility checks, not execution validation."""
from .client import jreq
from .registry import target_field


def compatibility(graph, contract, object_info, *, patches=None, uploads=None):
    if not isinstance(object_info, dict) or not object_info:
        raise ValueError('ComfyUI /object_info did not return a node catalog')
    patches = patches or {}
    unresolved = set(uploads or ())
    for spec in contract['inputs'].values():
        if spec['kind'] == 'image':
            unresolved.add(spec['target'])
        elif spec['target'] not in patches:
            if 'default' in spec:
                patches = {**patches, spec['target']: spec['default']}
            else:
                unresolved.add(spec['target'])
    issues = []
    warnings = []
    bound = {target_field(graph, spec['target']) for spec in contract['inputs'].values()}
    output_nodes = set(contract['outputs'].get('nodes', []))
    for node_id, node in graph.items():
        cls = node['class_type']
        if cls not in object_info:
            issues.append(f'{node_id}: missing node class {cls}')
            continue
        info = object_info[cls]
        schema = info.get('input') if isinstance(info, dict) else None
        if not isinstance(schema, dict):
            warnings.append(f'{node_id}: node input schema unavailable')
            continue
        required = schema.get('required', {})
        optional = schema.get('optional', {})
        if not isinstance(required, dict) or not isinstance(optional, dict):
            warnings.append(f'{node_id}: dynamic node input schema; inspect manually')
            continue
        for field in required:
            if field not in node['inputs']:
                issues.append(f'{node_id}: required server input missing: {field}')
        fields = {**required, **optional}
        for field, raw in node['inputs'].items():
            if field not in fields:
                if (node_id, field) in bound:
                    warnings.append(f'{node_id}: bound input not advertised: {field}')
                continue
            target = node_id+'.inputs.'+field
            if target in unresolved:
                continue
            value = patches.get(target, raw)
            spec = fields[field]
            if not isinstance(value, str) or not isinstance(spec, (tuple, list)) or not spec:
                continue
            # Legacy enum lists and newer COMBO metadata. Dynamic or empty lists
            # are not proof of an unavailable model.
            choices = spec[0]
            if choices == 'COMBO' and len(spec) > 1 and isinstance(spec[1], dict):
                choices = spec[1].get('options')
            if isinstance(choices, list) and choices and all(isinstance(x, str) for x in choices):
                if '{' in value and '}' in value:
                    warnings.append(f'{node_id}: dynamic option not checked: {field}')
                elif value not in choices:
                    issues.append(f'{node_id}: configured option not available: {field}')
        if node_id in output_nodes and info.get('output_node') is False:
            warnings.append(f'{node_id}: server does not mark this class as an output node')
    return {'ok': not issues, 'issues': issues, 'warnings': warnings,
            'node_count': len(graph), 'catalog_classes': len(object_info),
            'limits': 'Catalog only; does not load weights, execute nodes, verify VRAM or validate geometry.'}


def check_server(base, graph, contract, **kwargs):
    return compatibility(graph, contract, jreq(base, '/object_info'), **kwargs)
