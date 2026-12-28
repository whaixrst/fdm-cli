"""Native Bambu facet painting on a geometry-preserving copy of an unsliced project.

The first provider accepts registered orthographic RGBA reference views. It
does not infer camera pose or synthesize unseen surfaces. No source is edited.
"""
import hashlib
import json
import math
import re
import zipfile
from collections import Counter
from xml.dom import minidom
from xml.parsers import expat

from .core.artifact import safe, sha
from .core.diagnostics import event
from .validators.structure import check_file

SETTINGS = 'Metadata/project_settings.config'
MAX_BYTES = 512 * 1024 * 1024
DIRECTIONS = {
    # Horizontal screen axis, vertical screen axis, toward-camera axis.
    'front': ((0, 1), (2, 1), (1, -1)),
    'back': ((0, -1), (2, 1), (1, 1)),
    'left': ((1, -1), (2, 1), (0, -1)),
    'right': ((1, 1), (2, 1), (0, 1)),
    'top': ((0, 1), (1, 1), (2, 1)),
    'bottom': ((0, 1), (1, -1), (2, -1)),
}


def paint_code(slot):
    """Whole facet state, serialized high nibble first (Bambu reads right to left)."""
    if type(slot) is not int or not 1 <= slot <= 8:
        raise ValueError('Supported project filament slots are 1..8')
    return ('4' if slot == 1 else '8' if slot == 2 else f'{slot - 3:X}C')


def _nodes(node, name):
    return [n for n in node.getElementsByTagName('*') if n.localName == name]


def _xml(data):
    if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise ValueError('Unsupported XML declarations')
    return minidom.parseString(data)


def _require_layout(meshes, instances):
    if meshes != 1 or instances != 1:
        raise ValueError(f'当前工程有 {meshes} 个网格、{instances} 个打印实例。已有模型上色只支持 1 个网格、1 个打印实例。')


def is_recolor_source(pipe, stage):
    return (stage == 'source' and pipe.get('route') == 'recolor'
            and pipe['stages'][stage].get('kind') == 'manual'
            and pipe['stages'].get('recolor', {}).get('kind') == 'recolor'
            and any(item.get('role') == 'source-project' and item.get('path') == 'source.3mf'
                    for item in pipe['stages'][stage].get('outputs', [])))


def _source_settings(z, allow_sliced=False):
    names = z.namelist()
    if sum(i.file_size for i in z.infolist()) > MAX_BYTES:
        raise ValueError('工程解压后超过上色支持的大小上限')
    if not allow_sliced and any(n.lower().endswith(('.gcode', '.gcode.md5')) for n in names):
        raise ValueError('工程已包含切片刀路。请在 Bambu Studio 另存未切片的 3MF 工程。')
    if not {'[Content_Types].xml', SETTINGS, 'Metadata/model_settings.config'} <= set(names):
        raise ValueError('缺少拓竹工程配置。请在 Bambu Studio 使用「保存工程」，不要只导出网格。')
    settings = json.loads(z.read(SETTINGS))
    colors = settings.get('filament_colour') if isinstance(settings, dict) else None
    if (not isinstance(colors, list) or not 2 <= len(colors) <= 8
            or any(not isinstance(c, str) or not re.fullmatch(r'#[0-9A-Fa-f]{6}', c) for c in colors)):
        raise ValueError('请在 Bambu Studio 配置 2 至 8 个实际耗材槽并保存工程。')
    return colors


def inspect_source(source):
    """Check recolor input compatibility without building a DOM for every triangle."""
    meshes = instances = faces = 0
    whole_paint = True

    def reject_declaration(*_):
        raise ValueError('模型 XML 含有不支持的声明')

    def start(name, attrs):
        nonlocal meshes, instances, faces, whole_paint
        tag = name.rsplit('}', 1)[-1]
        if tag == 'mesh':
            meshes += 1
        elif tag == 'item':
            instances += 1
        elif tag == 'triangle':
            faces += 1
            whole_paint = whole_paint and attrs.get('paint_color') in codes

    try:
        with zipfile.ZipFile(source) as z:
            colors = _source_settings(z)
            codes = {paint_code(i + 1) for i in range(len(colors))}
            for member in z.infolist():
                if member.filename.lower().endswith('.model'):
                    parser = expat.ParserCreate(namespace_separator='}')
                    parser.StartDoctypeDeclHandler = reject_declaration
                    parser.StartElementHandler = start
                    with z.open(member) as stream:
                        parser.ParseFile(stream)
    except (zipfile.BadZipFile, expat.ExpatError, json.JSONDecodeError, UnicodeError) as exc:
        raise ValueError('无法读取 3MF 工程，请用 Bambu Studio 重新保存。') from exc
    _require_layout(meshes, instances)
    if not faces:
        raise ValueError('工程中没有可上色的三角面')
    return dict(meshes=meshes, instances=instances, faces=faces, colors=colors, whole_paint=whole_paint)


