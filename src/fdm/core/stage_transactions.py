"""Recoverable directory + Manifest commits for imports and retry archives.

All writers hold the existing Workspace lock. Publication of a prepared
journal is the commit intent; readers never infer completion from files alone.
"""
import shutil
from copy import deepcopy
from uuid import uuid4

from . import common as C
from .artifact import entries, safe
from .diagnostics import event, error_fields
from .runtime import now, save


def _clear_outputs(record):
    record['artifacts'] = []
    for key in ('typed_artifacts', 'manual_override', 'imported_at', 'slicer_receipt', 'last_import_files'):
        record.pop(key, None)


def _recover(run, manifest, stage, tx):
    journal = C.load(safe(tx, 'journal.json'))
    if journal.get('schema') != 'fdm.stage-transaction.v1' or journal.get('stage') != stage:
        raise ValueError('Invalid stage transaction: ' + stage)
    if manifest['stages'][stage] not in (journal['before'], journal['after']):
        raise ValueError('Manifest changed outside the stage transaction: ' + stage)
    current = safe(run, stage)
    prepared = safe(tx, 'next')
    previous = (safe(run, journal['archive']) if journal['archive'] else safe(tx, 'previous'))
    if prepared.exists():
        if _stage_entries(prepared, stage) != journal['next_files']:
            raise ValueError('Prepared stage files changed: ' + stage)
        if previous.exists():
            if current.exists() or _stage_entries(previous, stage) != journal['previous_files']:
                raise ValueError('Original stage files changed during commit: ' + stage)
        else:
            if not current.is_dir() or entries(run, stage) != journal['previous_files']:
                raise ValueError('Original stage files changed before commit: ' + stage)
            previous.parent.mkdir(parents=True, exist_ok=True)
            current.rename(previous)
        prepared.rename(current)
    if not current.is_dir() or entries(run, stage) != journal['next_files']:
        raise ValueError('Published stage files changed during recovery: ' + stage)
    if not previous.is_dir() or _stage_entries(previous, stage) != journal['previous_files']:
        raise ValueError('Original stage files missing or changed during recovery: ' + stage)
    if manifest['stages'][stage] != journal['after']:
        manifest['stages'][stage] = journal['after']
        manifest['status'] = journal['run_status']
        save(run, manifest)
    # Remove the visible transaction in one rename, then clean only the
    # hidden copies created by this transaction. Invalid journals fail closed.
    hidden = safe(tx.parent, '.committed-' + uuid4().hex)
    # If the journal cannot be retired, do not allow a later stage write
    # to invalidate its before/after record. The next writer can retry.
    tx.rename(hidden)
    try:
        shutil.rmtree(hidden)
    except OSError as exc:
        event('stage.transaction.cleanup_failed', level='WARNING', stage=stage, **error_fields(exc))


def _stage_entries(folder, stage):
    return [{**item, 'path': stage + item['path'][len(folder.name):]}
            for item in entries(folder.parent, folder.name)]


def recover_transactions(run, manifest):
    folder = safe(run, '.stage-transactions')
    if folder.exists():
        for path in sorted(folder.iterdir()):
            if path.name.startswith('.'):
                continue
            if path.name not in manifest['stages']:
                raise ValueError('Unknown stage transaction: ' + path.name)
            _recover(run, manifest, path.name, safe(folder, path.name))
            event('stage.transaction.recovered', stage=path.name)


def pending_transactions(run):
    folder = safe(run, '.stage-transactions')
    return sorted(path.name for path in folder.iterdir() if not path.name.startswith('.')) if folder.exists() else []


def commit_stage(run, manifest, stage, *, sources=None, manual_override=False, check_prepared=None):
    """Prepare a full replacement, then publish it or leave a replayable journal."""
    current = safe(run, stage)
    folder = safe(run, '.stage-transactions')
    folder.mkdir(exist_ok=True)
    tx = safe(folder, stage)
    if tx.exists():
        raise ValueError('Stage transaction must be recovered before starting another')
    temp = safe(folder, '.prepare-' + uuid4().hex)
    temp.mkdir()
    try:
        prepared = safe(temp, 'next')
        before = manifest['stages'][stage]
        after = deepcopy(before)
        previous_files = entries(run, stage)
        archive = None
        if sources is None or (before['status'] == 'failed' and not before.get('retry_archive_ready')):
            archive = 'attempts/' + stage + '/' + uuid4().hex
            after.setdefault('attempts', []).append({'archive': archive, 'error': before.get('error'), 'at': now()})
            _clear_outputs(after)
            prepared.mkdir()
        else:
            shutil.copytree(current, prepared)
        for source in sources or []:
            shutil.copy2(source, safe(prepared, source.name))
        if check_prepared is not None:
            check_prepared(prepared)
        next_files = _stage_entries(prepared, stage)
        if sources is not None:
            after.update(status='awaiting_review', artifacts=next_files,
                         manual_override=manual_override, imported_at=now())
            after.pop('typed_artifacts', None)
            after.pop('error', None)
            after.pop('retry_archive_ready', None)
            by_path = {row['path']: row['sha256'] for row in next_files}
            after['last_import_files'] = {source.name: by_path[stage + '/' + source.name] for source in sources}
        else:
            after['retry_archive_ready'] = True
        journal = {'schema': 'fdm.stage-transaction.v1', 'stage': stage, 'before': before, 'after': after,
                   'run_status': 'blocked' if sources is not None else manifest['status'],
                   'previous_files': previous_files, 'next_files': next_files, 'archive': archive}
        C.dump(safe(temp, 'journal.json'), journal)
        temp.rename(tx)
    finally:
        if temp.exists():
            shutil.rmtree(temp)
    _recover(run, manifest, stage, tx)
    if archive:
        event('stage.archived', stage=stage, archive=archive)
