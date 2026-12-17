"""Offline, loopback-only FDM dashboard.

Read-only Run introspection plus explicit user actions: upload four reference PNGs,
switch the active Run or create a new Run. Does not bypass CLI approval gates,
execute external engines, or expose the workspace beyond loopback.
"""
import hashlib
import json
import os
import secrets
import shutil
import struct
import uuid
import webbrowser
import zlib
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from ..core import common as C
from ..core.artifact import reject_link, safe, sha
from ..core.runtime import lock
from ..core.session import append_event, ensure, select_run, view
from ..core.project import new_run


VIEWS = ('front', 'left', 'back', 'right')
MAX_UPLOAD_BYTES = 32 * 1024 * 1024
MAX_JSON_PREVIEW = 2 * 1024 * 1024
MAX_LOG_TAIL = 512 * 1024


def png_metadata(payload):
    """Validate PNG framing, CRC and usable dimensions without image libraries."""
    if (not payload.startswith(b'\x89PNG\r\n\x1a\n') or
            len(payload) < 45 or len(payload) > MAX_UPLOAD_BYTES):
        raise ValueError('Only PNG images up to 32 MiB are supported')
    pos, chunks, found_idat, found_end = 8, 0, False, False
    width, height = None, None
    while pos < len(payload):
        if pos + 12 > len(payload):
            raise ValueError('Truncated PNG chunk')
        length = struct.unpack('>I', payload[pos:pos + 4])[0]
        kind = payload[pos + 4:pos + 8]
        end = pos + 12 + length
        if end > len(payload):
            raise ValueError('Truncated PNG data')
        crc = struct.unpack('>I', payload[pos + 8 + length:end])[0]
        if zlib.crc32(payload[pos + 4:pos + 8 + length]) != crc:
            raise ValueError('PNG chunk checksum mismatch')
        if chunks == 0:
            if kind != b'IHDR' or length != 13:
                raise ValueError('Invalid PNG header')
            width, height = struct.unpack('>II', payload[pos + 8:pos + 16])
            if not 64 <= width <= 8192 or not 64 <= height <= 8192:
                raise ValueError('Image dimensions must be between 64 and 8192 pixels')
        if kind == b'IDAT':
            found_idat = True
        if kind == b'IEND':
            if length or end != len(payload):
                raise ValueError('Invalid PNG ending')
            found_end = True
            break
        pos = end
        chunks += 1
        if chunks > 20000:
            raise ValueError('Too many PNG chunks')
    if not found_idat or not found_end:
        raise ValueError('Incomplete PNG image')
    return {'width': width, 'height': height, 'bytes': len(payload)}


def refs(project):
    result = {}
    folder = safe(project, 'references/original')
    for side in VIEWS:
        p = safe(folder, side + '.png')
        if p.is_file():
            reject_link(p)
            try:
                head = p.read_bytes()
                details = png_metadata(head)
                details['sha256'] = hashlib.sha256(head).hexdigest()
                details['exists'] = True
            except (OSError, ValueError) as exc:
                details = {'exists': True, 'invalid': str(exc)}
        else:
            details = {'exists': False}
        result[side] = details
    dims = {(v['width'], v['height']) for v in result.values()
            if v.get('exists') and not v.get('invalid')}
    return {'views': result, 'complete': all(v.get('exists') and not v.get('invalid')
                                            for v in result.values()),
            'consistent': len(dims) <= 1,
            'warning': 'Four views must use the same pixel dimensions'
            if len(dims) > 1 else None}


def list_projects(workspace):
    response = []
    for item in sorted((workspace / 'projects').glob('*/*/design.json')):
        p = item.parent
        reject_link(p)
        d = C.load(item)
        state = ensure(p)
        run_id = state.get('active_run')
        status = 'not_started'
        if run_id:
            manifest = safe(p / 'runs' / run_id, 'manifest.json')
            if manifest.is_file():
                status = C.load(manifest).get('status', 'unknown')
        response.append({'id': d['id'], 'title': d.get('title') or d['id'],
                         'route': d.get('route'), 'active_run': run_id, 'status': status})
    return response


def project_path(root, ident):
    return C.project(root, ident)


def current_run(project, run_id):
    if not isinstance(run_id, str) or not run_id:
        raise ValueError('A Run ID is required')
    run = safe(project / 'runs', run_id)
    if run.parent.resolve() != (project / 'runs').resolve():
        raise ValueError('Invalid Run ID')
    manifest = safe(run, 'manifest.json')
    if not manifest.is_file():
        raise ValueError('Run does not exist in this project')
    return run, C.load(manifest)


def saved_artifact(project, run_id, relative):
    """Only expose a recorded, unchanged artifact of the specified Run."""
    if not isinstance(relative, str):
        raise ValueError('Artifact path is required')
    run, manifest = current_run(project, run_id)
    saved = [entry for record in manifest['stages'].values()
             for entry in record.get('artifacts', [])
             if entry.get('path') == relative]
    if len(saved) != 1:
        raise ValueError('Only recorded Run artifacts can be opened')
    path = safe(run, relative)
    entry = saved[0]
    if (not path.is_file() or path.stat().st_size != entry['bytes']
            or sha(path) != entry['sha256']):
        raise ValueError('Artifact changed or missing; inspect the Run')
    return path


