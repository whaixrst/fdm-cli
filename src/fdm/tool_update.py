"""Read the installed build and update an existing uv-managed FDM installation."""

from dataclasses import dataclass
import hashlib
from importlib.metadata import PackageNotFoundError, distribution
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen

from . import __version__
from .web import control


NAME = 'fdm-workbench'
REPOSITORY = 'https://github.com/whaixrst/fdm-cli'
MAIN_REF = 'https://api.github.com/repos/whaixrst/fdm-cli/git/ref/heads/main'
OBJECT_ID = r'(?:[a-f0-9]{40}|[a-f0-9]{64})'


def archive(revision):
    return f'{REPOSITORY}/archive/{revision}.zip'


def revision_in(data):
    if not isinstance(data, dict) or not isinstance(data.get('url'), str):
        return None
    match = re.fullmatch(re.escape(REPOSITORY) + rf'/archive/({OBJECT_ID})\.zip', data['url'])
    return match[1] if match else None


def installed_revision():
    try:
        return revision_in(json.loads(distribution(NAME).read_text('direct_url.json') or '{}'))
    except (PackageNotFoundError, OSError, ValueError):
        return None


def build_identity():
    try:
        record = distribution(NAME).read_text('RECORD') or ''
    except (PackageNotFoundError, OSError):
        record = ''
    return hashlib.sha256(f'{__version__}\0{Path(__file__).resolve()}\0{record}'.encode()).hexdigest()


def latest_revision():
    request = Request(MAIN_REF, headers={'Accept': 'application/vnd.github+json', 'User-Agent': NAME})
    try:
        with urlopen(request, timeout=12) as response:
            data = json.loads(response.read(16384))
        revision = data['object']['sha']
        if (data['ref'] == 'refs/heads/main' and data['object']['type'] == 'commit'
                and re.fullmatch(OBJECT_ID, revision)):
            return revision
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError('Could not check GitHub main for updates. Try again later.') from exc
    raise ValueError('GitHub did not return a valid main commit.')


def version_command(_args):
    print(f'fdm {__version__} (commit {installed_revision() or "unknown"})')


def check_command(_args):
    current, latest = installed_revision(), latest_revision()
    print(f'Installed: fdm {__version__} ({current or "commit unknown"})')
    print(f'GitHub main: {latest}')
    print('Already up to date.' if current == latest else
          'Update available. Run fdm update.' if current else
          'The installed commit is unknown. Run fdm update to install GitHub main.')


def read_receipt(path):
    if sys.version_info >= (3, 11):
        import tomllib
    else:
        import tomli as tomllib
    try:
        with path.open('rb') as stream:
            return tomllib.load(stream)['tool']
    except (OSError, ValueError, KeyError) as exc:
        raise ValueError('Could not read the uv installation receipt for FDM.') from exc


def installed_extras(path):
    tool = read_receipt(path)
    requirements = tool.get('requirements')
    if (not isinstance(requirements, list) or len(requirements) != 1
            or not isinstance(requirements[0], dict) or requirements[0].get('name') != NAME
            or tool.get('constraints') or tool.get('overrides')):
        raise ValueError('This custom uv installation must be updated with its original install command.')
    extras = requirements[0].get('extras', [])
    if not isinstance(extras, list) or any(not isinstance(x, str) or not re.fullmatch(r'[a-zA-Z0-9_-]+', x) for x in extras):
        raise ValueError('Invalid extras in the uv installation receipt.')
    return tuple(sorted(set(extras)))


@dataclass(frozen=True)
class ManagedInstall:
    uv: str
    prefix: Path
    launcher: Path
    python: str
    extras: tuple


def tool_dir(uv, *options):
    result = subprocess.run([uv, 'tool', 'dir', *options], capture_output=True, text=True, timeout=20, check=True)
    path = Path(result.stdout.strip())
    if not path.is_absolute():
        raise ValueError('uv returned an invalid tool directory.')
    return path.resolve()


