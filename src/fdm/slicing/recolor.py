"""Compare painted slots with native Studio slice metadata, independently of AMS."""
import json
import math
import re
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from ..recolor import _load
from ..regions import facet_slots
from .motion import PROJECT_SETTINGS
from .package_receipt import _metadata, _read, _xml, printer_profile


def _settings(archive):
    names = archive.namelist()
    if len(set(name.casefold() for name in names)) != len(names):
        raise ValueError('Duplicate Bambu project member')
    return printer_profile(json.loads(_read(archive, PROJECT_SETTINGS)))


def _mesh(path, *, sliced=False):
    _, doc, triangles, vertices, faces, colors = _load(path, allow_sliced=sliced)
    try:
        return vertices, faces, facet_slots(triangles, colors)
    finally:
        doc.unlink()


def material_evidence(project, sliced, audit):
    """Single plate, whole-face painting. Slicer estimates are not measured use."""
    try:
        with ZipFile(project) as source, ZipFile(sliced) as output:
            profile, slots = _settings(source)
            if (profile, slots) != _settings(output):
                raise ValueError('Bambu printer, process or filament settings changed during slicing')
            info = _xml(output, 'Metadata/slice_info.config')
            versions = info.findall("./header/header_item[@key='X-BBL-Client-Version']")
            if len(versions) != 1 or not re.fullmatch(r'\d+(?:\.\d+){2,3}', versions[0].get('value', '')):
                raise ValueError('Missing or ambiguous Bambu Studio slice version')
            version = versions[0].get('value')
            plates = info.findall('./plate')
            if len(plates) != 1 or len(audit['gcode_files']) != 1:
                raise ValueError('Recolor material audit requires a single sliced plate')
            plate = plates[0]
            index = _metadata(plate)['index']
            member = audit['gcode_files'][0]['member']
            if not re.fullmatch('[1-9][0-9]*', index) or member != f'Metadata/plate_{index}.gcode':
                raise ValueError('Slice metadata and G-code plate disagree')
            with output.open(member) as stream:
                header = stream.read(4096).splitlines()
            if [line for line in header if line.startswith(b'; BambuStudio ')] != [
                    b'; BambuStudio ' + version.encode('ascii')]:
                raise ValueError('Bambu version mismatch between slice metadata and G-code')
    except (BadZipFile, KeyError, ParseError, UnicodeError) as exc:
        raise ValueError('Invalid or missing Bambu slice metadata') from exc

    used = {}
    seen = set()
    for item in plate.findall('./filament'):
        ident = int(item.get('id', ''))
        if ident in seen or not 1 <= ident <= len(slots):
            raise ValueError('Duplicate or unknown Bambu filament slot')
        seen.add(ident)
        slot = slots[ident - 1]
        if item.get('color', '').upper() != slot['color_hex'] or item.get('type') != slot['material']:
            raise ValueError(f'Sliced material or color differs from slot {ident}')
        if item.get('used_for_object') == 'true':
            grams = float(item.get('used_g', ''))
            if not math.isfinite(grams) or grams <= 0:
                raise ValueError(f'Invalid estimated filament weight for slot {ident}')
            used[ident] = grams
    mesh = _mesh(project)
    if mesh != _mesh(sliced, sliced=True):
        raise ValueError('Sliced mesh geometry or facet paint differs from approved project')
    if len(used) < 2 or set(used) != set(mesh[2]):
        raise ValueError('Sliced object filament slots differ from painted faces')
    return {'schema': 'fdm.recolor.materials.v1', 'studio_version': version,
            'profile': profile, 'filament_slots': slots, 'plate': int(index),
            'estimated_g_by_object_slot': {str(k): used[k] for k in sorted(used)},
            'embedded_mesh_and_paint_match': True, 'ams_mapping_verified': False}
