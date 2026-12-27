"""Per-invocation JSONL diagnostics; stdout remains a stable CLI interface."""
import contextlib
import contextvars
import json
import re
import sys
import tempfile
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .artifact import safe
from .log_policy import LogPolicy, append_segment, mark_active, prune_directory

_ACTIVE = contextvars.ContextVar('fdm_diagnostics', default=None)
_STAGE = contextvars.ContextVar('fdm_diagnostic_stage', default=None)


def _message(exc):
    # Exceptions from subprocesses can contain their full argv, including secrets.
    if hasattr(exc, 'cmd'):
        if hasattr(exc, 'returncode'):
            return f'{type(exc).__name__}: external process exit code {exc.returncode}'
        if hasattr(exc, 'timeout'):
            return f'{type(exc).__name__}: external process timed out after {exc.timeout}s'
        return type(exc).__name__
    msg = str(exc)
    msg = re.sub(r'https?://[^\s\'"<>]+', '[URL redacted]', msg)
    msg = re.sub(r'(?i)(authorization|api[_-]?key|token|password|secret)(\s*[:=]\s*)[^\s,;]+', r'\1\2[redacted]', msg)
    return msg[:4000]


def error_fields(exc):
    data = {'error_type': type(exc).__name__, 'message': _message(exc),
            'traceback': [{'file': f.filename, 'line': f.lineno, 'function': f.name}
                          for f in traceback.extract_tb(exc.__traceback__)]}
    if hasattr(exc, 'returncode'):
        data['returncode'] = exc.returncode
    if hasattr(exc, 'code') and isinstance(exc.code, int):
        data['http_status'] = exc.code
    return data


class Session:
    def __init__(self, args):
        self.id = uuid4().hex
        self.command = args.cmd
        self.project = getattr(args, 'project', None)
        self.run_id = getattr(args, 'run', None)
        self.verbose = args.verbose
        self.started = time.monotonic()
        self.path = None
        self.run_path = None
        self.records = []
        self.warned = False
        self.policy = LogPolicy()
        self.auto_prune = args.cmd not in ('logs-prune', 'metrics')
        self.markers = []
        self.segments = {}
        # Do not rely on parsing workspace.json to locate diagnostic logs: it may be invalid.
        try:
            if args.cmd.startswith('web-'):
                from .common import workspace
                root = workspace()
            elif args.cmd == 'init':
                root = Path(args.path).expanduser().resolve()
            elif args.cmd in ('help', 'check', 'update') or (args.cmd == 'version' and self.project is None):
                root = None
            else:
                root = next((p for p in (Path.cwd(), *Path.cwd().parents)
                             if (p/'workspace.json').is_file()), None)
            if root is not None:
                self.path = self._path(root, 'runtime/logs')
                try:
                    self.policy = LogPolicy.from_config(root)
                except (OSError, ValueError, TypeError) as exc:
                    self.auto_prune = False
                    self._warn(exc)
        except (OSError, ValueError):
            pass
        if self.path is None:
            try:
                self.path = Path(tempfile.mkdtemp(prefix='fdm-logs-'))/self.filename
            except OSError as exc:
                self._warn(exc)

        if self.path is not None:
            self._activate(self.path)

    def _activate(self, path):
        try:
            self.markers.append(mark_active(path))
            if self.auto_prune:
                prune_directory(path.parent, self.policy)
        except (OSError, ValueError) as exc:
            self._warn(exc)

    def close(self):
        for marker in self.markers:
            try:
                marker.unlink(missing_ok=True)
            except OSError as exc:
                self._warn(exc)

    @property
    def filename(self):
        return 'cli-'+self.id+'.jsonl'

    def _path(self, root, directory):
        target = safe(root, directory+'/'+self.filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def _warn(self, exc):
        if not self.warned:
            print('Warning: FDM diagnostic log unavailable: '+_message(exc), file=sys.stderr)
            self.warned = True

    def _write(self, path, data):
        if path is None:
            return
        try:
            self.segments[path] = append_segment(path, data, self.policy.max_bytes, self.segments.get(path, 0))
        except (OSError, ValueError) as exc:
            self._warn(exc)

    def bind(self, run):
        if self.run_path is not None or (self.run_id and self.run_id != run.name):
            return
        self.run_id = run.name
        try:
            self.run_path = self._path(run, 'logs')
            self._activate(self.run_path)
            for line in self.records:
                self._write(self.run_path, line)
        except (OSError, ValueError) as exc:
            self._warn(exc)
        self.records.clear()

    def emit(self, event, level='INFO', **fields):
        if _STAGE.get() is not None:
            fields.setdefault('stage', _STAGE.get())
        record = {'timestamp': datetime.now(timezone.utc).isoformat(), 'level': level,
                  'invocation_id': self.id, 'command': self.command,
                  'project': self.project, 'run_id': self.run_id,
                  'event': event, 'elapsed_ms': round((time.monotonic()-self.started)*1000), **fields}
        line = json.dumps(record, ensure_ascii=False, default=str)
        self._write(self.path, line)
        self._write(self.run_path, line)
        if self.run_path is None and len(self.records)<100:
            self.records.append(line)
        if self.verbose:
            info = ' '.join(f'{k}={v}' for k,v in fields.items() if k!='traceback')
            print(f'{record["timestamp"]} [{level}] {event} {info}'.rstrip(), file=sys.stderr)


@contextlib.contextmanager
def invocation(args):
    session = Session(args)
    token = _ACTIVE.set(session)
    try:
        yield session
    finally:
        session.close()
        _ACTIVE.reset(token)


def event(name, level='INFO', **fields):
    session = _ACTIVE.get()
    if session:
        session.emit(name, level, **fields)


def bind_run(run):
    session = _ACTIVE.get()
    if session:
        session.bind(run)


@contextlib.contextmanager
def stage_scope(stage):
    token = _STAGE.set(stage)
    try:
        yield
    finally:
        _STAGE.reset(token)
