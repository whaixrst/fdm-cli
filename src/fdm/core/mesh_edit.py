"""Topology-preserving edits to static, single-primitive GLB geometry."""

import json
import struct
from ..validators.appearance import MAX_BYTES


def unpack(raw):
    size = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20 : 20 + size])
    length, kind = struct.unpack_from("<I4s", raw, 20 + size)
    data = raw[28 + size :]
    if (
        kind != b"BIN\0"
        or len(data) != length
        or length % 4
        or not 0 <= length - doc["buffers"][0]["byteLength"] <= 3
    ):
        raise ValueError("需要单个内嵌二进制块")
    return doc, data


def replace_geometry(raw, vertices, faces, updated):
    """Append new attributes, keeping every original resource byte untouched."""
    import numpy as np
    import trimesh

    doc, data = unpack(raw)
    nodes = [n for n in doc["nodes"] if "mesh" in n]
    if (
        len(doc["meshes"]) != 1
        or len(doc["meshes"][0]["primitives"]) != 1
        or len(nodes) != 1
        or nodes[0]["mesh"] != 0
        or any(
            set(n) & {"matrix", "translation", "rotation", "scale", "skin", "weights"}
            for n in doc["nodes"]
        )
        or doc.get("extensionsUsed")
    ):
        raise ValueError("当前修改仅支持无变换、无扩展的静态单网格")
    attrs = doc["meshes"][0]["primitives"][0]["attributes"]
    if "TANGENT" in attrs:
        raise ValueError("当前无法在修改时保持切线空间")

    def vector(name):
        item = doc["accessors"][attrs[name]]
        if (
            item.get("componentType") != 5126
            or item.get("type") != "VEC3"
            or item.get("count") != len(vertices)
            or "sparse" in item
            or "bufferView" not in item
        ):
            raise ValueError("需要非稀疏浮点几何属性")
        view = doc["bufferViews"][item["bufferView"]]
        offset = view.get("byteOffset", 0)
        start = item.get("byteOffset", 0)
        stride = view.get("byteStride", 12)
        if (
            view["buffer"] != 0
            or not 12 <= stride <= 252
            or stride % 4
            or min(offset, start) < 0
            or start + (len(vertices) - 1) * stride + 12 > view["byteLength"]
            or offset + view["byteLength"] > len(data)
        ):
            raise ValueError("无效的 GLB 属性范围")
        return np.ndarray(
            vertices.shape,
            dtype="<f4",
            buffer=data,
            offset=offset + start,
            strides=(stride, 4),
        ).copy()

    if not np.array_equal(vector("POSITION"), vertices):
        raise ValueError("模型位置与原始坐标不一致")
    changes = {"POSITION": updated}
    if "NORMAL" in attrs:
        normals = vector("NORMAL")
        moved = (updated != vertices).any(axis=1)
        edited = trimesh.Trimesh(updated, faces, process=False)
        normals[moved] = edited.vertex_normals[moved]
        changes["NORMAL"] = normals
    for key, array in changes.items():
        if not np.isfinite(array).all():
            raise ValueError("几何数据出现非有限值")
        payload = array.astype("<f4", copy=False).tobytes()
        attrs[key] = len(doc["accessors"])
        doc["accessors"].append(
            dict(
                bufferView=len(doc["bufferViews"]),
                componentType=5126,
                type="VEC3",
                count=len(vertices),
                min=array.min(0).tolist(),
                max=array.max(0).tolist(),
            )
        )
        doc["bufferViews"].append(
            dict(buffer=0, byteOffset=len(data), byteLength=len(payload), target=34962)
        )
        data += payload
    doc["buffers"][0]["byteLength"] = len(data)
    header = json.dumps(doc, allow_nan=False, separators=(",", ":")).encode()
    header += b" " * (-len(header) % 4)
    length = 28 + len(header) + len(data)
    if length > MAX_BYTES:
        raise ValueError("修改结果超过 GLB 大小上限")
    return (
        struct.pack("<4sIIII", b"glTF", 2, length, len(header), 0x4E4F534A)
        + header
        + struct.pack("<I4s", len(data), b"BIN\0")
        + data
    )


def verify_resources(before, after):
    """Only allow appended geometry and updated POSITION/NORMAL references."""
    source, old = unpack(before)
    target, new = unpack(after)
    if not new.startswith(old):
        raise ValueError("原始二进制资源发生变化")
    for key in ("accessors", "bufferViews"):
        target[key] = target[key][: len(source[key])]
    target["buffers"][0]["byteLength"] = source["buffers"][0]["byteLength"]
    for doc in (source, target):
        attrs = doc["meshes"][0]["primitives"][0]["attributes"]
        for key in ("POSITION", "NORMAL"):
            attrs.pop(key, None)
    if target != source:
        raise ValueError("贴图、材质、UV 或其他保护属性发生变化")


def displace(v, f, movable, amount):
    import numpy as np
    import trimesh

    mesh = trimesh.Trimesh(v, f, process=False)
    if (
        not movable.any()
        or movable.all()
        or not mesh.is_volume
        or not 0 < abs(amount) <= 0.1
    ):
        raise ValueError("请选择封闭曲面内部，可沿法线偏移最长边的 0–10%")
    updated = v.copy()
    updated[movable] += mesh.vertex_normals[movable] * mesh.extents.max() * amount

    def normals(points):
        a, b, c = points[f].transpose(1, 0, 2)
        return np.cross(b - a, c - a)

    if (
        not np.isfinite(updated).all()
        or np.any((normals(v) * normals(updated)).sum(1) <= 0)
        or not trimesh.Trimesh(updated, f, process=False).is_volume
        or np.array_equal(v, updated)
    ):
        raise ValueError("曲面偏移退化或翻转，请减小偏移量")
    return updated
