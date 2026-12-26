"""Cross-section tests on the exported planar solids, not the design curves."""

from zipfile import ZipFile
from xml.etree import ElementTree as ET
from ..core.planetary import palette, angles, SAMPLES
from ..core.carrier import gear_height


def read_parts(folder):
    import trimesh

    with ZipFile(folder / "body.3mf") as archive:
        doc = ET.fromstring(archive.read("3D/3dmodel.model"))
    bases = [v.get("displaycolor") for v in doc.findall(".//{*}base")]
    objects = doc.findall(".//{*}object")
    items = doc.findall(".//{*}item")
    if (
        doc.get("unit") != "millimeter"
        or len(objects) not in (5, 6)
        or len(set(o.get("name") for o in objects)) != len(objects)
        or [o.get("id") for o in objects] != [i.get("objectid") for i in items]
        or any("transform" in i.attrib for i in items)
    ):
        raise ValueError("装配清单不完整")
    parts = {}
    colors = {}
    for obj in objects:
        name = obj.attrib["name"]
        colors[name] = bases[int(obj.attrib["pindex"])]
        vertices = [
            [float(row.attrib[k]) for k in "xyz"] for row in obj.findall(".//{*}vertex")
        ]
        faces = [
            [int(row.attrib[k]) for k in ("v1", "v2", "v3")]
            for row in obj.findall(".//{*}triangle")
        ]
        parts[name] = trimesh.Trimesh(vertices, faces, process=False)
    return parts, colors


def measure(folder, goal):
    import numpy as np
    import trimesh
    import manifold3d as m

    parts, colors = read_parts(folder)
    if set(parts) != set(palette(goal)):
        raise ValueError("缺失或未知的装配零件")
    captive = goal.get("carrier", False)
    depth = gear_height(goal) if captive else goal["height"]
    profiles = {}
    bodies = {}
    size = [goal["diameter"]] * 2 + [goal["height"]]
    for name, part in parts.items():
        raw = m.Mesh(
            np.array(part.vertices, dtype="float32"),
            np.array(part.faces, dtype="uint32"),
        )
        bodies[name] = m.Manifold(raw)
        profiles[name] = bodies[name].slice(depth * 0.75).simplify(0.0001)
    stl = trimesh.load(folder / "body.stl", force="mesh")
    glb = trimesh.load(folder / "body.glb", force="mesh")
    glb.apply_transform([[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]])

    def signature(mesh):
        return sorted(
            tuple(np.round(np.r_[p.bounds.flatten(), p.volume], 3))
            for p in mesh.split(only_watertight=False)
        )

    ref = trimesh.util.concatenate(list(parts.values()))
    checks = dict(
        valid=all(
            p.is_volume
            and p.body_count == 1
            and (n == "carrier" or len(profiles[n].decompose()) == 1)
            and np.allclose(
                p.bounds[:, 2], [0, goal["height"] if n == "carrier" else depth]
            )
            for n, p in parts.items()
        ),
        exports=all(
            mesh.is_volume and signature(mesh) == signature(ref) for mesh in (glb, stl)
        ),
        colors=colors == palette(goal),
        dimensions=bool(np.allclose(ref.extents, size, atol=0.0001, rtol=0)),
        bed=bool(np.all(ref.extents <= np.array(goal["bed"]) + 1e-5)),
    )
    gap = goal["gap"]
    pair = [profiles["sun"], profiles["ring"]]
    expanded = [p.offset(gap) for p in pair]
    contact = [p.offset(gap + 0.24) for p in pair]
    # Check all three planets. Bounding disks exclude planet-planet collisions at every angle.
    planets = []
    r = goal["diameter"] * (29 if captive else 32) / 110
    for i in range(3):
        local = profiles["planet" + str(i)].rotate(-120 * i).translate((-r, 0))
        planets.append(local)
    max_radius = max(
        np.linalg.norm(p, axis=1).max() for part in planets for p in part.to_polygons()
    )
    if 2 * max_radius + gap >= np.sqrt(3) * r:
        raise ValueError("行星轮运动包络重叠")
    bearings = {}
    if captive:
        frame = bodies["carrier"]
        for name, body in bodies.items():
            if name == "carrier":
                continue
            clearance = frame.min_gap(body, 2.0)
            stops = [(frame ^ body.translate((0, 0, z))).volume() for z in (-1.4, 1.4)]
            bearings[name] = dict(
                gap_mm=round(clearance, 5),
                stop_overlap_mm3=[round(x, 4) for x in stops],
            )
        checks["retention"] = all(
            min(v["stop_overlap_mm3"]) > 0.1 for v in bearings.values()
        )
        checks["bearing_gap"] = all(v["gap_mm"] >= gap for v in bearings.values())
    hits = thin = loose = 0
    first = None
    samples = SAMPLES
    for i in range(samples):
        b = i * 360 / samples
        a, c = angles(b)
        for j, p in enumerate(planets):
            moved = p.rotate(b).translate((r, 0))
            for k, angle in enumerate((a, c)):
                relative = moved.rotate(120 * j - angle)
                if (relative ^ pair[k]).area() > 1e-6:
                    hits += 1
                if (relative ^ expanded[k]).area() > 1e-6:
                    thin += 1
                if (relative ^ contact[k]).is_empty():
                    loose += 1
                if first is None and (hits or thin or loose):
                    first = dict(angle=b, planet=j, mate=("sun", "ring")[k])
    checks.update(motion=hits == 0, clearance=thin == 0, engagement=loose == 0)
    return dict(
        checks=checks,
        size_mm=ref.extents.round(4).tolist(),
        samples=samples,
        collisions=hits,
        under_gap=thin,
        out_of_reach=loose,
        first_failure=first,
        physical_test=None,
        bearings=bearings,
        pitch_radius_mm=r,
        bridge_span_mm=round(max(r - 6, goal["diameter"] / 2 - r - 4.8), 2)
        if captive
        else None,
        contours={
            name: [p.round(5).tolist() for p in shape.to_polygons()]
            for name, shape in profiles.items()
        },
    )


