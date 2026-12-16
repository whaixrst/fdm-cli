"""Blender-only DFAM worker. Run with blender --background --python <this> -- ...

No agent-generated code is executed. No voxel remesh, decimation, object
deletion, color quantization, or automatic part reconstruction is performed.
"""
import hashlib
import json
import sys
from pathlib import Path

# Blender --python executes an isolated script, not the installed FDM Python env.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from manufacturing_scan import measure
from operators import apply_operations, visual_attributes
from plan_v2 import validate_plan_v2, EXECUTION_V2

import bmesh
import bpy
from mathutils import Vector
from operators import scene_meshes


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def _weld_render_seams(obj):
    """Rejoin *coincident* GLB vertices split at UV/normal rendering seams.

    No mesh across different objects is merged. POINT-domain color and morph
    geometry are blocked because combining their vertex attributes may lose
    meaning. UVs remain stored on face corners.
    """
    if obj.data.shape_keys:
        raise ValueError('GLB morph targets require a specialized geometry importer')
    if any(x.domain == 'POINT' for x in obj.data.color_attributes):
        raise ValueError('GLB POINT vertex colors require a specialized seam-preserving importer')
    if not obj.data.polygons:
        return 0
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        before = len(bm.verts)
        extent = max(obj.dimensions)
        # glTF's float32 vertices can differ slightly after import/export,
        # especially in Blender 4.3. Relative 1e-6 is still 0.0001 mm on a
        # 100 mm model: recover rendering seams without remeshing features.
        tolerance = max(extent * 1e-6, 1e-9)
        bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=tolerance)
        removed = before - len(bm.verts)
        if removed:
            bm.to_mesh(obj.data)
            obj.data.update()
        return removed
    finally:
        bm.free()


def read_mesh(path):
    if not path.is_file() or path.suffix.lower() != '.glb':
        raise ValueError('DFAM v0.6 accepts existing GLB source files only')
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    # glTF splits vertices across UV/normal seams for rendering. Recover
    # connected geometry on import while Blender keeps loop-domain UVs.
    # Without this, valid closed GLBs appear as non-manifold fragments.
    bpy.ops.import_scene.gltf(filepath=str(path), merge_vertices=True)
    objects = [x for x in bpy.context.scene.objects if x.type == 'MESH']
    if not objects or not any(len(x.data.polygons) for x in objects):
        raise ValueError('GLB contains no nonempty mesh')
    for obj in objects:
        removed = _weld_render_seams(obj)
        if removed:
            print('FDM GLB seam weld:', obj.name, 'rejoined_vertices=', removed)
    return objects


def count_components(bm):
    """Face-connected shells; disconnected vertices do not create phantom shells."""
    pending = set(bm.faces)
    components = 0
    while pending:
        components += 1
        stack = [pending.pop()]
        while stack:
            for edge in stack.pop().edges:
                for neighbour in edge.link_faces:
                    if neighbour in pending:
                        pending.remove(neighbour)
                        stack.append(neighbour)
    return components


