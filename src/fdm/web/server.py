"""Offline, loopback-only FDM dashboard.

Read-only Run introspection plus explicit user actions: upload project reference PNGs,
switch the active Run or create a new Run. Does not bypass CLI approval gates,
execute external engines, or expose the workspace beyond loopback.
"""
import hashlib
import json
import os
import secrets
import shutil
import uuid
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import parse_qs, urlsplit
from pathlib import PurePosixPath

from ..core import common as C
from ..core.artifact import reject_link, safe, sha
from ..core.runtime import WorkspaceLocked, lock, read_run
from ..core.session import append_event, ensure, project_update, select_run, view
from ..core.project import create_run
from ..core.pipeline import resolved_pipeline
from ..core.references import (MAX_UPLOAD_BYTES, RECOLOR_VIEWS, VIEWS, image_requirements,
                               png_header, png_metadata, reference_name)

REFERENCE_IMAGES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                    '.webp': 'image/webp', '.gif': 'image/gif'}
MAX_JSON_PREVIEW = 2 * 1024 * 1024
MAX_LOG_TAIL = 512 * 1024


def _reference_card(path, name, *, required=False, digest=None, recolor=False):
    record = {'path': name, 'required': required, 'exists': False}
    try:
        with path.open('rb') as stream:
            header = stream.read(33)
            stat = os.fstat(stream.fileno())
        record.update(exists=True, bytes=stat.st_size, sha256=digest,
                      revision=f'{stat.st_mtime_ns}:{stat.st_size}')
        if path.suffix.lower() == '.png':
            record.update(png_header(header))
            if recolor:
                _recolor_image(record)
    except FileNotFoundError:
        if digest:
            record['invalid'] = 'Frozen reference is missing'
    except (ValueError, OSError) as exc:
        record['invalid'] = str(exc)
    return record


def _recolor_image(details):
    if not details.get('rgba') or max(details['width'], details['height']) > 2048:
        raise ValueError('Recolor needs an RGBA PNG at up to 2048 pixels per side')


def _project_reference_specs(project, root=None):
    route = C.load(safe(project, 'design.json'))['route']
    requirements, issues = {}, []
    if root is not None:
        try:
            pipe = resolved_pipeline(root, project, route)
            for item in image_requirements(pipe):
                requirements.setdefault(item['path'], []).append(item['name'])
        except (ValueError, KeyError, OSError) as exc:
            issues.append(str(exc))
    group, views = ('views', RECOLOR_VIEWS) if route == 'recolor' else ('original', VIEWS)
    names = list(requirements) if requirements and route != 'recolor' else [f'{group}/{side}.png' for side in views]
    names = list(dict.fromkeys((*names, *requirements)))
    return route, names, requirements, issues


def refs(project, root=None):
    """Project references are lightweight metadata; image bytes are fetched on demand."""
    route, names, requirements, issues = _project_reference_specs(project, root)
    items = []
    for name in names:
        path = safe(project, 'references/' + name)
        item = _reference_card(path, name, required=name in requirements,
                               recolor=route == 'recolor' and name.startswith('views/'))
        item['bindings'] = requirements.get(name, [])
        items.append(item)
    # Retain the original four-view fields for existing loopback API clients.
    views = {side: _reference_card(safe(project, 'references/original/' + side + '.png'),
                                  'original/' + side + '.png') for side in VIEWS}
    dims = {(item['width'], item['height']) for item in views.values()
            if 'width' in item and not item.get('invalid')}
    return {'views': views, 'complete': all(item['exists'] and not item.get('invalid') for item in views.values()),
            'consistent': len(dims) <= 1, 'scope': 'project', 'route': route,
            'warning': 'Four views have different pixel dimensions' if len(dims) > 1 else None,
            'items': items, 'issues': issues}


def run_refs(project, run_id):
    if run_id is None:
        return None
    run, manifest = read_run(project, run_id)
    result = []
    for row in sorted(manifest.get('inputs', []), key=lambda x: x['path']):
        if not row['path'].startswith('inputs/'):
            continue
        name = reference_name(row['path'][len('inputs/'):])
        if PurePosixPath(name).suffix.lower() not in REFERENCE_IMAGES:
            continue
        path = safe(run, 'inputs/' + name)
        result.append(_reference_card(path, name, digest=row['sha256']))
    return {'scope': 'run', 'run_id': run_id, 'route': manifest['route'], 'items': result}


def find_reference(root, project, query):
    run_id = query.get('run')
    if run_id:
        if 'path' not in query or 'view' in query:
            raise ValueError('Frozen references require a Run and relative path')
        name = reference_name(query['path'])
        run, manifest = read_run(project, run_id)
        relative = 'inputs/' + name
        entry = next((row for row in manifest.get('inputs', []) if row['path'] == relative), None)
        if not entry:
            raise ValueError('Reference is not in this Run snapshot')
        source = safe(run, relative)
        return source, entry['sha256']
    name = project_reference_name(root, project, query)
    return safe(project, 'references/' + name), None


def project_reference_name(root, project, query):
    if 'path' not in query:
        side = query.get('view')
        if side not in VIEWS:
            raise ValueError('Unknown reference view')
        return 'original/' + side + '.png'  # Legacy explicit project view.
    if 'view' in query:
        raise ValueError('Choose a project reference path or a legacy view, not both')
    name = reference_name(query['path'])
    _, names, _, _ = _project_reference_specs(project, root)
    if name not in names:
        raise ValueError('Reference path is not a project input slot')
    return name


