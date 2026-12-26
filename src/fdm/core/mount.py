"""Y-up mesh fixtures in millimetres, using explicit tool volumes."""

from pathlib import Path
from tempfile import TemporaryDirectory
import re

from ..adapters.silhouette import save_mesh
from ..validators.appearance import read_mesh


def validate(base):
    if (
        not isinstance(base, dict)
        or set(base) != {"width", "depth", "height", "pitch", "diameter", "frame"}
        or any(type(v) not in (int, float) or not 1 <= v <= 500 for v in base.values())
        or base["pitch"] + base["diameter"] + 2 > base["width"]
        or base["pitch"] < base["diameter"] + 1
        or base["diameter"] + 2 > base["depth"]
    ):
        raise ValueError("请核对底板、孔距、孔径与边缘余量")


def drill(body, spec, center, low, high):
    import trimesh
    from math import pi

    tools = []
    for side in (-1, 1):
        hole = trimesh.creation.cylinder(
            radius=spec["diameter"] / 2, height=high - low + 2, sections=96
        )
        hole.apply_transform(trimesh.transformations.rotation_matrix(pi / 2, [1, 0, 0]))
        hole.apply_translation(
            [center[0] + side * spec["pitch"] / 2, (low + high) / 2, center[2]]
        )
        tools.append(hole)
    result = trimesh.boolean.difference([body, *tools], engine="manifold")
    delta = sum(h.volume for h in tools) * (high - low) / (high - low + 2)
    if (
        not result.is_volume
        or result.body_count != 1
        or result.euler_number != body.euler_number - 4
        or abs(body.volume - result.volume - delta) > max(0.01, delta * 0.001)
    ):
        raise ValueError("双孔贯通或保护区域复测失败")
    return result, tools


def reread(folder, result, tools):
    import trimesh
    import numpy as np

    path = folder / "source.glb"
    save_mesh(path, result.vertices, result.faces)
    v, f = read_mesh(path)
    actual = trimesh.Trimesh(v, f)
    if (
        not actual.is_volume
        or actual.body_count != 1
        or not np.allclose(actual.bounds, result.bounds, rtol=0, atol=0.0001)
        or actual.euler_number != result.euler_number
        or abs(actual.volume - result.volume) > max(0.01, result.volume * 0.00001)
    ):
        raise ValueError("导出实体与目标不一致")
    for hole in tools:
        if (
            abs(trimesh.boolean.intersection([actual, hole], engine="manifold").volume)
            > 0.001
        ):
            raise ValueError("导出孔被堵塞")
    return v, f, actual


def combine(folder, vertices, faces, spec):
    import trimesh
    import numpy as np

    validate(spec)
    shell = trimesh.Trimesh(vertices * spec["frame"], faces)
    if not shell.is_volume or shell.body_count != 1:
        raise ValueError("外观需要单个封闭实体")
    width, depth, height = (spec[k] for k in ("width", "depth", "height"))
    top = float(shell.bounds[0, 1]) + min(1, height / 2)
    center = [0, top - height / 2, 0]
    plate = trimesh.creation.box([width, height, depth]).apply_translation(center)
    inner = (spec["pitch"] - spec["diameter"]) / 2
    if inner < np.abs(shell.bounds[:, 0]).max() + 0.5:
        raise ValueError("安装孔与外观投影重叠，请调整孔距或底板尺寸")
    joint = trimesh.boolean.intersection([shell, plate], engine="manifold").volume
    if joint <= 0.01:
        raise ValueError("外观与底板缺少可靠连接")
    union = trimesh.boolean.union([shell, plate], engine="manifold")
    result, tools = drill(union, spec, center, top - height, top)
    _, _, actual = reread(folder, result, tools)
    # Check the appearance independently of the construction outside the joint.
    if (
        abs(trimesh.boolean.difference([shell, actual], engine="manifold").volume)
        > 0.01
    ):
        raise ValueError("外观保护失败")
    return dict(
        connected=True,
        joint_mm3=float(joint),
        holes=2,
        size_mm=float(max(actual.extents)),
        plate_mm=[width, depth, height],
        pitch_mm=spec["pitch"],
        diameter_mm=spec["diameter"],
    )


