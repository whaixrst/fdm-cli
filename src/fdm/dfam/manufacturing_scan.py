"""Scale-aware Blender geometric screening, independent of object semantics.

Numbers are screening estimates, NOT certified wall thickness/support results.
Only Blender's bundled bpy, bmesh and mathutils are used.
"""
import math

import bmesh
from mathutils.bvhtree import BVHTree
from mathutils import Vector


def _world_bounds(obj):
    pts = [obj.matrix_world @ Vector(vertex) for vertex in obj.bound_box]
    return ([min(p[i] for p in pts) for i in range(3)],
            [max(p[i] for p in pts) for i in range(3)])


def _connected_shells(bm):
    pending = set(bm.faces)
    while pending:
        seed = pending.pop()
        found = [seed]
        stack = [seed]
        while stack:
            for edge in stack.pop().edges:
                for adjacent in edge.link_faces:
                    if adjacent in pending:
                        pending.remove(adjacent)
                        found.append(adjacent)
                        stack.append(adjacent)
        yield found


def _face_area_normal(points):
    """Triangle-fan world area and representative normal; samples only."""
    origin = points[0]
    vector = points[1] - origin
    cross = vector.cross(points[2] - origin)
    area = cross.length / 2.0
    for index in range(3, len(points)):
        segment = (points[index - 1] - origin).cross(points[index] - origin)
        area += segment.length / 2.0
        cross += segment
    return area, cross.normalized() if cross.length else None


def measure(objects, profile):
    """Inspect scale, connected shells, overhang proxy, and sampled ray distances.

    Profile target dimension *interprets* source geometry in mm for screening;
    it does not scale/rewrite GLB geometry. +Z is the assumed build direction.
    """
    mins = [float('inf')] * 3
    maxs = [float('-inf')] * 3
    for obj in objects:
        if not len(obj.data.polygons):
            continue
        low, high = _world_bounds(obj)
        for axis in range(3):
            mins[axis] = min(mins[axis], low[axis])
            maxs[axis] = max(maxs[axis], high[axis])
    dimensions = [maxs[i] - mins[i] for i in range(3)]
    if not all(math.isfinite(x) for x in dimensions) or max(dimensions) <= 0:
        raise ValueError('Invalid or empty global source mesh dimensions')
    scale = profile['target_max_dimension_mm'] / max(dimensions)
    shell_rows = []
    total_shells = 0
    overhang_area = 0.0
    sampled_area = 0.0
    samples = 0
    hits = 0
    min_thickness = None
    count_downward = 0
    sample_limit = profile['sample_faces']
    threshold = -math.cos(math.radians(profile['max_overhang_angle_deg']))
    # A downward-facing patch resting on the build plate does not require a
    # removable support. This is a screen, not a true contact simulation.
    bed_epsilon_world = 0.3 / scale

    for obj in objects:
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            bm.normal_update()
            for shell in _connected_shells(bm):
                index = total_shells
                total_shells += 1
                if len(shell_rows) < 128:
                    verts = {v for face in shell for v in face.verts}
                    world_points = [obj.matrix_world @ vert.co for vert in verts]
                    low = [min(v[i] for v in world_points) for i in range(3)]
                    high = [max(v[i] for v in world_points) for i in range(3)]
                    edges = {e for f in shell for e in f.edges}
                    shell_rows.append({
                        'object': obj.name, 'component': index, 'faces': len(shell),
                        'vertices': len(verts),
                        'dimensions_mm': [round((high[i] - low[i]) * scale, 6) for i in range(3)],
                        'boundary_edges': sum(e.is_boundary for e in edges),
                        'non_manifold_edges': sum(not e.is_manifold for e in edges),
                    })

            if not bm.faces:
                continue
            faces = list(bm.faces)
            # Avoid quadratic time on huge meshes: cap global ray/normal sampling.
            remaining = max(0, sample_limit - samples)
            if remaining == 0:
                continue
            per_obj = min(len(faces), remaining)
            stride = max(1, math.ceil(len(faces) / per_obj))
            bvh = BVHTree.FromBMesh(bm, epsilon=0.0)
            local_size = max(obj.dimensions)
            eps = max(1e-7, local_size * 1e-6)
            transform = obj.matrix_world.to_3x3()
            for face in faces[::stride][:per_obj]:
                world = [obj.matrix_world @ v.co for v in face.verts]
                if len(world) < 3:
                    continue
                area, normal = _face_area_normal(world)
                if normal is not None and area > 0:
                    sampled_area += area
                    if (normal.z < threshold
                            and max(v.z for v in world) > mins[2] + bed_epsilon_world):
                        overhang_area += area
                        count_downward += 1
                samples += 1
                if not face.normal.length:
                    continue
                origin = face.calc_center_median() - face.normal * eps
                _, hit_normal, _, distance = bvh.ray_cast(origin, -face.normal)
                if (distance is None or hit_normal is None or distance <= 2 * eps
                        or hit_normal.dot(face.normal) >= -0.3):
                    continue
                estimated_mm = (transform @ (face.normal * distance)).length * scale
                if math.isfinite(estimated_mm) and estimated_mm > 0:
                    hits += 1
                    min_thickness = (estimated_mm if min_thickness is None
                                     else min(min_thickness, estimated_mm))
        finally:
            bm.free()

    if not shell_rows:
        raise ValueError('No connected face components to analyze')
    return {
        'profile': profile,
        'dimensions_mm': [round(v * scale, 6) for v in dimensions],
        'source_units_to_mm': round(scale, 9),
        'scale_applied_to_output': False,
        'build_direction': '+Z',
        'components': shell_rows,
        'total_components': total_shells,
        'components_truncated': total_shells > len(shell_rows),
        'overhang': {
            'area_ratio': round(overhang_area / sampled_area, 6) if sampled_area else 0.0,
            'sampled_downward_faces': count_downward,
            'sampled_area_source_units2': round(sampled_area, 6),
            'method': 'sampled downward-facing area above the build plate (+Z); not support simulation',
        },
        'wall_samples': {
            'samples': samples, 'opposing_hits': hits,
            'min_opposing_surface_mm': round(min_thickness, 6) if min_thickness else None,
            'method': 'inward BVH ray, partial proxy; cannot prove minimum wall thickness',
        },
        'limits': {
            'true_minimum_wall_thickness': 'not_certified',
            'self_intersection': 'not_checked',
            'support_accessibility': 'not_checked',
            'color_fidelity': 'not_checked',
            'component_semantics': 'unknown',
        },
    }
