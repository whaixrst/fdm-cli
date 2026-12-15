"""Smoke command tests use doubles, not the real external applications."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fdm import cli
from fdm.core import smoke


class Smoke(unittest.TestCase):
    def test_isolated_real_adapter_dispatch(self):
        old = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                with contextlib.redirect_stdout(io.StringIO()):
                    cli.main(['init'])
                    with patch.object(smoke, 'run_adapter') as execute, patch.object(smoke, 'check_stage', return_value=[{'ok':True}]):
                        self.assertEqual(cli.main(['smoke','--blender']), 0)
                r = next(Path('runtime/smoke').iterdir())
                self.assertTrue((r/'cube.obj').is_file())
                self.assertTrue(cli.load(r/'smoke-report.json')['ok'])
                self.assertFalse(cli.load(r/'smoke-report.json')['printer_submission'])
                self.assertEqual(execute.call_args.args[4],'03_mesh')
                self.assertFalse(list(Path('projects').iterdir()))
                self.assertTrue(list((r/'logs').glob('cli-*.jsonl')))
            finally:
                os.chdir(old)

    def test_engine_failure_is_nonzero(self):
        old = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    cli.main(['init'])
                    with patch.object(smoke,'run_adapter',side_effect=OSError('engine offline')):
                        with self.assertRaises(SystemExit) as e:
                            cli.main(['smoke','--blender'])
                    self.assertEqual(e.exception.code,1)
                r = next(Path('runtime/smoke').iterdir())
                self.assertFalse(cli.load(r/'smoke-report.json')['ok'])
            finally:
                os.chdir(old)
