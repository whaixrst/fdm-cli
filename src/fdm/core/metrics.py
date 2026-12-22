"""Aggregate retained workspace JSONL events without reading model artifacts."""
from collections import Counter, defaultdict
import json
import re

from . import common as C
from .artifact import reject_link, safe
from .log_policy import CLI_NAME


def _events(directory, skipped):
    # A Run's copy may lack pre-bind failures. Only read the workspace stream.
    if not directory.is_dir():
        return
    for path in directory.iterdir():
        match = CLI_NAME.fullmatch(path.name)
        if not match:
            continue
        try:
            reject_link(path)
            if not path.is_file():
                continue
            with path.open('rb') as stream:
                for line in stream:
                    try:
                        row = json.loads(line)
                    except (ValueError, UnicodeError, RecursionError):
                        skipped['invalid_records'] += 1
                        continue
                    if not isinstance(row, dict) or row.get('invocation_id') != match[1][4:]:
                        skipped['invalid_records'] += 1
                        continue
                    yield row
        except (OSError, ValueError):
            skipped['unreadable_segments'] += 1


def _label(value):
    return value if isinstance(value, str) and re.fullmatch(r'[\w.-]{1,128}', value) else 'unknown'


def summarize(workspace, project=None, run=None):
    if run is not None and not project:
        raise ValueError('--run requires a project')
    timings = defaultdict(lambda: dict(count=0, total_ms=0, max_ms=0, failed=0, interrupted=0))
    recoveries = Counter()
    failures = Counter()
    conflicts = 0
    skipped = Counter()
    for row in _events(safe(workspace, 'runtime/logs'), skipped):
        if project is not None and row.get('project') != project:
            continue
        if run is not None and row.get('run_id') != run:
            continue
        name = row.get('event')
        stage = _label(row.get('stage'))
        if name == 'lock.conflict':
            conflicts += 1
            continue
        if name in ('stage.retrying', 'stage.resuming'):
            recoveries[stage, _label(row.get('reason'))] += 1
            continue
        if name == 'stage.failed':
            failures[stage, _label(row.get('error_type') or row.get('reason'))] += 1
        if name == 'lock.released':
            key = ('lock', None, _label(row.get('command')))
        elif name == 'adapter.finished':
            key = ('adapter', stage, _label(row.get('adapter')))
        elif name in ('stage.completed', 'stage.failed', 'process.completed', 'process.failed'):
            key = (name.split('.')[0], stage, _label(row.get('adapter') or row.get('executable')))
        else:
            continue
        duration = row.get('duration_ms')
        if type(duration) is not int or duration < 0:
            skipped['missing_or_invalid_duration'] += 1
            continue
        sample = timings[key]
        sample['count'] += 1
        sample['total_ms'] += duration
        sample['max_ms'] = max(sample['max_ms'], duration)
        if name.endswith('.failed') or row.get('outcome') == 'failed':
            sample['failed'] += 1
        elif row.get('outcome') == 'interrupted':
            sample['interrupted'] += 1

    return {
        'schema': 'fdm.metrics.v1', 'project': project, 'run_id': run,
        'source': 'retained_workspace_logs', 'lock_conflicts': conflicts,
        'timings': [dict(scope=scope, stage=stage, name=label, **sample)
                    for (scope, stage, label), sample in sorted(timings.items())],
        'recoveries': [dict(stage=s, reason=reason, count=count)
                       for (s, reason), count in sorted(recoveries.items())],
        'stage_failures': [dict(stage=s, reason=reason, count=count)
                           for (s, reason), count in sorted(failures.items())],
        'skipped': dict(skipped),
    }


def metrics_command(args):
    print(json.dumps(summarize(C.workspace(), args.project, args.run), ensure_ascii=False, indent=2))