def upload_view(root, ident, side, payload):
    if side not in VIEWS:
        raise ValueError('View must be front, left, back or right')
    metadata = png_metadata(payload)
    project = project_path(root, ident)
    with lock(root):
        directory = safe(project, 'references/original')
        directory.mkdir(parents=True, exist_ok=True)
        dest = safe(directory, side + '.png')
        digest = hashlib.sha256(payload).hexdigest()
        if dest.is_file() and sha(dest) == digest:
            return {'view': side, 'unchanged': True, **metadata,
                    'sha256': digest, 'references': refs(project)}
        old_archive = None
        if dest.exists():
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            archive = safe(project, 'assets/reference-history/' +
                           stamp + '-' + uuid.uuid4().hex[:6] + '/' + side + '.png')
            archive.parent.mkdir(parents=True, exist_ok=False)
            shutil.copy2(dest, archive)
            old_archive = archive.relative_to(project).as_posix()
        temp = safe(directory, '.fdm-upload-' + uuid.uuid4().hex)
        try:
            temp.write_bytes(payload)
            os.replace(temp, dest)
        finally:
            temp.unlink(missing_ok=True)
        append_event(project, 'reference_uploaded', view=side,
                     sha256=digest, width=metadata['width'], height=metadata['height'],
                     archived_previous=old_archive)
    return {'view': side, 'unchanged': False, **metadata,
            'sha256': digest, 'archived_previous': old_archive,
            'references': refs(project)}


