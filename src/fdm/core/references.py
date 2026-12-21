"""Reference image contracts shared by Run creation and the local workbench."""
import struct
import zlib
from pathlib import PurePosixPath

from .artifact import safe

VIEWS = ('front', 'left', 'back', 'right')
RECOLOR_VIEWS = (*VIEWS, 'top', 'bottom')
MAX_UPLOAD_BYTES = 32 * 1024 * 1024
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


def png_header(data):
    if not data.startswith(PNG_SIGNATURE) or len(data) < 33 or data[8:16] != b'\x00\x00\x00\rIHDR':
        raise ValueError('Invalid PNG header')
    if zlib.crc32(data[12:29]) != struct.unpack('>I', data[29:33])[0]:
        raise ValueError('PNG header checksum mismatch')
    width, height, depth, color, _, _, _ = struct.unpack('>IIBBBBB', data[16:29])
    if not width or not height:
        raise ValueError('Invalid PNG dimensions')
    return {'width': width, 'height': height, 'rgba': depth == 8 and color == 6}


def png_metadata(payload):
    """Validate upload framing, checksums and bounds without decoding pixels."""
    if not 45 <= len(payload) <= MAX_UPLOAD_BYTES:
        raise ValueError('Only PNG images up to 32 MiB are supported')
    details = png_header(payload)
    if not 64 <= details['width'] <= 8192 or not 64 <= details['height'] <= 8192:
        raise ValueError('Image dimensions must be between 64 and 8192 pixels')
    pos, chunks, found_idat = 8, 0, False
    while pos + 12 <= len(payload) and chunks < 20000:
        length, kind = struct.unpack('>I4s', payload[pos:pos + 8])
        end = pos + 12 + length
        if end > len(payload):
            break
        if zlib.crc32(memoryview(payload)[pos + 4:end - 4]) != struct.unpack('>I', payload[end - 4:end])[0]:
            raise ValueError('PNG chunk checksum mismatch')
        if kind == b'IDAT':
            found_idat = True
        if kind == b'IEND':
            if length or end != len(payload) or not found_idat:
                raise ValueError('Invalid PNG ending or missing image data')
            return {**details, 'bytes': len(payload)}
        pos = end
        chunks += 1
    raise ValueError('Incomplete PNG image or too many chunks')


def reference_name(value):
    """Portable relative paths under references/ or inputs/."""
    path = PurePosixPath(value)
    if (not value or path.as_posix() != value or path.is_absolute() or not path.parts
            or any(part == '..' or part.endswith((' ', '.')) or
                   any(char in '\\:<>"|?*' or ord(char) < 32 for char in part)
                   for part in path.parts)):
        raise ValueError('Invalid reference path: ' + value)
    return path.as_posix()


def image_requirements(pipe):
    """Only paths explicitly bound to the new Run snapshot are required now.

    Earlier-stage outputs and legacy external bindings remain execution-time
    checks. The Registry compiles named image inputs into upload targets.
    """
    rows = []
    for stage, config in pipe['stages'].items():
        if config['kind'] == 'silhouette':
            for view in config['views']:
                rows.append({'path': 'original/'+view+'.png', 'stage': stage, 'name': view, 'png': True})
        if config['kind'] != 'comfy':
            continue
        spec = config.get('workflow_registry', {}).get('contract', {}).get('inputs', {})
        by_target = {item['target']: name for name, item in spec.items()
                     if item['kind'] == 'image'}
        for target, value in config.get('uploads', {}).items():
            for prefix in ('{inputs}/', '{run}/inputs/'):
                if value.startswith(prefix):
                    name = by_target.get(target, target)
                    path = reference_name(value[len(prefix):])
                    rows.append({'path': path, 'stage': stage, 'name': name,
                                 'png': config.get('equal_size_refs', False)})
                    break
    return rows


def validate_frozen_references(pipe, inputs):
    sizes = {}
    for spec in image_requirements(pipe):
        path = safe(inputs, spec['path'])
        if not path.is_file() or not path.stat().st_size:
            raise ValueError('Missing Run reference for ' + spec['stage'] + ': ' + spec['path'])
        if spec['png']:
            try:
                with path.open('rb') as stream:
                    meta = png_header(stream.read(33))
            except ValueError as exc:
                raise ValueError('Invalid PNG Run reference: ' + spec['path']) from exc
            sizes.setdefault(spec['stage'], set()).add((meta['width'], meta['height']))
    for stage, dimensions in sizes.items():
        if pipe['stages'][stage].get('equal_size_refs') and len(dimensions) > 1:
            raise ValueError('Run references for ' + stage + ' must use the same pixel dimensions')
