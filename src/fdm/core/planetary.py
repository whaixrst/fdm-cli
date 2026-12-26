"""Plan and construct free or retained planetary gears using swept envelopes."""

from math import sin, radians
import re
from ..parts.package import write_3mf

SCHEMA = "fdm.planetary.v1"
SAMPLES = 720
CHECKS = {
    "valid",
    "dimensions",
    "bed",
    "clearance",
    "motion",
    "engagement",
    "colors",
    "exports",
}
FILES = ("body.3mf", "body.stl", "body.glb", "record.json")
BLUE = "#2666CE"
YELLOW = "#FFCA32"
PARTS = {
    "ring": BLUE,
    "sun": BLUE,
    "planet0": YELLOW,
    "planet1": YELLOW,
    "planet2": YELLOW,
}


def requirements(goal):
    return CHECKS | ({"retention", "bearing_gap"} if goal.get("carrier") else set())


def palette(goal):
    return goal.get("colors", PARTS)


def number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def program_for(goal):
    return dict(teeth=goal["teeth"], offset=round(goal["gap"] + 0.07, 5))


def validate(program):
    if (
        not isinstance(program, dict)
        or set(program) != {"teeth", "offset"}
        or type(program["teeth"]) is not int
        or program["teeth"] not in (12, 15, 18)
        or not number(program["offset"], 0.02, 1)
    ):
        raise ValueError("行星轮齿数限 12、15、18，包络偏移限 0.02–1 mm")


def proposal(text, params):
    if set(params) - {
        "carrier",
        "colors",
        "diameter",
        "bed",
        "height",
        "gap",
        "program",
        "attempts",
        "teeth",
    }:
        raise ValueError("未知齿轮参数")

    def field(name, pattern, default=None):
        values = re.findall(pattern + r"\s*([0-9.]+)\s*(?:毫米|mm)", text, re.I)
        return params.get(name, float(values[-1]) if values else default)

    diameter = field("diameter", "(?:直径|外径)")
    height = field("height", "(?:厚度|厚)", 8)
    gap = field("gap", "间隙", 0.3)
    bed = params.get("bed")
    if (
        not number(diameter, 90, 180)
        or not number(height, 4, 15)
        or not number(gap, 0.2, 0.5)
    ):
        raise ValueError("请确认外径 90–180、厚度 4–15、最小间隙 0.2–0.5 mm")
    if (
        not isinstance(bed, list)
        or len(bed) != 3
        or not all(
            number(v, x, 2000) for v, x in zip(bed, [diameter, diameter, height])
        )
    ):
        raise ValueError("缺少打印空间或模型超出可用打印范围")
    counts = re.findall(r"(\d+)\s*齿", text)
    supplied = params.get("program")
    if supplied is not None:
        validate(supplied)
    teeth = params.get(
        "teeth", int(counts[-1]) if counts else supplied["teeth"] if supplied else 15
    )
    if (
        type(teeth) is not int
        or teeth not in (12, 15, 18)
        or (supplied and supplied["teeth"] != teeth)
    ):
        raise ValueError("行星轮齿数需匹配目标，支持 12、15、18 齿")
    goal = dict(diameter=diameter, height=height, gap=gap, bed=bed, teeth=teeth)
    captive = params.get("carrier", "一体打印" in text or "保持架" in text)
    if type(captive) is not bool or (captive and height < 6):
        raise ValueError("带保持架的总厚度需要至少 6 mm")
    colors = dict(PARTS)
    if captive:
        colors["carrier"] = BLUE
    changes = params.get("colors", {})
    if (
        not isinstance(changes, dict)
        or set(changes) - set(colors)
        or any(
            not isinstance(v, str) or not re.fullmatch("#[0-9a-fA-F]{6}", v)
            for v in changes.values()
        )
    ):
        raise ValueError("零件和配色不匹配")
    colors.update({k: v.upper() for k, v in changes.items()})
    if len(set(colors.values())) > 4:
        raise ValueError("最多使用四种颜色")
    goal.update(carrier=captive, colors=colors)
    program = params.get("program", program_for(goal))
    validate(program)
    return dict(
        schema=SCHEMA,
        goal=goal,
        program=program,
        planner="external" if "program" in params else "rules",
        actions=["gear.envelope"]
        + (["gear.carrier"] if captive else [])
        + ["gear.color", "gear.motion"],
        checks=sorted(requirements(goal)),
    )


def angles(b):
    # Fixed carrier frame. Threefold modulation gives a closed, variable speed cycle.
    delta = 2 * sin(radians(3 * b))
    return -b + delta, (b + delta) / 3


def sections(goal, program):
    import numpy as np
    import manifold3d as m

    C = m.CrossSection
    r = goal["diameter"] * (14.5 if goal.get("carrier") else 16) / 110
    teeth = program["teeth"]
    t = np.arange(teeth * 20) * 2 * np.pi / (teeth * 20)
    radius = r * (1 + 0.05 * np.cos(3 * t) + 0.098 * np.cos(teeth * t))
    planet = C([np.c_[radius * np.cos(t), radius * np.sin(t)]])
    inner = []
    outer = []
    for i in range(360):
        a, c = angles(i)
        moved = planet.rotate(i).translate((2 * r, 0))
        inner.append(moved.rotate(-a))
        outer.append(moved.rotate(-c))

    def envelope(parts):
        return (
            C.batch_boolean(parts, m.OpType.Add)
            .simplify(0.005)
            .offset(program["offset"])
            .simplify(0.008)
        )

    sun = C.circle(r * 1.4, 120) - envelope(inner)
    sweep = envelope(outer)
    ring = C.circle(goal["diameter"] / 2, 240) - (
        sweep + sweep.rotate(120) + sweep.rotate(240) + C.circle(2 * r, 120)
    )
    parts = dict(ring=ring, sun=sun)
    for j in range(3):
        parts["planet" + str(j)] = planet.translate((2 * r, 0)).rotate(120 * j)
    return parts


def build(folder, goal, program):
    import trimesh
    import numpy as np

    validate(program)
    parts = {}
    from .capabilities import invoke
    from .carrier import solids

    profiles = sections(goal, program)
    if goal.get("carrier"):
        bodies = invoke("gear.carrier", "design", lambda: solids(goal, profiles))
    else:
        bodies = {name: p.extrude(goal["height"]) for name, p in profiles.items()}
    colors = palette(goal)
    for name, body in bodies.items():
        mesh = body.to_mesh()
        part = trimesh.Trimesh(
            mesh.vert_properties[:, :3], mesh.tri_verts, process=False
        )
        part.visual.vertex_colors = np.array(
            [*bytes.fromhex(colors[name][1:]), 255], dtype="uint8"
        )
        parts[name] = part
    invoke(
        "gear.color", "design", lambda: write_3mf(folder / "body.3mf", parts, colors)
    )
    trimesh.util.concatenate(list(parts.values())).export(folder / "body.stl")
    scene = trimesh.Scene(parts)
    scene.apply_transform([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]])
    scene.export(folder / "body.glb")