def _load(source, *, allow_sliced=False):
    """Restrict v1 to a single mesh and one build item; no pre-sliced projects."""
    with zipfile.ZipFile(source) as z:
        infos = z.infolist()
        colors = _source_settings(z, allow_sliced)
        for i in infos:
            if i.filename.lower().endswith(('.model', '.xml', 'model_settings.config')):
                _xml(z.read(i))
        result = check_file(source, package=True)
        if not result['ok']:
            raise ValueError('Invalid Bambu project: ' + result['detail'])
        meshes = []
        builds = 0
        for i in infos:
            if not i.filename.lower().endswith('.model'):
                continue
            doc = _xml(z.read(i))
            builds += len(_nodes(doc, 'item'))
            for mesh in _nodes(doc, 'mesh'):
                meshes.append((i.filename, doc, mesh))
        _require_layout(len(meshes), builds)
        name, doc, mesh = meshes[0]
        triangles = _nodes(mesh, 'triangle')
        verts = [tuple(float(v.getAttribute(k)) for k in ('x', 'y', 'z'))
                 for v in _nodes(mesh, 'vertex')]
        faces = [tuple(int(t.getAttribute(k)) for k in ('v1', 'v2', 'v3'))
                 for t in triangles]
        if not faces or not verts or any(not math.isfinite(v) for xyz in verts for v in xyz):
            raise ValueError('Invalid mesh coordinates')
        if any(any(v < 0 or v >= len(verts) for v in f) for f in faces):
            raise ValueError('Invalid mesh indices')
        return name, doc, triangles, verts, faces, colors


def _geometry_digest(doc):
    # Compare the complete model document except the only attribute we modify.
    clone = doc.cloneNode(True)
    for t in _nodes(clone, 'triangle'):
        if t.hasAttribute('paint_color'):
            t.removeAttribute('paint_color')
    return hashlib.sha256(clone.toxml(encoding='utf-8')).hexdigest()


def compile_paint(source, target, slots):
    """Keep all package members and model data except the selected paint attributes."""
    if target.exists() or source.resolve() == target.resolve():
        raise ValueError('Refusing to overwrite source or existing output')
    name, doc, triangles, _, _, colors = _load(source)
    if len(slots) != len(triangles) or any(type(s) is not int or not 1 <= s <= len(colors) for s in slots):
        raise ValueError('Every face must have a valid configured filament slot')
    if len(set(slots)) < 2:
        raise ValueError('Output must use at least two different filament slots')
    geometry = _geometry_digest(doc)
    for triangle, slot in zip(triangles, slots):
        code = paint_code(slot)
        if triangle.getAttribute('paint_color') != code:
            triangle.setAttribute('paint_color', code)
    if _geometry_digest(doc) != geometry:
        raise ValueError('Geometry changed during color compilation')
    try:
        with zipfile.ZipFile(source) as src, zipfile.ZipFile(target, 'x') as dst:
            for info in src.infolist():
                dst.writestr(info, doc.toxml(encoding='utf-8') if info.filename == name else src.read(info))
        verify_paint(source, target, slots)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return {'source_sha256': sha(source), 'project_sha256': sha(target),
            'model_member': name, 'geometry_sha256': geometry,
            'face_count': len(slots), 'slot_face_counts': dict(sorted(Counter(slots).items())),
            'filament_colours': colors}


