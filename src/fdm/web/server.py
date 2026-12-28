"""Loopback dashboard for Run inspection and explicit user actions.

Core services enforce workspace locks, approval and execution policies.
"""
import contextlib
import errno
import hashlib
import io
import json
import os
import secrets
import shutil
import tempfile
import threading
import uuid
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from itertools import count
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from pathlib import Path, PurePosixPath

from ..core import common as C
from ..core import run_service, locations, reference_intake
from ..core.artifact import reject_link, safe, sha
from ..core.diagnostics import invocation
from ..core.execution import import_artifacts
from ..core.geometry_repair import (REPAIR_MAX_BYTES, candidate_source, repaired_source_info,
                                    source_digest)
from ..core.runtime import WorkspaceLocked, load_run, lock, read_run
from ..core.session import append_event, ensure, project_update, select_run, view
from ..core.project import create_project, create_run
from ..core.pipeline import resolved_pipeline
from ..core.release import release as release_run
from ..core.references import (MAX_UPLOAD_BYTES, RECOLOR_VIEWS, VIEWS, image_requirements,
                               png_header, png_metadata, reference_name)
from ..validators.gate import validate_run
from . import control
from .preview import GLB_VIEWS, embedded_3mf_preview, glb_views

REFERENCE_IMAGES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                    '.webp': 'image/webp', '.gif': 'image/gif'}
MAX_JSON_PREVIEW = 2 * 1024 * 1024
MODEL_MAX_BYTES = 512 * 1024 * 1024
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


def create_web_project(root, data):
    route = data.get('route')
    if route not in ('reconstruction', 'recolor', 'text'):
        raise ValueError('请选择参考图建模、已有模型编辑或文字描述建模')
    title = data.get('title')
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 80:
        raise ValueError('请输入 1 到 80 个字符的项目名称')
    automatic_id = 'name' not in data
    series = data.get('series', 'misc')
    name = 'model-' + uuid.uuid4().hex[:12] if automatic_id else data['name']
    try:
        if not isinstance(series, str) or not isinstance(name, str):
            raise ValueError()
        ident = locations.project_id(series + '/' + name)
    except ValueError:
        raise ValueError('目录名请使用小写字母、数字和短横线，避开系统保留名称') from None
    preset = data.get('preset', 'manual')
    if preset not in ('manual', 'workspace', 'comfy'):
        raise ValueError('请选择有效的建模方式')
    if route == 'text' and (data.get('text_kind') not in ('art', 'engineering', 'organizer', 'planetary', 'mechanical') or preset != 'manual'):
        raise ValueError('请选择艺术模型或工程模型')
    args = SimpleNamespace(series=series, name=name, title=title.strip(),
                           route='reconstruction' if route == 'text' else route,
                           text_kind=data.get('text_kind') if route == 'text' else None,
                           brief=data.get('brief') or None)
    directory = data.get('directory', '' if automatic_id else None)
    if 'directory' in data and not isinstance(directory, str):
        raise ValueError('请输入项目保存位置的绝对路径')
    pipeline = reference_intake.template(root, preset) if route == 'reconstruction' else None
    create_project(root, args, pipeline=pipeline, directory=directory,
                   reference_setup=route == 'reconstruction' and automatic_id and 'preset' not in data)
    return {'project': ident}


def list_projects(workspace):
    response = []
    for p in locations.project_paths(workspace):
        d = C.load(safe(p, 'design.json'))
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
                         'route': d.get('route'), 'text_kind': d.get('text_kind'),
                         'active_run': run_id, 'status': 'blocked' if not run_id and d.get('text_kind') == 'engineering' else status})
    return response


def project_path(root, ident):
    return C.project(root, ident)


def recorded_artifact(project, run_id, relative):
    """Return (path, manifest entry) for a recorded, unchanged Run artifact."""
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
    return path, entry


def inherited_regions(project, run_id, digest):
    # Only reuse names from the exact plan verified when branching. Losing
    # access to the parent must not disable manual editing of the frozen copy.
    from ..regions import SCHEMA
    _, manifest = read_run(project, run_id)
    change = manifest.get('change_set') or {}
    if change.get('source_sha256') != digest or not change.get('parent_plan_sha256'):
        return []
    try:
        path, entry = recorded_artifact(project, change['parent_run'], 'color-plan/color-plan.json')
        if entry['sha256'] == change['parent_plan_sha256']:
            plan = C.load(path)
            if plan.get('schema') == SCHEMA:
                return plan['regions']
    except (ValueError, OSError, KeyError):
        pass
    return []


def saved_artifact(project, run_id, relative):
    """Only expose a recorded, unchanged artifact of the specified Run."""
    return recorded_artifact(project, run_id, relative)[0]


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


MAX_IMPORT_BYTES = REPAIR_MAX_BYTES


def repair_progress(project):
    try:
        folder = safe(Path(project), 'assets/repair-harness')
    except ValueError:
        folder = None
    empty = {'attempts': 0, 'ready': 0, 'latest': None, 'latest_ready': None}
    if folder is None or not folder.is_dir():
        return empty
    rows = []
    for child in sorted(folder.iterdir()):
        if not child.is_dir():
            continue
        try:
            evaluation = safe(child, 'evaluation.json')
            if not evaluation.is_file():
                continue
            data = C.load(evaluation)
            modified = evaluation.stat().st_mtime
        except (ValueError, OSError, KeyError):
            continue
        if not isinstance(data, dict):
            continue
        candidate = data.get('candidate') if isinstance(data.get('candidate'), dict) else {}
        mfg = data.get('manufacturability') if isinstance(data.get('manufacturability'), dict) else {}
        wall = mfg.get('wall_samples') if isinstance(mfg.get('wall_samples'), dict) else {}
        overhang = mfg.get('overhang') if isinstance(mfg.get('overhang'), dict) else {}
        plan = data.get('plan') if isinstance(data.get('plan'), dict) else {}
        blockers = data.get('screen_blockers') or plan.get('blockers') or data.get('warnings') or []
        rows.append({
            'sha256': candidate.get('sha256'),
            'ready': data.get('ready') is True,
            'decision': plan.get('decision'),
            'blockers': blockers[:6] if isinstance(blockers, list) else [],
            'wall_min_mm': wall.get('min_opposing_surface_mm'),
            'overhang_ratio': overhang.get('area_ratio'),
            'evaluated_at': datetime.fromtimestamp(modified, timezone.utc).isoformat(),
        })
    rows.sort(key=lambda row: row['evaluated_at'])
    ready = [row for row in rows if row['ready']]
    return {'attempts': len(rows), 'ready': len(ready),
            'latest': rows[-1] if rows else None,
            'latest_ready': ready[-1] if ready else None}
