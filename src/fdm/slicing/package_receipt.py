"""Human-declared GLB → Bambu assembly, checked against frozen project metadata."""
import json
import math
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from ..core import common as C
from ..core.artifact import resolve_input, safe, sha
from ..parts.contracts import verify_manifest

SCHEMA = 'fdm.bambu.package-receipt.v1'
_IDENTITY = [1., 0., 0., 0., 1., 0., 0., 0., 1., 0., 0., 0.]
_MAX_METADATA = 16 * 1024 * 1024


def _output(config, role):
    return next((row for row in config.get('outputs', []) if row['role'] == role), None)


def validate_package_binding(config):
    receipt = _output(config, 'package-receipt')
    if receipt is None:
        return
    project = _output(config, 'bambu-project')
    roles = [row['role'] for row in config.get('inputs', [])]
    if (config['kind'] != 'manual' or receipt['format'] != 'json' or not project or project['format'] != '3mf'
            or any(roles.count(role) != 1 for role in ('parts-manifest', 'manufactured-mesh', 'verification-report'))):
        raise ValueError('Package receipt needs a manual 3MF and unique model, verification and Parts inputs')


def _metadata(node):
    result = {}
    for item in node.findall('./{*}metadata'):
        key = item.get('key')
        if key:
            if key in result:
                raise ValueError('Duplicate Bambu metadata: ' + key)
            result[key] = item.get('value', '')
    return result


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _transform(text):
    result = _IDENTITY if text is None else [float(value) for value in text.split()]
    if len(result) != 12 or not all(_number(value) for value in result):
        raise ValueError('Expected a finite 3MF build transform (12 numbers)')
    return result


def _read(archive, path):
    if archive.getinfo(path).file_size > _MAX_METADATA:
        raise ValueError('Oversized Bambu metadata: ' + path)
    return archive.read(path)


def _xml(archive, path):
    data = _read(archive, path)
    if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise ValueError('Unsupported Bambu XML declarations')
    return ET.fromstring(data)


def printer_profile(settings):
    try:
        profile = {key: settings[key] for key in ('printer_model', 'printer_settings_id', 'print_settings_id')}
        if not all(isinstance(value, str) and value.strip() for value in profile.values()):
            raise ValueError('Missing printer or print preset')
        nozzles = settings['nozzle_diameter']
        if not isinstance(nozzles, list) or not nozzles:
            raise ValueError('Missing nozzle diameters')
        profile['nozzle_diameter_mm'] = [float(diameter) for diameter in nozzles]
        if not all(math.isfinite(diameter) and diameter > 0 for diameter in profile['nozzle_diameter_mm']):
            raise ValueError('Invalid nozzle diameter')
        types, colors, presets = (settings[key] for key in ('filament_type', 'filament_colour', 'filament_settings_id'))
        if (not all(isinstance(values, list) for values in (types, colors, presets))
                or not 1 <= len(types) == len(colors) == len(presets) <= 32):
            raise ValueError('Incomplete configured Bambu filament slots')
        slots = [{'slot': i, 'material': material, 'color_hex': color.upper(), 'preset': preset}
                 for i, (material, color, preset) in enumerate(zip(types, colors, presets), 1)]
        if any(not isinstance(slot['material'], str) or not slot['material']
               or not re.fullmatch(r'#[0-9A-F]{6}', slot['color_hex'])
               or not isinstance(slot['preset'], str) or not slot['preset'] for slot in slots):
            raise ValueError('Invalid configured Bambu filament slots')
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError('Incomplete Bambu printer and filament metadata') from exc
    return profile, slots


