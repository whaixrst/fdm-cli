"""Audit the *current* sliced 3MF and each plate's actual deposited layers.

An audit is deterministic evidence, not a printability certificate. Crucially
a Z-hop, layer marker, retract or a different plate cannot create a valid layer.
"""
import hashlib
import math
import re
import zipfile

from ..core.artifact import sha
from ..validators.structure import check_file

SCHEMA = 'fdm.slice.audit.v2'
MAX_GCODE_BYTES = 256 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 256
# G01 / G00 are valid G-code spellings; do not treat G010 as G1.
MOTION = re.compile(r'^G0*([0123])(?=\s|$)', re.I)
TOOL = re.compile(r'^T(\d+)(?=\s|$)', re.I)
PARAM = re.compile(r'(?:^|\s)([XYZE])([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?=\s|$)', re.I)
LAYER = re.compile(r'^;(?:LAYER_CHANGE|LAYER:|LAYER\s+\d+)', re.I)


def _params(code):
    values = {}
    for key, raw in PARAM.findall(code):
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError('Nonfinite G-code motion coordinate')
        values[key.upper()] = value
    return values


def _plate(stream, max_bytes, max_tool):
    """Track G0/G1/G2/G3, M82/M83, G90/G91 and G92 per plate.

    Only positive E delta coupled with XY movement at a known Z is extrusion.
    A standalone E advance (prime/retraction) does not count as deposited
    material. This remains a conservative G-code proxy, not nozzle physics.
    """
    xy_absolute = True
    e_absolute = True
    z_position = None
    last_xy = {'X': None, 'Y': None}
    tool = 0
    extrusion_positions = {0: 0.0}
    tools = set()
    deposited = set()
    comment_layers = 0
    bytes_read = 0
    moves = 0
    positive_moves = 0
    support_comment = False
    digest = hashlib.sha256()
    for raw in stream:
        bytes_read += len(raw)
        if bytes_read > max_bytes:
            raise ValueError('Embedded G-code exceeds size limit')
        digest.update(raw)
        line = raw.decode('ascii', errors='replace').strip()
        if line.startswith(';'):
            comment_layers += bool(LAYER.match(line))
            support_comment |= 'support' in line.lower()
            continue
        code = line.partition(';')[0].strip()
        upper = code.upper()
        if upper in ('G90', 'G090'):
            xy_absolute = True
            continue
        if upper in ('G91', 'G091'):
            xy_absolute = False
            continue
        if upper == 'M82':
            e_absolute = True
            continue
        if upper == 'M83':
            e_absolute = False
            continue
        selection = TOOL.match(upper)
        if selection:
            tool = int(selection.group(1))
            if tool > max_tool:
                raise ValueError('Tool ID exceeds configured maximum')
            tools.add(tool)
            extrusion_positions.setdefault(tool, 0.0)
            continue
        if upper.startswith('G92 '):
            params = _params(code)
            if 'E' in params:
                extrusion_positions[tool] = params['E']
            if 'Z' in params:
                z_position = params['Z']
            for axis in ('X', 'Y'):
                if axis in params:
                    last_xy[axis] = params[axis]
            continue
        motion = MOTION.match(upper)
        if not motion:
            continue
        moves += 1
        params = _params(code)
        if 'Z' in params:
            if xy_absolute:
                z_position = params['Z']
            elif z_position is not None:
                z_position += params['Z']
        moved_xy = False
        for axis in ('X', 'Y'):
            if axis not in params:
                continue
            val = params[axis]
            current = last_xy[axis]
            if current is None:
                # The first commanded XY position may already constitute
                # a depositing move; the E delta remains mandatory.
                moved_xy = True
                last_xy[axis] = val
            else:
                newval = val if xy_absolute else current + val
                moved_xy |= abs(newval - current) > 1e-7
                last_xy[axis] = newval
        positive_e = False
        if 'E' in params:
            previous = extrusion_positions[tool]
            newval = params['E'] if e_absolute else previous + params['E']
            positive_e = newval - previous > 1e-7
            extrusion_positions[tool] = newval
        if motion.group(1) in ('1', '2', '3') and moved_xy and positive_e:
            positive_moves += 1
            if z_position is not None:
                deposited.add(round(z_position, 3))
    return {
        'bytes': bytes_read, 'sha256': digest.hexdigest(),
        'motion_commands': moves,
        'extrusion_parameter_commands': positive_moves,
        'positive_extrusion_moves': positive_moves,
        'printing_layers': len(deposited),
        'printing_z_mm': sorted(deposited),
        'layer_marker_count': comment_layers,
        'tool_ids_in_T_commands': sorted(tools),
        'comment_mentions_support': support_comment,
    }


def audit_3mf(path, expected_parts_sha, max_tool=15, min_layer_count=2):
    if type(max_tool) is not int or not 0 <= max_tool <= 31:
        raise ValueError('max_tool must be 0..31')
    if type(min_layer_count) is not int or not 1 <= min_layer_count <= 100:
        raise ValueError('min_layer_count must be 1..100')
    result = check_file(path, sliced=True)
    if not result['ok']:
        raise ValueError('Sliced 3MF structure invalid: ' + result['detail'])
    files = []
    tools = set()
    support_comment = False
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) > MAX_ARCHIVE_MEMBERS:
            raise ValueError('Sliced 3MF contains too many entries')
        for member in members:
            if not member.filename.lower().endswith('.gcode'):
                continue
            if member.file_size > MAX_GCODE_BYTES or member.file_size <= 0:
                raise ValueError('Oversized or empty embedded G-code')
            with archive.open(member) as stream:
                metrics = _plate(stream, MAX_GCODE_BYTES, max_tool)
            files.append({'member': member.filename, **metrics})
            tools.update(metrics['tool_ids_in_T_commands'])
            support_comment |= metrics['comment_mentions_support']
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
