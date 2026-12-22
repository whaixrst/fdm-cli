"""Cached, offline artifact previews for the local workbench.

Renders recorded GLB artifacts with the configured Blender in headless mode
(Workbench engine) and reads embedded preview images from 3MF archives. Preview
files live under the workspace runtime cache and are keyed by artifact SHA-256;
they are never written into Run snapshots or registered as Run artifacts.
"""
import os
import shutil
import subprocess
import tempfile
import threading
import uuid
import zipfile
from pathlib import Path

from ..core.artifact import safe, sha
from ..core.runtime import config, location

GLB_VIEWS = ('front', 'left', 'back', 'right')
GLB_SIZE_LIMIT = 256 * 1024 * 1024
PREVIEW_REVISION = 'v2'  # bump when the fallback renderer settings change
RENDER_TIMEOUT = 180
_LOCKS = {}
_LOCKS_GUARD = threading.Lock()

_RENDER_SCRIPT = r"""
import sys
from pathlib import Path

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index('--') + 1:]
src, outdir = argv[0], Path(argv[1])

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
objs = [o for o in bpy.context.scene.objects if o.type == 'MESH']
if not objs:
    raise SystemExit('GLB contains no mesh')

lo = Vector((1e18, 1e18, 1e18))
hi = Vector((-1e18, -1e18, -1e18))
for obj in objs:
    for corner in obj.bound_box:
        world = obj.matrix_world @ Vector(corner)
        for i in range(3):
            lo[i] = min(lo[i], world[i])
            hi[i] = max(hi[i], world[i])
center = (lo + hi) / 2
size = hi - lo
maxdim = max(size)
if not maxdim or maxdim <= 0:
    raise SystemExit('GLB has invalid bounds')

scene = bpy.context.scene
scene.render.resolution_x = 960
scene.render.resolution_y = 960
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = 'PNG'
scene.render.film_transparent = False
try:
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
except Exception:
    pass
try:
    scene.render.engine = 'BLENDER_WORKBENCH'
except Exception:
    scene.render.engine = 'BLENDER_EEVEE_NEXT'
if scene.render.engine == 'BLENDER_WORKBENCH':
    shading = scene.display.shading
    has_texture = any(
        node.type == 'TEX_IMAGE' and node.image is not None
        for material in bpy.data.materials if material.use_nodes and material.node_tree
        for node in material.node_tree.nodes)
    shading.light = 'STUDIO'
    shading.color_type = 'TEXTURE' if has_texture else 'MATERIAL'
    try:
        shading.show_shadows = True
        shading.show_cavity = True
        shading.cavity_type = 'BOTH'
        shading.show_specular_highlight = True
        shading.show_object_outline = False
    except Exception:
        pass
    try:
        scene.display.render_aa = '16'
    except Exception:
        pass
    if scene.world is None:
        scene.world = bpy.data.worlds.new('World')
    # Neutral mid-tone backdrop keeps both white and black parts readable.
    scene.world.color = (0.14, 0.16, 0.19)
    try:
        shading.background_type = 'WORLD'
    except Exception:
        pass

cam_data = bpy.data.cameras.new('FdmPreviewCamera')
cam = bpy.data.objects.new('FdmPreviewCamera', cam_data)
scene.collection.objects.link(cam)
scene.camera = cam
cam_data.type = 'ORTHO'
cam_data.ortho_scale = maxdim * 1.15
dist = maxdim * 3
directions = {
    'front': Vector((0, -1, 0)),
    'left': Vector((-1, 0, 0)),
    'back': Vector((0, 1, 0)),
    'right': Vector((1, 0, 0)),
}
for name, direction in directions.items():
    cam.location = center + direction.normalized() * dist
    cam.rotation_euler = (center - cam.location).to_track_quat('-Z', 'Y').to_euler()
    scene.render.filepath = str(outdir / (name + '.png'))
    bpy.ops.render.render(write_still=True)
"""


class PreviewUnavailable(ValueError):
    """The artifact cannot be previewed with the configured engines."""


