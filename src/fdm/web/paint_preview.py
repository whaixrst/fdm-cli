"""Read whole-face paint in local mesh coordinates. Never rewrite the project."""
import json
import struct
import zipfile
from xml.parsers.expat import ExpatError

from ..recolor import _load, paint_code


def paint_data(path, *, preview, metadata=False, overrides=None):
    try:
        _, _, triangles, vertices, faces, colors = _load(path)
    except (KeyError, TypeError, AttributeError, zipfile.BadZipFile, ExpatError) as exc:
        raise ValueError('无法读取单网格拓竹工程') from exc
    if metadata:
        from ..regions import facet_slots
        try:
            facet_slots(triangles, colors)
        except ValueError as exc:
            return {'colors': colors, 'region_error': str(exc)}
        return {'colors': colors, 'face_count': len(faces)}
    if not preview:
        return colors
    try:
        import numpy as np
    except ImportError as exc:
        raise ValueError('请安装上色组件') from exc

    # Expand corners so adjacent triangles never interpolate across slot boundaries.
    points = np.asarray(vertices, dtype='<f4')[faces, :].reshape(-1, 3)
    if not np.isfinite(points).all():
        raise ValueError('坐标超出预览范围')
    points = points[:, [0, 2, 1]].copy()
    points[:, 2] *= -1
    codes = {paint_code(i + 1): i for i in range(len(colors))}
    try:
        slots = [codes[t.getAttribute('paint_color')] for t in triangles]
    except KeyError as exc:
        raise ValueError('仅支持已完整上色的整面涂装') from exc
    if overrides is not None:
        slots = [slot - 1 for slot in overrides]
    rgb = np.array([list(bytes.fromhex(c[1:])) for c in colors]) / 255
    linear = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
    paint = np.repeat(linear.astype('<f4')[slots], 3, axis=0)
    binary = points.tobytes() + paint.tobytes()
    doc = {
        'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [0]}],
        'nodes': [{'mesh': 0}],
        'meshes': [{'primitives': [{'attributes': {'POSITION': 0, 'COLOR_0': 1}, 'material': 0}]}],
        'materials': [{'doubleSided': True, 'pbrMetallicRoughness': {'metallicFactor': 0}}],
        'buffers': [{'byteLength': len(binary)}],
        'bufferViews': [{'buffer': 0, 'byteOffset': i * points.nbytes,
                         'byteLength': points.nbytes} for i in range(2)],
        'accessors': [{'bufferView': i, 'componentType': 5126, 'count': len(points),
                       'type': 'VEC3'} for i in range(2)],
    }
    doc['accessors'][0].update(min=points.min(0).tolist(), max=points.max(0).tolist())
    header = json.dumps(doc).encode()
    header += b' ' * (-len(header) % 4)
    return (struct.pack('<4sIIII', b'glTF', 2, 28 + len(header) + len(binary), len(header), 0x4E4F534A)
            + header + struct.pack('<I4s', len(binary), b'BIN\x00') + binary)
