"""Read and independently audit bounded G-code from a sliced 3MF archive.

These measurements come from actual embedded G-code, not an LLM estimate.
They do NOT prove support removal, exact material use, or physical printability.
"""
import hashlib
import re
import zipfile

from ..core.artifact import sha
from ..validators.structure import check_file

SCHEMA = 'fdm.slice.audit.v1'
MAX_GCODE_BYTES = 256 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 256
GCODE = re.compile(r'^(G0?[0123])\s+', re.I)
E_VALUE = re.compile(r'(?:^|\s)E([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?=\s|$)', re.I)
Z_VALUE = re.compile(r'(?:^|\s)Z([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?=\s|$)', re.I)
TOOL = re.compile(r'^T(\d+)(?:\s|$)', re.I)
LAYER = re.compile(r'^;(?:LAYER_CHANGE|LAYER:|LAYER\s+\d+)', re.I)


def audit_3mf(path, expected_parts_sha, max_tool=15, min_layer_count=2):
    if type(max_tool) is not int or not 0 <= max_tool <= 31:
        raise ValueError('max_tool must be 0..31')
    if type(min_layer_count) is not int or not 1 <= min_layer_count <= 100:
        raise ValueError('min_layer_count must be 1..100')
    result = check_file(path, sliced=True)
    if not result['ok']:
        raise ValueError('Sliced 3MF structure invalid: ' + result['detail'])
    files = []
    total_moves = 0
    total_extrusion_commands = 0
    tools = set()
    comments_support = False
    layers = set()
    layer_markers = 0
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) > MAX_ARCHIVE_MEMBERS:
            raise ValueError('Sliced 3MF contains too many entries')
        for member in members:
            if not member.filename.lower().endswith('.gcode'):
                continue
            if member.file_size > MAX_GCODE_BYTES or member.file_size <= 0:
                raise ValueError('Oversized or empty embedded G-code')
            count = 0
            extrusions = 0
            byte_count = 0
            digest = hashlib.sha256()
            with archive.open(member) as stream:
                for raw in stream:
                    byte_count += len(raw)
                    if byte_count > MAX_GCODE_BYTES:
                        raise ValueError('Embedded G-code exceeds size limit')
                    digest.update(raw)
                    line = raw.decode('ascii', errors='replace').strip()
                    if line.startswith(';'):
                        if LAYER.match(line):
                            layer_markers += 1
                        if 'support' in line.lower():
                            comments_support = True
                        continue
                    code = line.partition(';')[0].strip()
                    tool = TOOL.match(code)
                    if tool:
                        value = int(tool.group(1))
                        if value > max_tool:
                            raise ValueError('Tool ID exceeds configured maximum')
                        tools.add(value)
                    motion = GCODE.match(code)
                    if not motion:
                        continue
                    count += 1
                    z = Z_VALUE.search(code)
                    if z:
                        layers.add(round(float(z.group(1)), 3))
                    if motion.group(1).upper().lstrip('G') in ('1', '2', '3') and E_VALUE.search(code):
                        extrusions += 1
            total_moves += count
            total_extrusion_commands += extrusions
            files.append({
                'member': member.filename, 'bytes': byte_count,
                'sha256': digest.hexdigest(), 'motion_commands': count,
                'extrusion_parameter_commands': extrusions,
            })
    layer_count = max(layer_markers, len(layers))
    basic_ok = bool(files and total_extrusion_commands > 0 and
                    layer_count >= min_layer_count)
    return {
        'schema': SCHEMA,
        'sliced_sha256': sha(path), 'parts_manifest_sha256': expected_parts_sha,
        'gcode_files': files,
        'motion_commands': total_moves,
        'extrusion_parameter_commands': total_extrusion_commands,
        'layer_marker_count': layer_markers,
        'distinct_z_commands': len(layers),
        'inferred_layer_count': layer_count,
        'tool_ids_in_T_commands': sorted(tools),
        'comment_mentions_support': comments_support,
        'basic_toolpath_ok': basic_ok,
        'printability_verified': False, 'human_review_required': True,
        'unsupported_checks': [
            'actual support removability', 'material-tool equivalence',
            'overhang stability', 'wall thickness validation',
            'Bambu M620/AMS mapping', 'measured material usage',
        ]
    }
