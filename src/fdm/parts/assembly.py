"""Rigid assembly in mm. Convert glTF Y-up to Z-up before any cutting."""
import math

from ..core import common as C
from ..core.artifact import sha
from ..validators.appearance import read_mesh


def number(x, low, high):
    if type(x) not in (int, float) or not low <= x <= high:
        raise ValueError(f'Expected a finite value in [{low}, {high}]')
    return x


def libraries():
    try:
        import manifold3d as md
        import numpy as np
        import trimesh as tm
    except ImportError as exc:
        raise ValueError('请安装拆件依赖 pip install "fdm-workbench[assembly]"') from exc
    return md, np, tm


def solid(mesh):
    md, np, _ = libraries()
    if not mesh.is_volume:
        raise ValueError('拆件需要闭合、方向一致且体积为正的实体')
    result = md.Manifold(md.Mesh(np.array(mesh.vertices, dtype=np.float32),
                                 np.array(mesh.faces, dtype=np.uint32)))
    if result.status() != md.Error.NoError or result.is_empty() or result.volume() <= 0:
        raise ValueError('无法转换为有效流形实体')
    return result


def mesh_of(body):
    md, _, tm = libraries()
    if body.status() != md.Error.NoError or body.is_empty() or len(body.decompose()) != 1:
        raise ValueError('切分后每个零件必须为单一连通实体')
    mesh = body.to_mesh()
    result = tm.Trimesh(mesh.vert_properties[:, :3], mesh.tri_verts, process=False)
    if not result.is_volume:
        raise ValueError('Invalid resulting volume')
    return result


def components(path, size):
    _, np, tm = libraries()
    v, f, owners, nodes = read_mesh(path, with_nodes=True)
    mesh = tm.Trimesh(v[:, [0, 2, 1]] * [1, -1, 1], f, process=False)
    mesh.merge_vertices()
    mesh.remove_unreferenced_vertices()
    mesh.apply_scale(number(size, 1, 2000)/mesh.extents.max())
    mesh.apply_translation(-mesh.bounds.mean(0))
    mesh.apply_translation([0, 0, -mesh.bounds[0, 2]])
    groups = tm.graph.connected_components(mesh.face_adjacency, nodes=np.arange(len(mesh.faces)))
    if not 1 <= len(groups) <= 24:
        raise ValueError('支持 1 到 24 个独立闭合壳体')
    shells = []
    for faces in groups:
        item = mesh.submesh([faces], append=True, repair=False)
        solid(item)
        ids = np.unique(owners[faces])
        item.metadata['nodes'] = [nodes[i] for i in ids]
        shells.append(item)
    shells.sort(key=lambda x: (*x.bounds[0], *x.bounds[1], x.volume))
    return shells


def summary(shells):
    return [dict(index=i+1, nodes=m.metadata['nodes'], bounds_mm=m.bounds.round(4).tolist(), volume_mm3=round(m.volume, 4))
            for i, m in enumerate(shells)]


def validate(plan, count):
    keys = {'mode', 'source_sha256', 'size_mm', 'names', 'printer', 'filament'}
    plane = plan.get('mode') == 'plane'
    if plane:
        keys.update(('height_mm', 'joint'))
    if set(plan) != keys or plan['mode'] not in ('plane', 'shells'):
        raise ValueError('请核对拆件方式及参数字段')
    names = plan['names']
    if (not isinstance(names, list) or len(names) != (2 if plane else count)
            or any(not isinstance(n, str) or not n.strip() or n.strip() != n or len(n) > 60 for n in names)
            or len(set(names)) != len(names)):
        raise ValueError('每个零件需要唯一且非空的名称')
    if not plane:
        if count < 2:
            raise ValueError('按壳体拆分至少需要两个独立壳体')
        return
    if count != 1:
        raise ValueError('平面切割仅适用于单一闭合实体')
    number(plan['height_mm'], .01, plan['size_mm'])
    j = plan['joint']
    if j is not None:
        if not isinstance(j, dict) or set(j) != {'x', 'y', 'radius', 'length', 'radial_gap', 'end_gap', 'wall'}:
            raise ValueError('请明确插销位置、半径、长度、径向和端部间隙及保留壁厚')
        for key in ('x', 'y'):
            number(j[key], -1000, 1000)
        for key in ('radius', 'length', 'wall'):
            number(j[key], .1, 500)
        for key in ('radial_gap', 'end_gap'):
            number(j[key], .01, 10)


