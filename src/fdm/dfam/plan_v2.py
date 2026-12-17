"""Versioned, deliberately bounded geometry-operation plans.

Standalone pure-Python module, also imported by Blender --python. The default
is conservative. Geometry changes require explicit opt-in in the stage config.
No Python code, arbitrary Blender modifiers, or face deletion is accepted.
"""
import math

PLAN_V2 = 'fdm.dfam.plan.v2'
EXECUTION_V2 = 'fdm.dfam.execution.v2'
VERIFICATION_V2 = 'fdm.dfam.verification.v2'
KINDS = frozenset(('solidify_open_sheet', 'split_disconnected'))


def options_config(options):
    if options is None:
        options = {}
    if not isinstance(options, dict) or set(options) - {
        'allow_solidify_open_sheet', 'allow_split_disconnected',
        'acknowledge_multibody', 'wall_thickness_mm', 'allow_no_change'}:
        raise ValueError('Unsupported DFAM operator policy')
    result = {
        'allow_solidify_open_sheet': False,
        'allow_split_disconnected': False,
        'acknowledge_multibody': False,
        'allow_no_change': False,
        'wall_thickness_mm': 1.2,
    }
    result.update(options)
    for key in ('allow_solidify_open_sheet', 'allow_split_disconnected',
                'acknowledge_multibody', 'allow_no_change'):
        if type(result[key]) is not bool:
            raise ValueError(key + ' must be boolean')
    thickness = result['wall_thickness_mm']
    if (type(thickness) not in (int, float) or not math.isfinite(thickness)
            or not 0 < thickness <= 20):
        raise ValueError('wall_thickness_mm must be finite and within (0, 20]')
    if result['allow_split_disconnected'] and not result['acknowledge_multibody']:
        raise ValueError('split_disconnected requires acknowledge_multibody')
    return result


def _sha(value):
    return (isinstance(value, str) and len(value) == 64
            and all(ch in '0123456789abcdef' for ch in value))


def validate_plan_v2(plan, source_sha, analysis_sha=None):
    if (not isinstance(plan, dict) or plan.get('schema') != PLAN_V2
            or plan.get('source_sha256') != source_sha
            or not _sha(plan.get('analysis_sha256'))):
        raise ValueError('Untrusted, stale, or unsupported DFAM manufacturing plan v2')
    if analysis_sha is not None and plan['analysis_sha256'] != analysis_sha:
        raise ValueError('Manufacturing plan analysis hash mismatch')
    if plan.get('decision') not in ('execute_reviewed', 'manual_required', 'no_change'):
        raise ValueError('Invalid DFAM manufacturing decision')
    if not isinstance(plan.get('operations'), list) or len(plan['operations']) > 8:
        raise ValueError('Invalid manufacturing operation count')
    if (plan['decision'] != 'execute_reviewed' and plan['operations'] or
            plan['decision'] == 'execute_reviewed' and not plan['operations']):
        raise ValueError('Manufacturing decision/operation mismatch')
    if not isinstance(plan.get('blockers'), list):
        raise ValueError('Manufacturing blockers must be a list')
    if plan['decision'] != 'manual_required' and plan['blockers']:
        raise ValueError('Cannot execute with unresolved blockers')
    if plan['decision'] == 'no_change' and not isinstance(plan.get('manufacturability'), dict):
        raise ValueError('Unchanged geometry requires a manufacturing profile')
    seen = set()
    for op in plan['operations']:
        if not isinstance(op, dict) or set(op) != {
            'id', 'kind', 'target', 'parameters', 'preconditions', 'preserve', 'expected'}:
            raise ValueError('Manufacturing operation contract invalid')
        if (not isinstance(op['id'], str) or op['id'] in seen or
                op['kind'] not in KINDS):
            raise ValueError('Unknown or duplicate manufacturing operation')
        seen.add(op['id'])
        target = op['target']
        before = op['preconditions']
        if (not isinstance(target, dict) or set(target) != {'object'}
                or not isinstance(target['object'], str) or not target['object']
                or not isinstance(before, dict) or set(before) != {
                    'faces', 'components', 'boundary_edges', 'non_manifold_edges'}
                or any(type(v) is not int or v < 0 for v in before.values())):
            raise ValueError('Manufacturing target/preconditions invalid')
        if (op['preserve'] != ['materials', 'uv', 'source']
                or not isinstance(op['expected'], dict)):
            raise ValueError('Manufacturing preservation contract invalid')
        if op['kind'] == 'solidify_open_sheet':
            if set(op['parameters']) != {'thickness_mm', 'source_units_to_mm'}:
                raise ValueError('Solidify parameters invalid')
            for key in ('thickness_mm', 'source_units_to_mm'):
                val = op['parameters'][key]
                if type(val) not in (int, float) or not math.isfinite(val) or val <= 0:
                    raise ValueError('Solidify parameters must be finite and positive')
            if (before['components'] != 1 or before['faces'] < 2
                    or before['boundary_edges'] <= 0
                    or before['non_manifold_edges'] != before['boundary_edges']
                    or op['expected'] != {'watertight': True}):
                raise ValueError('Solidify requires a single open manifold sheet')
        elif op['kind'] == 'split_disconnected':
            if (op['parameters'] != {} or before['components'] < 2
                    or op['expected'] != {'separate_objects': before['components']}):
                raise ValueError('Split requires at least two disconnected shells')
    return plan


