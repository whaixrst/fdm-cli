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
    return evidence
