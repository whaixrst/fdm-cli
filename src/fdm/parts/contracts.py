"""P1 material mapping and immutable per-part artifact verification."""
import math
import re
from pathlib import PurePosixPath

from ..core.artifact import safe
from ..validators.structure import check_file

SCHEMA = 'fdm.parts.v1'
FILAMENT_ID = re.compile(r'[a-z0-9][a-z0-9-]{0,62}\Z')


def stage_config(config):
    if not isinstance(config.get('material_map'), dict):
        raise ValueError('parts stage needs explicit material_map')
    if not isinstance(config.get('filaments'), dict):
        raise ValueError('parts stage needs explicit filaments')
    if config.get('require_all_mapped', True) is not True:
        raise ValueError('parts stage must require mapped material roles')
    for name, filament in config['material_map'].items():
        if not isinstance(name, str) or not name or not isinstance(filament, str):
            raise ValueError('Invalid material mapping')
        if not FILAMENT_ID.fullmatch(filament):
            raise ValueError('Material maps to invalid filament ID')
        if filament not in config['filaments']:
            raise ValueError('Material mapping references unknown filament: ' + filament)
    for ident, value in config['filaments'].items():
        if (not isinstance(ident, str) or not FILAMENT_ID.fullmatch(ident) or
                not isinstance(value, dict) or set(value) != {'material', 'color_hex'} or
                value['material'] not in ('PLA', 'PETG', 'TPU') or
                not isinstance(value['color_hex'], str) or
                not re.fullmatch('#[0-9A-Fa-f]{6}', value['color_hex'])):
            raise ValueError('Filament profile must declare material and RGB reference')
    if 'auto_material_assignment' in config:
        validate_auto_assignment(config['auto_material_assignment'], config['material_map'])
    return config


def _number(value, low, high):
    return (type(value) in (int, float) and not isinstance(value, bool)
            and math.isfinite(value)
            and (low is None or value >= low) and (high is None or value <= high))


def validate_auto_assignment(auto, material_map):
    """Validate optional texture-color region splitting for the parts stage."""
    if not isinstance(auto, dict):
        raise ValueError('auto_material_assignment must be an object')
    allowed = {'mode', 'classes', 'rules', 'solidify_wall_mm', 'cleanup_voxel_mm',
               'target_max_dimension_mm', 'sample_points', 'label_smoothing_passes',
               'min_island_faces'}
    if set(auto) - allowed:
        raise ValueError('Unknown auto_material_assignment options: ' +
                         ', '.join(sorted(set(auto) - allowed)))
    if auto.get('mode') != 'texture_color_v1':
        raise ValueError('Unsupported auto_material_assignment mode')
    classes = auto.get('classes')
    if not isinstance(classes, list) or len(classes) < 2:
        raise ValueError('auto_material_assignment needs at least two color classes')
    ids, materials = [], set()
    for row in classes:
        if (not isinstance(row, dict) or set(row) - {'id', 'material', 'note'}
                or not isinstance(row.get('id'), str) or
                not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,31}', row['id']) or
                not isinstance(row.get('material'), str) or
                row['material'] not in material_map):
            raise ValueError('Invalid auto material color class')
        if 'note' in row and (not isinstance(row['note'], str) or len(row['note']) > 200):
            raise ValueError('Invalid auto material class note')
        if row['id'] in ids or row['material'] in materials:
            raise ValueError('Duplicate auto material color class or material')
        ids.append(row['id'])
        materials.add(row['material'])
    rules = auto.get('rules')
    if not isinstance(rules, list) or not rules:
        raise ValueError('auto_material_assignment needs ordered color rules')
    allowed_rule = {'class', 'hue_ranges', 'min_saturation', 'max_saturation',
                    'min_value', 'max_value', 'default', 'note'}
    defaults = 0
    for position, rule in enumerate(rules):
        if (not isinstance(rule, dict) or set(rule) - allowed_rule
                or rule.get('class') not in ids):
            raise ValueError('Invalid auto material color rule')
        if 'note' in rule and (not isinstance(rule['note'], str) or len(rule['note']) > 200):
            raise ValueError('Invalid auto material color rule note')
        if 'default' in rule:
            if rule['default'] is not True or set(rule) - {'class', 'default', 'note'}:
                raise ValueError('Default auto material rule must be the last matcher-free rule')
            defaults += 1
            if position != len(rules) - 1:
                raise ValueError('Default auto material rule must be last')
            continue
        conditions = set(rule) - {'class', 'note'}
        if not conditions:
            raise ValueError('Auto material rule needs a color condition or default')
        if 'hue_ranges' in rule:
            ranges = rule['hue_ranges']
            if (not isinstance(ranges, list) or not ranges or
                    any(not isinstance(pair, (list, tuple)) or len(pair) != 2 or
                        not _number(pair[0], 0, 360) or not _number(pair[1], 0, 360) or
                        not pair[0] < pair[1] for pair in ranges)):
                raise ValueError('Invalid auto material hue_ranges')
        for key in ('min_saturation', 'max_saturation', 'min_value', 'max_value'):
            if key in rule and not _number(rule[key], 0, 1):
                raise ValueError('Invalid auto material threshold: ' + key)
        if ('min_saturation' in rule and 'max_saturation' in rule
                and rule['min_saturation'] > rule['max_saturation']):
            raise ValueError('Auto material saturation range is inverted')
        if 'min_value' in rule and 'max_value' in rule and rule['min_value'] > rule['max_value']:
            raise ValueError('Auto material value range is inverted')
    if defaults != 1:
        raise ValueError('Auto material rules need exactly one default rule')
    if not _number(auto.get('solidify_wall_mm'), 0, 20) or auto['solidify_wall_mm'] <= 0:
        raise ValueError('Auto material parts require solidify_wall_mm within 0..20 mm')
    if (not _number(auto.get('target_max_dimension_mm'), 0, 100000)
            or auto['target_max_dimension_mm'] <= 0):
        raise ValueError('Auto material parts require target_max_dimension_mm in mm')
    if 'cleanup_voxel_mm' in auto and (
            not _number(auto['cleanup_voxel_mm'], 0, 10) or auto['cleanup_voxel_mm'] <= 0):
        raise ValueError('Invalid cleanup_voxel_mm')
    if 'sample_points' in auto and auto['sample_points'] not in (1, 4):
        raise ValueError('sample_points must be 1 or 4')
    if 'label_smoothing_passes' in auto and (
            type(auto['label_smoothing_passes']) is not int
            or not 0 <= auto['label_smoothing_passes'] <= 10):
        raise ValueError('label_smoothing_passes must be an integer within 0..10')
    if 'min_island_faces' in auto and (
            type(auto['min_island_faces']) is not int
            or not 0 <= auto['min_island_faces'] <= 100000):
        raise ValueError('min_island_faces must be an integer within 0..100000')
    return auto


