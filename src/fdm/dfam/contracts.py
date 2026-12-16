"""Contracts for the bounded v0.6 DFAM manufacturing loop.

This is geometric *screening*, not certified printability or a semantic repair
engine. Scripts may not execute arbitrary operations supplied by an Agent.
"""
from hashlib import sha256
from pathlib import Path

from .manufacturability import profile_config, inspect_risks

ANALYSIS = 'fdm.dfam.analysis.v1'
PLAN = 'fdm.dfam.plan.v1'
VERIFICATION = 'fdm.dfam.verification.v1'
EXECUTION = 'fdm.dfam.execution.v1'
SAFE_OPERATIONS = ('remove_loose', 'recalculate_normals')
OPS = {
    'analyze': (('source-mesh',), ('geometry-report',)),
    'plan': (('source-mesh', 'geometry-report'), ('manufacturing-plan',)),
    'manufacture': (('source-mesh', 'geometry-report', 'manufacturing-plan'), ('manufactured-mesh', 'execution-report')),
    'verify': (('manufactured-mesh', 'manufacturing-plan', 'execution-report'), ('verification-report', 'geometry-report')),
    'plan_v2': (('source-mesh', 'geometry-report'), ('manufacturing-plan',)),
    'manufacture_v2': (('source-mesh', 'geometry-report', 'manufacturing-plan'),
                       ('manufactured-mesh', 'execution-report')),
    'verify_v2': (('manufactured-mesh', 'geometry-report', 'manufacturing-plan', 'execution-report'),
                  ('verification-report', 'geometry-report')),
}


def file_sha(path):
    digest = sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def check_policy(value):
    if value is None:
        value = {}
    if not isinstance(value, dict) or set(value) - {'max_components', 'require_closed', 'max_degenerate_faces', 'manufacturability'}:
        raise ValueError('Invalid DFAM policy')
    result = {'max_components': 1, 'require_closed': True, 'max_degenerate_faces': 0}
    result.update(value)
    if result['max_components'] is not None and (
            type(result['max_components']) is not int or result['max_components'] < 1):
        raise ValueError('max_components must be a positive integer or null')
    if type(result['require_closed']) is not bool:
        raise ValueError('require_closed must be boolean')
    if type(result['max_degenerate_faces']) is not int or result['max_degenerate_faces'] < 0:
        raise ValueError('max_degenerate_faces must be a nonnegative integer')
    if 'manufacturability' in value:
        result['manufacturability'] = profile_config(value['manufacturability'])
    return result


def validate_options(options):
    operation = options.get('operation')
    if operation not in OPS:
        raise ValueError('DFAM operation must be analyze, plan, manufacture or verify')
    if 'timeout' in options:
        from ..adapters.base import timeout_seconds
        timeout_seconds(options)
    needed_inputs, needed_outputs = OPS[operation]
    inputs = options.get('inputs', [])
    outputs = options.get('outputs', [])
    if (not isinstance(inputs, list) or not isinstance(outputs, list)
            or {x.get('role') for x in inputs if isinstance(x, dict)} != set(needed_inputs)
            or {x.get('role') for x in outputs if isinstance(x, dict)} != set(needed_outputs)):
        raise ValueError(operation + ': DFAM input/output roles must match operation contract')
    expected = {
        'geometry-report': '.json', 'manufacturing-plan': '.json',
        'execution-report': '.json', 'verification-report': '.json',
        'manufactured-mesh': '.glb',
    }
    for x in outputs:
        if Path(x['path']).suffix.lower() != expected[x['role']]:
            raise ValueError('DFAM output extension mismatch for ' + x['role'])
    check_policy(options.get('policy'))
    if operation == 'plan_v2':
        from .plan_v2 import options_config
        options_config(options.get('operator_policy'))
    if 'manufacturability' in options:
        if operation not in ('analyze', 'verify', 'verify_v2'):
            raise ValueError('Manufacturability profile belongs to analyze or verify')
        profile_config(options['manufacturability'])


