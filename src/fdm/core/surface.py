"""Flat triangle previews in exact selection order, no mesh welding or decimation."""

import json
import struct


def surface_glb(points, colors, slots):
    import numpy as np

    rgb = np.array([list(bytes.fromhex(c[1:])) for c in colors]) / 255
    linear = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    paint = np.repeat(linear.astype("<f4")[slots], 3, axis=0)
    binary = points.tobytes() + paint.tobytes()
    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [
            {
                "primitives": [
                    {"attributes": {"POSITION": 0, "COLOR_0": 1}, "material": 0}
                ]
            }
        ],
        "materials": [
            {"doubleSided": True, "pbrMetallicRoughness": {"metallicFactor": 0}}
        ],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": i * points.nbytes, "byteLength": points.nbytes}
            for i in range(2)
        ],
        "accessors": [
            {
                "bufferView": i,
                "componentType": 5126,
                "count": len(points),
                "type": "VEC3",
            }
            for i in range(2)
        ],
    }
    doc["accessors"][0].update(min=points.min(0).tolist(), max=points.max(0).tolist())
    header = json.dumps(doc).encode()
    header += b" " * (-len(header) % 4)
    return (
        struct.pack(
            "<4sIIII",
            b"glTF",
            2,
            28 + len(header) + len(binary),
            len(header),
            0x4E4F534A,
        )
        + header
        + struct.pack("<I4s", len(binary), b"BIN\x00")
        + binary
    )


def paint_points(vertices, faces):
    # 3MF local coordinates to GLB, with source triangle order preserved.
    import numpy as np

    points = np.asarray(vertices, dtype="<f4")[faces, :].reshape(-1, 3)
    if not np.isfinite(points).all():
        raise ValueError("坐标超出预览范围")
    points = points[:, [0, 2, 1]].copy()
    points[:, 2] *= -1
    return points
