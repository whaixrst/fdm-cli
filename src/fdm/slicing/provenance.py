"""Verify the v3 Bambu input, output and execution receipt contract."""
from ..core.artifact import resolve_input, safe, sha


def sliced_output(config):
    matches = [item for item in config.get('outputs', []) if item['role'] == 'sliced-project']
    if len(matches) != 1 or matches[0]['format'] != '3mf':
        raise ValueError('Bambu stage requires one sliced-project 3MF output')
    path = matches[0]['path']
    if 'output' in config and config['output'] != path:
        raise ValueError('Bambu output path conflicts with the declared sliced-project')
    return path


def validate_bambu_binding(config, stages):
    bindings = config.get('inputs', [])
    if len(bindings) != 1 or bindings[0]['role'] != 'bambu-project':
        raise ValueError('Bambu stage requires one typed bambu-project input')
    stage = bindings[0]['from_stage']
    matches = [item for item in stages[stage].get('outputs', []) if item['role'] == 'bambu-project']
    if len(matches) != 1 or matches[0]['format'] != '3mf':
        raise ValueError('Bambu input must bind to a declared bambu-project 3MF')
    if 'input' in config and config['input'] != '{run}/' + stage + '/' + matches[0]['path']:
        raise ValueError('Bambu input path conflicts with the declared bambu-project; remove input or bind it to the Run artifact')
    sliced_output(config)


def make_receipt(run, source, stage, path):
    return {'schema': 'fdm.bambu.slice.v1', 'input': source,
            'output': {'role': 'sliced-project', 'path': path.relative_to(run).as_posix(),
                       'sha256': sha(path), 'bytes': path.stat().st_size},
            'adapter': 'bambu', 'stage': stage}


def verify_bambu_receipts(run, manifest, pipeline):
    verified = {}
    for stage, config in pipeline['stages'].items():
        if config['kind'] != 'bambu':
            continue
        validate_bambu_binding(config, pipeline['stages'])
        record = manifest['stages'][stage]
        if record['status'] != 'done' or record.get('manual_override'):
            raise ValueError(stage + ': requires a completed v3 Bambu execution')
        if not record.get('slicer_receipt'):
            raise ValueError(stage + ': missing Bambu execution receipt; create a new Run and slice again')
        _, source = resolve_input(run, manifest, config['inputs'], 'bambu-project')
        dest = safe(safe(run, stage), sliced_output(config))
        expected = make_receipt(run, source, stage, dest)
        if record['slicer_receipt'] != expected:
            raise ValueError(stage + ': Bambu execution receipt does not match current input/output')
        verified[stage] = expected
    return verified
