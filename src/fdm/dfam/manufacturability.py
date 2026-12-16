"""General FDM manufacturability heuristics, deliberately independent of model subject.

No detector here certifies printability. Small feature detection uses shell
bounding boxes (not true wall thickness); sampled opposing-surface distances
are estimates (not exact wall-thickness minima).
"""
import math


DEFAULT_PROFILE = {
    'target_max_dimension_mm': 100.0,
    'min_feature_mm': 1.0,
    'min_wall_mm': 1.2,
    'max_overhang_angle_deg': 45.0,
    'max_downward_area_ratio': 0.15,
    'sample_faces': 256,
}

STRATEGIES = {
    'multiple_shells': ('classify_components', 'split_parts_or_keep_assembly'),
    'thin_feature_candidate': ('local_thickening', 'reorient_or_split', 'local_rebuild'),
    'wall_thickness_candidate': ('local_thickening', 'local_rebuild'),
    'support_risk': ('reorient', 'split_parts', 'add_printable_connection'),
    'incomplete_analysis': ('manual_geometry_inspection', 'repeat_analysis'),
}


def profile_config(config):
    """None preserves v0.6 legacy behavior; an explicit profile is fully checked."""
    if config is None:
        return None
    if not isinstance(config, dict) or set(config) - set(DEFAULT_PROFILE):
        raise ValueError('Unknown DFAM manufacturability profile field')
    result = {**DEFAULT_PROFILE, **config}
    for key in ('target_max_dimension_mm', 'min_feature_mm', 'min_wall_mm'):
        val = result[key]
        if type(val) not in (int, float) or not math.isfinite(val) or val <= 0:
            raise ValueError(key + ' must be finite and positive')
    val = result['max_overhang_angle_deg']
    if type(val) not in (int, float) or not math.isfinite(val) or not 0 < val < 90:
        raise ValueError('max_overhang_angle_deg must be between 0 and 90')
    val = result['max_downward_area_ratio']
    if type(val) not in (int, float) or not math.isfinite(val) or not 0 <= val <= 1:
        raise ValueError('max_downward_area_ratio must be within [0, 1]')
    val = result['sample_faces']
    if type(val) is not int or not 8 <= val <= 2048:
        raise ValueError('sample_faces must be an integer in [8, 2048]')
    if result['min_wall_mm'] > result['target_max_dimension_mm']:
        raise ValueError('min_wall_mm exceeds the target dimension')
    return result


def _issue(code, evidence, strategies, *, confidence='screening'):
    return {
        'kind': code, 'evidence': evidence,
        'candidate_strategies': list(strategies),
        'confidence': confidence,
        'status': 'requires_review',
    }