def verify_paint(source, target, slots=None):
    name, original, _, _, _, colors = _load(source)
    new_name, painted, triangles, _, _, new_colors = _load(target)
    if name != new_name or colors != new_colors or _geometry_digest(original) != _geometry_digest(painted):
        raise ValueError('Recolored project geometry or settings changed')
    with zipfile.ZipFile(source) as a, zipfile.ZipFile(target) as b:
        if a.namelist() != b.namelist() or any(
                a.read(n) != b.read(n) for n in a.namelist() if n != name):
            raise ValueError('Non-paint package data changed')
    valid = {paint_code(i): i for i in range(1, len(colors) + 1)}
    actual = [valid.get(t.getAttribute('paint_color')) for t in triangles]
    if None in actual or len(set(actual)) < 2 or (slots is not None and actual != slots):
        raise ValueError('Invalid or mismatched output facet paint')
    return actual


def project_views(source, plan, inputs):
    """Rasterize visible faces into registered views and vote for palette colors.

    Each view is an RGBA image in mesh-local coordinates; box is the exact
    projected mesh bounding rectangle [left, top, right, bottom] in pixels.
    Alpha < 128 is ignored. All votes are nearest explicit reference RGBs.
    """
    try:
        import numpy as np
        from PIL import Image
    except ImportError as exc:
        raise ValueError('Install recolor dependencies: pip install "fdm-workbench[recolor]"') from exc
    _, _, _, verts, faces, colors = _load(source)
    if not isinstance(plan, dict) or plan.get('schema') != 'fdm.recolor.views.v1':
        raise ValueError('Expected fdm.recolor.views.v1 plan')
    palette = plan.get('palette')
    if not isinstance(palette, dict) or not 2 <= len(palette) <= len(colors):
        raise ValueError('Provide explicit reference RGB to project slot mapping')
    refs, slots = [], []
    for key, rgb in palette.items():
        if not isinstance(key, str) or not key.isdecimal() or not 1 <= int(key) <= len(colors):
            raise ValueError('Invalid palette slot')
        if not isinstance(rgb, str) or not re.fullmatch(r'#[0-9A-Fa-f]{6}', rgb):
            raise ValueError('Invalid reference RGB')
        slots.append(int(key))
        refs.append([int(rgb[i:i+2], 16) for i in (1, 3, 5)])
    if len(set(slots)) != len(slots) or len(set(map(tuple, refs))) != len(refs):
        raise ValueError('Duplicate palette slot or reference color')
    views = plan.get('views')
    if not isinstance(views, list) or not 1 <= len(views) <= 6:
        raise ValueError('Provide 1..6 registered views')
    vertices = np.asarray(verts, dtype=float)
    indices = np.asarray(faces, dtype=int)
    votes = np.zeros((len(faces), len(slots)), dtype=np.int64)
    refs = np.asarray(refs, dtype=np.int32)
    seen, hashes = set(), {}
    for view in views:
        if not isinstance(view, dict):
            raise ValueError('Each view must be an object')
        direction = view.get('direction')
        if direction not in DIRECTIONS or direction in seen:
            raise ValueError('Invalid or duplicate view direction')
        seen.add(direction)
        name = view.get('image')
        if not isinstance(name, str) or not name.lower().endswith('.png'):
            raise ValueError('Reference must be an RGBA PNG')
        path = safe(inputs, name)
        with Image.open(path) as im:
            if im.mode != 'RGBA' or max(im.size) > 2048:
                raise ValueError('Use RGBA reference images at up to 2048 pixels per side')
            rgba = np.asarray(im)
        hashes[name] = sha(path)
        h, w = rgba.shape[:2]
        box = view.get('box')
        if (not isinstance(box, list) or len(box) != 4
                or any(type(v) not in (float, int) or not math.isfinite(v) for v in box)):
            raise ValueError('View box needs four finite pixel coordinates')
        left, top, right, bottom = box
        if not (0 <= left < right <= w and 0 <= top < bottom <= h):
            raise ValueError('View box outside reference image')
        (u, us), (v, vs), (d, ds) = DIRECTIONS[direction]
        xy = vertices[:, [u, v]] * [us, -vs]
        lo, hi = xy.min(axis=0), xy.max(axis=0)
        if np.any(hi <= lo):
            raise ValueError('Degenerate projected mesh')
        xy = (xy - lo) / (hi - lo) * [right - left, bottom - top] + [left, top]
        depth = vertices[:, d] * ds
        zbuf = np.full((h, w), -np.inf)
        owner = np.full((h, w), -1, dtype=np.int32)
        for i, f in enumerate(indices):
            p, q, s = xy[f]
            xmin, ymin = np.maximum(0, np.floor(np.min([p, q, s], axis=0))).astype(int)
            xmax, ymax = np.minimum([w-1, h-1], np.ceil(np.max([p, q, s], axis=0))).astype(int)
            den = (q[1]-s[1])*(p[0]-s[0]) + (s[0]-q[0])*(p[1]-s[1])
            if abs(den) < 1e-12 or xmin > xmax or ymin > ymax:
                continue
            yy, xx = np.mgrid[ymin:ymax+1, xmin:xmax+1]
            xx, yy = xx + .5, yy + .5
            a = ((q[1]-s[1])*(xx-s[0])+(s[0]-q[0])*(yy-s[1]))/den
            c = ((s[1]-p[1])*(xx-s[0])+(p[0]-s[0])*(yy-s[1]))/den
            e = 1-a-c
            z = a*depth[f[0]] + c*depth[f[1]] + e*depth[f[2]]
            region = zbuf[ymin:ymax+1, xmin:xmax+1]
            hit = (a >= -1e-8) & (c >= -1e-8) & (e >= -1e-8) & (z > region)
            region[hit] = z[hit]
            owner[ymin:ymax+1, xmin:xmax+1][hit] = i
        mask = (owner >= 0) & (rgba[:, :, 3] >= 128)
        rgb = rgba[:, :, :3][mask].astype(np.int32)
        dist = ((rgb[:, None, :] - refs[None, :, :]) ** 2).sum(axis=2)
        nearest = dist.argmin(axis=1)
        max_dist = plan.get('max_rgb_distance', 80)
        if type(max_dist) not in (int, float) or not 0 < max_dist <= 442:
            raise ValueError('Invalid max_rgb_distance')
        accepted = dist[np.arange(len(rgb)), nearest] <= max_dist ** 2
        np.add.at(votes, (owner[mask][accepted], nearest[accepted]), 1)
        event('recolor.view.projected', direction=direction, visible_pixels=int(mask.sum()), accepted_pixels=int(accepted.sum()))
    total = votes.sum(axis=1)
    winners = votes.argmax(axis=1)
    confidence = votes.max(axis=1) / np.maximum(total, 1)
    threshold = plan.get('min_vote_fraction', 0.6)
    if type(threshold) not in (int, float) or not .5 < threshold <= 1:
        raise ValueError('Invalid min_vote_fraction')
    uncertain = (total == 0) | (confidence < threshold)
    fallback = plan.get('unresolved_slot')
    if fallback is not None and (type(fallback) is not int or fallback not in slots):
        raise ValueError('unresolved_slot must be an explicit palette slot')
    result = [slots[i] if not bad else fallback for i, bad in zip(winners, uncertain)]
    return result, {'view_sha256': hashes, 'unresolved_faces': int(uncertain.sum()),
                    'unseen_faces': int((total == 0).sum()), 'unresolved_slot': fallback,
                    'method': 'registered-orthographic-visible-facet-vote',
                    'camera_alignment_verified': False}


