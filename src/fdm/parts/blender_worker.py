"""Blender Headless: export independent GLB objects and their audit manifest.

By default this stage preserves visible materials without painting, splitting
or inventing connections. When the Pipeline enables ``auto_material_assignment``
it samples the embedded base-color texture under explicit HSV rules, splits
each mesh into monochrome color regions, solidifies each region inward into a
closed shell and exports one single-filament GLB per region. It still labels
semantic color fidelity, assembly and printability as unverified.
"""
import hashlib
import json
import struct
import sys
import tempfile
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'dfam'))
from blender_worker import read_mesh
sys.path.insert(0, str(Path(__file__).resolve().parent))
import color_rules


def file_sha(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def _select_only(obj):
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def _mesh_extent_world(objects):
    lo = [float('inf')] * 3
    hi = [float('-inf')] * 3
    for obj in objects:
        for corner in obj.bound_box:
            value = obj.matrix_world @ Vector(corner)
            for axis in range(3):
                lo[axis] = min(lo[axis], value[axis])
                hi[axis] = max(hi[axis], value[axis])
    if not all(lo[axis] < hi[axis] for axis in range(3)):
        raise ValueError('Auto material assignment requires a mesh with volume')
    return max(hi[axis] - lo[axis] for axis in range(3))


def _embedded_base_color(source, folder):
    """Extract the first embedded baseColor image referenced by a GLB mesh."""
    data = Path(source).read_bytes()
    if len(data) < 20 or data[:4] != b'glTF':
        raise ValueError('Source is not a GLB container')
    total = struct.unpack_from('<I', data, 8)[0]
    offset, document, binary = 12, None, None
    while offset + 8 <= min(total, len(data)):
        length, kind = struct.unpack_from('<I4s', data, offset)
        body = data[offset + 8:offset + 8 + length]
        if kind == b'JSON' and document is None:
            document = json.loads(body.decode('utf-8'))
        elif kind == b'BIN\x00' and binary is None:
            binary = body
        offset += 8 + length
    if not isinstance(document, dict) or binary is None:
        raise ValueError('GLB has no embedded binary chunk')
    for mesh in document.get('meshes', []):
        for primitive in mesh.get('primitives', []):
            material_index = primitive.get('material')
            if material_index is None:
                continue
            material = document.get('materials', [])[material_index]
            texture_info = material.get('pbrMetallicRoughness', {}).get('baseColorTexture')
            if not texture_info:
                continue
            texture = document.get('textures', [])[texture_info['index']]
            image = document.get('images', [])[texture['source']]
            if 'bufferView' not in image:
                raise ValueError('Auto material assignment requires an embedded baseColor texture')
            view = document['bufferViews'][image['bufferView']]
            start = view.get('byteOffset', 0)
            blob = binary[start:start + view['byteLength']]
            mime = image.get('mimeType', 'image/png')
            suffix = '.jpg' if mime in ('image/jpeg', 'image/jpg') else '.png'
            target = Path(folder) / ('basecolor' + suffix)
            target.write_bytes(blob)
            return target
    raise ValueError('Auto material assignment requires a baseColor texture')


def _load_pixels(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        if not width or not height:
            raise ValueError('Base-color texture has no pixels')
        import numpy as np
        buffer = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(buffer)
        return buffer.reshape(height, width, 4)[:, :, :3]
    finally:
        bpy.data.images.remove(image)


def _classify_mesh(obj, pixels, rules, class_ids, sample_points):
    import numpy as np
    mesh = obj.data
    if mesh.uv_layers.active is None:
        raise ValueError('Auto material assignment requires a UV layer')
    face_count = len(mesh.polygons)
    if not face_count:
        return None
    loop_total = np.empty(face_count, dtype=np.int32)
    mesh.polygons.foreach_get('loop_total', loop_total)
    if len(mesh.loops) != face_count * 3 or not np.all(loop_total == 3):
        raise ValueError('Auto material assignment requires a triangulated mesh')
    uv = np.empty(len(mesh.loops) * 2, dtype=np.float32)
    mesh.uv_layers.active.data.foreach_get('uv', uv)
    corners = uv.reshape(face_count, 3, 2)
    height, width = pixels.shape[:2]

    def sample(uvs):
        coords = np.mod(uvs, 1.0)
        x = np.clip((coords[..., 0] * width).astype(np.int64), 0, width - 1)
        y = np.clip((coords[..., 1] * height).astype(np.int64), 0, height - 1)
        return pixels[y, x, :3]

    points = [corners.mean(axis=1)]
    if sample_points == 4:
        first, second, third = corners[:, 0], corners[:, 1], corners[:, 2]
        points.extend([
            first * 0.7 + second * 0.15 + third * 0.15,
            second * 0.7 + first * 0.15 + third * 0.15,
            third * 0.7 + first * 0.15 + second * 0.15,
        ])
    sampled = np.stack([sample(point) for point in points])
    votes = color_rules.classify_array(sampled, rules, class_ids)
    counts = np.stack([(votes == index).sum(axis=0) for index in range(len(class_ids))], axis=1)
    return counts.argmax(axis=1)


def _mesh_adjacency(obj):
    import numpy as np
    mesh = obj.data
    face_count = len(mesh.polygons)
    vertex_count = len(mesh.vertices)
    vertices = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get('vertex_index', vertices)
    triangles = vertices.reshape(face_count, 3).astype(np.int64)
    edges = np.stack([triangles[:, [0, 1]], triangles[:, [1, 2]],
                      triangles[:, [2, 0]]], axis=1).reshape(-1, 2)
    edges.sort(axis=1)
    face_ids = np.repeat(np.arange(face_count, dtype=np.int64), 3)
    keys = edges[:, 0] * vertex_count + edges[:, 1]
    order = np.argsort(keys, kind='stable')
    sorted_keys = keys[order]
    sorted_faces = face_ids[order]
    shared = sorted_keys[1:] == sorted_keys[:-1]
    return sorted_faces[:-1][shared], sorted_faces[1:][shared]


def _refine_labels(labels, first, second, passes, min_island_faces, class_count):
    import numpy as np
    count = len(labels)
    for _ in range(passes):
        votes = np.stack([
            np.bincount(first, weights=(labels[second] == index), minlength=count)
            + np.bincount(second, weights=(labels[first] == index), minlength=count)
            for index in range(class_count)
        ])
        majority = votes.argmax(axis=0)
        strength = votes.max(axis=0)
        labels = np.where((majority != labels) & (strength >= 2), majority, labels)
    if not min_island_faces:
        return labels
    same = labels[first] == labels[second]
    parent = list(range(count))

    def find(value):
        while parent[value] != value:
            parent[value] = parent[parent[value]]
            value = parent[value]
        return value

    for left, right in zip(first[same].tolist(), second[same].tolist()):
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left
    roots = np.array([find(value) for value in range(count)], dtype=np.int64)
    sizes = np.bincount(roots, minlength=count)
    small = sizes[roots] < min_island_faces
    if not small.any():
        return labels
    original = labels.copy()
    labels = np.where(small, -1, labels)
    for _ in range(64):
        pending = labels < 0
        if not pending.any():
            break
        votes = np.stack([
            np.bincount(first, weights=((labels[second] == index) & (labels[first] >= 0)),
                        minlength=count)
            + np.bincount(second, weights=((labels[first] == index) & (labels[second] >= 0)),
                          minlength=count)
            for index in range(class_count)
        ])
        strength = votes.max(axis=0)
        fill = pending & (strength > 0)
        if not fill.any():
            break
        labels = np.where(fill, votes.argmax(axis=0), labels)
    labels = np.where(labels < 0, original, labels)
    return labels


def _make_materials(classes, mapping):
    materials = []
    for row in classes:
        name = row['material']
        hex_color = mapping['filaments'][mapping['material_map'][name]]['color_hex']
        rgb = [int(hex_color[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        material = bpy.data.materials.new(name)
        if material.name != name:
            raise ValueError('Auto material name collides in Blender: ' + name)
        material.use_nodes = True
        shader = material.node_tree.nodes.get('Principled BSDF')
        if shader is not None:
            shader.inputs['Base Color'].default_value = (*linear, 1.0)
            shader.inputs['Roughness'].default_value = 0.65
        material.diffuse_color = (*linear, 1.0)
        materials.append(material)
    return materials


def _set_single_material(obj, material):
    import numpy as np
    mesh = obj.data
    mesh.materials.clear()
    mesh.materials.append(material)
    mesh.polygons.foreach_set('material_index', np.zeros(len(mesh.polygons), dtype=np.int32))
    if len(mesh.polygons):
        mesh.polygons.foreach_set('use_smooth', np.ones(len(mesh.polygons), dtype=bool))
    mesh.update()


def _finalize_part(obj, class_id, material, auto, extent_world):
    scale = obj.matrix_world.to_scale()
    if min(scale) <= 0 or max(scale) / min(scale) > 1.00001:
        raise ValueError('Auto material assignment requires uniformly scaled mesh objects')
    factor = sum(scale) / 3.0
    target = float(auto['target_max_dimension_mm'])
    wall = float(auto['solidify_wall_mm'])
    _select_only(obj)
    modifier = obj.modifiers.new('FdmColorWall', 'SOLIDIFY')
    modifier.thickness = wall * extent_world / target / factor
    modifier.offset = -1.0
    modifier.use_rim = True
    modifier.use_even_offset = False
    modifier.use_quality_normals = True
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    if 'cleanup_voxel_mm' in auto:
        mesh = obj.data
        mesh.remesh_voxel_size = float(auto['cleanup_voxel_mm']) * extent_world / target / factor
        mesh.remesh_voxel_adaptivity = 0.0
        try:
            mesh.use_remesh_preserve_volume = True
        except AttributeError:
            pass
        _select_only(obj)
        bpy.ops.object.voxel_remesh()
    _set_single_material(obj, material)
    import bmesh
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        boundary = sum(1 for edge in bm.edges if edge.is_boundary)
        non_manifold = sum(1 for edge in bm.edges if not edge.is_manifold)
        volume = bm.calc_volume(signed=True)
    finally:
        bm.free()
    if boundary or non_manifold or volume <= 0:
        raise ValueError(
            'Auto color part is not a closed outward solid: ' + class_id +
            ' boundary=' + str(boundary) + ' non_manifold=' + str(non_manifold) +
            ' volume=' + str(round(volume, 8)))
    return {'boundary_edges': boundary, 'non_manifold_edges': non_manifold}


def export_auto_parts(source, out_dir, manifest_path, mapping, meshes):
    import numpy as np
    auto = mapping['auto_material_assignment']
    classes = auto['classes']
    class_ids = [row['id'] for row in classes]
    material_classes = {row['material']: index for index, row in enumerate(classes)}
    rules = auto['rules']
    sample_points = auto.get('sample_points', 4)
    extent_world = _mesh_extent_world(meshes)
    materials = _make_materials(classes, mapping)
    with tempfile.TemporaryDirectory(prefix='fdm-parts-color-') as folder:
        texture = _load_pixels(_embedded_base_color(source, folder))
    collected = []
    face_totals = [0] * len(classes)
    source_materials = []
    for source_order, obj in enumerate(meshes):
        for slot in obj.material_slots:
            if slot.material and slot.material.name not in source_materials:
                source_materials.append(slot.material.name)
        labels = _classify_mesh(obj, texture, rules, class_ids, sample_points)
        if labels is None:
            continue
        first, second = _mesh_adjacency(obj)
        labels = _refine_labels(
            labels, first, second, int(auto.get('label_smoothing_passes', 2)),
            int(auto.get('min_island_faces', 0)), len(classes))
        counts = np.bincount(labels, minlength=len(classes))
        face_totals = [total + int(count) for total, count in zip(face_totals, counts)]
        source_name = obj.name
        mesh = obj.data
        mesh.materials.clear()
        for material in materials:
            mesh.materials.append(material)
        mesh.polygons.foreach_set('material_index', labels.astype(np.int32))
        mesh.update()
        before = set(bpy.context.scene.objects)
        _select_only(obj)
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.separate(type='MATERIAL')
        bpy.ops.object.mode_set(mode='OBJECT')
        piece_objects = [obj] + [item for item in bpy.context.scene.objects if item not in before]
        for piece in piece_objects:
            if not piece.data.polygons:
                continue
            indices = np.empty(len(piece.data.polygons), dtype=np.int32)
            piece.data.polygons.foreach_get('material_index', indices)
            used = np.unique(indices)
            if len(used) != 1:
                raise ValueError('Material separation left mixed faces in one part')
            slot = piece.data.materials[int(used[0])]
            if slot is None or slot.name not in material_classes:
                raise ValueError('Material separation produced an unknown color class')
            class_index = material_classes[slot.name]
            piece.name = source_name + '__auto-' + class_ids[class_index]
            collected.append((class_index, source_order, piece.name, piece, len(piece.data.polygons)))
    missing = [class_ids[index] for index, total in enumerate(face_totals) if total == 0]
    if missing:
        raise ValueError('Auto material color rules matched no faces for: ' + ', '.join(missing))
    collected.sort(key=lambda item: (item[0], item[1], item[2]))
    out_dir.mkdir(parents=True, exist_ok=True)
    result, stats = [], []
    for index, (class_index, source_order, original_name, piece, classified_faces) in enumerate(collected, 1):
        part_id = 'part-' + str(index).zfill(3)
        target = out_dir / (part_id + '.glb')
        class_id = class_ids[class_index]
        material = materials[class_index]
        topology = _finalize_part(piece, class_id, material, auto, extent_world)
        _select_only(piece)
        bpy.ops.export_scene.gltf(filepath=str(target), export_format='GLB',
                                  use_selection=True)
        if not target.is_file() or not target.stat().st_size:
            raise ValueError('Blender did not export part ' + part_id)
        material_name = material.name
        result.append({
            'id': part_id,
            'object': piece.name,
            'path': 'parts/' + target.name,
            'sha256': file_sha(target),
            'bytes': target.stat().st_size,
            'materials': [{'name': material_name,
                           'filament_id': mapping['material_map'].get(material_name)}],
            'assembly': {'status': 'requires_review', 'connectors': 'not_generated'},
        })
        stats.append({
            'class': class_id,
            'material': material_name,
            'filament_id': mapping['material_map'].get(material_name),
            'part_id': part_id,
            'classified_faces': classified_faces,
            **topology,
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
        'limitation': ('Automatic texture color-region split into solidified monochrome shells; '
                       'semantic colors, assembly fit, supports and physical print require human review'),
        'auto_material_assignment': {
            'mode': auto['mode'],
            'classes': stats,
            'source_materials': source_materials,
            'solidify_wall_mm': auto['solidify_wall_mm'],
            'cleanup_voxel_mm': auto.get('cleanup_voxel_mm'),
            'target_max_dimension_mm': auto['target_max_dimension_mm'],
            'sample_points': sample_points,
            'label_smoothing_passes': int(auto.get('label_smoothing_passes', 2)),
            'min_island_faces': int(auto.get('min_island_faces', 0)),
            'method': ('per-triangle baseColor UV sampling with majority vote, explicit HSV rules, '
                       'adjacency majority smoothing and small-island cleanup'),
        },
    }
    manifest_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n',
                             encoding='utf-8')


def export_parts(source, out_dir, manifest_path, mapping):
    meshes = sorted((obj for obj in read_mesh(source) if obj.type == 'MESH' and obj.data.polygons),
                    key=lambda obj: obj.name)
    if not meshes:
        raise ValueError('No mesh objects to export')
    if 'auto_material_assignment' in mapping:
        export_auto_parts(source, out_dir, manifest_path, mapping, meshes)
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    result = []
    for idx, obj in enumerate(meshes, 1):
        part_id = 'part-' + str(idx).zfill(3)
        target = out_dir / (part_id + '.glb')
        _select_only(obj)
        bpy.ops.export_scene.gltf(filepath=str(target), export_format='GLB',
                                  use_selection=True)
        material_names = [slot.material.name for slot in obj.material_slots if slot.material]
        if not material_names and not obj.material_slots and '__unassigned__' in mapping['material_map']:
            material_names = ['__unassigned__']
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
    config = json.loads(config_file.read_text(encoding='utf-8'))
    if 'auto_material_assignment' in config:
        config = {**config, 'auto_material_assignment': config['auto_material_assignment']}
    export_parts(source, out_dir, manifest_path, config)
