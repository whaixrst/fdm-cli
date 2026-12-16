"""Blender Headless: export independent GLB objects and their audit manifest.

This stage does not paint meshes or invent connections. It preserves visible
materials and explicitly labels assembly/color fidelity as unverified.
"""
import json
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'dfam'))
from blender_worker import read_mesh
import hashlib


def file_sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def export_parts(source, out_dir, manifest_path, mapping):
    meshes = sorted((obj for obj in read_mesh(source) if obj.type == 'MESH' and obj.data.polygons),
                    key=lambda obj: obj.name)
    if not meshes:
        raise ValueError('No mesh objects to export')
    out_dir.mkdir(parents=True, exist_ok=True)
    result = []
    for idx, obj in enumerate(meshes, 1):
        part_id = 'part-' + str(idx).zfill(3)
        target = out_dir / (part_id + '.glb')
        bpy.ops.object.select_all(action='DESELECT')
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.export_scene.gltf(filepath=str(target), export_format='GLB',
                                  use_selection=True)
        material_names = [slot.material.name for slot in obj.material_slots if slot.material]
        materials = [{'name': name, 'filament_id': mapping['material_map'].get(name)}
                     for name in material_names]
        if not target.is_file() or not target.stat().st_size:
            raise ValueError('Blender did not export part ' + part_id)
        result.append({
            'id': part_id, 'object': obj.name, 'path': 'parts/' + target.name,
            'sha256': file_sha(target), 'bytes': target.stat().st_size,
            'materials': materials,
            'assembly': {'status': 'requires_review', 'connectors': 'not_generated'}
        })
    all_mapped = all(part['materials'] and all(
        material['filament_id'] in mapping['filaments']
        for material in part['materials']) for part in result)
    report = {
        'schema': 'fdm.parts.v1', 'source_sha256': file_sha(source),
        'parts': result, 'material_map': mapping['material_map'],
        'filaments': mapping['filaments'],
        'all_materials_mapped': all_mapped,
        'semantic_color_verified': False,
        'assembly_verified': False,
        'limitation': 'No semantic recoloring, joint design or printability certification'
    }
    manifest_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n',
                             encoding='utf-8')


if __name__ == '__main__':
    args = sys.argv[sys.argv.index('--') + 1:]
    if len(args) != 4:
        raise ValueError('Usage: -- SOURCE PARTS_DIR MANIFEST_JSON MATERIAL_CONFIG_JSON')
    source, out_dir, manifest_path, config_file = map(Path, args)
    export_parts(source, out_dir, manifest_path,
                 json.loads(config_file.read_text(encoding='utf-8')))
