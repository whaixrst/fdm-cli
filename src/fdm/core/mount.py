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
    if not np.isfinite(joint) or joint <= 0.01:
        raise ValueError("外观与底板缺少可靠连接")
    union = trimesh.boolean.union([shell, plate], engine="manifold")
    result, tools = drill(union, spec, center, top - height, top)
    _, _, actual = reread(folder, result, tools)
    # Check the appearance independently of the construction outside the joint.
    remainder = trimesh.boolean.difference([shell, actual], engine="manifold")
    # Coincident surfaces can leave zero-volume triangles with no defined centroid.
    missing = (
        0.0
        if remainder.is_empty
        else trimesh.triangles.mass_properties(
            remainder.triangles, center_mass=np.zeros(3), skip_inertia=True
        ).volume
    )
    if not np.isfinite(missing) or abs(missing) > 0.01:
        raise ValueError("外观保护失败")
    return dict(
        connected=True,
        appearance_clearance_mm=round(
            float(inner - np.abs(shell.bounds[:, 0]).max()), 5
        ),
        edge_clearance_mm=(width - spec["pitch"] - spec["diameter"]) / 2,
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


def hole_faces(vertices, faces, spec):
    """Identify the two cylindrical walls from frozen dimensions, never from face order."""
    import numpy as np

    tri = vertices[faces].astype(float)
    walls = {}
    for side, sign in (("left", -1), ("right", 1)):
        radial = np.hypot(tri[:, :, 0] - sign * spec["pitch_mm"] / 2, tri[:, :, 2])
        mask = (np.abs(radial - spec["diameter_mm"] / 2) < 1e-4).all(axis=1)
        mask &= np.ptp(tri[:, :, 1], axis=1) > 1e-5
        walls[side] = np.where(mask)[0].tolist()
    return walls


def revision(project, selection_id):
    """Resolve an explicit request against the active immutable hybrid candidate."""
    from . import dialogue, candidates
    from .runtime import load_run
    from .selection import read_selection, load_surface, resolve

    state = dialogue.conversation(project)
    messages = state["messages"]
    row = messages[-1] if messages else {}
    text = row.get("text", "")
    if (
        len(messages) >= 2
        and row.get("role") == "agent"
        and row["kind"] == "proposal"
        and not row.get("target")
        and row["reply_to"] == messages[-2]["id"]
        and row["binding"] == state["binding"]
    ):
        row = messages[-2]
    if (
        row.get("role") != "user"
        or row["binding"] != state["binding"]
        or not selection_id
        or row.get("selection_id") != selection_id
    ):
        raise ValueError("底座选区或版本已变化，请重新选择")
    run = state["binding"]["run_id"]
    meta, _, _, data = load_surface(project, run)
    selection = read_selection(project, selection_id)
    area = resolve(meta, selection, data)
    if not area.get("hole_sides"):
        raise ValueError("请仅选安装孔内壁，说明双孔孔距或孔径，单位毫米")
    m = re.fullmatch(
        r"(?:双孔|安装孔)?(孔距|孔径)(?:改为|设为|调整为)([0-9]+(?:\.[0-9]+)?)(?:毫米|mm)",
        re.sub(r"\s+", "", text).rstrip("。"),
    )
    if not m:
        raise ValueError("两孔对称联动，请明确孔距或孔径目标值，单位毫米")
    _, manifest, _ = load_run(project, run)
    key = manifest["candidate_id"]
    _, record = candidates.read(project, key)
    if record["files"]["source.glb"] != meta["source"]:
        raise ValueError("原底座候选已经变化")
    previous = record["origin"]["plan"]
    goal = previous["goal"]
    param = "pitch" if m[1] == "孔距" else "diameter"
    amount = float(m[2])
    if goal["base"][param] == amount:
        raise ValueError("安装孔尺寸没有变化")
    info = dict(
        parent=key,
        selection=selection_id,
        previous=record["origin"]["base"],
        sides=area["hole_sides"],
        protected=len(selection.get("protected", [])),
        parameter=param,
    )
    return dict(goal, base={**goal["base"], param: amount}), info, previous


def check_revision(project, folder, revision):
    from .selection import read_selection
    from .candidates import read
    from ..validators.spatial import coverage

    selection = read_selection(project, revision["selection"])
    if selection.get("protected"):
        original, _ = read(project, revision["parent"])
        v, f = read_mesh(original / "source.glb")
        a, b = read_mesh(folder / "source.glb")
        coverage(v[f[selection["protected"]]], a[b])
