"""Bounded diagnostic segments and conservative, opt-in/automatic log retention."""
import json
import os
import re
import time
from dataclasses import dataclass
from uuid import uuid4

from .artifact import reject_link, safe

CLI_NAME = re.compile(r'^(cli-[0-9a-f]{32})(?:\.\d{4,})?\.jsonl$')
RAW_ARCHIVE = re.compile(r'^0[1-8]_[a-z]+\.\d{8}T\d{6}Z-[0-9a-f]{8}\.log$')


@dataclass(frozen=True)
class LogPolicy:
    max_bytes: int = 5 * 1024 * 1024
    retention_days: int = 30

    @classmethod
    def from_config(cls, root):
        path = safe(root, 'config.local.json')
        if not path.is_file():
            return cls()
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict):
            raise ValueError('config.local.json must be a JSON object')
        values = data.get('logging', {})
        if not isinstance(values, dict):
            raise ValueError('logging must be an object')
        for key in values:
            if key not in ('max_bytes', 'retention_days'):
                raise ValueError('Unknown logging setting: '+key)
        result = cls(**values)
        if type(result.max_bytes) is not int or not 1024 <= result.max_bytes <= 1024**3:
            raise ValueError('logging.max_bytes must be an integer between 1024 and 1073741824')
        if type(result.retention_days) is not int or not 1 <= result.retention_days <= 3650:
            raise ValueError('logging.retention_days must be an integer between 1 and 3650')
        return result


def active_marker(path):
    return path.with_suffix('.active')


def mark_active(path):
    marker = safe(path.parent, active_marker(path).name)
    fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        handle.write(str(os.getpid()))
    return marker


def prune_directory(directory, policy, *, dry_run=False, now=None):
    """Only known log names, no recursion or links; preserve live/crashed marked groups."""
    reject_link(directory)
    if not directory.is_dir():
        return []
    cutoff = (time.time() if now is None else now) - policy.retention_days * 86400
    groups = {}
    deleted = []
    for path in directory.iterdir():
        # Unknown files, symlinks and directories are never deleted.
        try:
            reject_link(path)
            if not path.is_file():
                continue
            match = CLI_NAME.fullmatch(path.name)
            if match:
                groups.setdefault(match[1], []).append(path)
            elif RAW_ARCHIVE.fullmatch(path.name) and path.stat().st_mtime < cutoff:
                if not dry_run:
                    path.unlink()
                deleted.append(path)
        except (OSError, ValueError):
            continue
    for group, paths in groups.items():
        marker = directory / (group + '.active')
        # lexists also detects dangling marker symlinks. Never remove active or orphan markers.
        if os.path.lexists(marker):
            continue
        try:
            if max(p.stat().st_mtime for p in paths) >= cutoff:
                continue
            for path in paths:
                reject_link(path)
                if not dry_run:
                    path.unlink()
                deleted.append(path)
        except (OSError, ValueError):
            continue
    return deleted


def append_segment(path, data, limit, index):
    """Rotate before writing whole JSONL records. A single oversized record stays intact."""
    encoded = (data+'\n').encode('utf-8')
    def part(i):
        return path if i == 0 else path.with_name(f'{path.stem}.{i:04d}.jsonl')
    target = safe(path.parent, part(index).name)
    if target.exists() and target.stat().st_size and target.stat().st_size + len(encoded) > limit:
        index += 1
        target = safe(path.parent, part(index).name)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, 'ab') as handle:
        handle.write(encoded)
    return index


def rotate_process(path):
    """Keep the latest engine output at its familiar path, archive earlier attempts."""
    reject_link(path)
    if not path.exists():
        return None
    stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
    archived = safe(path.parent, f'{path.stem}.{stamp}-{uuid4().hex[:8]}.log')
    path.rename(archived)
    os.utime(archived, None)
    return archived


def log_directories(root):
    """Enumerate workspace and project-run log directories without following links."""
    yield safe(root, 'runtime/logs')
    smoke = safe(root, 'runtime/smoke')
    if smoke.is_dir():
        for run in smoke.iterdir():
            try:
                reject_link(run)
                if run.is_dir() and (run/'manifest.json').is_file():
                    yield safe(run, 'logs')
            except (OSError, ValueError):
                continue
    from .locations import projects_dir
    projects = projects_dir(root)
    if not projects.is_dir():
        return
    for series in projects.iterdir():
        try:
            reject_link(series)
            if not series.is_dir():
                continue
            for project in series.iterdir():
                try:
                    reject_link(project)
                    if not project.is_dir():
                        continue
                    runs = safe(project, 'runs')
                    if not runs.is_dir():
                        continue
                    for run in runs.iterdir():
                        try:
                            reject_link(run)
                            if run.is_dir() and (run/'manifest.json').is_file():
                                yield safe(run, 'logs')
                        except (OSError, ValueError):
                            continue
                except (OSError, ValueError):
                    continue
        except (OSError, ValueError):
            continue


def prune_command(args):
    from .common import workspace
    from .runtime import lock
    from .diagnostics import event
    root = workspace()
    policy = LogPolicy.from_config(root)
    with lock(root):
        removed = [(p.relative_to(root) if p.is_relative_to(root) else p).as_posix() for directory in log_directories(root)
                   for p in prune_directory(directory, policy, dry_run=args.dry_run)]
    event('logs.pruned', dry_run=args.dry_run, count=len(removed))
    print(json.dumps({'dry_run': args.dry_run, 'retention_days': policy.retention_days,
                      'files': removed}, ensure_ascii=False, indent=2))