def unchanged_blockers(scan, profile):
    """A conservative single-shell screen, not a printability certificate."""
    # Used by the orchestrator, not by the standalone Blender worker.
    from .contracts import ANALYSIS
    from .manufacturability import inspect_risks, profile_config

    if (scan.get('schema') != ANALYSIS or not isinstance(profile, dict)
            or profile_config(profile) != profile):
        return ['profile_or_metrics_missing']
    summary = scan.get('summary', {})
    measurement = scan.get('manufacturability', {})
    rows = scan.get('objects', [])
    shells = measurement.get('components', [])
    if (not all(type(summary.get(k)) is int and summary[k] == n for k, n in (
            ('objects', 1), ('components', 1), ('boundary_edges', 0),
            ('non_manifold_edges', 0), ('degenerate_faces', 0)))
            or type(summary.get('faces')) is not int or summary['faces'] < 4
            or len(rows) != 1 or len(shells) != 1
            or measurement.get('total_components') != 1
            or measurement.get('components_truncated') is not False):
        return ['unsupported_unchanged_topology']
    if any(row.get('faces') != summary['faces'] or row.get('boundary_edges') != 0
           or row.get('non_manifold_edges') != 0 for row in (rows[0], shells[0])):
        return ['inconsistent_unchanged_topology']
    scale = measurement.get('source_units_to_mm')
    area = measurement.get('overhang', {}).get('sampled_area_source_units2')
    wall = measurement.get('wall_samples', {})
    if (any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in (scale, area))
            or type(wall.get('samples')) is not int
            or not min(8, summary['faces']) <= wall['samples'] <= min(summary['faces'], profile['sample_faces'])
            or type(wall.get('opposing_hits')) is not int or wall['opposing_hits'] * 2 < wall['samples']
            or wall.get('min_opposing_surface_mm') is None):
        return ['incomplete_unchanged_measurements']
    return [risk['kind'] for risk in inspect_risks(scan, profile)]


