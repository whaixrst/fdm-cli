"""Compare the exact ordered flat previews produced by core.surface."""


def arrays(raw):
    import numpy as np

    offset = 28 + int.from_bytes(raw[12:16], "little")
    return np.frombuffer(raw, dtype="<f4", offset=offset).reshape(2, -1, 3, 3)


def coverage(original, result):
    """A protected triangle must remain covered by equally oriented coplanar faces."""
    import numpy as np
    from manifold3d import CrossSection

    if len(original) * len(result) > 12000000:
        raise ValueError("保护区复测超出预算，请减少保护面或简化模型")
    normals = np.cross(result[:, 1] - result[:, 0], result[:, 2] - result[:, 0])
    for tri in original.astype(float):
        a, b, c = tri
        n = np.cross(b - a, c - a)
        if np.linalg.norm(n) < 1e-8:
            raise ValueError("保护区包含退化面")
        n /= np.linalg.norm(n)
        u = (b - a) / np.linalg.norm(b - a)
        basis = np.stack([u, np.cross(n, u)], axis=1)
        mask = (normals @ n > 0) & (np.abs((result - a) @ n).max(1) <= 1e-5)
        target = CrossSection([(tri - a) @ basis])
        if not mask.any() or target.area() <= 0:
            raise ValueError("保护区表面发生变化，请重新规划")
        actual = CrossSection(list((result[mask] - a) @ basis))
        if (target - actual).area() > max(1e-8, target.area() * 1e-7):
            raise ValueError("操作将破坏保护区表面，请重新规划")


def compare(before, after, protected, topology, units):
    import numpy as np

    a, old = arrays(before)
    b, new = arrays(after)

    def size(points):
        return np.ptp(points.reshape(-1, 3).astype(float), axis=0).round(5).tolist()

    result = dict(
        before=size(a),
        after=size(b),
        units=units,
        faces=[len(a), len(b)],
        protected=len(protected),
    )
    if topology:
        if protected:
            coverage(a[protected], b)
    else:
        if a.shape != b.shape:
            raise ValueError("候选面序变化，无法复核")
        moved = (a != b).any(axis=(1, 2))
        painted = (old != new).any(axis=(1, 2))
        if protected and (moved | painted)[protected].any():
            raise ValueError("修改会联动保护区，请重新选择或调整方案")
        result.update(moved=int(moved.sum()), painted=int(painted.sum()))
    return result


def screen_solids(data, mesh, config):
    """Y-up screening for explicit millimetre edits. The full DFAM gate still applies."""
    import math
    import numpy as np
    import trimesh
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from ..dfam.manufacturability import profile_config
    from .appearance import read_mesh

    profile = profile_config(config)
    if not profile or "target_max_dimension_mm" not in config:
        raise ValueError("请先核对项目打印尺寸设置")
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "source.glb"
        path.write_bytes(mesh)
        vertices, faces = read_mesh(path)
    if not np.isclose(
        profile["target_max_dimension_mm"],
        max(np.ptp(vertices, axis=0)),
        atol=1e-4,
        rtol=0,
    ):
        raise ValueError("修改后的最长边与打印尺寸设置不符，请先核对缩放")
    angle = profile["max_overhang_angle_deg"]

    def metrics(v, f):
        body = trimesh.Trimesh(v, f, process=False)
        if not body.is_volume:
            raise ValueError("无法复核非封闭实体的打印风险")
        # Exclude only triangles lying on the bed, not raised horizontal ledges.
        raised = body.triangles[:, :, 1].max(axis=1) > body.bounds[0, 1] + 1e-5
        down = body.face_normals[:, 1] < -math.cos(math.radians(angle))
        ratio = body.area_faces[raised & down].sum() / body.area
        return dict(
            bodies=int(body.body_count),
            downward_percent=round(float(ratio) * 100, 3),
            support_risk=bool(ratio > profile["max_downward_area_ratio"]),
        )

    return dict(
        angle=angle,
        before=metrics(data["vertices"], data["faces"]),
        after=metrics(vertices, faces),
    )
