"""Measure exported geometry without reading the CSG instructions."""

from itertools import combinations
import math


def solids(folder):
    import cadquery as cq

    return cq.importers.importStep(str(folder / "body.step")).val().Solids()


def bounds(part):
    b = part.BoundingBox()
    return [round(x, 5) for x in (b.xmin, b.ymin, b.zmin, b.xlen, b.ylen, b.zlen)]


def probe(parts, row):
    import cadquery as cq

    kind, index, x, y, z, radius, height = row
    inner = cq.Solid.makeCylinder(radius, height, (x, y, z))
    ring = cq.Solid.makeCylinder(radius + 0.1, height, (x, y, z)).cut(inner)
    solid, empty = (inner, ring) if kind == "pin" else (ring, inner)
    return (
        solid.cut(parts[index]).Volume() < 1e-5
        and empty.intersect(parts[index]).Volume() < 1e-5
    )


def measure(folder, goal):
    import numpy as np
    import trimesh

    parts = solids(folder)
    if len(parts) != len(goal["bounds"]):
        raise ValueError("STEP 零件数量不符")
    boxes = [bounds(part) for part in parts]
    size = [
        round(max(b[i] + b[i + 3] for b in boxes) - min(b[i] for b in boxes), 5)
        for i in range(3)
    ]
    probes = [probe(parts, row) for row in goal["probes"]]
    checks = dict(
        valid=all(s.isValid() and s.Volume() > 0 for s in parts),
        dimensions=bool(np.allclose(boxes, goal["bounds"], rtol=0, atol=1e-4)),
        probes=all(probes),
        bed=all(x <= y for x, y in zip(size, goal["bed"])),
        separation=all(a.distance(b) > 1e-6 for a, b in combinations(parts, 2)),
    )
    for ext in ("stl", "glb"):
        mesh = trimesh.load(str(folder / ("body." + ext)), force="mesh")
        if ext == "glb":
            mesh.apply_transform(
                [[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]]
            )
        mesh.merge_vertices()
        pieces = list(mesh.split(only_watertight=False))
        for part, box in zip(parts, boxes):
            match = next(
                (
                    i
                    for i, piece in enumerate(pieces)
                    if piece.is_volume
                    and np.allclose(piece.bounds[0], box[:3], atol=0.01, rtol=0)
                    and np.allclose(piece.extents, box[3:], atol=0.02, rtol=0)
                    and abs(piece.volume - part.Volume()) <= part.Volume() * 0.001
                ),
                None,
            )
            if match is None:
                break
            pieces.pop(match)
        checks[ext] = match is not None and not pieces
    return dict(checks=checks, size_mm=size, bounds=boxes, probes=probes)


def rotate(folder, goal):
    parts = solids(folder)
    index, x, y, degrees, gap = goal["rotation"]
    moving = parts.pop(index)
    steps = math.ceil(abs(degrees))
    minimum = math.inf
    failures = []
    for i in range(steps + 1):
        angle = degrees * i / steps
        pose = moving.rotate((x, y, 0), (x, y, 1), angle)
        for j, part in enumerate(parts):
            distance = pose.distance(part)
            if not math.isfinite(distance):
                raise ValueError("无法测量距离")
            minimum = min(minimum, distance)
            if distance + 1e-6 < gap:
                failures.append(
                    dict(angle=angle, other=j + int(j >= index), gap_mm=distance)
                )
    return dict(
        samples=steps + 1, minimum_mm=minimum, first_failure=next(iter(failures), None)
    )


def translate(folder, goal):
    """Sample a rigid stroke. Only a named snap partner may overlap in transit."""
    parts = solids(folder)
    index, *delta, gap = goal["slide"]
    snap = goal.get("snap")
    steps = math.ceil(math.hypot(*delta) * 2)
    peak = 0.0
    first = None
    minimum = math.inf
    for i in range(steps + 1):
        pose = parts[index].translate(tuple(x * i / steps for x in delta))
        for j, part in enumerate(parts):
            if j == index:
                continue
            if snap and j == snap[0] and 0 < i < steps:
                volume = pose.intersect(part).Volume()
                if not math.isfinite(volume):
                    raise ValueError("无法测量干涉体积")
                peak = max(volume, peak)
                if volume > snap[2] and first is None:
                    first = dict(step=i, other=j, overlap_mm3=volume)
                continue
            distance = pose.distance(part)
            if not math.isfinite(distance):
                raise ValueError("无法测量滑动间隙")
            minimum = min(minimum, distance)
            if distance + 1e-6 < gap and first is None:
                first = dict(step=i, other=j, gap_mm=distance)
    if snap and peak < snap[1] and first is None:
        first = dict(other=snap[0], peak_mm3=peak)
    return dict(
        samples=steps + 1,
        minimum_mm=minimum,
        peak_mm3=peak,
        first_failure=first,
        passed=first is None,
    )
