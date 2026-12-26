"""Trusted interpreter for numeric box operations. No source evaluation or user paths."""

from pathlib import Path
import json
import sys

from .capabilities import invoke
from ..validators.organizer import measure


def validate(program):
    if not isinstance(program, list) or not 1 <= len(program) <= 16:
        raise ValueError("需要 1 到 16 条实体指令")
    for i, row in enumerate(program):
        if (
            not isinstance(row, list)
            or len(row) != 7
            or row[0] not in ("box", "cut", "add")
            or (row[0] == "box") != (i == 0)
            or any(type(x) not in (int, float) or not -500 <= x <= 500 for x in row[1:])
            or min(row[4:]) < 0.5
        ):
            raise ValueError("仅允许 box/cut/add 和有界数值坐标、尺寸")


def build(folder, program):
    import cadquery as cq
    import trimesh

    validate(program)
    for op, x, y, z, w, d, h in program:
        part = cq.Solid.makeBox(w, d, h, (x, y, z))
        if op == "box":
            body = part
        elif op == "cut":
            body = body.cut(part)
        else:
            body = body.fuse(part)
    if not body.Solids():
        raise ValueError("空实体")
    body.exportStep(str(folder / "body.step"))
    body.exportStl(str(folder / "body.stl"))
    mesh = trimesh.load(str(folder / "body.stl"), force="mesh")
    # STEP/STL are Z-up. glTF uses Y-up, as do the viewer and Blender importer.
    mesh.apply_transform([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]])
    (folder / "body.glb").write_bytes(
        trimesh.exchange.gltf.export_glb(mesh, include_normals=False)
    )
    return body


def main():
    if sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (45, 45))
        resource.setrlimit(resource.RLIMIT_FSIZE, (32 << 20, 32 << 20))
    data = json.load(sys.stdin)
    folder = Path.cwd()
    if "bounds" in data["goal"]:
        from . import mechanical
        from ..validators.mechanical import measure as inspect, rotate

        goal, program = data["goal"], data["program"]
        mechanical.validate(goal, program)
        invoke("csg.build", "design", lambda: mechanical.build(folder, program))
        report = invoke("csg.measure", "design", lambda: inspect(folder, goal))
        if "rotation" in goal:
            motion = invoke("csg.rotate", "design", lambda: rotate(folder, goal))
            report.update(motion)
            report["checks"]["motion"] = motion["first_failure"] is None
        if "slide" in goal:
            from ..validators.mechanical import translate

            result = invoke("csg.translate", "design", lambda: translate(folder, goal))
            report["translation"] = result
            report["checks"]["translation"] = result["passed"]
        (folder / "report.json").write_text(json.dumps(report, allow_nan=False))
        return
    if "diameter" in data["goal"]:
        from .planetary import build as gears
        from ..validators.motion import measure as motion

        invoke(
            "gear.envelope",
            "design",
            lambda: gears(folder, data["goal"], data["program"]),
        )
        report = invoke("gear.motion", "design", lambda: motion(folder, data["goal"]))
        (folder / "report.json").write_text(json.dumps(report))
        return
    invoke("solid.build", "design", lambda: build(folder, data["program"]))
    report = invoke("solid.measure", "design", lambda: measure(folder, data["goal"]))
    (folder / "report.json").write_text(json.dumps(report))


if __name__ == "__main__":
    main()