def cut(body, plan):
    md, _, _ = libraries()
    h, joint = plan['height_mm'], plan['joint']
    upper, lower = body.split_by_plane((0, 0, 1), h)
    if joint is None:
        return [lower, upper]
    r, length = joint['radius'], joint['length']
    hole, depth = r + joint['radial_gap'], length + joint['end_gap']
    wall = joint['wall']

    def cylinder(start, end, radius):
        return md.Manifold.cylinder(end-start, radius, circular_segments=96).translate(
            (joint['x'], joint['y'], start))

    # The sleeve and both end walls must be entirely within the original solid.
    guard = cylinder(h-wall, h+depth+wall, (hole+wall)/math.cos(math.pi/96))
    outside = guard - body
    if outside.status() != md.Error.NoError or not outside.is_empty():
        raise ValueError('插销或孔位超出实体安全范围，请调整位置、长度或保留壁厚')
    pin = cylinder(h-wall/2, h+length, r)
    bore = cylinder(h-wall/2, h+depth, hole)
    return [lower + pin, upper - bore]


def verify_fit(meshes, plan):
    """Re-read STL vertices, check interference and the actual polygonal pin clearance."""
    md, np, _ = libraries()
    bodies = [solid(m) for m in meshes]
    for i, body in enumerate(bodies):
        for other in bodies[:i]:
            overlap = body ^ other
            if overlap.status() != md.Error.NoError or overlap.volume() > 1e-5:
                raise ValueError('分件存在装配干涉')
    result = dict(interference_mm3_max_allowed=1e-5, interference_check_passed=True,
                  physical_fit_verified=False, joint=None)
    j = plan.get('joint')
    if not j:
        return result
    rings = []
    for mesh, height, radius in zip(meshes, [j['length'], j['length']+j['end_gap']],
                                    [j['radius'], j['radius']+j['radial_gap']]):
        v = mesh.vertices
        radial = np.linalg.norm(v[:, :2]-[j['x'], j['y']], axis=1)
        ids = (abs(v[:, 2]-plan['height_mm']-height) < .001) & (abs(radial-radius) < .001)
        if ids.sum() < 96:
            raise ValueError('无法从导出零件复测插销或盲孔')
        rings.append((float(radial[ids].max()), float(radial[ids].min()), float(v[ids, 2].mean())))
    minimum = rings[1][1]*math.cos(math.pi/96)-rings[0][0]
    axial = rings[1][2]-rings[0][2]
    if minimum <= 0 or axial <= 0 or abs(axial-j['end_gap']) > .001:
        raise ValueError('实际复测间隙不足')
    result['joint'] = dict(min_radial_gap_bound_mm=minimum, measured_end_gap_mm=axial,
                           pin_radius_mm=rings[0][0], hole_radius_mm=rings[1][1])
    return result


def assemble(source, folder, plan):
    _, _, tm = libraries()
    shells = components(source, plan['size_mm'])
    validate(plan, len(shells))
    bodies = [solid(mesh) for mesh in shells]
    if plan['mode'] == 'plane':
        bodies = cut(bodies[0], plan)
    scene = tm.Scene()
    parts, saved = [], []
    for i, (name, body) in enumerate(zip(plan['names'], bodies)):
        mesh = mesh_of(body)
        path = folder / f'part-{i+1:02}.stl'
        mesh.export(path)
        loaded = tm.load_mesh(path, file_type='stl')
        if not math.isclose(loaded.volume, body.volume(), rel_tol=1e-5):
            raise ValueError('保存 STL 后零件体积发生变化')
        saved.append(loaded)
        parts.append(dict(name=name, file=path.name, sha256=sha(path), volume_mm3=float(loaded.volume)))
        mesh.vertices = mesh.vertices[:, [0, 2, 1]] * [1, 1, -1]
        mesh.visual.face_colors = ([49, 136, 161, 255], [227, 149, 68, 255], [120, 158, 87, 255])[i % 3]
        scene.add_geometry(mesh, node_name=name)
    result = verify_fit(saved, plan)
    scene.export(str(folder / 'assembly.glb'))
    C.dump(folder / 'assembly.json', dict(schema='fdm.assembly.v1', source_sha256=sha(source),
                                          plan=plan, parts=parts, fit=result, units='mm'))
