"""Read whole-face paint in local mesh coordinates. Never rewrite the project."""
from ..core.surface import paint_points, surface_glb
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
        points = paint_points(vertices, faces)
    except ImportError as exc:
        raise ValueError('请安装上色组件') from exc

    codes = {paint_code(i + 1): i for i in range(len(colors))}
    try:
        slots = [codes[t.getAttribute('paint_color')] for t in triangles]
    except KeyError as exc:
        raise ValueError('仅支持已完整上色的整面涂装') from exc
    if overrides is not None:
        slots = [slot - 1 for slot in overrides]
    return surface_glb(points, colors, slots)
