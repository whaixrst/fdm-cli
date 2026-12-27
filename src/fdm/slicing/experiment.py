"""Bounded local comparisons. These archives never satisfy a release gate."""

import json
from zipfile import ZipFile

from ..core.artifact import sha
from . import preflight
from ..validators import support
from .motion import MAX_GCODE_BYTES, scan_plate, supports_bambu_controls


def verify(row, profile, pattern):
    if (
        row["printer"]["printer_model"] != profile["printer"]
        or row["layer_mm"] != profile["layer"]
        or row["printer"]["nozzle_diameter_mm"] != [profile["nozzle"]]
        or row["plates"][0]["materials"][0]["material"] != profile["material"]
        or row["support"] is not profile["support"]
        or row["pattern"] != pattern
    ):
        raise ValueError("切片工程的设备、材料或工艺与本轮预设不一致")


def check_archive(path, digest):
    if not path.is_file() or sha(path) != digest:
        raise ValueError("试算工程或刀路缺失或已替换，请重新核对")


def model_frame(archive_path, mesh, pose, *, object_id=None):
    """Only accept a single build instance with bed-plane rotation of the oriented STL."""
    import numpy as np
    from .package_receipt import _xml

    with ZipFile(archive_path) as z:
        root = _xml(z, "3D/3dmodel.model")
        items = root.findall(".//{*}item")
        instances = root.findall(".//{*}object")
        if object_id is not None:
            items = [i for i in items if i.get("objectid") == object_id]
            instances = [i for i in instances if i.get("id") == object_id]
        components = [c for obj in instances for c in obj.findall(".//{*}component")]
        if len(items) != 1 or len(components) != 1 or root.get("unit") != "millimeter":
            raise ValueError("需要毫米单位单实例切片工程")
        item, component = items[0], components[0]
        name = component.get(
            "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}path", ""
        ).lstrip("/")
        if not name or name not in z.namelist():
            raise ValueError("缺少切片网格")
        doc = _xml(z, name)
        objects = doc.findall(".//{*}object")
        if (
            len(instances) != 1
            or len(objects) != 1
            or objects[0].get("id") != component.get("objectid")
            or doc.get("unit") != "millimeter"
            or len(doc.findall(".//{*}mesh")) != 1
            or instances[0].get("id") != item.get("objectid")
        ):
            raise ValueError("工程对象与构建实例不匹配")
        placement = np.eye(4)
        for node in (component, item):
            matrix = np.array(
                [float(x) for x in node.get("transform", "").split()]
            ).reshape(4, 3)
            rotation = matrix[:3]
            if (
                not np.isfinite(matrix).all()
                or not np.allclose(rotation @ rotation.T, np.eye(3), atol=1e-7, rtol=0)
                or not np.allclose(rotation[2], [0, 0, 1], atol=1e-7, rtol=0)
                or np.linalg.det(rotation) < 0
            ):
                raise ValueError("工程改变了指定打印方向或比例")
            step = np.eye(4)
            step[:3, :] = matrix.T
            placement = step @ placement
        vertices = np.array(
            [[float(v.attrib[k]) for k in "xyz"] for v in doc.findall(".//{*}vertex")]
        )
        faces = np.array(
            [
                [int(t.attrib[k]) for k in ("v1", "v2", "v3")]
                for t in doc.findall(".//{*}triangle")
            ]
        )
        if (
            len(faces) != len(mesh.faces)
            or faces.min() < 0
            or faces.max() >= len(vertices)
        ):
            raise ValueError("工程面数或索引不一致")
        actual = vertices[faces]
        delta = actual[0, 0] - mesh.triangles[0, 0]
        if not np.allclose(actual - delta, mesh.triangles, atol=0.0001, rtol=0):
            raise ValueError("工程三角面与定向模型不一致")
        transform = np.array(pose, dtype=float)
        transform[:3, 3] += delta
        return np.linalg.inv(placement @ transform).tolist()


def locate(rows, inverse):
    """Map annotated deposition segments to the source STL in millimetres."""
    import numpy as np

    for row in rows:
        points = [
            (a, b, row["z"], 1)
            for x, y, u, v, _, k in row["segments"]
            if k in ("overhang", "bridge")
            for a, b in ((x, y), (u, v))
        ]
        if points:
            source = (np.array(points) @ np.array(inverse).T)[:, :3]
            row["region_mm"] = [
                f(axis=0).round(2).tolist() for f in (source.min, source.max)
            ]


def compare(exe, files, path, value, folder):
    process = json.loads(files["process"])
    initial = process.get("sparse_infill_pattern")
    if not isinstance(initial, str) or not initial:
        raise ValueError("工艺预设缺少填充图案")
    rows = []
    for index, pattern in enumerate(
        (initial, "gyroid" if initial != "gyroid" else "grid")
    ):
        preset = dict(process, sparse_infill_pattern=pattern)
        inputs = dict(files, process=json.dumps(preset).encode())
        archive = folder / f"{index}.3mf"
        row = preflight.slice_copy(
            exe, inputs, path, value["screen"]["transform"], archive=archive
        )
        verify(row, value["profile"], pattern)
        check_archive(archive, row["audit"]["sliced_sha256"])
        row["preparation"] = support.recommend(value["screen"], row["plates"])
        rows.append(row)
    if rows[0]["oriented_stl_sha256"] != rows[1]["oriented_stl_sha256"]:
        raise ValueError("两轮模型不同，无法比较")
    choice = min(
        range(2),
        key=lambda i: (
            support.priority(rows[i]),
            len(rows[i]["warning"]),
            rows[i]["time_s"],
            rows[i]["total_g"],
        ),
    )
    return dict(
        rounds=rows,
        selected=choice,
        baseline=value["baseline"],
        reason="先排查支撑困料风险，再比较警告数、预计耗时和用料。相同时保留原工艺。填充变化对强度的影响需另验。",
        manufacturing=False,
        physical_print_verified=False,
    )