def tail_log(project, run_id):
    run, _ = current_run(project, run_id)
    folder = safe(run, 'logs')
    if not folder.is_dir():
        return {'events': [], 'file': None}
    logs = sorted((p for p in folder.glob('cli-*.jsonl') if p.is_file()),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    if not logs:
        return {'events': [], 'file': None}
    path = safe(folder, logs[0].name)
    reject_link(path)
    with path.open('rb') as stream:
        stream.seek(0, 2)
        end = stream.tell()
        stream.seek(max(0, end - MAX_LOG_TAIL))
        raw = stream.read().decode('utf-8', 'replace')
    items = []
    for line in raw.splitlines()[-150:]:
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                items.append({key: row.get(key) for key in (
                    'timestamp', 'level', 'stage', 'event', 'message',
                    'status', 'reason', 'duration_ms', 'adapter') if key in row})
        except ValueError:
            continue
    return {'events': items, 'file': str(path)}


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = 'FDM-Local-Web/1.0'

    def log_message(self, format_string, *args):
        # Do not emit full user-supplied URLs to stdout.
        if os.getenv('FDM_WEB_DEBUG') == '1':
            super().log_message(format_string, *args)

    def secure(self):
        host = self.headers.get('Host', '')
        return host in (f'127.0.0.1:{self.server.server_port}',
                        f'localhost:{self.server.server_port}',
                        '127.0.0.1', 'localhost')

    def headers_common(self, content_type, length):
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; img-src 'self' blob: data:; "
                         "script-src 'self'; style-src 'self'; connect-src 'self'; "
                         "base-uri 'none'; object-src 'none'; frame-ancestors 'none'")

    def send_bytes(self, payload, content_type='application/json; charset=utf-8',
                   status=200, filename=None):
        self.send_response(status)
        self.headers_common(content_type, len(payload))
        if filename:
            self.send_header('Content-Disposition', 'attachment; filename="' +
                             filename.replace('"', '') + '"')
        self.end_headers()
        self.wfile.write(payload)

    def send_file(self, path, content_type, filename=None):
        import re
        self.send_response(200)
        self.headers_common(content_type, path.stat().st_size)
        if filename:
            clean = re.sub(r'[^A-Za-z0-9._-]', '_', filename)
            self.send_header('Content-Disposition', 'attachment; filename="' + clean + '"')
        self.end_headers()
        with path.open('rb') as stream:
            shutil.copyfileobj(stream, self.wfile, length=1024 * 1024)

    def send_json(self, payload, status=200):
        self.send_bytes(json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                        status=status)

    def query(self):
        p = urlsplit(self.path)
        return p.path, {key: value[0] for key, value in parse_qs(p.query).items()}

    def handle_error(self, exc):
        code = 400 if isinstance(exc, (ValueError, KeyError, json.JSONDecodeError)) else 500
        self.send_json({'error': str(exc) if code == 400 else 'Internal server error'}, status=code)

    def do_GET(self):
        if not self.secure():
            self.send_json({'error': 'Host not allowed'}, 403)
            return
        try:
            path, q = self.query()
            root = self.server.workspace
            if path == '/api/bootstrap':
                return self.send_json({'token': self.server.token, 'workspace': str(root),
                                       'version': '1.0'})
            if path == '/api/projects':
                return self.send_json({'projects': list_projects(root)})
            if path == '/api/session':
                project = project_path(root, q['project'])
                return self.send_json({'session': view(project),
                                       'references': refs(project)})
            if path == '/api/reference':
                project = project_path(root, q['project'])
                if q['view'] not in VIEWS:
                    raise ValueError('Unknown reference view')
                source = safe(project, 'references/original/' + q['view'] + '.png')
                reject_link(source)
                if not source.is_file():
                    raise ValueError('Reference view missing')
                return self.send_file(source, 'image/png')
            if path in ('/api/artifact', '/api/document'):
                project = project_path(root, q['project'])
                source = saved_artifact(project, q['run'], q['path'])
                if path == '/api/document':
                    if source.suffix.lower() not in ('.json', '.md', '.txt'):
                        raise ValueError('Only text reports support inline preview')
                    if source.stat().st_size > MAX_JSON_PREVIEW:
                        raise ValueError('Report exceeds preview limit')
                    return self.send_json({'path': q['path'], 'text':
                                           source.read_text(encoding='utf-8')})
                return self.send_file(source, 'application/octet-stream',
                                      filename=source.name)
            if path == '/api/logs':
                project = project_path(root, q['project'])
                return self.send_json(tail_log(project, q['run']))
            if path in ('/', '/index.html', '/app.js', '/style.css'):
                name = 'index.html' if path == '/' else path[1:]
                mime = {'index.html': 'text/html; charset=utf-8',
                        'app.js': 'text/javascript; charset=utf-8',
                        'style.css': 'text/css; charset=utf-8'}[name]
                resource = files('fdm.web').joinpath('static', name)
                return self.send_bytes(resource.read_bytes(), mime)
            return self.send_json({'error': 'Not found'}, 404)
        except (ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
            self.handle_error(exc)

    def do_POST(self):
        if not self.secure():
            return self.send_json({'error': 'Host not allowed'}, 403)
        origin = self.headers.get('Origin')
        allowed = (f'http://127.0.0.1:{self.server.server_port}',
                   f'http://localhost:{self.server.server_port}')
        if origin not in (None, *allowed):
            return self.send_json({'error': 'Origin not allowed'}, 403)
        if not secrets.compare_digest(self.headers.get('X-FDM-Token', ''),
                                      self.server.token):
            return self.send_json({'error': 'Invalid request token'}, 403)
        try:
            length = int(self.headers.get('Content-Length', '-1'))
            if length < 0 or length > MAX_UPLOAD_BYTES:
                raise ValueError('Request exceeds maximum size or has no Content-Length')
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError('Incomplete request body')
            path, q = self.query()
            root = self.server.workspace
            if path == '/api/reference':
                if self.headers.get('Content-Type', '').split(';')[0] != 'image/png':
                    raise ValueError('Upload a PNG image')
                return self.send_json(upload_view(root, q['project'], q['view'], body))
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                raise ValueError('Expected application/json')
            data = json.loads(body.decode('utf-8'))
            if not isinstance(data, dict):
                raise ValueError('Expected JSON object')
            project = project_path(root, data['project'])
            if path == '/api/new-run':
                with lock(root):
                    # Image bindings reference originals snapshotted on new-run.
                    pipeline_path = project / 'pipeline.json'
                    if pipeline_path.is_file():
                        pipeline = C.load(pipeline_path)
                        generation = pipeline.get('stages', {}).get('generate', {})
                        if generation.get('kind') == 'comfy':
                            state = refs(project)
                            if not state['complete'] or not state['consistent']:
                                raise ValueError('Upload four equal-sized PNG views before a ComfyUI Run')
                    result = new_run(SimpleNamespace(project=data['project'], route=None))
                return self.send_json({'run_id': result.name, 'session': view(project)})
            if path == '/api/select-run':
                with lock(root):
                    select_run(project, data['run'])
                return self.send_json({'session': view(project)})
            raise ValueError('Unknown action')
        except (ValueError, KeyError, OSError, UnicodeError, json.JSONDecodeError) as exc:
            self.handle_error(exc)


def serve(port=8765, open_browser=True, root=None):
    root = root or C.workspace()
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        raise ValueError('Port must be between 1024 and 65535')
    server = ThreadingHTTPServer(('127.0.0.1', port), DashboardHandler)
    server.workspace = root
    server.token = secrets.token_urlsafe(32)
    server.daemon_threads = True
    url = f'http://127.0.0.1:{port}'
    print('FDM Workbench: ' + url, flush=True)
    print('Workspace: ' + str(root), flush=True)
    print('Local only. Press Ctrl+C to stop.', flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.25)
    finally:
        server.server_close()


def command(args):
    serve(port=args.port, open_browser=not args.no_open)


def add_commands(sp):
    p = sp.add_parser('web', help='Open the offline, local project dashboard')
    p.add_argument('--port', type=int, default=8765)
    p.add_argument('--no-open', action='store_true')
    p.set_defaults(fn=command)