def modify(data, selected, text):
    import numpy as np
    import trimesh
    from .selection import geometry_surface

    m = re.fullmatch(
        r"每单位1毫米[，,]顶部加厚([0-9.]+)毫米[，,]开两个直径([0-9.]+)毫米的通孔[，,]孔距([0-9.]+)毫米",
        text,
    )
    if not m:
        raise ValueError("请明确模型单位、顶部加厚量、孔径与孔距")
    amount, diameter, pitch = map(float, m.groups())
    original = trimesh.Trimesh(data["vertices"], data["faces"], process=False)
    if (
        not original.is_volume
        or original.body_count != 1
        or not original.is_watertight
        or not np.all(
            np.isclose(np.abs(original.face_normals[:, 1]), 0, atol=1e-6)
            | np.isclose(np.abs(original.face_normals[:, 1]), 1, rtol=0, atol=1e-6)
        )
        or np.abs(original.bounds).max() > 1000
    ):
        raise ValueError("请使用单个封闭、沿 Y 轴直拉伸的无材质板件")
    top = np.where(original.face_normals[:, 1] > 0.99999)[0].tolist()
    if selected != top:
        raise ValueError("请只选择完整顶面，保留侧面与孔外底面")
    width, height, depth = map(float, original.extents)
    spec = dict(
        width=width,
        height=amount,
        depth=depth,
        frame=height,
        pitch=pitch,
        diameter=diameter,
    )
    validate(spec)
    low, high = original.bounds[:, 1]
    center = original.bounds.mean(0)
    ys = original.vertices[:, 1]
    upper = np.isclose(ys, high, atol=1e-5, rtol=0)
    if not np.all(upper | np.isclose(ys, low, atol=1e-5, rtol=0)):
        raise ValueError("板件必须等厚，不能包含台阶或倒角")
    thick = original.copy()
    thick.vertices[upper, 1] += amount
    added = original.area_faces[top].sum() * amount
    if not thick.is_volume or not np.isclose(
        thick.volume - original.volume, added, rtol=1e-5
    ):
        raise ValueError("顶面拉伸量或实体检查失败")
    # Check the actual top perimeter, including inner loops, independently of hole spacing.
    edges, counts = np.unique(
        original.edges_sorted.reshape(-1, 3, 2)[top].reshape(-1, 2),
        axis=0,
        return_counts=True,
    )
    a, b = original.vertices[edges[counts == 1]][:, :, [0, 2]].transpose(1, 0, 2)
    line = b - a
    for side in (-1, 1):
        diff = center[[0, 2]] + [side * pitch / 2, 0] - a
        t = np.clip((diff * line).sum(1) / (line * line).sum(1), 0, 1)
        if (
            np.linalg.norm(diff - line * t[:, None], axis=1).min()
            < diameter / 2 + 1 - 1e-5
        ):
            raise ValueError("孔边与板件轮廓的间距不足 1 毫米")
    result, tools = drill(thick, spec, center, low, high + amount)
    with TemporaryDirectory() as tmp:
        v, f, actual = reread(Path(tmp), result, tools)
        if abs(actual.bounds[1, 1] - high - amount) > 0.0001:
            raise ValueError("加厚量复测失败")
        if (
            abs(
                trimesh.boolean.difference(
                    [original, actual, *tools], engine="manifold"
                ).volume
            )
            > 0.001
        ):
            raise ValueError("保护区域材料缺失")
        mesh = (Path(tmp) / "source.glb").read_bytes()
    return (
        mesh,
        f"顶部 +{amount:g} mm，沿 X 居中开两个竖直通孔，直径 {diameter:g} mm，孔距 {pitch:g} mm，底面仅孔口改变",
        geometry_surface(v, f),
    )


def modified_size(mesh):
    import numpy as np

    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "source.glb"
        path.write_bytes(mesh)
        vertices, _ = read_mesh(path)
        return max(np.ptp(vertices, axis=0))
