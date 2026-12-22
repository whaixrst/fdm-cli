"""Portable evidence inventory and checks shared by Run and Release validation."""
from ..core.artifact import safe, sha

SNAPSHOTS = (('design.snapshot.json', 'design_sha256'),
             ('pipeline.snapshot.json', 'pipeline_sha256'))


def frozen_evidence(manifest, pipe):
    evidence = []
    seen = set()
    for item in manifest.get('inputs', []):
        name = item['path']
        if not name.startswith('inputs/') or name.casefold() in seen:
            raise ValueError('Invalid or duplicate frozen input reference: ' + name)
        seen.add(name.casefold())
        evidence.append({'path': name, 'sha256': item['sha256'], 'kind': 'run-input'})
    for stage, config in pipe['stages'].items():
        if config['kind'] == 'comfy':
            name = 'workflow-sources/' + stage + '.json'
            if config.get('workflow') != '{run}/' + name or not config.get('workflow_sha256'):
                raise ValueError('Missing frozen Workflow reference: ' + stage)
            evidence.append({'path': name, 'sha256': config['workflow_sha256'], 'kind': 'workflow'})
    return evidence


def check_evidence_file(root, item):
    path = safe(root, item['path'])
    if not path.is_file() or sha(path) != item['sha256']:
        raise ValueError('Release evidence missing or changed: ' + item['path'])
    return path


def check_snapshots(root, manifest):
    for name, key in SNAPSHOTS:
        check_evidence_file(root, {'path': name, 'sha256': manifest[key]})


def verify_frozen_evidence(root, manifest, pipe):
    evidence = frozen_evidence(manifest, pipe)
    for item in evidence:
        check_evidence_file(root, item)
    if pipe['stages'].get('split', {}).get('kind') == 'assembly':
        from ..core.common import load
        spec = load(safe(root, 'design.snapshot.json'))['assembly']
        base = manifest['assembly_base']
        if (base['stage'] != spec['source']['from_stage'] or base['plan'] != spec['plan'] or base['run'] != spec['parent_run']
                or spec['source']['sha256'] != spec['plan']['source_sha256']
                or sha(safe(root, 'inputs/source.glb')) != spec['source']['sha256']):
            raise ValueError('Assembly source changed')
    if manifest.get('candidate_id'):
        from ..core.common import load
        receipt = safe(root, 'inputs/candidate.json')
        if sha(receipt) != manifest['candidate_id']:
            raise ValueError('Candidate selection changed')
        source = load(receipt)
        if (source['project'] != manifest['project'] or source['files']['design.json'] != manifest['design_sha256']
                or any(sha(safe(root, name)) != value for name, value in source['files'].items()
                       if name.startswith('inputs/'))):
            raise ValueError('Candidate reference or design mismatch')
        repairs = manifest.get('repair_history')
        original = (repairs[0]['previous_source_sha256'] if repairs else sha(safe(root, 'generate/source.glb')))
        if original != source['files']['source.glb']:
            raise ValueError('Candidate geometry does not match the original selection')
    return evidence