def make_plan_v2(scan, source_sha, analysis_sha, policy, options):
    if scan.get('schema') != 'fdm.dfam.analysis.v1' or scan.get('source_sha256') != source_sha:
        raise ValueError('Analysis cannot be associated with source mesh')
    if not _sha(analysis_sha) or not _sha(source_sha):
        raise ValueError('Analysis/source digest invalid')
    cfg = options_config(options)
    metrics = scan.get('summary', {})
    objs = scan.get('objects', [])
    manufacturability = scan.get('manufacturability', {})
    profile = manufacturability.get('profile')
    shape = manufacturability.get('components', [])
    ops = []
    blockers = []
    reason = 'No narrowly admissible automatic operator'
    # Only whole-object edits are admitted. Local face edits need verified,
    # stable face IDs and proper UV/color re-projection, which is not v0.8.
    if (not isinstance(objs, list) or len(objs) != 1 or
            not isinstance(shape, list) or not shape or
            manufacturability.get('components_truncated') or
            not isinstance(profile, dict)):
        blockers.append('unsupported_or_unmeasured_source')
    elif (type(metrics.get('degenerate_faces')) is not int or
          metrics['degenerate_faces'] > 0):
        blockers.append('degenerate_geometry')
    else:
        obj = objs[0]
        if not all(type(obj.get(k)) is int for k in (
                'faces', 'components', 'boundary_edges', 'non_manifold_edges')):
            raise ValueError('Incomplete per-object geometry metrics')
        before = {k: obj[k] for k in (
            'faces', 'components', 'boundary_edges', 'non_manifold_edges')}
        target = {'object': obj['object']}
        preserve = ['materials', 'uv', 'source']
        if (cfg['allow_solidify_open_sheet'] and before['faces'] >= 2
                and before['components'] == 1 and before['boundary_edges'] > 0
                and before['non_manifold_edges'] == before['boundary_edges']
                and len(shape) == 1 and
                min(shape[0]['dimensions_mm']) <= profile['min_feature_mm']
                and manufacturability.get('overhang', {}).get('area_ratio', 1.0)
                    <= profile['max_downward_area_ratio']):
            scale = manufacturability.get('source_units_to_mm')
            if type(scale) not in (int, float) or not math.isfinite(scale) or scale <= 0:
                blockers.append('invalid_source_scale')
            else:
                ops.append({
                    'id': 'op-001', 'kind': 'solidify_open_sheet',
                    'target': target,
                    'parameters': {'thickness_mm': cfg['wall_thickness_mm'],
                                   'source_units_to_mm': scale},
                    'preconditions': before, 'preserve': preserve,
                    'expected': {'watertight': True},
                })
                reason = 'Opted-in, isolated open thin sheet; Blender will fail closed'
        elif (cfg['allow_split_disconnected'] and cfg['acknowledge_multibody']
              and before['components'] >= 2 and before['boundary_edges'] == 0
              and before['non_manifold_edges'] == 0 and
              len(shape) == before['components']):
            ops.append({
                'id': 'op-001', 'kind': 'split_disconnected', 'target': target,
                'parameters': {}, 'preconditions': before,
                'preserve': preserve,
                'expected': {'separate_objects': before['components']},
            })
            reason = 'User acknowledged independent closed shells as intended parts'
        else:
            blockers.append('no_safe_geometry_operator')
    decision = 'execute_reviewed' if ops else 'manual_required'
    if cfg['allow_no_change'] and blockers == ['no_safe_geometry_operator']:
        from .contracts import check_policy
        pin = check_policy(policy).get('manufacturability', profile)
        blockers = unchanged_blockers(scan, pin)
        if not blockers:
            decision = 'no_change'
            reason = 'Single closed mesh passed the configured screen; preserve source bytes and rescan'
        else:
            reason = 'Unchanged geometry did not pass the conservative manufacturing screen'
    if ops and blockers:
        raise ValueError('Inconsistent operator selection')
    value = {
        'schema': PLAN_V2,
        'source_sha256': source_sha, 'analysis_sha256': analysis_sha,
        'decision': decision,
        'operations': ops, 'blockers': blockers,
        'review_required': True, 'reason': reason,
        'manufacturability': profile,
        'limitations': [
            'Only entire single-object sheets / closed multi-shell meshes',
            'No arbitrary local-face selection or semantic part reconstruction',
            'Texture and color fidelity require independent visual review',
            'Slicer review and physical print not certified',
        ],
    }
    return validate_plan_v2(value, source_sha, analysis_sha)