def verify_manifest(path, require_mapped=True):
    """Verify every referenced part GLB and its source mapping; fail closed."""
    import json
    from ..dfam.contracts import file_sha
    manifest = json.loads(path.read_text(encoding='utf-8'))
    if manifest.get('schema') != SCHEMA or not isinstance(manifest.get('parts'), list) or not manifest['parts']:
        raise ValueError('Invalid or empty parts manifest')
    if (not isinstance(manifest.get('source_sha256'), str) or
            len(manifest['source_sha256']) != 64 or
            not isinstance(manifest.get('material_map'), dict) or
            not isinstance(manifest.get('filaments'), dict)):
        raise ValueError('Incomplete parts provenance')
    previous = set()
    for index, part in enumerate(manifest['parts']):
        if (not isinstance(part, dict) or set(part) !=
                {'id', 'object', 'path', 'sha256', 'bytes', 'materials', 'assembly'} or
                part['id'] != 'part-' + str(index + 1).zfill(3) or
                not isinstance(part['materials'], list) or
                not isinstance(part['assembly'], dict)):
            raise ValueError('Invalid part record')
        name = part['path']
        posix = PurePosixPath(name) if isinstance(name, str) else PurePosixPath('/')
        if (posix.is_absolute() or '..' in posix.parts or len(posix.parts) != 2 or
                posix.parts[0] != 'parts' or posix.suffix.lower() != '.glb' or
                '\\' in name or name.casefold() in previous):
            raise ValueError('Unsafe/duplicate part path')
        previous.add(name.casefold())
        part_file = safe(path.parent, name)
        if (not part_file.is_file() or part_file.stat().st_size != part['bytes'] or
                file_sha(part_file) != part['sha256']):
            raise ValueError('Part file missing or changed: ' + name)
        if not check_file(part_file)['ok']:
            raise ValueError('Invalid GLB part: ' + name)
        if not part['materials']:
            # A mesh without a material must not be mistaken for fully colored.
            if require_mapped:
                raise ValueError('Part has no verified material allocation')
        for material in part['materials']:
            if (not isinstance(material, dict) or set(material) !=
                    {'name', 'filament_id'} or not isinstance(material['name'], str) or
                    material['filament_id'] != manifest['material_map'].get(material['name'])):
                raise ValueError('Unmapped material detected: ' + str(material))
            if material['filament_id'] not in manifest['filaments']:
                raise ValueError('Unknown filament ID')
        if part['assembly'].get('status') != 'requires_review':
            raise ValueError('Part assembly must remain unverified')
    if require_mapped and manifest.get('all_materials_mapped') is not True:
        raise ValueError('Missing verified material assignments')
    return manifest