def inspect(objects, source, profile=None):
    rows = []
    mins = [float('inf')] * 3
    maxs = [float('-inf')] * 3
    for obj in objects:
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            if not bm.faces:
                continue
            row = {
                'object': obj.name, 'vertices': len(bm.verts), 'faces': len(bm.faces),
                'boundary_edges': sum(e.is_boundary for e in bm.edges),
                'non_manifold_edges': sum(not e.is_manifold for e in bm.edges),
                'degenerate_faces': sum(face.calc_area() <= 1e-12 for face in bm.faces),
                'components': count_components(bm),
                'material_slots': len(obj.material_slots),
            }
            for corner in obj.bound_box:
                world = obj.matrix_world @ Vector(corner)
                for axis in range(3):
                    mins[axis] = min(mins[axis], world[axis])
                    maxs[axis] = max(maxs[axis], world[axis])
            rows.append(row)
        finally:
            bm.free()
    if not rows:
        raise ValueError('No mesh faces to analyze')
    summary = {key: sum(x[key] for x in rows) for key in (
        'vertices', 'faces', 'boundary_edges', 'non_manifold_edges',
        'degenerate_faces', 'components')}
    summary['objects'] = len(rows)
    summary['dimensions_source_units'] = [round(maxs[i] - mins[i], 8) for i in range(3)]
    report = {
        'schema': 'fdm.dfam.analysis.v1',
        'source_sha256': digest(source),
        'summary': summary, 'objects': rows,
        'blender_version': bpy.app.version_string,
        'limitations': {
            'dimensions': 'Blender scene units; not verified millimeters',
            'wall_thickness': 'not_checked',
            'self_intersections': 'not_checked',
            'overhangs': 'not_checked',
            'support_removal': 'not_checked',
            'semantic_parts': 'not_checked',
            'texture_fidelity': 'not_checked',
            'physical_print': 'not_checked'
        }
    }
    if profile is not None:
        report['manufacturability'] = measure(objects, profile)
    return report


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def manufacture(objects, source, output, report, plan_file):
    plan = json.loads(plan_file.read_text(encoding='utf-8'))
    if plan.get('schema') != 'fdm.dfam.plan.v1' or plan.get('source_sha256') != digest(source):
        raise ValueError('Plan is missing or refers to another source GLB')
    if plan.get('decision') != 'automatic_conservative':
        raise ValueError('Automatic manufacture is blocked: manual intervention required')
    if plan.get('operations') != ['remove_loose', 'recalculate_normals']:
        raise ValueError('Unsupported operations: conservative operator list must match')
    before = inspect(objects, source)['summary']
    removed_vertices = 0
    for obj in objects:
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            old_count = len(bm.verts)
            # Only vertices not referenced by faces are considered safe to remove.
            loose = [v for v in bm.verts if not v.link_faces]
            if loose:
                bmesh.ops.delete(bm, geom=loose, context='VERTS')
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            removed_vertices += old_count - len(bm.verts)
            bm.to_mesh(obj.data)
            obj.data.update()
        finally:
            bm.free()
    if output.suffix.lower() != '.glb':
        raise ValueError('Manufacturing output must be a GLB')
    bpy.ops.export_scene.gltf(filepath=str(output), export_format='GLB')
    if not output.is_file() or output.stat().st_size == 0:
        raise ValueError('Blender failed to export manufactured GLB')
    # Reimport the exported bytes to avoid reporting only the in-memory state.
    result_objects = read_mesh(output)
    after = inspect(result_objects, output)['summary']
    write_json(report, {
        'schema': 'fdm.dfam.execution.v1', 'source_sha256': digest(source),
        'plan_sha256': digest(plan_file), 'output_sha256': digest(output),
        'operations_applied': ['remove_loose', 'recalculate_normals'],
        'removed_loose_vertices': removed_vertices, 'before': before,
        'after': after, 'blender_version': bpy.app.version_string,
        'texture_fidelity_verified': False,
        'note': 'Conservative cleanup, not semantic repair, slicing or printability certification'
    })


def execute_plan_v2(objects, source, output, report, plan_file):
    plan = json.loads(plan_file.read_text(encoding='utf-8'))
    validate_plan_v2(plan, digest(source))
    if plan['decision'] != 'execute_reviewed':
        raise ValueError('Plan v2 is blocked; no geometry change permitted')
    source_report = inspect(objects, source)
    appearance_before = visual_attributes(objects)
    applied = apply_operations(plan)
    if output.suffix.lower() != '.glb':
        raise ValueError('Geometry operator output must be GLB')
    bpy.ops.object.select_all(action='DESELECT')
    # Export scene meshes without dropping material definitions.
    for mesh in scene_meshes():
        mesh.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(output), export_format='GLB',
                              use_selection=True)
    if not output.is_file() or not output.stat().st_size:
        raise ValueError('Blender did not write the manufactured mesh')
    final_objects = read_mesh(output)
    final_report = inspect(final_objects, output)
    appearance_after = visual_attributes(final_objects)
    # These checks catch obvious data loss, not semantic color differences.
    write_json(report, {
        'schema': EXECUTION_V2, 'source_sha256': digest(source),
        'plan_sha256': digest(plan_file), 'output_sha256': digest(output),
        'operations_applied': [item['kind'] for item in plan['operations']],
        'operation_results': applied,
        'before': source_report['summary'],
        'after': final_report['summary'],
        'material_slots_preserved': (
            appearance_after['material_slots'] >= appearance_before['material_slots']),
        'uv_layers_preserved': (
            appearance_after['uv_layers'] >= appearance_before['uv_layers']),
        'appearance_before': appearance_before,
        'appearance_after': appearance_after,
        'visual_similarity_verified': False,
        'blender_version': bpy.app.version_string,
        'limitations': [
            'No semantic color-region validation', 'No exact minimum thickness',
            'No actual support removal verification', 'No physical print',
        ],
    })


def main():
    args = sys.argv[sys.argv.index('--') + 1:]
    if len(args) in (3, 4) and args[0] == 'analyze':
        source, output = Path(args[1]), Path(args[2])
        profile = json.loads(args[3]) if len(args) == 4 else None
        write_json(output, inspect(read_mesh(source), source, profile))
    elif len(args) == 5 and args[0] == 'manufacture':
        _, source, output, report, plan = args
        source, output, report, plan = map(Path, (source, output, report, plan))
        manufacture(read_mesh(source), source, output, report, plan)
    elif len(args) == 5 and args[0] == 'execute_plan_v2':
        _, source, output, report, plan = args
        source, output, report, plan = map(Path, (source, output, report, plan))
        execute_plan_v2(read_mesh(source), source, output, report, plan)
    else:
        raise ValueError('Usage: -- analyze, manufacture, or execute_plan_v2')


if __name__ == '__main__':
    main()
