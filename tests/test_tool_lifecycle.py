import contextlib
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from fdm import cli, tool_update
from fdm.core import versions
from fdm.web import control, server


class ToolCommands(unittest.TestCase):
    def test_help_version_and_snapshot_compatibility(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(tool_update, 'installed_revision', return_value='a' * 40):
            self.assertEqual(cli.main(['help']), 0)
            self.assertEqual(cli.main(['version']), 0)
        for name in ('fdm help', 'fdm version', 'fdm check', 'fdm update', 'fdm web'):
            self.assertIn(name, out.getvalue())
        self.assertIn('a' * 40, out.getvalue())
        with patch.object(versions, 'command') as snapshot:
            self.assertEqual(cli.main(['version', 'series/project', 'list']), 0)
            self.assertEqual(snapshot.call_args.args[0].operation, 'list')
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            cli.main(['help', 'update'])
        self.assertEqual(error.exception.code, 2)

    def test_check_reports_same_version_new_commit_without_installing(self):
        out = io.StringIO()
        with (patch.object(tool_update, 'installed_revision', return_value='a' * 40),
              patch.object(tool_update, 'latest_revision', return_value='b' * 40),
              patch.object(tool_update, 'managed_install') as managed,
              contextlib.redirect_stdout(out)):
            self.assertEqual(cli.main(['check']), 0)
        self.assertIn('Update available', out.getvalue())
        self.assertIn('b' * 40, out.getvalue())
        managed.assert_not_called()

    def test_update_stages_before_stopping_web_and_restores_install_on_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            prefix = base / 'tools' / 'fdm-workbench'
            prefix.mkdir(parents=True)
            (prefix / 'marker').write_text('old', encoding='utf-8')
            entry = base / 'fdm'
            entry.write_text('old launcher', encoding='utf-8')
            install = tool_update.ManagedInstall('uv', prefix, entry, 'python', ('cad', 'recolor'))
            steps = []

            def install_uv(_install, revision, *, staging=None):
                self.assertEqual(revision, 'b' * 40)
                self.assertEqual(_install.extras, ('cad', 'recolor'))
                if staging is not None:
                    steps.append('stage')
                    return
                steps.append('install')
                (prefix / 'marker').write_text('damaged', encoding='utf-8')
                entry.unlink()
                raise ValueError('install failed')

            with (patch.object(tool_update, 'uv_install', side_effect=install_uv),
                  patch.object(control, 'locked', return_value=contextlib.nullcontext()),
                  patch.object(control, 'stop_idle', side_effect=lambda: steps.append('stop'))):
                with self.assertRaisesRegex(ValueError, 'Previous installation restored'):
                    tool_update.apply_update(install, 'b' * 40)
            self.assertEqual(steps, ['stage', 'stop', 'install'])
            self.assertEqual((prefix / 'marker').read_text(encoding='utf-8'), 'old')
            self.assertEqual(entry.read_text(encoding='utf-8'), 'old launcher')

    def test_failed_preparation_never_stops_the_existing_workbench(self):
        with (patch.object(tool_update, 'installed_revision', return_value=None),
              patch.object(tool_update, 'uv_install', side_effect=RuntimeError('build failed')),
              patch.object(control, 'locked', return_value=contextlib.nullcontext()),
              patch.object(control, 'stop_idle') as stop):
            with self.assertRaisesRegex(RuntimeError, 'build failed'):
                tool_update.apply_update(None, 'b' * 64)
            stop.assert_not_called()

    def test_uv_receipt_retains_selected_extras_and_rejects_other_tools(self):
        with tempfile.TemporaryDirectory() as folder:
            receipt = Path(folder) / 'uv-receipt.toml'
            receipt.write_text('[tool]\nrequirements = [{name = "fdm-workbench", extras = ["cad", "reference"]}]\n',
                               encoding='utf-8')
            self.assertEqual(tool_update.installed_extras(receipt), ('cad', 'reference'))
            receipt.write_text('[tool]\nrequirements = [{name = "fdm-workbench"}, {name = "other"}]\n',
                               encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'custom'):
                tool_update.installed_extras(receipt)

    def test_revision_requires_an_official_pinned_source(self):
        with patch.object(tool_update, 'distribution') as package:
            for source, result in (
                (tool_update.archive('a' * 40), 'a' * 40),
                (tool_update.archive('a' * 64), 'a' * 64),
                (tool_update.archive('refs/heads/main'), None),
                ('https://example.com/archive/' + 'a' * 40 + '.zip', None),
            ):
                package.return_value.read_text.return_value = json.dumps({'url': source})
                self.assertEqual(tool_update.installed_revision(), result)


class WorkbenchLifecycle(unittest.TestCase):
    def test_web_skips_foreign_port_reuses_instance_and_refuses_busy_update(self):
        with tempfile.TemporaryDirectory() as folder, socket.socket() as foreign:
            foreign.bind(('127.0.0.1', 0))
            foreign.listen()
            with socket.socket() as free:
                free.bind(('127.0.0.1', 0))
                port = free.getsockname()[1]
            occupied = foreign.getsockname()[1]
            with (patch.object(control, 'state_dir', return_value=Path(folder)),
                  patch.object(server, 'DEFAULT_PORTS', (occupied, port)),
                  patch.object(server.locations, 'startup', return_value=None),
                  patch.object(server.webbrowser, 'open') as browser,
                  contextlib.redirect_stdout(io.StringIO()) as out):
                worker = threading.Thread(target=server.serve, kwargs={'open_browser': False}, daemon=True)
                worker.start()
                try:
                    deadline = time.monotonic() + 5
                    while not any(control.instances()) and time.monotonic() < deadline:
                        time.sleep(.015)
                    rows = list(control.instances())
                    self.assertEqual([row['port'] for row in rows], [port])
                    with contextlib.closing(HTTPConnection('127.0.0.1', port, timeout=2)) as connection:
                        for headers in ({}, {control.CONTROL_HEADER: rows[0]['token'],
                                             'Origin': f'http://127.0.0.1:{port}'}):
                            connection.request('POST', control.CONTROL_PATH, headers=headers)
                            response = connection.getresponse()
                            self.assertEqual(response.status, 403)
                            response.read()
                    self.assertEqual(server.serve(), f'http://127.0.0.1:{port}')
                    browser.assert_called_once_with(f'http://127.0.0.1:{port}')
                    self.assertIn('already running', out.getvalue())
                    with patch.dict(server._JOBS, {'test': {'status': 'running'}}):
                        with self.assertRaisesRegex(ValueError, 'busy'):
                            control.stop_idle()
                        self.assertTrue(worker.is_alive())
                    with self.assertRaisesRegex(ValueError, 'occupied'):
                        server.serve(port=occupied, open_browser=False)
                finally:
                    control.stop_idle()
                    worker.join(5)
                self.assertFalse(worker.is_alive())
                self.assertEqual(foreign.getsockname()[1], occupied)