def validate_report(goal, report):
    """Check measured values against verdicts at creation and on later verification."""
    from math import isfinite
    from ..core.planetary import PARTS, requirements

    checks = report.get("checks")
    if (
        not isinstance(checks, dict)
        or set(checks) != requirements(goal)
        or any(type(v) is not bool for v in checks.values())
        or report.get("samples") != SAMPLES
        or any(
            type(report.get(key)) is not int
            or not 0 <= report[key] <= SAMPLES * 6
            or checks[check] != (report[key] == 0)
            for key, check in (
                ("collisions", "motion"),
                ("under_gap", "clearance"),
                ("out_of_reach", "engagement"),
            )
        )
    ):
        raise ValueError("运动采样证据不完整")
    if not goal.get("carrier"):
        return

    def measured(v):
        return type(v) in (int, float) and v >= 0 and isfinite(v)

    bearings = report.get("bearings")
    span = report.get("bridge_span_mm")
    if (
        not isinstance(bearings, dict)
        or set(bearings) != set(PARTS)
        or not measured(span)
        or not span
    ):
        raise ValueError("保持架复测证据不完整")
    for row in bearings.values():
        stops = row.get("stop_overlap_mm3") if isinstance(row, dict) else None
        if (
            not isinstance(stops, list)
            or len(stops) != 2
            or not all(map(measured, stops))
            or not measured(row.get("gap_mm"))
        ):
            raise ValueError("保持架测量值无效")
    if checks["retention"] != all(
        min(row["stop_overlap_mm3"]) > 0.1 for row in bearings.values()
    ) or checks["bearing_gap"] != all(
        row["gap_mm"] >= goal["gap"] for row in bearings.values()
    ):
        raise ValueError("保持架复测结论与测量值不符")