_JOBS = {}
_JOBS_LOCK = threading.Lock()
_JOB_SEQ = count(1)


class _JobOutput(io.TextIOBase):
    def __init__(self, job, limit=64 * 1024):
        self.job = job
        self.limit = limit

    def write(self, text):
        text = str(text)
        with _JOBS_LOCK:
            self.job['output'] = (self.job.get('output', '') + text)[-self.limit:]
        return len(text)

    def flush(self):
        return None


def _job_public(job):
    return {key: job.get(key) for key in (
        'id', 'project', 'run_id', 'until', 'status', 'started_at',
        'finished_at', 'error', 'output', 'proposal_id')}


def latest_job(root, project_id, run_id):
    with _JOBS_LOCK:
        matches = [job for job in _JOBS.values()
                   if job['root'] == str(root) and job['project'] == project_id
                   and job['run_id'] == run_id]
        if not matches:
            return None
        return _job_public(max(matches, key=lambda job: job['seq']))


def _run_execute_job(root, job, request):
    def update_gate(until):
        with _JOBS_LOCK:
            job['until'] = until

    status, error = 'done', None
    try:
        args = SimpleNamespace(cmd='web-execute', project=request.project, run=request.run, verbose=False)
        with C.use_workspace(root), invocation(args):
            with contextlib.redirect_stdout(_JobOutput(job)):
                from ..core.harness import dispatch
                dispatch(root, request.project, request, True, update_gate)
    except Exception as exc:  # Background jobs record failures for the dashboard.
        status, error = 'failed', str(exc)
    with _JOBS_LOCK:
        job['status'] = status
        job['error'] = error
        job['finished_at'] = datetime.now(timezone.utc).isoformat()


def start_execution(root, project_id, run_id, *, retry=False, confirmed_stopped=False, proof=None, optional=False,
                    expected_stage=None, context_id=None):
    request = run_service.plan_execution(root, project_id, run_id, retry=retry, confirmed_stopped=confirmed_stopped,
                                         proof=proof, optional=optional, workbench=True,
                                         expected_stage=expected_stage, context_id=context_id)
    if request is None:
        return None
    with _JOBS_LOCK:
        for existing in _JOBS.values():
            if existing['status'] == 'running' and existing['root'] == str(root):
                raise WorkspaceLocked('A stage execution job is already running in this workspace')
        job = {'seq': next(_JOB_SEQ), 'id': uuid.uuid4().hex, 'root': str(root),
               'project': project_id, 'run_id': run_id, 'until': request.until,
               'retry': bool(retry),
               'status': 'running', 'started_at': datetime.now(timezone.utc).isoformat(),
               'finished_at': None, 'error': None, 'output': ''}
        if proof is not None:
            job.update(proposal_id=proof['message_id'])
        _JOBS[job['id']] = job
        finished = sorted((item for item in _JOBS.values() if item['status'] != 'running'),
                          key=lambda item: item['seq'])
        for old in finished[:-32]:
            _JOBS.pop(old['id'], None)
    threading.Thread(target=_run_execute_job,
                     args=(root, job, request), daemon=True).start()
    with _JOBS_LOCK:
        return _job_public(job)


def approve_stage(root, data):
    by = data.get('by')
    note = data.get('note')
    by = by.strip() if isinstance(by, str) and by.strip() else 'web'
    note = note.strip() if isinstance(note, str) and note.strip() else '网页人工确认'
    if len(by) > 120 or len(note) > 2000:
        raise ValueError('Reviewer or note is too long')
    args = SimpleNamespace(cmd='web-approve', verbose=False, project=data['project'], run=data['run'],
                           stage=data['stage'], by=by, note=note)
    if 'context_id' in data:
        args.context_id=data['context_id']
    with invocation(args):
        return run_service.approve_stage(root, args, create_review=True, text=data.get('text'))


def continuation_job(root, project_id, run_id):
    try:
        return start_execution(root, project_id, run_id, optional=True)
    except (ValueError, KeyError, OSError):
        return None


def load_repair_candidate(root, project_id, run_id, candidate_path=None, *, confirmation=None):
    from ..core.geometry_repair import confirm_repair
    with invocation(SimpleNamespace(cmd='web-approve', project=project_id, run=run_id, verbose=False)):
        result = confirm_repair(root, project_id, run_id, candidate_path, confirmation)
    approved = {'stage': result['source_stage'], 'approved': True}
    job = continuation_job(root, project_id, run_id)
    return {**result, 'approved': True, 'approval': approved, 'job': job}


def validate_run_now(root, project_id, run_id):
    args = SimpleNamespace(cmd='web-validate', project=project_id, run=run_id, verbose=False)
    with invocation(args):
        return {'validation': validate_run(root, args)}


def release_version(root, data):
    project_id = data['project']
    run_id = data['run']
    version = data.get('version')
    if not isinstance(version, str) or not version.strip():
        raise ValueError('Release version is required (v1.0 or v1.0.0)')
    version = version.strip()
    include_evidence = data.get('include_evidence') is True
    project = project_path(root, project_id)
    args = SimpleNamespace(project=project_id, run=run_id, version=version,
                           include_evidence=include_evidence)
    with invocation(SimpleNamespace(cmd='web-release', project=project_id,
                                    run=run_id, verbose=False)):
        release_run(args)
    return {'version': version, 'path': str(project / 'releases' / version),
            'include_evidence': include_evidence}


def _disposition_param(header, key):
    for piece in header.split(';')[1:]:
        if '=' not in piece:
            continue
        name, value = piece.split('=', 1)
        if name.strip().lower() != key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1].replace('\\"', '"')
        return value
    return None


