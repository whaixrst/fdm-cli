"""Measure the exported files independently of the constructive program."""


def measure(folder, goal):
    import cadquery as cq
    import numpy as np
    import trimesh

    shape = cq.importers.importStep(str(folder / "body.step")).val()
    solid = shape.Solids()
    bounds = shape.BoundingBox()
    size = [round(d, 5) for d in (bounds.xlen, bounds.ylen, bounds.zlen)]
    w, d, h = [goal[k] for k in ("width", "depth", "height")]
    t, n = goal["wall"], goal["cells"]
    span = (w - t) / n
    # Construct the acceptance envelope by addition of walls, not the worker's cuts.
    expected = cq.Solid.makeBox(w, d, t)
    for y in (0, d - t):
        expected = expected.fuse(cq.Solid.makeBox(w, t, h - t, (0, y, t)))
    for i in range(n + 1):
        expected = expected.fuse(
            cq.Solid.makeBox(t, d - 2 * t, h - t, (span * i, t, t))
        )
    expected = expected.clean()
    checks = dict(
        valid=shape.isValid() and len(solid) == 1,
        dimensions=size == [w, d, h],
        bed=all(x <= m for x, m in zip(size, goal["bed"])),
        cells=shape.cut(expected).Volume() < 0.001
        and expected.cut(shape).Volume() < 0.001,
    )
    for ext in ("stl", "glb"):
        mesh = trimesh.load(str(folder / ("body." + ext)), force="mesh")
        if ext == "glb":
            mesh.apply_transform(
                [[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]]
            )
        mesh.merge_vertices()
        checks[ext] = bool(
            mesh.is_volume
            and mesh.body_count == 1
            and np.allclose(mesh.bounds, [[0, 0, 0], [w, d, h]], atol=1e-4, rtol=0)
            and abs(mesh.volume - shape.Volume()) < max(0.01, shape.Volume() * 1e-5)
        )
    return dict(checks=checks, size_mm=size, volume_mm3=round(shape.Volume(), 3))