def layers(stream, profile, *, heights=None):
    rows = {}
    count = 0

    def add(z, start, end, tool, feature, motion):
        nonlocal count
        if heights is not None and z not in heights:
            return
        count += 1
        if count > 250000 or len(rows) > 5000:
            raise ValueError("刀路超过交互预览上限")
        kind = next(
            (
                k
                for k in ("support", "bridge", "overhang", "flush", "wipe")
                if k in feature
            ),
            "model",
        )
        layer = rows.setdefault(z, dict(z=z, segments=[], arcs=0))
        if not feature or feature == "custom":
            layer["unlabelled"] = True
        layer["segments"].append([*start, *end, tool, kind])
        layer["arcs"] += motion != "1"

    scan_plate(stream, MAX_GCODE_BYTES, 15, profile, on_segment=add)
    if not rows:
        raise ValueError("没有可预览的沉积线段")
    return [rows[z] for z in sorted(rows)]


def preview(path, audit, plate, *, heights=None):
    if type(plate) is not int or not 0 <= plate < len(audit["gcode_files"]):
        raise ValueError("未知盘号")
    check_archive(path, audit["sliced_sha256"])
    with ZipFile(path) as archive:
        with archive.open(audit["gcode_files"][plate]["member"]) as stream:
            result = layers(stream, supports_bambu_controls(archive), heights=heights)
    check_archive(path, audit["sliced_sha256"])
    return result


def color_cost(path, row):
    """Tool transitions between deposited paths, including layer boundaries."""
    from .package_receipt import _read, printer_profile
    from ..parts.assembly import number

    previous = None
    transitions = {}

    def observe(z, start, end, tool, feature, motion):
        nonlocal previous
        if previous is not None and tool != previous:
            pair = previous, tool
            transitions[pair] = transitions.get(pair, 0) + 1
        previous = tool

    with ZipFile(path) as archive:
        settings = json.loads(_read(archive, "Metadata/project_settings.config"))
        _, slots = printer_profile(settings)
        with archive.open(row["plates"][0]["member"]) as stream:
            scan_plate(
                stream,
                MAX_GCODE_BYTES,
                15,
                supports_bambu_controls(archive),
                on_segment=observe,
            )
    matrix = settings.get("flush_volumes_matrix")
    factor = settings.get("flush_multiplier")
    size = len(slots)
    volume = None
    if (
        isinstance(matrix, list)
        and len(matrix) == size**2
        and isinstance(factor, list)
        and len(factor) == 1
        and transitions
        and all(max(pair) < size for pair in transitions)
    ):
        multiplier = number(float(factor[0]), 0.001, 100)
        volume = round(
            sum(
                number(float(matrix[a * size + b]), 0, 1e6) * count * multiplier
                for (a, b), count in transitions.items()
            ),
            2,
        )
    return dict(
        changes=sum(transitions.values()),
        matrix_mm3=volume,
        transitions=[
            dict(start=a, end=b, count=n) for (a, b), n in sorted(transitions.items())
        ],
    )


def regional_metrics(rows, inverse, region):
    """Clip deposition to the original model-space box, including crossing segments."""
    import numpy as np

    if not rows or any(r["arcs"] or r.get("unlabelled") for r in rows):
        raise ValueError("同区复测需要完整标注的直线沉积路径")
    segments = [
        (x, y, u, v, r["z"], k) for r in rows for x, y, u, v, _, k in r["segments"]
    ]
    if not segments:
        raise ValueError("没有可复测的刀路")
    x, y, u, v, z, k = zip(*segments)
    frame = np.asarray(inverse, dtype=float)
    low, high = np.asarray(region, dtype=float)
    a = np.column_stack((x, y, z)) @ frame[:3, :3].T + frame[:3, 3]
    b = np.column_stack((u, v, z)) @ frame[:3, :3].T + frame[:3, 3]
    delta = b - a
    parallel = np.abs(delta) < 1e-10
    valid = ~np.any(parallel & ((a < low) | (a > high)), axis=1)
    divisor = np.where(parallel, 1, delta)
    t1, t2 = (low - a) / divisor, (high - a) / divisor
    start = np.maximum(0, np.where(parallel, 0, np.minimum(t1, t2)).max(axis=1))
    end = np.minimum(1, np.where(parallel, 1, np.maximum(t1, t2)).min(axis=1))
    length = np.where(
        valid, np.maximum(0, end - start) * np.linalg.norm(delta, axis=1), 0
    )
    inside = length > 1e-6
    risk = np.isin(k, ["bridge", "overhang"])
    if not (inside & (risk | np.equal(k, "model"))).any():
        raise ValueError("原区域没有模型沉积，无法确认对应关系")
    return dict(
        risk=int((inside & risk).sum()),
        risk_mm=round(float(length[risk].sum()), 3),
        support=int((inside & np.equal(k, "support")).sum()),
        plate_risk=int(risk.sum()),
    )
