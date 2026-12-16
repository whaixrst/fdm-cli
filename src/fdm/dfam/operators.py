"""Restricted Blender geometry operators for DFAM plan.v2.

Only whole-object sheet solidification or explicit separation of disconnected
closed shells is available. No general AI-generated script execution.
"""
import bmesh
import bpy


def scene_meshes():
    return [obj for obj in bpy.context.scene.objects
            if obj.type == 'MESH' and len(obj.data.polygons)]


def mesh_stats(obj):
    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        pending = set(bm.faces)
        shells = 0
        while pending:
            shells += 1
            stack = [pending.pop()]
            while stack:
                for edge in stack.pop().edges:
                    for neighbor in edge.link_faces:
                        if neighbor in pending:
                            pending.remove(neighbor)
                            stack.append(neighbor)
        return {
            'faces': len(bm.faces),
            'components': shells,
            'boundary_edges': sum(e.is_boundary for e in bm.edges),
            'non_manifold_edges': sum(not e.is_manifold for e in bm.edges),
        }
    finally:
        bm.free()


def visual_attributes(objects):
    """Counts alone are weak proxies; visual verification remains mandatory."""
    return {
        'material_slots': sum(len(obj.material_slots) for obj in objects),
        'uv_layers': sum(len(obj.data.uv_layers) for obj in objects),
    }


def _target(operation):
    name = operation['target']['object']
    matches = [obj for obj in scene_meshes() if obj.name == name]
    if len(matches) != 1:
        raise ValueError('DFAM operator target is absent/ambiguous: ' + name)
    obj = matches[0]
    if mesh_stats(obj) != operation['preconditions']:
        raise ValueError('Source geometry changed since analysis: ' + name)
    return obj


def _activate(obj):
    bpy.ops.object.mode_set(mode='OBJECT') if bpy.context.object and bpy.context.object.mode != 'OBJECT' else None
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def _uniform_scale(obj):
    axes = [obj.matrix_world.to_3x3().col[i].copy() for i in range(3)]
    scales = [axis.length for axis in axes]
    if min(scales) < 1e-10 or max(scales) / min(scales) > 1.00001:
        raise ValueError('Solidify needs a uniformly scaled mesh transform')
    for a in range(3):
        for b in range(a + 1, 3):
            if abs(axes[a].normalized().dot(axes[b].normalized())) > 1e-5:
                raise ValueError('Solidify refuses sheared object transforms')
    if obj.matrix_world.determinant() <= 0:
        raise ValueError('Solidify refuses mirrored transforms')
    return sum(scales) / 3.0


def solidify_open_sheet(op):
    obj = _target(op)
    factor = _uniform_scale(obj)
    source_to_mm = op['parameters']['source_units_to_mm']
    thickness_world = op['parameters']['thickness_mm'] / source_to_mm
    thickness_local = thickness_world / factor
    if thickness_local <= 0:
        raise ValueError('Invalid solidify thickness')
    _activate(obj)
    modifier = obj.modifiers.new(name='FDM_Solidify_OpenSheet', type='SOLIDIFY')
    modifier.thickness = thickness_local
    modifier.offset = 0
    modifier.use_rim = True
    modifier.use_even_offset = True
    modifier.use_quality_normals = True
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    after = mesh_stats(obj)
    if (after['faces'] <= op['preconditions']['faces'] or
            after['boundary_edges'] != 0 or after['non_manifold_edges'] != 0 or
            after['components'] != 1):
        raise ValueError('Solidify did not create a closed single-shell result')
    return {
        'id': op['id'], 'kind': op['kind'], 'object': obj.name,
        'thickness_mm_requested': op['parameters']['thickness_mm'],
        'faces_added': after['faces'] - op['preconditions']['faces'],
        'after': after,
    }


def split_disconnected(op):
    obj = _target(op)
    before = mesh_stats(obj)
    if before['boundary_edges'] or before['non_manifold_edges']:
        raise ValueError('Split supports closed shells only')
    old = set(scene_meshes())
    _activate(obj)
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.mesh.separate(type='LOOSE')
    bpy.ops.object.mode_set(mode='OBJECT')
    added = [x for x in scene_meshes() if x not in old]
    produced = [obj] + added
    if (len(produced) != before['components'] or
            sum(mesh_stats(x)['faces'] for x in produced) != before['faces'] or
            any(mesh_stats(x)['components'] != 1 for x in produced)):
        raise ValueError('Split did not preserve every closed face shell')
    return {
        'id': op['id'], 'kind': op['kind'],
        'source_object': obj.name, 'result_objects': sorted(x.name for x in produced),
        'face_count_preserved': True,
    }


def apply_operations(plan):
    result = []
    for op in plan['operations']:
        if op['kind'] == 'solidify_open_sheet':
            result.append(solidify_open_sheet(op))
        elif op['kind'] == 'split_disconnected':
            result.append(split_disconnected(op))
        else:
            raise ValueError('Unknown DFAM operator: ' + str(op['kind']))
    return result