def project_inventory(path):
    """Read a deliberately bounded native Bambu assembly layout.

    Assembly v1 accepts uniquely placed objects, one normal volume per
    object and one configured material per part; it is not an AMS reader.
    """
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len({name.casefold() for name in names}) != len(names) or any(
                name.lower().endswith('.gcode') for name in names):
            raise ValueError('Expected an unsliced Bambu project with unique members')
        settings = json.loads(_read(archive, 'Metadata/project_settings.config'))
        config = _xml(archive, 'Metadata/model_settings.config')
        model = _xml(archive, '3D/3dmodel.model')
    application = [row.text for row in model.findall('./{*}metadata') if row.get('name') == 'Application']
    if (model.get('unit', 'millimeter') != 'millimeter' or len(application) != 1 or
            not re.fullmatch(r'BambuStudio[- ][\d.]+', application[0] or '')):
        raise ValueError('Expected a millimeter Bambu Studio project with recorded Studio version')
    model_objects = {int(node.attrib['id']): node for node in model.findall('./{*}resources/{*}object')}
    profile, slots = printer_profile(settings)
    builds = {}
    for node in model.findall('./{*}build/{*}item'):
        ident = int(node.attrib['objectid'])
        if ident in builds or ident <= 0 or node.get('printable', '1') in ('0', 'false'):
            raise ValueError('Package receipt v1 requires one printable build instance per object')
        builds[ident] = _transform(node.get('transform'))
    plates = {}
    for plate in config.findall('./{*}plate'):
        number = int(_metadata(plate)['plater_id'])
        for instance in plate.findall('./{*}model_instance'):
            metadata = _metadata(instance)
            ident = int(metadata['object_id'])
            if ident in plates or number <= 0:
                raise ValueError('Package receipt v1 requires a unique plate for each object')
            plates[ident] = number
    objects = {}
    for node in config.findall('./{*}object'):
        ident = int(node.attrib['id'])
        parts = node.findall('./{*}part')
        if (ident in objects or ident not in builds or ident not in plates
                or ident not in model_objects or len(parts) != 1
                or parts[0].get('subtype', 'normal_part') != 'normal_part'):
            raise ValueError('Package receipt v1 requires a single normal volume per placed object')
        metadata = _metadata(node)
        slot = int(_metadata(parts[0]).get('extruder', '0')) or int(metadata['extruder'])
        if not 1 <= slot <= len(slots) or not metadata.get('name', '').strip():
            raise ValueError('Missing object name or invalid Bambu material assignment')
        objects[ident] = {'object_id': ident, 'object_name': metadata['name'], 'plate': plates[ident],
                          'build_transform': builds[ident], 'slot': slot}
    if not objects or objects.keys() != builds.keys() or objects.keys() != plates.keys():
        raise ValueError('Bambu build items, objects and plates do not agree')
    return {'studio_application': application[0], 'profile': profile, 'filament_slots': slots,
            'objects': [objects[key] for key in sorted(objects)]}


def package_sources(run, manifest, config):
    paths = {role: resolve_input(run, manifest, config['inputs'], role)[0]
             for role in ('manufactured-mesh', 'parts-manifest', 'verification-report')}
    parts = verify_manifest(paths['parts-manifest'])
    model_sha = sha(paths['manufactured-mesh'])
    verification = C.load(paths['verification-report'])
    if (parts['source_sha256'] != model_sha or verification.get('manufactured_sha256') != model_sha
            or (verification.get('ready_for_parts') is not True and verification.get('operation_effective') is not True)):
        raise ValueError('Package Parts, model and DFAM verification refer to different models')
    return parts, {'manufactured_mesh_sha256': model_sha,
                   'parts_manifest_sha256': sha(paths['parts-manifest']),
                   'verification_report_sha256': sha(paths['verification-report'])}


def receipt_draft(run, manifest, config, project):
    from ..core.artifact import reject_link
    reject_link(project)
    if not project.is_file() or _output(config, 'package-receipt') is None:
        raise ValueError('Select a real 3MF and a Pipeline package stage declaring package-receipt')
    try:
        return _draft(run, manifest, config, project)[0]
    except (KeyError, TypeError, AttributeError, OverflowError, ET.ParseError, BadZipFile) as exc:
        raise ValueError('Incomplete or unsupported Bambu package metadata: ' + str(exc)) from exc