def inspect_risks(scan, profile):
    """Return structured, review-required manufacturing risks from scan evidence.

    The component list is intentionally an unordered set of candidate shells:
    multiple shells may represent an intentional assembly. This code NEVER
    deletes components based on their number or bounds.
    """
    profile = profile_config(profile)
    if profile is None:
        return []
    data = scan.get('manufacturability')
    if not isinstance(data, dict) or data.get('profile') != profile:
        return [_issue('incomplete_analysis', {'reason': 'profile_or_metrics_missing'},
                       STRATEGIES['incomplete_analysis'], confidence='unknown')]
    dims = data.get('dimensions_mm')
    if (not isinstance(dims, list) or len(dims) != 3 or
            any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in dims)
            or max(dims) == 0):
        raise ValueError('Invalid analyzed manufacturing dimensions')
    components = data.get('components')
    if not isinstance(components, list):
        raise ValueError('Missing manufacturing component metrics')
    result = []
    if data.get('components_truncated'):
        result.append(_issue(
            'incomplete_analysis', {'reason': 'component_evidence_truncated'},
            STRATEGIES['incomplete_analysis'], confidence='unknown'))
    if scan['summary']['components'] > 1:
        result.append(_issue(
            'multiple_shells',
            {'count': scan['summary']['components'],
             'note': 'Shell role unknown; may be a deliberate printable assembly'},
            STRATEGIES['multiple_shells'], confidence='high_for_count_only'))
    risk_parts = []
    for shell in components:
        if (not isinstance(shell, dict) or not isinstance(shell.get('object'), str)
                or not isinstance(shell.get('component'), int)
                or not isinstance(shell.get('dimensions_mm'), list)
                or len(shell['dimensions_mm']) != 3
                or any(type(x) not in (int, float) or not math.isfinite(x) or x < 0
                       for x in shell['dimensions_mm'])):
            raise ValueError('Invalid component manufacturing evidence')
        if min(shell['dimensions_mm']) < profile['min_feature_mm']:
            risk_parts.append({'object': shell['object'],
                               'component': shell['component'],
                               'min_bbox_dimension_mm': round(min(shell['dimensions_mm']), 4)})
    if risk_parts:
        result.append(_issue(
            'thin_feature_candidate',
            {'count': len(risk_parts), 'components': risk_parts[:40],
             'method': 'oriented-world-axis component bounding box, not wall thickness'},
            STRATEGIES['thin_feature_candidate']))
    overhang = data.get('overhang')
    if not isinstance(overhang, dict) or type(overhang.get('area_ratio')) not in (float, int):
        result.append(_issue(
            'incomplete_analysis', {'reason': 'overhang_evidence_missing'},
            STRATEGIES['incomplete_analysis'], confidence='unknown'))
    elif (not math.isfinite(overhang['area_ratio']) or
          not 0 <= overhang['area_ratio'] <= 1):
        raise ValueError('Invalid estimated overhang area ratio')
    elif overhang['area_ratio'] > profile['max_downward_area_ratio']:
        result.append(_issue(
            'support_risk', {'downward_area_ratio': overhang['area_ratio'],
                             'maximum_ratio': profile['max_downward_area_ratio'],
                             'orientation': '+Z',
                             'note': 'downward-facing area proxy; support contact not simulated'},
            STRATEGIES['support_risk']))
    wall = data.get('wall_samples')
    if not isinstance(wall, dict) or type(wall.get('samples')) is not int:
        result.append(_issue(
            'incomplete_analysis', {'reason': 'sampled_thickness_evidence_missing'},
            STRATEGIES['incomplete_analysis'], confidence='unknown'))
    elif (wall['samples'] < 0 or type(wall.get('opposing_hits')) is not int or
          not 0 <= wall['opposing_hits'] <= wall['samples']):
        raise ValueError('Invalid sampled thickness counts')
    elif (wall.get('min_opposing_surface_mm') is not None and (
            type(wall['min_opposing_surface_mm']) not in (float, int)
            or not math.isfinite(wall['min_opposing_surface_mm'])
            or wall['min_opposing_surface_mm'] <= 0)):
        raise ValueError('Invalid sampled opposing-surface distance')
    elif (wall.get('min_opposing_surface_mm') is not None and
          wall['min_opposing_surface_mm'] < profile['min_wall_mm']):
        result.append(_issue(
            'wall_thickness_candidate',
            {'min_opposing_surface_mm': wall['min_opposing_surface_mm'],
             'minimum_required_mm': profile['min_wall_mm'],
             'sample_count': wall['samples'],
             'method': 'partial, approximate opposing-surface ray sampling'},
            STRATEGIES['wall_thickness_candidate']))
    # A scan with no opposing hits cannot establish even a partial wall proxy.
    if (isinstance(wall, dict) and wall.get('samples', 0) > 0
            and wall.get('opposing_hits') == 0):
        result.append(_issue(
            'incomplete_analysis', {'reason': 'no_opposing_surface_samples'},
            STRATEGIES['incomplete_analysis'], confidence='unknown'))
    # Sampled wall estimates remain incomplete even when no suspicious distance is found.
    return result
