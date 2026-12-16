"""P1 material mapping and immutable per-part artifact verification."""
import re
from pathlib import PurePosixPath

from ..core.artifact import safe, sha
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
    return config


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
