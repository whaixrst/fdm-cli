"""Resolve spatial references on verified, immutable Run artifacts."""

from hashlib import sha256
import re
from xml.parsers.expat import ExpatError
from zipfile import BadZipFile

from . import common as C
from .artifact import safe, sha
from .runtime import load_run
from .surface import paint_points, surface_glb

LIMIT = 300000
SEGMENTS = 128
LABELS = (
    "A 端内壁",
    "内侧过渡段",
    "B 端内壁",
    "B 端面",
    "B 端外壁",
    "外侧过渡段",
    "A 端外壁",
    "A 端面",
)


def reducer_surface(p):
    """Parametric picking proxy. Never infer feature IDs from STEP/GLB face order."""
    import numpy as np

    a, b = p["bore_a"] / 2, p["bore_b"] / 2
    w, z = p["wall"], p["depth_a"]
    t = z + p["transition"]
    h = t + p["depth_b"]
    section = [
        (a, 0),
        (a, z),
        (b, t),
        (b, h),
        (b + w, h),
        (b + w, t),
        (a + w, z),
        (a + w, 0),
    ]
    theta = np.arange(SEGMENTS) * 2 * np.pi / SEGMENTS
    rings = [
        np.column_stack((r * np.cos(theta), np.full_like(theta, y), r * np.sin(theta)))
        for r, y in section
    ]
    triangles, features = [], []
    for index, ring in enumerate(rings):
        other = rings[(index + 1) % len(rings)]
        features.append(
            dict(
                start=len(triangles),
                count=2 * SEGMENTS,
                label=LABELS[index],
                parameter={0: "bore_a", 2: "bore_b"}.get(index),
            )
        )
        for i in range(SEGMENTS):
            j = (i + 1) % SEGMENTS
            triangles.extend(
                [(ring[i], other[j], other[i]), (ring[i], ring[j], other[j])]
            )
    points = np.asarray(triangles, dtype="<f4").reshape(-1, 3)
    return surface_glb(points, ["#72AABB"], [0] * len(triangles)), features


def geometry_surface(vertices, faces):
    return surface_glb(vertices[faces].reshape(-1, 3), ["#81AEBA"], [0] * len(faces))


def load_surface(project, run_id):
    from ..regions import facet_slots
    from ..recolor import _load
    from .cad import validate, SCHEMA

    run, manifest, _ = load_run(project, run_id)
    paths = [
        item
        for stage in manifest["stages"].values()
        for item in stage.get("artifacts", [])
    ]
    for name in (
        "cad/preview.glb",
        "recolor/model.3mf",
        "source/source.3mf",
        "generate/source.glb",
    ):
        entry = next((item for item in paths if item["path"] == name), None)
        if entry:
            break
    else:
        raise ValueError("当前版本还没有可选择的模型")
    source = safe(run, name)
    if sha(source) != entry["sha256"]:
        raise ValueError("模型已变化，请重新核对")
    meta = dict(path=name, source=entry["sha256"], run=run_id)
    data = {}
    try:
        if name.startswith("cad/"):
            spec = C.load(safe(run, "design.snapshot.json"))["cad"]
            if spec.get("schema") != SCHEMA or spec.get("units") != "mm":
                raise ValueError("无法识别设计特征")
            values = validate(spec["parameters"])
            glb, features = reducer_surface(values)
            meta.update(
                kind="cad",
                features=features,
                parameters=values,
                count=2 * SEGMENTS * len(features),
            )
        elif name.endswith(".3mf"):
            _, _, triangles, vertices, faces, colors = _load(source)
            if len(faces) > LIMIT:
                raise ValueError("选区预览最多支持 30 万面")
            slots = facet_slots(triangles, colors)
            points = paint_points(vertices, faces)
            glb = surface_glb(points, colors, [i - 1 for i in slots])
            meta.update(kind="paint", colors=colors, count=len(faces))
            data.update(points=points, slots=slots)
        else:
            from ..validators.appearance import read_mesh

            from .planetary import SCHEMA as GEAR, PARTS

            if manifest.get("agent_design", {}).get("schema") == GEAR:
                vertices, faces, owners, nodes = read_mesh(source, with_nodes=True)
                glb = surface_glb(
                    vertices[faces].reshape(-1, 3),
                    [
                        manifest["agent_design"].get("colors", PARTS)[name]
                        for name in nodes
                    ],
                    owners,
                )
                meta["parts"] = nodes
                meta["part_ranges"] = [
                    dict(
                        name=name,
                        start=int((owners < i).sum()),
                        count=int((owners == i).sum()),
                    )
                    for i, name in enumerate(nodes)
                ]
                data["owners"] = owners
            else:
                vertices, faces = read_mesh(source)
                glb = geometry_surface(vertices, faces)
            if manifest.get("candidate_id") and name == "generate/source.glb":
                receipt = C.load(safe(run, "inputs/candidate.json"))
                if (
                    receipt["origin"].get("base")
                    and receipt["files"]["source.glb"] == meta["source"]
                ):
                    from .mount import hole_faces

                    meta["mount"] = receipt["origin"]["base"]
                    meta["hole_faces"] = hole_faces(vertices, faces, meta["mount"])
                if (
                    receipt["registered"]
                    and receipt["files"]["source.glb"] == meta["source"]
                ):
                    data["views"] = receipt["views"]
                    if receipt["origin"].get("palette"):
                        from .visual_color import decode

                        meta["colors"] = receipt["origin"]["palette"]
                        glb = source.read_bytes()
                        data["slots"] = (
                            decode(glb, vertices[faces].reshape(-1, 3), meta["colors"])
                            + 1
                        ).tolist()
            meta.update(kind="mesh", count=len(faces))
            data.update(vertices=vertices, faces=faces)
    except (BadZipFile, ExpatError, KeyError, AttributeError, TypeError) as exc:
        raise ValueError("模型不完整，无法建立可靠选区") from exc
    except ImportError as exc:
        raise ValueError("请安装当前模型的 cad、reference 或 recolor 依赖") from exc
    if sha(source) != meta["source"]:
        raise ValueError("读取期间模型已变更")
    meta["id"] = sha256((name + meta["source"] + run_id).encode() + glb).hexdigest()
    return meta, glb, source, data


