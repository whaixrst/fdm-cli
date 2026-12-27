"""Frozen delivery claims: an archive is not a manufacturing certification."""
ARCHIVE = 'structural_archive'
MANUFACTURING = 'manufacturing_evidence'
GRADES = frozenset((ARCHIVE, MANUFACTURING))


def requires_independent_execution(pipe, config):
    return config['kind'] in ('cad', 'assembly') or (pipe.get('release_grade') == MANUFACTURING and config['kind'] in ('dfam', 'parts'))


def binding(config, role):
    refs = [row['from_stage'] for row in config.get('inputs', []) if row['role'] == role]
    return refs[0] if len(refs) == 1 else None


def validate_delivery_policy(pipe):
    grade = pipe.get('release_grade', ARCHIVE)
    if not isinstance(grade, str) or grade not in GRADES:
        raise ValueError('Unsupported release_grade')
    if grade == ARCHIVE:
        return grade
    stages = pipe['stages']
    review = stages['review']
    audit_id = binding(review, 'slice-report')
    slice_id = binding(review, 'sliced-project')
    audit, sliced = stages.get(audit_id, {}), stages.get(slice_id, {})
    package = stages.get(binding(sliced, 'bambu-project'), {})
    if (review.get('kind') != 'manual' or sliced.get('kind') != 'bambu'
            or binding(audit, 'sliced-project') != slice_id
            or not any(row['role'] == 'slice-report' and row['format'] == 'json'
                       for row in audit.get('outputs', []))):
        raise ValueError('Manufacturing evidence requires Review of the same Bambu execution and audit')
    if pipe.get('route') == 'recolor':
        if (audit.get('kind') != 'recolor' or audit.get('operation') != 'audit'
                or binding(audit, 'bambu-project') != binding(sliced, 'bambu-project')
                or package.get('kind') != 'recolor' or package.get('operation') != 'paint'):
            raise ValueError('Manufacturing evidence requires the independent Recolor audit')
    elif (audit.get('kind') != 'slice-audit' or package.get('kind') != 'manual'
          or not any(row['role'] == 'package-receipt' for row in package.get('outputs', []))
          or binding(package, 'parts-manifest') is None
          or binding(audit, 'parts-manifest') != binding(package, 'parts-manifest')):
        raise ValueError('Manufacturing evidence requires a manual package receipt and an audit bound to the same Parts')
    else:
        parts = stages[binding(package, 'parts-manifest')]
        model_id = binding(package, 'manufactured-mesh')
        verify_id = binding(package, 'verification-report')
        model, verified = stages.get(model_id, {}), stages.get(verify_id, {})
        if (parts.get('kind') != 'parts' or binding(parts, 'manufactured-mesh') != model_id
                or binding(parts, 'verification-report') != verify_id
                or model.get('kind') != 'dfam' or model.get('operation') not in ('manufacture', 'manufacture_v2')
                or verified.get('kind') != 'dfam' or verified.get('operation') not in ('verify', 'verify_v2')
                or binding(verified, 'manufactured-mesh') != model_id):
            raise ValueError('Manufacturing evidence requires the same independently verified DFAM model for Parts and package')
    return grade


def check_completion(pipe, stage, record):
    """Shared rules for consuming, saving or releasing a finalized stage."""
    config = pipe['stages'][stage]
    status = record['status']
    if config['kind'] == 'manual' and status != 'approved':
        raise ValueError('Missing manual approval: ' + stage)
    if config['kind'] == 'skip' or status not in ('done', 'approved'):
        raise ValueError('Invalid stage completion: ' + stage)
    if requires_independent_execution(pipe, config) and (status != 'done' or record.get('manual_override')):
        raise ValueError(stage + ': manufacturing evidence requires independent execution')
    if status == 'approved':
        approval = record.get('approval')
        if (type(record.get('manual_override')) is not bool or not isinstance(approval, dict)
                or record.get('error') or any(not isinstance(approval.get(k), str) or not approval[k].strip()
                                              for k in ('by', 'note'))):
            raise ValueError(stage + ': invalid approval provenance; create a new run')


def review_binding(manifest):
    """Freeze the exact reviewed artifacts and execution receipts for this Run."""
    return {
        'run': manifest['id'],
        **({'agent_design': manifest['agent_design'], 'pipeline_sha256': manifest['pipeline_sha256'],
            'design_sha256': manifest['design_sha256'],
            'approvals': {k: v['approval'] for k,v in manifest['stages'].items()
                          if k != 'review' and v.get('approval')}} if manifest.get('agent_design',{}).get('body_filament') else {}),
        'artifacts': {
            name: [dict(path=item['path'], sha256=item['sha256']) for item in row.get('artifacts', [])]
            for name, row in manifest['stages'].items() if row.get('artifacts')
        },
        'executions': {
            name: row['slicer_receipt'] for name, row in manifest['stages'].items()
            if row.get('slicer_receipt')
        },
    }
