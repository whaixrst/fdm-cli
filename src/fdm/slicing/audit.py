"""Audit the *current* sliced 3MF and each plate's actual deposited layers.

An audit is deterministic evidence, not a printability certificate. Crucially
a Z-hop, layer marker, retract or a different plate cannot create a valid layer.
"""
import zipfile

from .motion import MAX_GCODE_BYTES, scan_plate, supports_bambu_controls
from ..core.artifact import sha
from ..validators.structure import check_file

SCHEMA = 'fdm.slice.audit.v2'
MAX_ARCHIVE_MEMBERS = 256


def audit_3mf(path, expected_parts_sha, max_tool=15, min_layer_count=2):
    if type(max_tool) is not int or not 0 <= max_tool <= 31:
        raise ValueError('max_tool must be 0..31')
    if type(min_layer_count) is not int or not 1 <= min_layer_count <= 100:
        raise ValueError('min_layer_count must be 1..100')
    # Parse each plate once below, preserving negative diagnostic reports
    # for retract-only jobs even though structural validation rejects them.
    result = check_file(path)
    if not result['ok']:
        raise ValueError('Sliced 3MF structure invalid: ' + result['detail'])
    files = []
    tools = set()
    support_comment = False
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) > MAX_ARCHIVE_MEMBERS:
            raise ValueError('Sliced 3MF contains too many entries')
        bambu_profile = supports_bambu_controls(archive)
        for member in members:
            if not member.filename.lower().endswith('.gcode'):
                continue
            if member.file_size > MAX_GCODE_BYTES or member.file_size <= 0:
                raise ValueError('Oversized or empty embedded G-code')
            with archive.open(member) as stream:
                metrics, e_commands = scan_plate(stream, MAX_GCODE_BYTES, max_tool, bambu_profile)
            if not e_commands:
                raise ValueError('G-code contains no extrusion motion: ' + member.filename)
            files.append({'member': member.filename, **metrics})
            tools.update(metrics['tool_ids_in_T_commands'])
            support_comment |= metrics['comment_mentions_support']
    if not files:
        raise ValueError("no embedded G-code")
    # A two-plate project with one layer on *each* plate is not a two-layer print.
    basic_ok = bool(files) and all(
        part['printing_layers'] >= min_layer_count and
        part['positive_extrusion_moves'] > 0 for part in files)
    return {
        'schema': SCHEMA,
        'sliced_sha256': sha(path),
        'parts_manifest_sha256': expected_parts_sha,
        'audit_policy': {'max_tool': max_tool, 'min_layer_count': min_layer_count},
        'gcode_files': files,
        'motion_commands': sum(x['motion_commands'] for x in files),
        'extrusion_parameter_commands': sum(x['positive_extrusion_moves'] for x in files),
        'layer_marker_count': sum(x['layer_marker_count'] for x in files),
        # Minimum per-plate count is the conservative project-level metric.
        'inferred_layer_count': min((x['printing_layers'] for x in files), default=0),
        'tool_ids_in_T_commands': sorted(tools),
        'comment_mentions_support': support_comment,
        'basic_toolpath_ok': basic_ok,
        'printability_verified': False,
        'human_review_required': True,
        'unsupported_checks': [
            'actual support removability', 'material-tool equivalence',
            'overhang stability', 'wall thickness validation',
            'Bambu M620/AMS mapping', 'measured material usage',
        ],
    }