def parse_multipart(content_type, body):
    media = [part.strip() for part in content_type.split(';')]
    if not media or media[0].lower() != 'multipart/form-data':
        raise ValueError('Expected multipart/form-data')
    boundary = None
    for part in media[1:]:
        if part.lower().startswith('boundary='):
            boundary = part.split('=', 1)[1].strip().strip('"')
            break
    if not boundary:
        raise ValueError('Multipart boundary missing')
    marker = b'--' + boundary.encode('latin-1')
    if not body.startswith(marker):
        raise ValueError('Malformed multipart body')
    fields, files = {}, []
    closed = False
    for chunk in body.split(marker)[1:]:
        if chunk.startswith(b'--'):
            closed = True
            break
        if chunk.startswith(b'\r\n'):
            chunk = chunk[2:]
        elif chunk.startswith(b'\n'):
            chunk = chunk[1:]
        else:
            raise ValueError('Malformed multipart boundary')
        if chunk.endswith(b'\r\n'):
            chunk = chunk[:-2]
        elif chunk.endswith(b'\n'):
            chunk = chunk[:-1]
        sep = chunk.find(b'\r\n\r\n')
        if sep < 0:
            sep = chunk.find(b'\n\n')
            if sep < 0:
                raise ValueError('Multipart part has no headers')
            header_bytes, payload = chunk[:sep], chunk[sep + 2:]
        else:
            header_bytes, payload = chunk[:sep], chunk[sep + 4:]
        headers = {}
        for line in header_bytes.replace(b'\r\n', b'\n').split(b'\n'):
            if b':' in line:
                key, _, value = line.partition(b':')
                headers[key.decode('latin-1').strip().lower()] = value.decode('utf-8', 'replace').strip()
        disposition = headers.get('content-disposition', '')
        filename = _disposition_param(disposition, 'filename')
        if filename is not None:
            base = filename.replace('\\', '/').split('/')[-1]
            if not base or base != filename or base in ('.', '..'):
                raise ValueError('Invalid upload filename')
            files.append((base, payload))
        else:
            name = _disposition_param(disposition, 'name')
            if name is not None:
                fields[name] = payload.decode('utf-8')
    if not closed:
        raise ValueError('Multipart body is incomplete')
    return fields, files