def resolve(meta, selection, data=None):
    if (
        not isinstance(selection, dict)
        or set(selection) - {"protected"} != {"model", "faces"}
        or selection["model"] != meta["id"]
    ):
        raise ValueError("选区与当前模型不匹配")
    faces = selection["faces"]
    if (
        not isinstance(faces, list)
        or not 0 < len(faces) <= meta["count"]
        or any(type(i) is not int or not 0 <= i < meta["count"] for i in faces)
        or faces != sorted(set(faces))
    ):
        raise ValueError("请提交有效且有序的选区")
    result = dict(
        kind=meta["kind"],
        model=meta["id"],
        path=meta["path"],
        source=meta["source"],
        count=len(faces),
        label=f"选中 {len(faces)} 面",
    )
    if meta.get("mount"):
        result["mount"] = meta["mount"]
        walls = meta["hole_faces"]
        if set(faces).issubset(set(walls["left"] + walls["right"])):
            result["hole_sides"] = [
                side for side, ids in walls.items() if set(ids).intersection(faces)
            ]
            result["label"] = "安装孔内壁 · " + "、".join(
                "左孔" if k == "left" else "右孔" for k in result["hole_sides"]
            )
    if "protected" in selection:
        protected = selection["protected"]
        if (
            not isinstance(protected, list)
            or not 0 < len(protected) <= meta["count"]
            or any(type(i) is not int or not 0 <= i < meta["count"] for i in protected)
            or protected != sorted(set(protected))
            or set(faces).intersection(protected)
        ):
            raise ValueError("请核对保护区，修改与保护范围不能重叠")
        result["protected"] = dict(count=len(protected))
        if data and meta["kind"] == "mesh":
            xyz = data["vertices"][data["faces"][protected]].reshape(-1, 3)
            result["protected"].update(min=xyz.min(0).tolist(), max=xyz.max(0).tolist())
            if "owners" in data:
                guarded = {meta["parts"][data["owners"][i]] for i in protected}
                if any(meta["parts"][data["owners"][i]] in guarded for i in faces):
                    raise ValueError("齿轮按整件改色，不能同时选中并保护同一零件")
                result["protected"]["parts"] = sorted(guarded)
    if meta["kind"] == "cad":
        feature = next(
            f
            for f in meta["features"]
            if f["start"] <= faces[0] < f["start"] + f["count"]
        )
        if faces[-1] >= feature["start"] + feature["count"]:
            raise ValueError("请一次选择一个设计特征")
        key = feature["parameter"]
        result.update(label=feature["label"], parameter=key)
        if key:
            result["diameter_mm"] = meta["parameters"][key]
    elif meta["kind"] == "paint":
        result["colors"] = meta["colors"]
    if data and meta["kind"] in ("paint", "mesh"):
        if meta["kind"] == "paint":
            from collections import Counter

            result["selected_slots"] = dict(
                Counter(str(data["slots"][i]) for i in faces)
            )
            points = data["points"].reshape(-1, 3, 3)[faces]
        else:
            if "slots" in data:
                from collections import Counter

                result["selected_slots"] = dict(
                    Counter(str(data["slots"][i]) for i in faces)
                )
                result["colors"] = meta["colors"]
            if "owners" in data:
                result["parts"] = sorted(
                    {meta["parts"][data["owners"][i]] for i in faces}
                )
            points = data["vertices"][data["faces"][faces]]
            import numpy as np

            if "slots" not in data and "owners" not in data:
                selected = data["faces"][faces]
                remaining = np.ones(len(data["faces"]), dtype=bool)
                remaining[faces] = False
                result["whole_components"] = not bool(
                    np.intersect1d(selected, data["faces"][remaining]).size
                )
            y = data["vertices"][:, 1]
            for label, level in (("顶面", y.max()), ("底面", y.min())):
                if np.all(points[:, :, 1] == level):
                    whole = np.where((y[data["faces"]] == level).all(axis=1))[
                        0
                    ].tolist()
                    result["surface"] = ("完整" if faces == whole else "局部") + label
                    result["label"] = result["surface"] + " · " + result["label"]
                    break
        points = points.reshape(-1, 3)
        if data.get("views"):
            from ..adapters.silhouette import SIZE
            import numpy as np

            boxes = {}
            for view in data["views"]:
                axis = 0 if view in ("front", "back") else 2
                sign = -1 if view in ("back", "right") else 1
                xy = ((points[:, [axis, 1]] * [sign, -1] + 0.5) * SIZE).clip(0, SIZE)
                boxes[view] = [
                    *np.floor(xy.min(0)).astype(int).tolist(),
                    *np.ceil(xy.max(0)).astype(int).tolist(),
                ]
            result.update(
                reference_boxes=boxes, grid=SIZE, visibility="projection_only"
            )
        result["preview_bounds"] = dict(
            min=points.min(axis=0).tolist(),
            max=points.max(axis=0).tolist(),
            units="model",
            up="Y",
        )
    return result