def list_projects(workspace):
    response = []
    for item in sorted((workspace / 'projects').glob('*/*/design.json')):
        safe(workspace, item.relative_to(workspace))
        p = item.parent
        reject_link(p)
        d = C.load(item)
        try:
            state = ensure(p, persist=False)
        except (ValueError, OSError):
            state = {}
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
    return safe(root, C.project(root, ident).relative_to(root))


def saved_artifact(project, run_id, relative):
    """Only expose a recorded, unchanged artifact of the specified Run."""
    if not isinstance(relative, str):
        raise ValueError('Artifact path is required')
    run, manifest = read_run(project, run_id)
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


def upload_view(root, ident, side, payload, *, relative=None):
    metadata = png_metadata(payload)
    project = project_path(root, ident)
    with lock(root):
        if relative is not None and side is not None:
            raise ValueError('Choose a project reference path or a legacy view, not both')
        query = {'view': side} if relative is None else {'path': relative}
        name = project_reference_name(root, project, query)
        if not name.lower().endswith('.png'):
            raise ValueError('Only PNG slots can be edited in the workbench; copy other inputs using the filesystem')
        if C.load(safe(project, 'design.json'))['route'] == 'recolor' and name.startswith('views/'):
            _recolor_image(metadata)
        dest = safe(project, 'references/' + name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(payload).hexdigest()
        if dest.is_file() and sha(dest) == digest:
            return {'view': side, 'path': name, 'unchanged': True, **metadata,
                    'sha256': digest, 'references': refs(project, root)}
        old_archive = None
        if dest.exists():
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
            archive = safe(project, 'assets/reference-history/' + stamp + '-' +
                           uuid.uuid4().hex[:6] + '/' + dest.name)
            archive.parent.mkdir(parents=True, exist_ok=False)
            shutil.copy2(dest, archive)
            old_archive = archive.relative_to(project).as_posix()
        temp = safe(dest.parent, '.fdm-upload-' + uuid.uuid4().hex)
        try:
            temp.write_bytes(payload)
            os.replace(temp, dest)
        finally:
            temp.unlink(missing_ok=True)
        project_update(append_event, project, 'reference_uploaded', view=side, path=name,
                       sha256=digest, width=metadata['width'], height=metadata['height'],
                       archived_previous=old_archive)
    return {'view': side, 'path': name, 'unchanged': False, **metadata,
            'sha256': digest, 'archived_previous': old_archive,
            'references': refs(project, root)}


def tail_log(project, run_id):
    run, _ = read_run(project, run_id)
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

    def send_file(self, path, content_type, filename=None, expected_sha=None):
        import re
        with path.open('rb') as stream:
            if expected_sha is not None:
                digest = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(chunk)
                if digest.hexdigest() != expected_sha:
                    raise ValueError('Frozen reference changed or is missing')
                stream.seek(0)
            self.send_response(200)
            self.headers_common(content_type, os.fstat(stream.fileno()).st_size)
            if filename:
                clean = re.sub(r'[^A-Za-z0-9._-]', '_', filename)
                self.send_header('Content-Disposition', 'attachment; filename="' + clean + '"')
            self.end_headers()
            shutil.copyfileobj(stream, self.wfile, length=1024 * 1024)

    def send_json(self, payload, status=200):
        self.send_bytes(json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                        status=status)

    def query(self):
        p = urlsplit(self.path)
        return p.path, {key: value[0] for key, value in parse_qs(p.query).items()}

    def handle_error(self, exc):
        code = 409 if isinstance(exc, WorkspaceLocked) else 400 if isinstance(exc, (ValueError, KeyError)) else 500
        self.send_json({'error': str(exc) if code != 500 else 'Internal server error'}, status=code)

    def session_view(self, project):
        return view(project, root=self.server.workspace, summary=True)

    def mutation_receipt(self, project, **data):
        # A readback failure must not turn a committed write into a retryable error.
        try:
            data['session'] = self.session_view(project)
        except (ValueError, KeyError, OSError):
            data['warning'] = 'Change saved; could not refresh Session. Refresh the dashboard before retrying.'
        return self.send_json(data)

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
                state = self.session_view(project)
                return self.send_json({'session': state, 'references': refs(project, root),
                                       'run_references': run_refs(project, state['active_run'])})
            if path == '/api/reference':
                project = project_path(root, q['project'])
                source, digest = find_reference(root, project, q)
                media = REFERENCE_IMAGES.get(source.suffix.lower())
                if media is None or not source.is_file():
                    raise ValueError('Reference view missing')
                return self.send_file(source, media, expected_sha=digest)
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
                if 'run' in q:
                    raise ValueError('Frozen Run references are read-only')
                return self.send_json(upload_view(root, q['project'], q.get('view'), body, relative=q.get('path')))
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                raise ValueError('Expected application/json')
            data = json.loads(body.decode('utf-8'))
            if not isinstance(data, dict):
                raise ValueError('Expected JSON object')
            project = project_path(root, data['project'])
            if path == '/api/new-run':
                result = create_run(root, data['project'], request_id=data.get('request_id'))
                return self.mutation_receipt(project, run_id=result.name)
            if path == '/api/select-run':
                with lock(root):
                    select_run(project, data['run'])
                return self.mutation_receipt(project, run_id=data['run'])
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