def verify_v2(before, after, execution, plan, model_sha, plan_sha):
    validate_plan_v2(plan, plan['source_sha256'])
    if (before.get('source_sha256') != plan['source_sha256'] or
            after.get('source_sha256') != model_sha or
            execution.get('schema') != EXECUTION_V2 or
            execution.get('output_sha256') != model_sha or
            execution.get('plan_sha256') != plan_sha):
        raise ValueError('Manufactured geometry provenance mismatch')
    prior = before.get('summary', {})
    current = after.get('summary', {})
    issues = []
    unchanged = plan['decision'] == 'no_change'
    if unchanged:
        if (execution.get('decision') != 'no_change' or execution.get('source_sha256') != model_sha
                or model_sha != plan['source_sha256']):
            issues.append('unchanged_source_bytes_not_preserved')
        for label, scan in (('before', before), ('after', after)):
            issues.extend(label + ':' + issue for issue in unchanged_blockers(scan, plan['manufacturability']))
    elif plan['decision'] != 'execute_reviewed':
        issues.append('manufacturing_plan_not_executable')
    if current.get('faces', 0) <= 0:
        issues.append('missing_mesh_faces')
    for op in plan['operations']:
        kind = op['kind']
        if kind == 'solidify_open_sheet':
            if (current.get('non_manifold_edges', 1) != 0 or
                    current.get('faces', 0) <= prior.get('faces', 0)):
                issues.append('solidify_not_watertight_or_not_effective')
            # Validate an actual millimeter-scale change, not just face count.
            parts = after.get('manufacturability', {}).get('components', [])
            dims = parts[0].get('dimensions_mm') if len(parts) == 1 else None
            required = op['parameters']['thickness_mm']
            if (not isinstance(dims, list) or len(dims) != 3 or
                    any(type(v) not in (int, float) or not math.isfinite(v)
                        for v in dims) or
                    min(dims) + 1e-4 < required * 0.90):
                issues.append('solidify_thickness_target_not_verified')
        elif kind == 'split_disconnected':
            expected_count = op['expected']['separate_objects']
            if (current.get('objects') != expected_count
                    or current.get('faces') != prior.get('faces')
                    or current.get('components') != prior.get('components')):
                issues.append('split_did_not_preserve_faces_and_components')
            # Counts alone are insufficient. Every exported mesh must still
            # be an independent, closed and non-degenerate printable shell.
            objects = after.get('objects')
            if (not isinstance(objects, list) or len(objects) != expected_count
                    or any(not isinstance(row, dict) or row.get('faces', 0) <= 0
                           or row.get('components') != 1
                           or row.get('boundary_edges') != 0
                           or row.get('non_manifold_edges') != 0
                           for row in objects)
                    or current.get('boundary_edges') != 0
                    or current.get('non_manifold_edges') != 0
                    or current.get('degenerate_faces') != 0):
                issues.append('split_parts_not_closed_or_degenerate')
    if not execution.get('material_slots_preserved', False):
        issues.append('material_slots_not_preserved')
    if not execution.get('uv_layers_preserved', False):
        issues.append('uv_layers_not_preserved')
    if execution.get('operations_applied') != [op['kind'] for op in plan['operations']]:
        issues.append('operation_trace_mismatch')
    return {
        'schema': VERIFICATION_V2,
        'decision': plan['decision'],
        'operation_effective': not unchanged and not issues,
        'ready_for_parts': not issues,
        'source_preserved_unchanged': unchanged and not issues,
        'issues': issues, 'source_sha256': plan['source_sha256'],
        'manufactured_sha256': model_sha,
        'plan_sha256': plan_sha,
        'before': prior, 'after': current,
        'printability_verified': False,
        'visual_similarity_verified': False,
        'checks': {
            'geometry_operator': 'not_needed' if unchanged else 'checked',
            'topology': 'checked',
            'materials_and_uv_counts': 'checked',
            'appearance_and_semantic_colors': 'not_checked',
            'slicer_and_supports': 'not_checked',
        },
    }
