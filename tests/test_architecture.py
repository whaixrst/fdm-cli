"""Regression tests for module boundaries and v0.2 format compatibility."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fdm import cli, engine
from fdm.adapters.base import EngineAdapter, ADAPTER_KINDS
from fdm.adapters.registry import ADAPTERS, get_adapter
from fdm.core import workspace, pipeline, execution
from fdm.validators import structure


class Architecture(unittest.TestCase):
    def test_registry_and_facade(self):
        self.assertEqual(set(ADAPTERS), ADAPTER_KINDS - {'manual', 'skip'})
        self.assertTrue(all(isinstance(a, EngineAdapter) for a in ADAPTERS.values()))
        self.assertTrue(get_adapter('comfy').reusable_submission)
        self.assertFalse(get_adapter('blender').reusable_submission)
        for name in ('manual', 'skip', 'unknown'):
            with self.assertRaises(ValueError):
                get_adapter(name)
        self.assertIs(engine.execute, execution.execute)
        self.assertIs(engine.check_file, structure.check_file)
        self.assertIs(engine.default_pipeline, pipeline.default_pipeline)

    def test_doctor_and_schema(self):
        old=Path.cwd()
        with tempfile.TemporaryDirectory() as temp:
            try:
                os.chdir(temp)
                out=io.StringIO()
                with contextlib.redirect_stdout(out), patch.object(workspace,'urlopen',side_effect=OSError('offline')), patch.object(workspace.shutil,'which',return_value=None):
                    self.assertEqual(cli.main(['init']),0)
                    self.assertEqual(cli.main(['doctor']),0)
                    self.assertEqual(cli.main(['new','cube','--series','test','--route','parametric']),0)
                    self.assertEqual(cli.main(['new-run','test/cube']),0)
                self.assertIn('ComfyUI API: unavailable',out.getvalue())
                self.assertEqual(cli.load(Path('workspace.json'))['schema'],'fdm.workspace.v1')
                p=Path('projects/test/cube')
                r=next((p/'runs').iterdir())
                self.assertEqual(cli.load(p/'design.json')['schema'],'fdm.design.v1')
                self.assertEqual(cli.load(r/'manifest.json')['schema'],'fdm.run.v1')
                self.assertEqual(cli.load(r/'pipeline.snapshot.json')['schema'],'fdm.pipeline.v2')
            finally:
                os.chdir(old)

if __name__ == '__main__':
    unittest.main()
