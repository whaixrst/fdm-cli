"""Real optional CadQuery integration and strict text-to-parameter contracts."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fdm import cli
from fdm.adapters.cad import verify_dimensions
from fdm.core import common as C
from fdm.core.artifact import sha
from fdm.core.cad import available, parse
from fdm.core.templates import template_json
from fdm.core.v3 import validate_pipeline

BRIEF = '做一个空气净化器转接头，A端内径80mm，B端内径60mm，A端插深20mm，B端插深15mm，过渡高度30mm，壁厚2mm'


class Reducer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.cmd('init')
        self.cmd('new', 'filter', '--text-kind', 'engineering', '--brief', BRIEF)
        self.ident = 'misc/filter'
        self.runs = Path.cwd() / 'projects' / self.ident / 'runs'

    def cmd(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(list(args)), 0)
        return out.getvalue()

    def reject(self, *args):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.cmd(*args)

    def test_preview_rejects_ambiguous_input_and_missing_engine(self):
        base = parse(BRIEF)
        self.assertEqual(parse('把壁厚改为2.5毫米', base), dict(base, wall=2.5))
        self.assertEqual(parse('把 B 端内径改为 65 mm', base), dict(base, bore_b=65))
        for text in ('A端内径80mm', BRIEF + '，加个法兰', BRIEF.replace('80mm','8cm'),
                     BRIEF.replace('60mm','80mm'), BRIEF.replace('2mm','-2mm'),
                     BRIEF + '，壁厚3mm', BRIEF.replace('30mm','30')):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse(text)
        with patch('fdm.core.cad.available', return_value=False):
            self.assertEqual(json.loads(self.cmd('cad', self.ident))['parameters'], base)
            self.reject('cad', self.ident, '--create')
        self.assertFalse(list(self.runs.iterdir()))

    def test_reject_missing_measurement(self):
        pipeline = template_json('workspace', 'workflows/pipelines/reducer.v3.json')
        validate_pipeline(pipeline, 'parametric')
        pipeline['stages']['measure']['kind'] = 'manual'
        with self.assertRaises(ValueError):
            validate_pipeline(pipeline, 'parametric')

    @unittest.skipUnless(available(), 'Requires the cad extra')
    def test_real_step_stl_regeneration_and_tampering(self):
        req = uuid4().hex
        create = ('cad', self.ident, '--create', '--request-id', req)
        old = self.runs / json.loads(self.cmd(*create))['run_id']
        self.assertEqual(json.loads(self.cmd(*create))['run_id'], old.name)
        self.reject(*create, '--request', BRIEF.replace('60mm', '68mm'))
        self.cmd('run', self.ident, '--run', old.name)
        before = sha(old / 'manifest.json')
        child = json.loads(self.cmd('cad', self.ident, '--create', '--from-run', old.name,
                                    '--request', '把B端内径改为65mm'))
        self.assertEqual(child['cad']['changed'], ['bore_b'])
        run = self.runs / child['run_id']
        args = (self.ident, '--run', run.name)
        self.reject('import', *args, 'measure', str(old / 'measure/dimensions.json'))
        self.cmd('run', *args)
        self.assertEqual(sha(old / 'manifest.json'), before)
        self.assertEqual(C.load(run / 'manifest.json')['stages']['review']['status'], 'awaiting_review')
        for folder, bore in [(old, 60), (run, 65)]:
            data = C.load(folder / 'measure/dimensions.json')
            for fmt in ['step', 'stl']:
                measured = data['measurements'][fmt]['measured']
                self.assertAlmostEqual(measured['bore_b'], bore, places=3)
                self.assertAlmostEqual(measured['height'], 65, places=3)
        Path('review.md').write_text('Fixture dimensions checked')
        self.cmd('import', *args, 'review', 'review.md')
        self.cmd('approve', *args, 'review', '--by', 'fixture', '--note', 'test')
        self.cmd('resume', *args)
        self.cmd('validate', *args)
        self.cmd('release', *args, '--version', 'v1.0', '--include-evidence')
        release = self.runs.parent / 'releases/v1.0'
        self.cmd('verify-release', str(release))
        self.assertEqual(C.load(release / 'validation.json')['validation_grade'], 'structural_archive')
        manifest = C.load(run / 'manifest.json')
        rebuild = Path('standalone')
        rebuild.mkdir()
        for name in ['rebuild.py', 'parameters.json']:
            shutil.copy(run / 'cad' / name, rebuild)
        subprocess.run([sys.executable, str(rebuild / 'rebuild.py')], check=True, timeout=180)
        from fdm.validators.dimensions import measure
        measure(rebuild, child['cad']['parameters'])
        report = run / 'measure/dimensions.json'
        original = report.read_bytes()
        C.dump(report, dict(C.load(report), measurements={}))
        with self.assertRaisesRegex(ValueError, 'evidence'):
            verify_dimensions(run, manifest)
        report.write_bytes(original)
        for ext in ('stl', 'step'):
            target = run / 'cad' / ('model.' + ext)
            original = target.read_bytes()
            shutil.copy(old / 'cad' / target.name, target)
            with self.assertRaisesRegex(ValueError, ext + ' bore_b'):
                verify_dimensions(run, manifest)
            target.write_bytes(original)
