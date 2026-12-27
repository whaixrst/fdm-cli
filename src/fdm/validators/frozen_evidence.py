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
    design = manifest.get('agent_design')
    if design and design.get('schema') != 'fdm.planetary.v1':
        from ..core.harness import FILES
        if design.get('schema') not in ('fdm.organizer.v1', 'fdm.csg.v1') or set(design['files']) != set(FILES):
            raise ValueError('Invalid Agent design inventory')
        evidence.extend(dict(path='agent/'+name,sha256=design['files'][name],kind='agent-design') for name in FILES)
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
    verify_design_receipt(root, manifest)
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


def verify_design_receipt(root, manifest):
    design = manifest.get('agent_design')
    if not design:
        return
    if design.get('schema') == 'fdm.planetary.v1':
        return verify_motion_receipt(root, manifest)
    from ..core import common as C, harness, mechanical
    if design.get('schema') not in ('fdm.organizer.v1', mechanical.SCHEMA) or set(design['files']) != set(harness.FILES):
        raise ValueError('Invalid Agent design inventory')
    files = design['files']
    for name in harness.FILES:
        check_evidence_file(root, dict(path='agent/'+name, sha256=files[name]))
    check_evidence_file(root, dict(path='generate/source.glb',sha256=files['body.glb']))
    record = C.load(safe(root,'agent/record.json'))
    plan = record['plan']
    if not record['trace'] or plan['schema'] != design['schema'] or plan['id'] != design['id'] or harness.digest(
            {k:v for k,v in plan.items() if k!='id'}) != plan['id']:
        raise ValueError('Agent design plan mismatch')
    if plan.get('body_filament') != design.get('body_filament'):
        raise ValueError('Agent body filament does not match the design')
    last = record['trace'][-1]
    if plan['schema'] == mechanical.SCHEMA:
        mechanical.validate_report(plan['goal'],last)
    elif set(last['checks']) != harness.CHECKS:
        raise ValueError('Incomplete organizer checks')
    if not all(v is True for v in last['checks'].values()) or last['hashes'] != {k: files[k] for k in harness.FILES[:-1]}:
        raise ValueError('Agent design checks or artifacts changed')


def verify_motion_receipt(root, manifest):
    """Bind the sampled motion evidence to the exact reviewed assembly and GLB."""
    from ..core.planetary import SCHEMA, FILES
    from .motion import validate_report
    from ..core.common import load
    design=manifest.get('agent_design',{})
    if design.get('schema')!=SCHEMA:
        return
    inputs={item['path']:item['sha256'] for item in manifest['inputs']}
    files=design['files']
    if set(files)!=set(FILES) or any(inputs.get('inputs/agent/'+f)!=files[f] for f in FILES):
        raise ValueError('齿轮设计证据缺失')
    check_evidence_file(root,dict(path='generate/source.glb',sha256=files['body.glb']))
    record=load(check_evidence_file(root,dict(path='inputs/agent/record.json',sha256=files['record.json'])))
    trace=record.get('trace')
    if not trace or record['plan']['id']!=design['id'] or record['plan']['schema']!=SCHEMA:
        raise ValueError('运动复测计划不匹配')
    goal=record['plan']['goal']
    if goal.get('colors')!=design.get('colors'):
        raise ValueError('零件配色与设计不匹配')
    report=trace[-1]
    validate_report(goal, report)
    if (not all(report['checks'].values())
            or report.get('hashes')!={name:files[name] for name in FILES[:-1]}):
        raise ValueError('装配或运动复测未通过')