def save_selection(project, run_id, selection, digest):
    meta, _, _, data = load_surface(project, run_id)
    result = resolve(meta, selection, data)
    path = safe(project, f"selections/{digest}.json")
    C.create_json_exclusive(path, selection)
    if C.load(path) != selection:
        raise ValueError("历史选区内容不一致")
    return dict(result, id=digest)


def read_selection(project, digest):
    from .dialogue import _hash

    if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("无效选区标识")
    value = C.load(safe(project, f"selections/{digest}.json"))
    if _hash(value) != digest:
        raise ValueError("历史选区已变化")
    return value


def component(project, run_id, model_id, seed):
    from ..regions import connected_faces

    meta, _, source, data = load_surface(project, run_id)
    resolve(meta, {"model": model_id, "faces": [seed]})
    if meta["kind"] == "paint":
        return connected_faces(source, seed)
    if meta["kind"] != "mesh":
        raise ValueError("请使用特征选择")
    import trimesh
    import numpy as np

    mesh = trimesh.Trimesh(data["vertices"], data["faces"], process=False)
    if "slots" in data:
        mesh.merge_vertices()
        slots = np.asarray(data["slots"])
        edges = mesh.face_adjacency
        edges = edges[slots[edges[:, 0]] == slots[edges[:, 1]]]
    else:
        edges = mesh.face_adjacency
    groups = trimesh.graph.connected_components(edges, nodes=np.arange(meta["count"]))
    return sorted(int(i) for group in groups if seed in group for i in group)