def _draft(run, manifest, config, project):
    parts, digests = package_sources(run, manifest, config)
    digest = sha(project)
    inventory = project_inventory(project)
    if sha(project) != digest:
        raise ValueError('Bambu project changed while inspecting metadata')
    rows = []
    for part in parts['parts']:
        filaments = {item['filament_id'] for item in part['materials']}
        rows.append({'part_id': part['id'], 'part_sha256': part['sha256'],
                     'filament_id': next(iter(filaments)) if len(filaments) == 1 else None,
                     'object_id': None, 'object_name': None, 'plate': None,
                     'build_transform': None, 'slot': None})
    return {'receipt': {'schema': SCHEMA, 'run_id': manifest['id'], 'project_sha256': digest,
                        **digests, **{k: v for k, v in inventory.items() if k != 'objects'},
                        'parts': rows, 'assembly_review': None}, 'project_objects': inventory['objects']}, parts['filaments']


def verify_package_handoff(run, manifest, stage, config):
    spec = _output(config, 'package-receipt')
    if spec is None:
        return None
    validate_package_binding(config)
    try:
        folder = safe(run, stage)
        receipt = C.load(safe(folder, spec['path']))
        project = safe(folder, _output(config, 'bambu-project')['path'])
        draft, filaments = _draft(run, manifest, config, project)
        expected = draft['receipt']
        if not isinstance(receipt, dict) or receipt.keys() != expected.keys() or any(
                receipt[k] != expected[k] for k in expected.keys() - {'parts', 'assembly_review'}):
            raise ValueError('Package receipt does not match the Run, source digests or Bambu profiles')
        note = receipt['assembly_review']
        if not isinstance(note, str) or not note.strip():
            raise ValueError('Document the actual human comparison of geometry, orientation and scale in assembly_review')
        by_part = {row['part_id']: row for row in expected['parts']}
        by_object = {row['object_id']: row for row in draft['project_objects']}
        slots = {row['slot']: row for row in expected['filament_slots']}
        if not isinstance(receipt['parts'], list) or len(receipt['parts']) != len(by_part) or len(by_object) != len(by_part):
            raise ValueError('Package receipt must cover all Parts and all printable objects exactly once')
        assigned_parts, assigned_objects = set(), set()
        for row in receipt['parts']:
            part_id, ident = row['part_id'], row['object_id']
            if (row.keys() != by_part[part_id].keys() or part_id in assigned_parts
                    or type(ident) is not int or ident in assigned_objects or ident not in by_object):
                raise ValueError('Duplicate or unknown Part or Bambu object in package receipt')
            assigned_parts.add(part_id)
            assigned_objects.add(ident)
            part = by_part[part_id]
            obj = by_object[ident]
            if (not part['filament_id'] or row['part_sha256'] != part['part_sha256']
                    or row['filament_id'] != part['filament_id']):
                raise ValueError('Package receipt Part digest or single-material assignment does not match Parts')
            matrix = row['build_transform']
            if (type(row['slot']) is not int or type(row['plate']) is not int or
                    not isinstance(matrix, list) or not all(_number(value) for value in matrix) or
                    any(row[key] != value for key, value in obj.items())):
                raise ValueError('Bambu object, plate, transform or slot differs from the package receipt')
            filament = filaments[part['filament_id']]
            if (filament['material'] != slots[row['slot']]['material'] or
                    filament['color_hex'].upper() != slots[row['slot']]['color_hex']):
                raise ValueError('Configured Bambu slot material/color differs from Parts allocation')
    except (OSError, KeyError, TypeError, AttributeError, OverflowError, ET.ParseError, BadZipFile) as exc:
        raise ValueError('Incomplete or unsupported Bambu package receipt: ' + str(exc)) from exc
    if manifest.get('agent_design',{}).get('body_filament'):
        from .production import verify
        verify(run, manifest, project, receipt)
    return {'project_sha256': expected['project_sha256'], 'parts': len(by_part),
            'receipt_sha256': sha(safe(folder, spec['path'])), 'studio_application': expected['studio_application'],
            'checks': {'object_plate_transform_slot': 'verified_from_metadata',
                       'glb_mesh_equivalence': 'human_review_only', 'physical_print': 'not_verified'}}
