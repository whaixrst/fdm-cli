"""Compare projected outlines, never claim texture, likeness or print readiness."""
import io
import json
import struct

from ..adapters.silhouette import dependencies, SIZE

MAX_BYTES = 64 * 1024 * 1024


def _has_uri(value):
    if isinstance(value, dict):
        return 'uri' in value or any(_has_uri(x) for x in value.values())
    return isinstance(value, list) and any(_has_uri(x) for x in value)


def read_mesh(path, *, with_nodes=False):
    np, trimesh, _, _ = dependencies()
    if not 28 <= path.stat().st_size <= MAX_BYTES:
        raise ValueError('Expected a GLB up to 64 MiB')
    raw = path.read_bytes()
    magic, version, size, length, tag = struct.unpack_from('<4sIII4s', raw)
    if (magic, version, size, tag) != (b'glTF', 2, len(raw), b'JSON') or length > len(raw)-28:
        raise ValueError('Invalid GLB header')
    try:
        doc = json.loads(raw[20:20+length])
        if (doc.get('skins') or doc.get('animations') or doc.get('extensionsRequired')
                or _has_uri(doc) or len(doc['buffers']) != 1
                or any(p.get('mode', 4) != 4 or p.get('targets')
                       for m in doc['meshes'] for p in m['primitives'])):
            raise ValueError('仅支持内嵌资源的静态三角网格 GLB')
        scene = trimesh.load_scene(io.BytesIO(raw), file_type='glb', process=False,
                                   skip_materials=True, allow_remote=False)
        if with_nodes:
            pieces = scene.dump()
            if not pieces or any(not isinstance(m, trimesh.Trimesh) for m in pieces):
                raise ValueError('Expected triangle meshes')
            mesh = trimesh.util.concatenate(pieces)
            owners = np.repeat(np.arange(len(pieces)), [len(m.faces) for m in pieces])
            nodes = [m.metadata.get('node', '') for m in pieces]
        else:
            mesh = scene.to_geometry()
        v = np.asarray(mesh.vertices, dtype='<f4')
        f = np.asarray(mesh.faces, dtype='<u4')
    except (AttributeError, KeyError, IndexError, TypeError, RuntimeError, struct.error) as exc:
        raise ValueError('无法读取静态三角网格 GLB') from exc
    if (not 0 < len(f) <= 300000 or not len(v) or f.max() >= len(v) or not np.isfinite(v).all()
            or np.any(np.ptp(v, axis=0) <= 0)):
        raise ValueError('需要非平面、有限坐标、至多 30 万面的网格')
    a, b, c = v[f].transpose(1, 0, 2)
    if not np.any(np.cross(b-a, c-a)):
        raise ValueError('Empty triangulated surface')
    return (v, f, owners, nodes) if with_nodes else (v, f)


def compare(folder, vertices, faces, refs, *, registered):
    np, _, Image, _ = dependencies()
    from PIL import ImageDraw
    if not registered:
        # Preserve aspect ratio, use one common camera scale across views.
        vertices = (vertices-(vertices.min(0)+vertices.max(0))/2)/np.ptp(vertices, axis=0).max()
    result = {}
    for name, ref in refs.items():
        axis = 0 if name in ('front', 'back') else 2
        sign = -1 if name in ('back', 'right') else 1
        xy = (vertices[:, [axis, 1]] * [sign, -1] + .5) * (SIZE*2)
        image = Image.new('L', (SIZE*2, SIZE*2))
        draw = ImageDraw.Draw(image)
        for tri in xy[faces].reshape(-1, 6):
            draw.polygon(tri.tolist(), fill=255)
        projected = np.asarray(image.resize((SIZE, SIZE), Image.Resampling.BOX)) >= 128
        overlap = projected & ref
        result[name] = {'iou': round(float(overlap.sum()/(projected | ref).sum()), 5),
                        'missing_pixels': int((ref & ~projected).sum()),
                        'extra_pixels': int((projected & ~ref).sum())}
        for kind, pixels in (("missing", ref & ~projected), ("extra", projected & ~ref)):
            y, x = np.where(pixels)
            if len(x):
                result[name][kind+"_box"] = [int(x.min()), int(y.min()), int(x.max()+1), int(y.max()+1)]
        diff = np.full((SIZE, SIZE, 3), 242, dtype=np.uint8)
        diff[ref] = [215, 76, 58]
        diff[projected] = [18, 145, 158]
        diff[overlap] = [45, 55, 72]
        Image.fromarray(diff).save(folder / (name+'.png'))
    return dict(views=result, vertices=len(vertices), triangles=len(faces),
                projection='registered' if registered else 'centered-max-axis', grid=SIZE,
                visual_review_required=True)


def smooth(vertices, faces, percent):
    """Smooth the upper band without touching any triangle crossing its boundary."""
    np, _, _, _ = dependencies()
    if type(percent) is not int or not 5 <= percent <= 75:
        raise ValueError('顶部范围应为高度的 5%–75%')
    y = vertices[:, 1]
    cut = y.max() - np.ptp(y)*percent/100
    protected = faces[(y[faces] < cut).any(axis=1)]
    movable = y >= cut
    movable[protected.ravel()] = False
    return smooth_vertices(vertices, faces, movable, protected, top_percent=percent)


def smooth_vertices(vertices, faces, movable, protected, **details):
    import numpy as np
    if not len(protected) or not movable.any():
        raise ValueError('选区没有可安全调整的内部顶点')
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    edges = np.unique(np.vstack([edges, edges[:, ::-1]]), axis=0)
    src, dst = edges.T
    degree = np.bincount(src, minlength=len(vertices)).clip(1)
    updated = vertices.copy()
    for _ in range(4):
        mean = np.stack([np.bincount(src, weights=col[dst], minlength=len(vertices))/degree
                         for col in updated.T], axis=1)
        updated[movable] += .35*(mean[movable]-updated[movable])

    def normals(v):
        a, b, c = v[faces].transpose(1, 0, 2)
        return np.cross(b-a, c-a)

    if np.any((normals(vertices)*normals(updated)).sum(1) <= 0):
        raise ValueError('平滑会导致三角面翻转或退化')
    changed = int((updated != vertices).any(axis=1).sum())
    if not changed:
        raise ValueError('选区未发生变化')
    return updated, protected, dict(**details, moved_vertices=changed,
                                    protected_triangles=len(protected))