def run_recolor(source, plan_file, inputs, out_dir):
    plan = json.loads(plan_file.read_text(encoding='utf-8'))
    from .regions import SCHEMA, resolve_regions
    if isinstance(plan, dict) and plan.get('schema') == SCHEMA:
        slots, coverage = resolve_regions(source, plan)
        event('recolor.regions', selected_faces=coverage['selected_faces'], changed_faces=coverage['changed_faces'])
    else:
        slots, coverage = project_views(source, plan, inputs)
        event('recolor.coverage', unresolved_faces=coverage['unresolved_faces'],
              unseen_faces=coverage['unseen_faces'], face_count=len(slots))
    if None in slots:
        (out_dir / 'coverage.json').write_text(json.dumps(coverage, indent=2)+'\n', encoding='utf-8')
        raise ValueError(f"{coverage['unresolved_faces']} unresolved facets; add aligned views or explicitly approve an unresolved_slot in a new Run")
    report = compile_paint(source, out_dir / 'model.3mf', slots)
    report['slot_face_counts'] = {str(k): v for k, v in report['slot_face_counts'].items()}
    report.update(coverage, schema='fdm.recolor.report.v1', plan_sha256=sha(plan_file),
                  visual_review_required=True, slicing_verified=False)
    (out_dir / 'color-report.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
    return report
