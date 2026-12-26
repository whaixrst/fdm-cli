"""Bounded CSG for independent solids. Coordinates and lengths are millimetres."""

SCHEMA = "fdm.csg.v1"
TOOLS = ["csg.build", "csg.measure", "csg.rotate"]


def vector(row, length, low=-500, high=500):
    return (
        isinstance(row, list)
        and len(row) == length
        and all(type(v) in (int, float) and low <= v <= high for v in row)
    )


def validate(goal, program):
    if (
        not isinstance(goal, dict)
        or set(goal) - {"bounds", "bed", "probes", "rotation"}
        or not vector(goal.get("bed"), 3, 1, 2000)
        or not isinstance(program, list)
        or not 1 <= len(program) <= 8
        or not isinstance(goal.get("bounds"), list)
        or len(goal["bounds"]) != len(program)
        or not isinstance(goal.get("probes"), list)
        or len(goal["probes"]) > 24
    ):
        raise ValueError("需要打印范围、各实体包围盒、探针和 1 至 8 个零件")
    for bound, part in zip(goal["bounds"], program):
        if (
            not vector(bound, 6)
            or min(bound[3:]) < 0.5
            or not isinstance(part, list)
            or not 1 <= len(part) <= 24
        ):
            raise ValueError("零件目标或程序长度无效")
        for i, row in enumerate(part):
            if (
                not isinstance(row, list)
                or not row
                or row[0] not in ("box", "cylinder", "cut", "bore")
                or (i == 0 and row[0] in ("cut", "bore"))
                or not vector(row[1:], 6 if row[0] in ("box", "cut") else 5)
                or min(row[4:]) < 0.25
            ):
                raise ValueError("仅允许有界的长方体、圆柱体及其差集")
    for row in goal["probes"]:
        if (
            not isinstance(row, list)
            or len(row) != 7
            or row[0] not in ("hole", "pin")
            or type(row[1]) is not int
            or not 0 <= row[1] < len(program)
            or not vector(row[2:], 5)
            or min(row[-2:]) < 0.25
        ):
            raise ValueError("圆柱探针无效")
    if "rotation" in goal:
        r = goal["rotation"]
        if (
            not vector(r, 5)
            or type(r[0]) is not int
            or not 0 <= r[0] < len(program)
            or len(program) < 2
            or not 1 <= abs(r[3]) <= 360
            or not 0.01 <= r[4] <= 10
        ):
            raise ValueError("旋转零件、轴线、角度或间隙无效")


def contract(goal):
    checks = ["bed", "dimensions", "glb", "probes", "separation", "stl", "valid"]
    if "rotation" in goal:
        checks.append("motion")
    return dict(
        schema=SCHEMA,
        planner="external",
        goal=goal,
        checks=checks,
        actions=TOOLS[:] if "rotation" in goal else TOOLS[:2],
    )


def build(folder, program):
    import cadquery as cq
    import trimesh

    solids = []
    for rows in program:
        body = None
        for op, x, y, z, *dims in rows:
            tool = (
                cq.Solid.makeBox(*dims, (x, y, z))
                if op in ("box", "cut")
                else cq.Solid.makeCylinder(*dims, (x, y, z))
            )
            if body is None:
                body = tool
            elif op in ("box", "cylinder"):
                body = body.fuse(tool)
            else:
                body = body.cut(tool)
        if len(body.Solids()) != 1:
            raise ValueError("每个零件必须是单个连通实体")
        solids.append(body.Solids()[0])
    shape = cq.Compound.makeCompound(solids)
    shape.exportStep(str(folder / "body.step"))
    shape.exportStl(str(folder / "body.stl"), tolerance=0.005, angularTolerance=0.05)
    mesh = trimesh.load(str(folder / "body.stl"), force="mesh")
    mesh.apply_transform([[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0], [0, 0, 0, 1]])
    (folder / "body.glb").write_bytes(
        trimesh.exchange.gltf.export_glb(mesh, include_normals=False)
    )


def validate_report(goal, report):
    import math

    checks = report.get("checks")
    if (
        not isinstance(checks, dict)
        or set(checks) != set(contract(goal)["checks"])
        or any(type(v) is not bool for v in checks.values())
        or not vector(report.get("size_mm"), 3, 0, 2000)
        or not isinstance(report.get("probes"), list)
        or len(report["probes"]) != len(goal["probes"])
        or any(type(v) is not bool for v in report["probes"])
        or checks["probes"] != all(report["probes"])
        or checks["bed"] != all(a <= b for a, b in zip(report["size_mm"], goal["bed"]))
    ):
        raise ValueError("机械验收证据不完整")
    boxes = report.get("bounds")
    if (
        not isinstance(boxes, list)
        or len(boxes) != len(goal["bounds"])
        or not all(vector(b, 6, -2000, 2000) and min(b[3:]) > 0 for b in boxes)
    ):
        raise ValueError("缺少零件尺寸证据")
    size = [
        round(max(b[i] + b[i + 3] for b in boxes) - min(b[i] for b in boxes), 5)
        for i in range(3)
    ]
    matches = all(
        abs(a - b) <= 1e-4
        for box, target in zip(boxes, goal["bounds"])
        for a, b in zip(box, target)
    )
    if checks["dimensions"] != matches or report["size_mm"] != size:
        raise ValueError("尺寸结论与复测不一致")
    if "rotation" in goal:
        _, _, _, angle, gap = goal["rotation"]
        if (
            report.get("samples") != math.ceil(abs(angle)) + 1
            or not vector([report.get("minimum_mm")], 1, 0, 4000)
            or checks["motion"] != (report["minimum_mm"] + 1e-6 >= gap)
            or "first_failure" not in report
            or checks["motion"] != (report["first_failure"] is None)
        ):
            raise ValueError("旋转采样结论不一致")