def managed_install():
    uv = shutil.which('uv')
    if not uv:
        raise ValueError('uv is required to update FDM. Install uv and make it available on PATH.')
    prefix = Path(sys.prefix).resolve()
    if prefix != tool_dir(uv) / NAME or not Path(__file__).resolve().is_relative_to(prefix):
        raise ValueError('fdm update requires a non-editable uv tool installation of FDM.')
    receipt = prefix / 'uv-receipt.toml'
    tool = read_receipt(receipt)
    bin_dir = tool_dir(uv, '--bin')
    entries = tool.get('entrypoints', [])
    if (not isinstance(entries, list) or len(entries) != 1 or not isinstance(entries[0], dict)
            or entries[0].get('name') not in ('fdm', 'fdm.exe')):
        raise ValueError('This custom uv installation must be updated with its original install command.')
    launcher = Path(entries[0].get('install-path', ''))
    if (not launcher.is_absolute() or launcher.parent.resolve() != bin_dir
            or launcher.name not in ('fdm', 'fdm.exe') or not launcher.is_file()
            or (launcher.is_symlink() and not launcher.resolve().is_relative_to(prefix))):
        raise ValueError('The installed fdm launcher no longer matches the uv receipt.')
    interpreter = Path(sys._base_executable).resolve()
    if not interpreter.is_file() or interpreter.is_relative_to(prefix):
        raise ValueError('Could not identify the base Python interpreter for the existing FDM installation.')
    return ManagedInstall(uv, prefix, launcher, str(interpreter), installed_extras(receipt))


def verify_install(prefix, launcher, revision, env):
    python = prefix / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    script = ("from importlib.metadata import distribution; import json, sys; "
              "data = json.loads(distribution('fdm-workbench').read_text('direct_url.json')); "
              "sys.exit(0 if data['url'] == sys.argv[1] else 1)")
    subprocess.run([str(python), '-I', '-c', script, archive(revision)], env=env, timeout=30, check=True)
    subprocess.run([str(launcher), 'help'], env=env, timeout=30, check=True, stdout=subprocess.DEVNULL)


def uv_install(install, revision, *, staging=None):
    env = {key: value for key, value in os.environ.items() if key not in ('PYTHONPATH', 'PYTHONHOME')}
    if staging is not None:
        env.update(UV_TOOL_DIR=str(staging / 'tools'), UV_TOOL_BIN_DIR=str(staging / 'bin'))
        env['PATH'] = str(staging / 'bin') + os.pathsep + env.get('PATH', '')
        prefix, launcher = staging / 'tools' / NAME, staging / 'bin' / install.launcher.name
    else:
        prefix, launcher = install.prefix, install.launcher
    extras = '[' + ','.join(install.extras) + ']' if install.extras else ''
    command = [install.uv, 'tool', 'install', '--quiet', '--python', install.python, '--reinstall-package', NAME,
               NAME + extras + ' @ ' + archive(revision)]
    subprocess.run(command, cwd=staging if staging is not None else prefix.parent, env=env,
                   timeout=900, check=True)
    verify_install(prefix, launcher, revision, env)


def replace_install(install, revision):
    backup = Path(tempfile.mkdtemp(prefix='.fdm-rollback-', dir=install.prefix.parent))
    preserved = backup / 'environment'
    saved_launcher = backup / 'launcher'
    clean = True
    try:
        shutil.copytree(install.prefix, preserved, symlinks=True)
        shutil.copy2(install.launcher, saved_launcher, follow_symlinks=False)
        control.stop_idle()
        try:
            uv_install(install, revision)
        except BaseException as exc:
            try:
                if install.prefix.exists():
                    install.prefix.replace(backup / 'failed')
                preserved.replace(install.prefix)
                install.launcher.unlink(missing_ok=True)
                shutil.copy2(saved_launcher, install.launcher, follow_symlinks=False)
            except OSError as restore_error:
                clean = False
                raise ValueError(f'Update failed and automatic recovery did not finish. Recovery files: {backup}') from restore_error
            if not isinstance(exc, Exception):
                print('Previous installation restored.', flush=True)
                raise
            raise ValueError('FDM update failed. Previous installation restored.') from exc
    finally:
        if clean:
            shutil.rmtree(backup, ignore_errors=True)


def apply_update(install, revision):
    with control.locked():
        if installed_revision() == revision:
            print('Already up to date.')
            return False
        print(f'Preparing FDM {revision}…', flush=True)
        with tempfile.TemporaryDirectory(prefix='fdm-update-') as folder:
            uv_install(install, revision, staging=Path(folder))
            replace_install(install, revision)
        return True


def update_command(_args):
    revision = latest_revision()
    if installed_revision() == revision:
        print(f'Already up to date: {revision}')
        return
    if apply_update(managed_install(), revision):
        print(f'Updated FDM to {revision}. Run fdm web to open the Workbench.')


def register(sp):
    sp.add_parser('check', help='Check GitHub main for an update without installing').set_defaults(fn=check_command)
    sp.add_parser('update', help='Install the latest GitHub main from the current uv tool installation').set_defaults(fn=update_command)