def _lock_for(key):
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def _cache_dir(workspace, digest):
    if not (isinstance(digest, str) and len(digest) == 64
            and all(ch in '0123456789abcdef' for ch in digest)):
        raise ValueError('Invalid preview cache key')
    return safe(Path(workspace), 'runtime/previews/' + digest + '/' + PREVIEW_REVISION)


def glb_views(workspace, artifact, digest):
    """Return {view: png_path} for a recorded GLB, rendering once per digest."""
    artifact = Path(artifact)
    if artifact.suffix.lower() != '.glb':
        raise PreviewUnavailable('Model preview requires a GLB artifact')
    if artifact.stat().st_size > GLB_SIZE_LIMIT:
        raise PreviewUnavailable('GLB exceeds the preview size limit')
    folder = _cache_dir(workspace, digest)
    views = {name: safe(folder, name + '.png') for name in GLB_VIEWS}
    if all(path.is_file() and path.stat().st_size > 0 for path in views.values()):
        return views
    with _lock_for(digest):
        if all(path.is_file() and path.stat().st_size > 0 for path in views.values()):
            return views
        settings = config(Path(workspace))
        configured = settings.get('blender_exe', '')
        exe = location(Path(workspace), configured) if configured else None
        if exe is None or not exe.is_file():
            raise PreviewUnavailable('Configured blender_exe is missing; model preview is unavailable')
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='fdm-preview-') as temp:
            temp_dir = Path(temp)
            frozen = temp_dir / 'model.glb'
            shutil.copyfile(artifact, frozen)
            if sha(frozen) != digest:
                raise PreviewUnavailable('GLB changed before rendering; refresh the preview')
            script = temp_dir / 'render_preview.py'
            script.write_text(_RENDER_SCRIPT, encoding='utf-8')
            output = temp_dir / 'out'
            output.mkdir()
            try:
                result = subprocess.run(
                    [str(exe), '--background', '--factory-startup', '--python-exit-code', '1',
                     '--python', str(script), '--', str(frozen), str(output)],
                    capture_output=True, text=True, encoding='utf-8', errors='replace',
                    timeout=RENDER_TIMEOUT)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise PreviewUnavailable('Blender preview failed: ' + str(exc)) from exc
            if result.returncode != 0:
                tail = ' '.join((result.stderr or result.stdout or '').split())[-300:]
                raise PreviewUnavailable('Blender preview failed: ' + (tail or 'exit code ' + str(result.returncode)))
            for name, target in views.items():
                source = output / (name + '.png')
                if not source.is_file() or source.stat().st_size == 0:
                    raise PreviewUnavailable('Blender did not render view: ' + name)
                staged = target.with_name(target.name + '.' + uuid.uuid4().hex + '.tmp')
                try:
                    shutil.copyfile(source, staged)
                    os.replace(staged, target)
                finally:
                    staged.unlink(missing_ok=True)
    return views


def embedded_3mf_preview(artifact):
    """Return (mime, bytes) for an image embedded in a 3MF archive."""
    try:
        with zipfile.ZipFile(artifact) as archive:
            names = [name for name in archive.namelist()
                     if name.lower().endswith(('.png', '.jpg', '.jpeg'))]
            if not names:
                raise PreviewUnavailable('This 3MF has no embedded preview image')
            def rank(name):
                low = name.lower()
                group = 0 if 'plate' in low else 1 if 'thumbnail' in low else 2
                return (group, -archive.getinfo(name).file_size, low)
            chosen = min(names, key=rank)
            if archive.getinfo(chosen).file_size > 32 * 1024 * 1024:
                raise PreviewUnavailable('Embedded 3MF preview image is too large')
            data = archive.read(chosen)
    except (OSError, zipfile.BadZipFile) as exc:
        raise PreviewUnavailable('Cannot read 3MF preview: ' + str(exc)) from exc
    if not data:
        raise PreviewUnavailable('Embedded 3MF preview image is empty')
    mime = 'image/png' if chosen.lower().endswith('.png') else 'image/jpeg'
    return mime, data
