"""Bounded edits of millimetre solids from a manual static GLB."""

from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ..adapters.silhouette import save_mesh
from ..validators.appearance import read_mesh
from .selection import geometry_surface

PREFIX = r"每单位1毫米[，,]"
NUMBER = r"([0-9]+(?:\.[0-9]+)?)"
OPERATIONS = {
    "move": r"沿([XYZ])移动([+-]?[0-9]+(?:\.[0-9]+)?)毫米",
    "scale": "零件缩放至" + NUMBER + "%",
    "delete": "删除零件",
    "union": "融合零件",
    "chamfer": "顶边倒角" + NUMBER + "毫米",
}


def operation(text):
    for name, pattern in OPERATIONS.items():
        m = re.fullmatch(PREFIX + pattern, text)
        if m:
            return name, m.groups()
    return "drill", ()


def chamfer(body, ids, distance):
    import numpy as np
    import trimesh

    w, h, d = body.extents
    if (
        body.body_count != 1
        or not np.isclose(body.volume, w * h * d, rtol=1e-7, atol=0)
        or ids != np.where(body.face_normals[:, 1] > 0.99999)[0].tolist()
        or not 0 < distance < min(w / 2, h, d / 2)
    ):
        raise ValueError("请选择轴对齐实心长方体的完整顶面，倒角须小于高度和半边长")
    center = body.bounds.mean(0)
    points = [
        [i * (w / 2 - inset), y, j * (d / 2 - inset)]
        for i in (-1, 1)
        for j in (-1, 1)
        for inset, y in ((0, -h / 2), (0, h / 2 - distance), (distance, h / 2))
    ]
    result = trimesh.convex.convex_hull(np.array(points) + center)
    removed = (w + d) * distance**2 - 4 * distance**3 / 3
    if not np.isclose(body.volume - result.volume, removed, rtol=1e-5, atol=1e-7):
        raise ValueError("倒角体积复测失败")
    return [result]


def modify(data, ids, text):
    import numpy as np
    import trimesh

    name, args = operation(text)
    body = trimesh.Trimesh(data["vertices"], data["faces"], process=False)
    if not body.is_volume or np.abs(body.bounds).max() > 1000:
        raise ValueError("需要封闭且法向一致的毫米实体")
    if name == "chamfer":
        pieces = chamfer(body, ids, float(args[0]))
    else:
        groups = trimesh.graph.connected_components(
            body.face_adjacency, nodes=np.arange(len(body.faces))
        )
        if len(groups) > 24:
            raise ValueError("最多同时核对 24 个实体")
        selected, other = [], []
        mask = np.zeros(len(body.faces), dtype=bool)
        mask[ids] = True
        for faces in groups:
            if mask[faces].any() != mask[faces].all():
                raise ValueError("请使用连通零件选择完整封闭实体")
            part = body.submesh([faces], append=True, repair=False)
            if not part.is_volume:
                raise ValueError("请使用连通零件选择完整封闭实体")
            (selected if mask[faces].all() else other).append(part)
        if name == "union":
            if len(selected) != 2:
                raise ValueError("请只选择两个有共同体积的零件")
            shared = trimesh.boolean.intersection(selected, engine="manifold")
            if shared.is_empty:
                raise ValueError("请选两个部分重叠的零件")
            overlap = shared.volume
            union = trimesh.boolean.union(selected, engine="manifold")
            volumes = [part.volume for part in selected]
            if (
                not 0.001 < overlap < min(volumes) - 0.001
                or union.body_count != 1
                or not np.isclose(union.volume, sum(volumes) - overlap, rtol=1e-5)
            ):
                raise ValueError("融合需要两个部分重叠且可连成一体的实体")
            pieces = other + [union]
        else:
            if len(selected) != 1 or not other:
                raise ValueError("请选一个完整零件，并保留至少一个其他零件")
            part = selected[0]
            if name == "move":
                amount = float(args[1])
                if not 0 < abs(amount) <= 500:
                    raise ValueError("请给出非零且不超过 500 mm 的位移")
                part.apply_translation(np.eye(3)["XYZ".index(args[0])] * amount)
            elif name == "scale":
                ratio = float(args[0]) / 100
                if not 0.1 <= ratio <= 3 or ratio == 1:
                    raise ValueError("缩放范围 10% 至 300%，且须改变大小")
                center = part.bounds.mean(0)
                part.vertices = (part.vertices - center) * ratio + center
            elif name != "delete":
                raise ValueError("未识别整件操作")
            pieces = other + ([] if name == "delete" else [part])
    for i, part in enumerate(pieces):
        for other in pieces[:i]:
            if (
                np.all(part.bounds[0] <= other.bounds[1])
                and np.all(other.bounds[0] <= part.bounds[1])
                and trimesh.boolean.intersection(
                    [part, other], engine="manifold"
                ).volume
                > 1e-6
            ):
                raise ValueError("零件发生干涉，请调整位移或缩放比例")
    target = trimesh.util.concatenate(pieces)
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "source.glb"
        save_mesh(path, target.vertices, target.faces)
        v, f = read_mesh(path)
        actual = trimesh.Trimesh(v, f, process=False)
        if (
            not actual.is_volume
            or actual.body_count != len(pieces)
            or not np.array_equal(f, target.faces)
            or not np.allclose(v, target.vertices, atol=1e-4, rtol=0)
            or not np.isclose(actual.volume, target.volume, rtol=1e-5, atol=0)
        ):
            raise ValueError("导出后的零件几何或体积复测失败")
        return (
            path.read_bytes(),
            text + f" · 复测 {len(pieces)} 个实体",
            geometry_surface(v, f),
        )