def assess(report, policy):
    if report.get('schema') != ANALYSIS:
        raise ValueError('Unsupported DFAM analysis schema')
    summary = report.get('summary')
    required = ('objects', 'vertices', 'faces', 'components', 'non_manifold_edges',
                'boundary_edges', 'degenerate_faces')
    if (not isinstance(summary, dict) or
            any(type(summary.get(key)) is not int or summary[key] < 0 for key in required)):
        raise ValueError('Invalid DFAM geometry metrics')
    if summary['objects'] == 0 or summary['faces'] == 0:
        raise ValueError('DFAM analysis contains no mesh geometry')
    failures = []
    if policy['max_components'] is not None and summary['components'] > policy['max_components']:
        failures.append('too_many_components')
    if policy['require_closed'] and summary['non_manifold_edges'] > 0:
        failures.append('non_manifold_edges')
    if summary['degenerate_faces'] > policy['max_degenerate_faces']:
        failures.append('degenerate_faces')
    return failures


def make_plan(report, source_sha, analysis_sha, policy):
    from . import __version__
    policy = check_policy(policy)
    if report.get('source_sha256') != source_sha:
        raise ValueError('Analysis source hash differs from source GLB')
    issues = assess(report, policy)
    risks = inspect_risks(report, policy.get('manufacturability'))
    blockers = issues + [risk['kind'] for risk in risks]
    return {
        'schema': PLAN, 'version': __version__,
        'source_sha256': source_sha, 'analysis_sha256': analysis_sha,
        'decision': 'manual_required' if blockers else 'automatic_conservative',
        'operations': [] if blockers else list(SAFE_OPERATIONS),
        'policy': policy, 'blockers': blockers, 'manufacturing_risks': risks,
        'limitations': ['No automatic part segmentation or semantic rebuilding',
                        'Scale/unit calibration not verified',
                        'Wall thickness, supports and texture fidelity not verified',
                        'Must pass human and slicer review before printing'],
    }


def validate_plan(plan, source_sha):
    if (not isinstance(plan, dict) or plan.get('schema') != PLAN
            or plan.get('source_sha256') != source_sha
            or plan.get('decision') not in ('manual_required', 'automatic_conservative')
            or not isinstance(plan.get('operations'), list)
            or any(op not in SAFE_OPERATIONS for op in plan['operations'])
            or len(set(plan['operations'])) != len(plan['operations'])):
        raise ValueError('Invalid, stale, or unsupported manufacturing plan')
    policy = check_policy(plan.get('policy'))
    if (plan.get('blockers') and plan['decision'] != 'manual_required'):
        raise ValueError('Manufacturing plan cannot ignore recorded blockers')
    if (plan['decision'] == 'manual_required' and plan['operations']
            or plan['decision'] == 'automatic_conservative'
            and tuple(plan['operations']) != SAFE_OPERATIONS):
        raise ValueError('Manufacturing plan operation/decision mismatch')
    if not isinstance(plan.get('analysis_sha256'), str) or len(plan['analysis_sha256']) != 64:
        raise ValueError('Manufacturing plan lacks analysis provenance')
    return policy


def make_verification(scan, model_sha, plan_sha, plan):
    if scan.get('source_sha256') != model_sha:
        raise ValueError('Verification scan does not match manufactured model')
    policy = validate_plan(plan, plan['source_sha256'])
    issues = assess(scan, policy)
    risks = inspect_risks(scan, policy.get('manufacturability'))
    return {
        'schema': VERIFICATION, 'topology_ok': not issues, 'issues': issues,
        'manufacturing_screening_ok': not issues and not risks,
        'manufacturing_risks': risks,
        'manufactured_sha256': model_sha, 'plan_sha256': plan_sha,
        'summary': scan['summary'],
        'printability_verified': False,
        'checks': {'topology': 'checked', 'dimensions_mm': 'not_checked',
                   'wall_thickness': 'not_checked', 'self_intersection': 'not_checked',
                   'overhangs': 'not_checked', 'color_fidelity': 'not_checked',
                   'slice': 'not_checked',
                   'component_role': 'not_checked',
                   'support_accessibility': 'not_checked'},
    }
