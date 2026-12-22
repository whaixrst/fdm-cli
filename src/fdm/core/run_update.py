"""Roll forward a prepared repair or Pipeline refresh under the workspace lock.

The visible journal is the commit decision. Each replacement is a same-volume
rename. Original directories stay in the attempt archive, including on replay.
"""
from contextlib import contextmanager
import re
import shutil
from uuid import uuid4

from . import common as C
from .artifact import files, safe, sha

PENDING = '.run-update'
SNAPSHOT = 'pipeline.snapshot.json'


def _inventory(path):
    if not path.exists():
        return None
    if path.is_file():
        return sha(path)
    return {p.relative_to(path).as_posix(): sha(p) for p in files(path)}


def _check(path, expected):
    if _inventory(path) != expected:
        raise ValueError('Run update contents changed: ' + str(path))


def _publish(run, tx, journal, save):
    archive = journal['archive']
    if not re.fullmatch(r'(repair|pipeline)-history/attempt-[0-9]{3,}', archive):
        raise ValueError('Invalid Run update archive')
    after = journal['manifest']
    current = C.load(safe(run, 'manifest.json'))
    if journal.get('schema') != 'fdm.run-update.v1':
        raise ValueError('Invalid Run update journal')
    if after['id'] != run.name or current['id'] != run.name:
        raise ValueError('Run update ID mismatch')
    committed = current == dict(after, updated_at=current.get('updated_at'))
    if not committed and sha(run/'manifest.json') != journal['before']:
        raise ValueError('Run changed during update')
    history = 'repair_history' if archive.startswith('repair-') else 'pipeline_history'
    attempt = after[history][-1]
    stages = set(attempt.get('previous_stages', {}))
    for stage in stages:
        C.slug(stage)
        if stage not in current['stages']:
            raise ValueError('Unknown Run update stage')
    if (attempt['archived'] != archive or set(journal['items']) != stages | {SNAPSHOT, 'workflow-sources'}
            or journal['items'][SNAPSHOT]['new'] != after['pipeline_sha256']):
        raise ValueError('Run update inventory mismatch')
    folder = safe(run, archive)
    folder.mkdir(parents=True, exist_ok=True)
    for name, item in journal['items'].items():
        target, saved, prepared = safe(run, name), safe(folder, name), safe(tx/'next', name)
        if prepared.exists():
            _check(prepared, item['new'])
            if item['old'] is not None and not saved.exists():
                _check(target, item['old'])
                target.rename(saved)
            _check(target, None)
            prepared.rename(target)
        _check(saved, item['old'])
        _check(target, item['new'])
    if not committed:
        save(run, after)
    retired = safe(run, '.completed-' + uuid4().hex)
    tx.rename(retired)
    shutil.rmtree(retired, ignore_errors=True)


def recover(run, save):
    tx = safe(run, PENDING)
    if not tx.exists():
        return
    journal = safe(tx, 'journal.json')
    if sha(journal) != safe(tx, 'digest').read_text(encoding='ascii'):
        raise ValueError('Run update journal changed')
    _publish(run, tx, C.load(journal), save)


@contextmanager
def prepare_update(run, manifest, archive, stages, save):
    from .stage_transactions import pending_transactions
    if pending_transactions(run):
        raise ValueError('Recover interrupted stage commits before updating the Run')
    if safe(run, archive).exists() or safe(run, PENDING).exists():
        raise ValueError('Run update or archive already exists')
    before = sha(safe(run, 'manifest.json'))
    temp = safe(run, '.preparing-' + uuid4().hex)
    prepared = temp/'next'
    prepared.mkdir(parents=True)
    try:
        items = {}
        for name in [SNAPSHOT, 'workflow-sources', *stages]:
            items[name] = {'old': _inventory(safe(run, name))}
            if name != SNAPSHOT:
                safe(prepared, name).mkdir()
        yield prepared
        for name, item in items.items():
            item['new'] = _inventory(safe(prepared, name))
            if item['new'] is None:
                raise ValueError('Incomplete Run update: ' + name)
        journal = temp/'journal.json'
        C.dump(journal, dict(schema='fdm.run-update.v1', archive=archive, items=items,
                             before=before, manifest=manifest))
        (temp/'digest').write_text(sha(journal), encoding='ascii')
        temp.rename(safe(run, PENDING))
    finally:
        if temp.exists():
            shutil.rmtree(temp)
    recover(run, save)
    manifest.update(C.load(run/'manifest.json'))
