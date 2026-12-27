"""Private, per-installation discovery and lifecycle for loopback Workbench instances."""

from contextlib import contextmanager
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

from ..core import locations


CONTROL_PATH = '/_fdm/control'
CONTROL_HEADER = 'X-FDM-Control'


def state_dir():
    install = hashlib.sha256(os.fsencode(Path(sys.prefix).resolve())).hexdigest()[:24]
    return locations.preferences().parent / 'web-instances' / install


@contextmanager
def locked():
    folder = state_dir()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (folder / 'lifecycle.lock').open('a+b') as stream:
        stream.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError('Another FDM launch or update is in progress. Try again shortly.') from exc
        yield


@contextmanager
def registered(port, token):
    folder = state_dir()
    path = folder / f'{port}-{token[:16]}.json'
    fd, name = tempfile.mkstemp(dir=folder, prefix='.instance-')
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump({'port': port, 'token': token}, stream)
        tmp.replace(path)
        yield
    finally:
        tmp.unlink(missing_ok=True)
        path.unlink(missing_ok=True)


def request(row, *, stop=False):
    conn = HTTPConnection('127.0.0.1', row['port'], timeout=1)
    try:
        conn.request('POST' if stop else 'GET', CONTROL_PATH, headers={CONTROL_HEADER: row['token']})
        response = conn.getresponse()
        if response.status == 403 or response.status == 404:
            return None
        if response.status == 409 and stop:
            raise ValueError('FDM Workbench is busy. Wait for its tasks to finish and retry.')
        if response.status != 200:
            raise ValueError(f'Could not verify Workbench on port {row["port"]}.')
        data = json.loads(response.read(8192))
        if not isinstance(data, dict) or data.get('schema') != 'fdm.web.control.v1':
            raise ValueError(f'Could not verify Workbench on port {row["port"]}.')
        return data
    except ConnectionRefusedError:
        return None
    except (OSError, HTTPException) as exc:
        raise ValueError(f'Could not verify Workbench on port {row["port"]}. Close it safely and retry.') from exc
    finally:
        conn.close()


def instances(*, strict=False):
    for path in sorted(state_dir().glob('*.json')):
        try:
            row = json.loads(path.read_text(encoding='utf-8'))
            if (not isinstance(row, dict) or type(row.get('port')) is not int
                    or not 1024 <= row['port'] <= 65535
                    or not isinstance(row.get('token'), str)
                    or not re.fullmatch(r'[0-9a-f]{64}', row['token'])
                    or path.name != f'{row["port"]}-{row["token"][:16]}.json'):
                raise ValueError('Invalid Workbench instance record.')
            status = request(row)
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            if strict:
                raise
            continue
        if status is None:
            path.unlink(missing_ok=True)
        else:
            yield {**status, 'port': row['port'], 'token': row['token'], 'record': path}


def stop_idle():
    rows = list(instances(strict=True))
    if any(row.get('busy') is not False for row in rows):
        raise ValueError('FDM Workbench is busy. Wait for its tasks to finish and retry.')
    for row in rows:
        if request(row, stop=True) is None:
            continue
        limit = time.monotonic() + 5
        # The record outlives the listening socket; probing a closing socket can reset.
        while row['record'].exists():
            if time.monotonic() >= limit:
                raise ValueError('FDM Workbench did not stop. Close it safely and retry.')
            time.sleep(0.05)