def import_stage_files(root, fields, files):
    project_id = fields.get('project')
    run_id = fields.get('run')
    stage = fields.get('stage')
    if not all(isinstance(value, str) and value for value in (project_id, run_id, stage)):
        raise ValueError('project, run and stage are required')
    project = project_path(root, project_id)
    _, _, pipe = load_run(project, run_id, verify_inputs=False)
    if stage not in pipe['stages']:
        raise ValueError('Unknown stage: ' + stage)
    cfg = pipe['stages'][stage]
    if cfg.get('kind') != 'manual':
        raise ValueError('Only manual stages accept dashboard imports; use the CLI for other stages')
    declared = [PurePosixPath(spec['path']).name for spec in cfg.get('outputs', [])
                if isinstance(spec, dict) and isinstance(spec.get('path'), str)]
    names = [name for name, _ in files]
    if not names:
        raise ValueError('Select the stage artifacts to import')
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError('Duplicate upload filenames')
    missing = [name for name in declared if name not in names]
    extra = [name for name in names if name not in declared]
    if missing or extra:
        detail = []
        if missing:
            detail.append('missing: ' + ', '.join(missing))
        if extra:
            detail.append('not declared: ' + ', '.join(extra))
        raise ValueError('Files must match stage outputs (' + '; '.join(detail) + ')')
    with tempfile.TemporaryDirectory() as folder:
        paths = []
        for name, payload in files:
            if not payload:
                raise ValueError('Empty upload: ' + name)
            target = Path(folder) / name
            target.write_bytes(payload)
            paths.append(str(target))
        with invocation(SimpleNamespace(cmd='web-import', project=project_id,
                                        run=run_id, verbose=False)):
            import_artifacts(SimpleNamespace(project=project_id, run=run_id,
                                             stage=stage, files=paths))
    return {'stage': stage, 'imported': names}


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

    def headers_common(self, content_type, length, cache_control='no-store'):
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control', cache_control)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy',
                         "default-src 'self'; img-src 'self' blob: data:; "
                         "script-src 'self'; style-src 'self'; connect-src 'self' blob: data:; "
                         "base-uri 'none'; object-src 'none'; frame-ancestors 'none'")

    def send_bytes(self, payload, content_type='application/json; charset=utf-8',
                   status=200, filename=None, cache_control='no-store'):
        self.send_response(status)
        self.headers_common(content_type, len(payload), cache_control)
        if filename:
            self.send_header('Content-Disposition', 'attachment; filename="' +
                             filename.replace('"', '') + '"')
        self.end_headers()
        self.wfile.write(payload)

    def send_file(self, path, content_type, filename=None, expected_sha=None, cache_control='no-store'):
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
            self.headers_common(content_type, os.fstat(stream.fileno()).st_size, cache_control)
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
        return view(project, root=self.root, summary=True)

    def mutation_receipt(self, project, **data):
        # A readback failure must not turn a committed write into a retryable error.
        try:
            data['session'] = self.session_view(project)
        except (ValueError, KeyError, OSError):
            data['warning'] = 'Change saved; could not refresh Session. Refresh the dashboard before retrying.'
        return self.send_json(data)

    _guard = threading.Lock()

    def do_GET(self):
        if self.path == control.CONTROL_PATH:
            self.lifecycle()
        else:
            self.dispatch(self.read_request)

    def do_POST(self):
        if self.path == control.CONTROL_PATH:
            self.lifecycle(stop=True)
        else:
            self.dispatch(self.write_request)

    def lifecycle(self, *, stop=False):
        token = getattr(self.server, 'control_token', None)
        if (not token or not self.secure() or self.headers.get('Origin') is not None
                or not secrets.compare_digest(self.headers.get(control.CONTROL_HEADER, ''), token)):
            return self.send_json({'error': 'WorkBench control not allowed'}, 403)
        with self._guard, _JOBS_LOCK:
            busy = (getattr(self.server, 'stopping', False) or bool(getattr(self.server, 'active', 0))
                    or any(job['status'] == 'running' for job in _JOBS.values()))
            status = {'schema': 'fdm.web.control.v1', 'build': self.server.build,
                      'workspace': str(self.server.workspace) if self.server.workspace else None,
                      'projects': str(self.server.projects) if self.server.projects else None,
                      'busy': busy}
            if stop and not busy:
                self.server.stopping = True
        if stop and busy:
            return self.send_json({'error': 'WorkBench is busy'}, 409)
        try:
            self.send_json(status)
        finally:
            if stop:
                self.server.shutdown()

    def dispatch(self, action):
        with self._guard:
            if getattr(self.server, 'stopping', False):
                return self.send_json({'error': 'WorkBench is stopping for an update'}, 503)
            self.root = self.server.workspace
            self.token = self.server.token
            self.server.active = getattr(self.server, 'active', 0) + 1
        try:
            self.directory = None
            if self.root and self.path.startswith('/api/'):
                try:
                    current = locations.projects_dir(self.root)
                    if current == getattr(self.server, 'projects', current):
                        self.directory = current
                except (ValueError, OSError):
                    pass
                if self.directory is None and self.path.split('?', 1)[0] not in ('/api/bootstrap', '/api/workspace'):
                    return self.send_json({'error': '目录已更改或不可用，请刷新后重新设置'}, 409)
            with C.use_workspace(self.root):
                action()
        finally:
            with self._guard:
                self.server.active -= 1

    def configure(self, data):
        with self._guard:
            if self.server.active > 1:
                raise WorkspaceLocked('正在处理其他请求，请稍后重试')
            with _JOBS_LOCK:
                if any(job['status'] == 'running' for job in _JOBS.values()):
                    raise WorkspaceLocked('请等待后台任务结束后再切换目录')
            root = locations.configure(data)
            self.server.workspace = root
            self.server.projects = locations.projects_dir(root)
            self.server.token = secrets.token_urlsafe(32)
        return self.send_json({'workspace': str(root)})

    def read_request(self):
        if not self.secure():
            self.send_json({'error': 'Host not allowed'}, 403)
            return
        try:
            path, q = self.query()
            root = self.root
            if path == '/api/bootstrap':
                return self.send_json({'token': self.token, 'workspace': str(root) if self.directory else None,
                                       'projects': str(self.directory) if self.directory else None,
                                       'suggested': str(Path.home() / 'FDM-Workspace'), 'version': '1.0'})
            if path.startswith('/api/'):
                if root is None:
                    raise ValueError('请先设置工作空间')
                if self.headers.get('X-FDM-Token', self.token) != self.token:
                    return self.send_json({'error': '目录已切换，请刷新页面'}, 409)
            if path == '/api/projects':
                return self.send_json({'projects': list_projects(root)})
            if path in ('/api/candidates', '/api/candidate-file'):
                from ..core.candidates import inventory, read
                project = project_path(root, q['project'])
                if path == '/api/candidates':
                    return self.send_json({'items': inventory(project)})
                folder, record = read(project, q['id'], verify=False)
                name = q['file']
                if name not in ('source.glb', *(v+'.png' for v in record['views'])):
                    raise ValueError('Invalid candidate preview')
                mime = 'model/gltf-binary' if name == 'source.glb' else 'image/png'
                return self.send_file(safe(folder, name), mime, expected_sha=record['files'][name])
            if path == '/api/versions':
                from ..core.versions import list_versions
                project = project_path(root, q['project'])
                result = list_versions(project)
                if q.get('run'):
                    run, _ = read_run(project, q['run'])
                    result['base_sha256'] = sha(safe(run, 'manifest.json'))
                return self.send_json(result)
            if path == '/api/capabilities':
                from ..core.capabilities import discover
                return self.send_json(discover(q.get('action', 'list'), q.get('name')))
            if path == '/api/design-external':
                from ..core.harness import external
                return self.send_json(external(project_path(root,q['project'])))
            if path == '/api/delivery-prepared':
                from ..core.delivery import prepared_bytes
                index = int(q['index'])
                data = prepared_bytes(root, project_path(root,q['project']), q['run'], q['baseline'], index, q['digest'])
                return self.send_bytes(data, 'application/octet-stream', filename=f'diagnostic-{index+1}.3mf')
            if path == '/api/delivery-plate':
                from ..core.delivery import plate_bytes
                index = int(q['plate'])
                data = plate_bytes(root, project_path(root,q['project']), q['run'], q['baseline'], index)
                return self.send_bytes(data, 'application/octet-stream', filename=f'plate-{index:02}.3mf')
            if path == '/api/design-evidence':
                from ..core.harness import evidence, FILES
                folder, record = evidence(project_path(root, q['project']), q['run'])
                if 'file' not in q:
                    return self.send_json(record)
                from ..core import planetary
                if q['file'] not in (planetary.FILES if record['plan']['schema']==planetary.SCHEMA else FILES):
                    raise ValueError('无效设计文件')
                return self.send_file(folder / q['file'], 'application/octet-stream', filename=q['file'], expected_sha=q.get('sha256'))
            if path == '/api/spatial-model':
                from ..core.spatial import model
                return self.send_json(model(project_path(root, q['project']), q['run']))
            if path == '/api/spatial-component':
                from ..core.selection import component
                return self.send_json({'faces': component(project_path(root, q['project']), q['run'],
                                                           q['model'], int(q['face']))})
            if path == '/api/selection':
                from ..core.selection import read_selection
                return self.send_json(read_selection(project_path(root, q['project']), q['id']))
            if path == '/api/session':
                project = project_path(root, q['project'])
                state = self.session_view(project)
                active_source = None
                repair_base = None
                stage_info = {}
                execution = None
                proposal_result = None
                if state['active_run']:
                    try:
                        run_dir, active_manifest = read_run(project, state['active_run'])
                        active_source = source_digest(active_manifest)
                        repair_base = sha(safe(run_dir, 'manifest.json'))
                        paint = active_manifest['stages'].get('recolor', {})
                        if paint.get('confirmed_proposal'):
                            proposal_result = {'id': paint['confirmed_proposal']['message_id'],
                                               'status': paint['status']}
                        snapshot = safe(run_dir, 'pipeline.snapshot.json')
                        if snapshot.is_file():
                            from ..recolor import is_recolor_source
                            from ..core.pipeline import standard_recolor
                            pipe = C.load(snapshot)
                            for name, cfg in pipe.get('stages', {}).items():
                                stage_info[name] = {
                                    'kind': cfg.get('kind'),
                                    'operation': cfg.get('operation'),
                                    'description': cfg.get('description'),
                                    'inputs': [{'from_stage': row.get('from_stage'),
                                                'role': row.get('role')}
                                               for row in cfg.get('inputs') or []
                                               if isinstance(row, dict)],
                                    'outputs': [{'path': row.get('path'), 'role': row.get('role'),
                                                 'format': row.get('format')}
                                                for row in cfg.get('outputs') or []
                                                if isinstance(row, dict)],
                                    'policy': cfg.get('policy'),
                                    'operator_policy': cfg.get('operator_policy'),
                                }
                                if is_recolor_source(pipe, name):
                                    stage_info[name]['recolor_source'] = True
                            if pipe.get('route') == 'recolor' and standard_recolor(pipe):
                                stage_info['recolor']['paint_only'] = True
                        execution = latest_job(root, state['project'], state['active_run'])
                    except (ValueError, KeyError, OSError):
                        active_source = None
                from ..core.dialogue import conversation
                try:
                    dialogue = conversation(project)
                    dialogue["proposal_result"] = proposal_result
                    if dialogue.get("text_kind") == "planetary":
                        path_failure = safe(project, "harness/latest-failure.json")
                        if path_failure.is_file():
                            latest = C.load(path_failure)
                            if latest["context_id"] == dialogue["context_id"]:
                                dialogue["design_failure"] = latest
                    from ..core.assistant import settings, ready
                    try:
                        options = settings(root)
                        dialogue['local_model'] = options['model'] if options else None
                    except (ValueError, OSError) as exc:
                        dialogue['model_error'] = str(exc)
                    last = dialogue['messages'][-1] if dialogue['messages'] else {}
                    if (last.get('kind') == 'proposal' and last.get('role') == 'agent'
                            and last.get('target') == 'recolor' and last.get('binding') == dialogue['binding']
                            and state['active_run'] and state['active_run'] == dialogue['binding']['run_id']):
                        candidate = load_run(project, state['active_run'], verify_inputs=False)
                        if ready(*candidate):
                            dialogue['confirmable_id'] = last['id']
                except (ValueError, OSError, KeyError, TypeError) as exc:
                    dialogue = {'error': str(exc)}
                return self.send_json({'session': state, 'dialogue': dialogue,
                                       'references': refs(project, root),
                                       'reference_setup': reference_intake.current(project) if not state['run_count'] else None,
                                       'run_references': run_refs(project, state['active_run']),
                                       'repaired_source': {**repaired_source_info(project, active_source),
                                                           'base_sha256': repair_base},
                                       'repair_progress': repair_progress(project),
                                       'stage_info': stage_info, 'execution': execution})
            if path == '/api/job':
                with _JOBS_LOCK:
                    job = _JOBS.get(q.get('id', ''))
                    payload = _job_public(job) if job is not None and job['root'] == str(root) else None
                if payload is None:
                    raise ValueError('Execution job not found')
                return self.send_json(payload)
            if path == '/api/reference':
                project = project_path(root, q['project'])
                source, digest = find_reference(root, project, q)
                media = REFERENCE_IMAGES.get(source.suffix.lower())
                if media is None or not source.is_file():
                    raise ValueError('Reference view missing')
                return self.send_file(source, media, expected_sha=digest)
            if path == '/api/repair-preview':
                project = project_path(root, q['project'])
                view = q.get('view', 'front')
                if view not in GLB_VIEWS:
                    raise ValueError('Unknown preview view')
                candidate_path, digest = candidate_source(project)
                if q.get('v', digest) != digest:
                    raise ValueError('修复候选已变化，请刷新后重新预览')
                views = glb_views(root, candidate_path, digest)
                return self.send_file(views[view], 'image/png',
                                      cache_control='private, max-age=60')
            if path == '/api/repair-model':
                project = project_path(root, q['project'])
                candidate_path, digest = candidate_source(project)
                if q.get('v', digest) != digest:
                    raise ValueError('修复候选已变化，请刷新后重新预览')
                if candidate_path.stat().st_size > MODEL_MAX_BYTES:
                    raise ValueError('Repair candidate GLB exceeds the 3D viewer size limit')
                return self.send_file(candidate_path, 'model/gltf-binary', expected_sha=digest,
                                      cache_control='private, max-age=60')
            if path in ('/api/region-preview', '/api/region-component', '/api/region-review'):
                from ..regions import connected_faces, resolve_regions
                from .paint_preview import paint_data
                project = project_path(root, q['project'])
                source, entry = recorded_artifact(project, q['run'], 'source/source.3mf')
                if entry['sha256'] != q.get('source'):
                    raise ValueError('源工程已变化，请重新选择区域')
                if path == '/api/region-component':
                    return self.send_json({'faces': connected_faces(source, int(q['face']))})
                slots = None
                if path == '/api/region-review':
                    plan, receipt = recorded_artifact(project, q['run'], 'color-plan/color-plan.json')
                    if q.get('plan') != receipt['sha256']:
                        raise ValueError('改色方案已变化')
                    slots, _ = resolve_regions(source, C.load(plan))
                return self.send_bytes(paint_data(source, preview=True, overrides=slots), 'model/gltf-binary')
            if path == '/api/recolor-source':
                from ..recolor import inspect_source
                project = project_path(root, q['project'])
                source, entry = recorded_artifact(project, q['run'], 'source/source.3mf')
                if q.get('source') != entry['sha256']:
                    raise ValueError('源工程已变化，请刷新后重新核对')
                try:
                    info = dict(compatible=True, **inspect_source(source))
                except ValueError as exc:
                    info = dict(compatible=False, reason=str(exc))
                return self.send_json(dict(info, source_sha256=entry['sha256']))
            if path in ('/api/filaments', '/api/paint-preview'):
                from .paint_preview import paint_data
                project = project_path(root, q['project'])
                preview = path == '/api/paint-preview'
                relative = 'recolor/model.3mf' if preview else 'source/source.3mf'
                source, entry = recorded_artifact(project, q['run'], relative)
                if preview:
                    if 'source' in q and q['source'] != entry['sha256']:
                        raise ValueError('上色文件已变化，请刷新后重新核对')
                    return self.send_bytes(paint_data(source, preview=True), 'model/gltf-binary')
                return self.send_json({**paint_data(source, preview=False, metadata=True),
                                       'regions': inherited_regions(project, q['run'], entry['sha256']),
                                       'source_sha256': entry['sha256']})
            if path == '/api/model':
                project = project_path(root, q['project'])
                source, entry = recorded_artifact(project, q['run'], q.get('path'))
                if source.suffix.lower() != '.glb':
                    raise ValueError('Only recorded GLB artifacts can be opened in the 3D viewer')
                if source.stat().st_size > MODEL_MAX_BYTES:
                    raise ValueError('Recorded GLB exceeds the 3D viewer size limit')
                return self.send_file(source, 'model/gltf-binary',
                                      cache_control='private, max-age=60')
            if path == '/api/preview':
                project = project_path(root, q['project'])
                source, entry = recorded_artifact(project, q['run'], q.get('path'))
                suffix = source.suffix.lower()
                if suffix == '.glb':
                    view = q.get('view', 'front')
                    if view not in GLB_VIEWS:
                        raise ValueError('Unknown preview view')
                    views = glb_views(root, source, entry['sha256'])
                    return self.send_file(views[view], 'image/png',
                                          cache_control='private, max-age=60')
                if suffix == '.3mf':
                    mime, payload = embedded_3mf_preview(source)
                    return self.send_bytes(payload, mime, cache_control='private, max-age=60')
                if suffix in ('.png', '.jpg', '.jpeg'):
                    mime = 'image/png' if suffix == '.png' else 'image/jpeg'
                    return self.send_file(source, mime, cache_control='private, max-age=60')
                raise ValueError('This artifact type has no rendered preview')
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
                                      filename=source.name, expected_sha=q.get('sha256'))
            if path == '/api/logs':
                project = project_path(root, q['project'])
                return self.send_json(tail_log(project, q['run']))
            if path in ('/', '/index.html', '/app.js', '/workflow.js', '/trial.js', '/spatial.js', '/harness.js', '/delivery.js', '/style.css', '/viewer.js'):
                name = 'index.html' if path == '/' else path[1:]
                mime = {'index.html': 'text/html; charset=utf-8',
                        'app.js': 'text/javascript; charset=utf-8',
                        'delivery.js': 'text/javascript; charset=utf-8',
                        'harness.js': 'text/javascript; charset=utf-8',
                        'spatial.js': 'text/javascript; charset=utf-8',
                        'trial.js': 'text/javascript; charset=utf-8',
                        'workflow.js': 'text/javascript; charset=utf-8',
                        'style.css': 'text/css; charset=utf-8',
                        'viewer.js': 'text/javascript; charset=utf-8'}[name]
                resource = files('fdm.web').joinpath('static', name)
                return self.send_bytes(resource.read_bytes(), mime)
            if path == '/vendor/fdm-three.js':
                resource = files('fdm.web').joinpath('static', 'vendor', 'fdm-three.js')
                return self.send_bytes(resource.read_bytes(), 'text/javascript; charset=utf-8',
                                       cache_control='private, max-age=3600')
            return self.send_json({'error': 'Not found'}, 404)
        except (ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
            self.handle_error(exc)

    def write_request(self):
        if not self.secure():
            return self.send_json({'error': 'Host not allowed'}, 403)
        origin = self.headers.get('Origin')
        allowed = (f'http://127.0.0.1:{self.server.server_port}',
                   f'http://localhost:{self.server.server_port}')
        if origin not in (None, *allowed):
            return self.send_json({'error': 'Origin not allowed'}, 403)
        if not secrets.compare_digest(self.headers.get('X-FDM-Token', ''),
                                      self.token):
            return self.send_json({'error': 'Invalid request token'}, 403)
        try:
            path, q = self.query()
            length = int(self.headers.get('Content-Length', '-1'))
            limit = (REPAIR_MAX_BYTES if path in ('/api/repair-source', '/api/import')
                     else MAX_UPLOAD_BYTES)
            if path == '/api/assembly-trial':
                limit = MAX_JSON_PREVIEW
            if length < 0 or length > limit:
                raise ValueError('Request exceeds maximum size or has no Content-Length')
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError('Incomplete request body')
            root = self.root
            if path == '/api/workspace':
                if self.headers.get_content_type() != 'application/json':
                    raise ValueError('Expected application/json')
                return self.configure(json.loads(body))
            if root is None:
                raise ValueError('请先设置工作空间')
            if path == '/api/delivery-compare':
                from ..core.delivery import compare_slice
                return self.send_json(compare_slice(root, project_path(root, q['project']), q['run'], q['baseline'], body, preview=q.get('preview') == '1'))
            if path == '/api/gear-paint':
                from ..core.gear_handoff import paint
                content, _ = paint(project_path(root, q['project']),q['run'],body)
                return self.send_bytes(content, 'application/octet-stream', filename='gear-painted.3mf')
            if path == '/api/reference':
                if self.headers.get('Content-Type', '').split(';')[0] != 'image/png':
                    raise ValueError('Upload a PNG image')
                if 'run' in q:
                    raise ValueError('Frozen Run references are read-only')
                return self.send_json(upload_view(root, q['project'], q.get('view'), body, relative=q.get('path')))
            if path == '/api/import':
                fields, files = parse_multipart(self.headers.get('Content-Type', ''), body)
                result = import_stage_files(root, fields, files)
                project = project_path(root, fields['project'])
                return self.mutation_receipt(project, **result)
            if path == '/api/repair-source':
                media = self.headers.get('Content-Type', '').split(';')[0].strip().lower()
                project = project_path(root, q['project'])
                if length == 0 or media == 'application/json':
                    proof = json.loads(body or b'{}')
                    if not isinstance(proof, dict):
                        raise ValueError('Expected repair preview confirmation')
                    result = load_repair_candidate(root, q['project'], q['run'], confirmation=proof)
                elif media in ('application/octet-stream', 'model/gltf-binary'):
                    with tempfile.TemporaryDirectory() as folder:
                        target = Path(folder) / 'source.glb'
                        target.write_bytes(body)
                        result = load_repair_candidate(root, q['project'], q['run'], target)
                else:
                    raise ValueError('Repair loads the detected project candidate')
                return self.mutation_receipt(project, **result)
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                raise ValueError('Expected application/json')
            data = json.loads(body.decode('utf-8'))
            if not isinstance(data, dict):
                raise ValueError('Expected JSON object')
            if path == '/api/projects':
                return self.send_json(create_web_project(root, data))
            project = project_path(root, data['project'])
            if path == '/api/reference-workflow':
                return self.send_json({'mode': reference_intake.choose(root, project, data['mode'], data['expected'])})
            if path == '/api/delivery-production-draft':
                import base64
                from ..core.delivery import production_draft
                content, receipt = production_draft(root, project, data['run'], data['baseline'], data.get('confirmed'))
                return self.send_json(dict(project_base64=base64.b64encode(content).decode('ascii'), receipt=receipt))
            if path == '/api/delivery-risk':
                from ..core.slice_risk import guide
                return self.send_json(guide(root, project, data['run'], data.get('risk')))
            if path in ('/api/delivery', '/api/delivery-diagnose', '/api/delivery-feedback', '/api/delivery-optimize', '/api/delivery-toolpath', '/api/delivery-prepare'):
                from ..core import delivery
                args = (root, project, data['run'])
                if path == '/api/delivery-prepare':
                    return self.send_json(delivery.prepare(*args, data['baseline'], data.get('confirmed')))
                if path == '/api/delivery-optimize':
                    return self.send_json(delivery.optimize(*args, data['baseline'], data.get('confirmed')))
                if path == '/api/delivery-toolpath':
                    return self.send_json(delivery.toolpath(*args, data['baseline'], data['source'], data['index'], data['plate'], data.get('start',0)))
                if path == '/api/delivery-diagnose':
                    return self.send_json(delivery.diagnose(*args, data['baseline'], data.get('confirmed')))
                if path == '/api/delivery-feedback':
                    return self.send_json(delivery.feedback(*args, data['feedback']))
                return self.send_json(delivery.inspect(*args))
            if path == '/api/design-plan':
                from ..core.harness import plan
                return self.send_json(plan(root, data['project'], data['params']))
            if path == '/api/design-execute':
                from ..core.harness import execute
                return self.send_json(execute(root, data['project'], data['plan'], data.get('confirmed')))
            if path == '/api/assembly-trial':
                from ..slicing.trial import trial_bytes
                estimates = data.get('estimates')
                sheet = data.get('measurements')
                if (not isinstance(estimates, str) or not estimates
                        or ('measurements' in data and not isinstance(sheet, str))):
                    raise ValueError('请提供估算文件和可选的实测表内容')
                try:
                    result = trial_bytes(project, data['run'], estimates.encode('utf-8'),
                                         sheet.encode('utf-8') if sheet is not None else None)
                    json.dumps(result, allow_nan=False)
                except (RecursionError, OverflowError, json.JSONDecodeError) as exc:
                    raise ValueError('请检查估算文件和实测表的 JSON 格式') from exc
                return self.send_json(result)
            if path == '/api/assembly-inspect':
                from ..core.assembly import inspect
                return self.send_json(inspect(project, data['run'], data['stage'], data['size_mm']))
            if path == '/api/assembly-create':
                if not data.get('request_id'):
                    raise ValueError('Request ID required')
                base = dict(run=data['run'], stage=data['stage'], plan=data['plan'])
                result = create_run(root, data['project'], assembly_base=base, request_id=data['request_id'])
                return self.mutation_receipt(project, run_id=result.name)
            if path == '/api/spatial-preview':
                from ..core.spatial import preview
                return self.send_json(preview(project, data['context_id']))
            if path == '/api/spatial-apply':
                from ..core.spatial import apply
                allowed = {'project','context_id','request_id','proposal','confirmed','by','note','approve_paint'}
                if set(data) - allowed:
                    raise ValueError('Invalid confirmation')
                return self.send_json({'run_id': apply(root, data['project'], data)})
            if path == '/api/candidate-create':
                from ..core.candidates import create
                if data['engine'] not in ('extrude', 'hull', 'smooth', 'run'):
                    raise ValueError('Invalid draft engine')
                result = create(root, data['project'], engine=data['engine'], views=data.get('views'),
                                depth=data.get('depth'), parent=data.get('parent'),
                                top=data.get('top'), run_id=data.get('run'))
                return self.send_json(result)
            if path == '/api/candidate-select':
                if not data.get('request_id') or not data.get('id'):
                    raise ValueError('Candidate and request ID required')
                result = create_run(root, data['project'], candidate_id=data['id'], request_id=data['request_id'])
                return self.mutation_receipt(project, run_id=result.name)
            if path in ('/api/cad-preview', '/api/cad-create'):
                from ..core.cad import available, prepare
                if C.load(safe(project, 'design.json')).get('text_kind') != 'engineering':
                    raise ValueError('请选择工程类文字建模项目')
                if path == '/api/cad-preview':
                    return self.send_json({'cad': prepare(project, data['text'], data.get('run')),
                                           'available': available()})
                spec = data.get('cad')
                if not isinstance(spec, dict) or not data.get('request_id'):
                    raise ValueError('请先核对参数')
                result = create_run(root, data['project'], request_id=data['request_id'],
                                    cad_parent=spec.get('parent_run'), cad_request=spec['request'],
                                    cad_confirmation=spec)
                return self.mutation_receipt(project, run_id=result.name)
            if path == '/api/suggest':
                from ..core.assistant import suggest
                if set(data) != {'project', 'request_id', 'context_id'}:
                    raise ValueError('Invalid model request')
                return self.send_json({'message': suggest(root, data['project'], data['context_id'],
                                                          data['request_id'])})
            if path == '/api/confirm-proposal':
                if (set(data) != {'project', 'run', 'context_id', 'message_id', 'confirmed'}
                        or data['confirmed'] is not True):
                    raise ValueError('请明确确认本次上色')
                proof = {key: data[key] for key in ('context_id', 'message_id')}
                return self.send_json(start_execution(root, data['project'], data['run'], proof=proof))
            if path == '/api/dialogue':
                from ..core.dialogue import send
                if set(data) - {'selection'} != {'project', 'text', 'request_id', 'context_id'}:
                    raise ValueError('Invalid user message fields')
                row = send(root, data['project'], data['request_id'], data['context_id'], data['text'], data.get('selection'))
                return self.send_json({'message': row})
            if path == '/api/version-save':
                from ..core.versions import save_version
                return self.send_json(save_version(root, data['project'], data['run'], data['base_sha256']))
            if path == '/api/version-restore':
                from ..core.versions import restore_version
                return self.send_json(restore_version(root, data['project'], data['version'], data['revision']))
            if path == '/api/version-fork':
                from ..core.versions import fork_version
                result = fork_version(root, data['project'], data['version'], data['request_id'])
                return self.mutation_receipt(project, run_id=result.name)
            if path == '/api/recolor-impact':
                from ..core.changes import preview
                return self.send_json(preview(project, data['run'], 'color-plan'))
            if path == '/api/fork-recolor':
                from ..core.changes import fork_recolor
                result = fork_recolor(root, data['project'], data['run'],
                                      data['base_sha256'], data['request_id'], painted=data.get('painted', False))
                return self.mutation_receipt(project, run_id=result.name)
            if path == '/api/new-run':
                result = create_run(root, data['project'], request_id=data.get('request_id'),
                                    expected_reference_mode=data.get('expected_reference_mode'))
                job = continuation_job(root, data['project'], result.name) if data.get('start') is True else None
                return self.mutation_receipt(project, run_id=result.name, job=job)
            if path == '/api/select-run':
                with lock(root):
                    select_run(project, data['run'])
                return self.mutation_receipt(project, run_id=data['run'])
            if path == '/api/approve':
                result = approve_stage(root, data)
                job = (continuation_job(root, data['project'], data['run'])
                       if data.get('continue') is True else None)
                return self.mutation_receipt(project, job=job, **result)
            if path == '/api/execute':
                if {'expected_stage', 'context_id', 'confirmed'} & data.keys():
                    if (data.get('confirmed') is not True or not isinstance(data.get('expected_stage'), str)
                            or not isinstance(data.get('context_id'), str) or not data['context_id']):
                        raise ValueError('请核对当前版本和步骤后确认执行')
                return self.send_json(start_execution(root, data['project'], data['run'],
                                                      retry=data.get('retry') is True,
                                                      confirmed_stopped=data.get('confirmed_stopped') is True,
                                                      expected_stage=data.get('expected_stage'), context_id=data.get('context_id')))
            if path == '/api/validate':
                return self.send_json(validate_run_now(root, data['project'], data['run']))
            if path == '/api/release':
                return self.send_json(release_version(root, data))
            raise ValueError('Unknown action')
        except (ValueError, KeyError, OSError, UnicodeError, json.JSONDecodeError) as exc:
            self.handle_error(exc)


DEFAULT_PORTS = tuple(range(8765, 8776))


class WorkbenchServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != 'nt'
    allow_reuse_port = False


def bind_server(ports):
    for port in ports:
        try:
            return WorkbenchServer(('127.0.0.1', port), DashboardHandler)
        except OSError as exc:
            if exc.errno not in (errno.EADDRINUSE, 10048):
                raise
    occupied = str(ports[0]) if len(ports) == 1 else f'{ports[0]}–{ports[-1]}'
    raise ValueError(f'Local port {occupied} is occupied. Close the other service or choose another port.')


def serve(port=None, open_browser=True, root=None):
    from ..tool_update import build_identity

    if root is None:
        try:
            root = locations.startup()
        except (OSError, ValueError) as exc:
            print(f'Workspace unavailable: {exc}', flush=True)
    if port is not None and (type(port) is not int or not 1024 <= port <= 65535):
        raise ValueError('Port must be between 1024 and 65535')
    projects = locations.projects_dir(root) if root else None
    ports = DEFAULT_PORTS if port is None else (port,)
    build = build_identity()
    with contextlib.ExitStack() as cleanup:
        with control.locked():
            existing = next((row for row in control.instances()
                             if row['port'] in ports and row.get('build') == build
                             and row.get('workspace') == (str(root) if root else None)
                             and row.get('projects') == (str(projects) if projects else None)), None)
            server = None
            if existing is None:
                server = bind_server(ports)
                server.workspace, server.projects, server.build = root, projects, build
                server.token = secrets.token_urlsafe(32)
                server.control_token = secrets.token_hex(32)
                try:
                    cleanup.enter_context(control.registered(server.server_port, server.control_token))
                except BaseException:
                    server.server_close()
                    raise
                cleanup.callback(server.server_close)
        selected = server.server_port if server else existing['port']
        url = f'http://127.0.0.1:{selected}'
        if server:
            if selected != ports[0]:
                print(f'Port {ports[0]} is occupied; using {selected}.', flush=True)
            print('FDM Workbench: ' + url, flush=True)
            print('Workspace: ' + (str(root) if root else 'configure in browser'), flush=True)
            print('Local only. Press Ctrl+C to stop.', flush=True)
        else:
            print('FDM Workbench is already running: ' + url, flush=True)
        if open_browser:
            webbrowser.open(url)
        if server:
            server.serve_forever(poll_interval=0.25)
        return url


def command(args):
    serve(port=args.port, open_browser=not args.no_open)


def add_commands(sp):
    p = sp.add_parser('web', help='Open the offline, local project dashboard')
    p.add_argument('--port', type=int)
    p.add_argument('--no-open', action='store_true')
    p.set_defaults(fn=command)
