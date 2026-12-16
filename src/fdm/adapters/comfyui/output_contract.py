"""Bind exactly one registered ComfyUI output to each typed pipeline artifact."""
from pathlib import PurePosixPath


def validate_bindings(config, outputs=None, output_nodes=None):
    mapping = config.get('output_bindings')
    if mapping is None:
        return {}
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError('ComfyUI output_bindings must be a nonempty object')
    allowed_paths = {item['path'] for item in outputs or []}
    result = {}
    used_nodes = set()
    for path, binding in mapping.items():
        if not isinstance(path, str):
            raise ValueError('ComfyUI output artifact path must be text')
        p = PurePosixPath(path)
        if (p.is_absolute() or '..' in p.parts or len(p.parts) != 1
                or p.suffix not in ('.glb', '.obj', '.3mf', '.png')
                or '\\' in path or ':' in path):
            raise ValueError('Unsafe typed ComfyUI output path')
        if (outputs is not None and path not in allowed_paths or
                not isinstance(binding, dict) or set(binding) != {'node'} or
                not isinstance(binding['node'], str) or not binding['node']):
            raise ValueError('Output mapping must reference a declared artifact and node')
        if output_nodes is not None and binding['node'] not in list(map(str, output_nodes)):
            raise ValueError('Output mapping references node not in registered output contract')
        if binding['node'] in used_nodes:
            raise ValueError('One output node cannot be aliased twice')
        used_nodes.add(binding['node'])
        result[path] = binding['node']
    if outputs is not None and set(result) != allowed_paths:
        raise ValueError('Every required ComfyUI typed output must have a binding')
    return result


def resolve_aliases(output_records, mapping):
    """Require a unique generated artifact per node and requested extension.

    output_records: {(node, query_json): (default_name, query_dict)}
    """
    aliases = {}
    for target, node in mapping.items():
        extension = PurePosixPath(target).suffix
        matching = [
            key for key, (filename, _) in output_records.items()
            if key[0] == node and PurePosixPath(filename).suffix.lower() == extension
        ]
        if len(matching) != 1:
            raise ValueError(
                'Expected exactly one ' + extension + ' output from ComfyUI node ' +
                node + ', got ' + str(len(matching)))
        aliases[matching[0]] = target
    return aliases
