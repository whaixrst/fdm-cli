"""Verify packaged scaffold resources and non-destructive initialization."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from fdm import cli
from fdm.core import templates, pipeline


class Templates(unittest.TestCase):
    def test_resource_and_init(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'workspace'
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(['init', str(root)]), 0)
            for name in ('AGENTS.md', '.gitignore', 'skills/fdm/SKILL.md', 'config.local.example.json', 'docs/fdm-workflow.md', 'profiles/printers/p3c.example.json', 'profiles/filaments/inventory.example.json', 'workflows/comfyui/README.md', 'workflows/comfyui/adapter.example.json'):
                self.assertEqual((root/name).read_text(encoding='utf-8'), templates.template_text('workspace', name))
            self.assertEqual(cli.load(root/'workspace.json')['name'], 'workspace')
            for route in cli.ROUTES:
                installed = cli.load(root / 'workflows/pipelines' / pipeline.pipeline_filename(route))
                self.assertEqual(installed, pipeline.default_pipeline(route))
                self.assertEqual(installed['schema'], 'fdm.pipeline.v3' if route == 'recolor' else 'fdm.pipeline.v2')
            (root/'AGENTS.md').write_text('custom rules', encoding='utf-8')
            (root/'skills/fdm/SKILL.md').write_text('custom skill', encoding='utf-8')
            (root/'config.local.json').write_text('{}', encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(['init', str(root)]), 0)
            self.assertEqual((root/'AGENTS.md').read_text(), 'custom rules')
            self.assertEqual((root/'skills/fdm/SKILL.md').read_text(), 'custom skill')
            self.assertEqual((root/'config.local.json').read_text(), '{}')

    def test_project_template(self):
        old = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(['init']), 0)
                    self.assertEqual(cli.main(['new', 'ace', '--series', 'ultraman', '--title', 'Ace', '--route', 'hybrid']), 0)
                p = Path('projects/ultraman/ace')
                self.assertEqual((p/'AGENTS.md').read_text(encoding='utf-8'), templates.template_text('project', 'AGENTS.md'))
                expected = templates.template_json('project', 'design.json')
                expected.update(id='ultraman/ace', title='Ace', route='hybrid')
                self.assertEqual(cli.load(p/'design.json'), expected)
            finally:
                os.chdir(old)

    def test_route_and_scope_guard(self):
        with self.assertRaises(ValueError):
            pipeline.default_pipeline('../bad')
        with self.assertRaises(ValueError):
            templates.template_text('workspace', '../project/AGENTS.md')

if __name__ == '__main__':
    unittest.main()
