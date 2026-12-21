"""Branching and target selection against temporary workspaces and synthetic data."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
import zipfile

from fdm import cli
from fdm.core import common as C
from fdm.core.artifact import sha
from fdm.core.changes import scope
from fdm.core.runtime import load_run
from fdm.recolor import verify_paint
from fdm.validators.geometry import has_extrusion
from fdm.validators.structure import check_file
from test_project_session import fixture
from test_recolor import cube
from test_slicing_audit import make_3mf


class Motion(unittest.TestCase):
    def test_effective_moves(self):
        for code in ('G1 E-1', 'G1 X3 E0', 'G1 E1', 'G0 X1 E1',
                     'G92 E3\nG1 X1 E2', 'G91\nG1 X0 E1', 'G1 X0 Y0 E1', 'G1 X1 (E2)',
                     'G1 X1\nG1 X1 E1', 'G1 X2 ; E1', 'N2 G10X2E3'):
            with self.subTest(code=code):
                self.assertFalse(has_extrusion(io.BytesIO(code.encode())))
        for code in ('N1 G01X1Y2E.5*13', 'G92 E3\nM83\nG1 X2 E1',
                     'G2 X1 Y1 I1 J0 E1', 'G3 X2 E2'):
            with self.subTest(code=code):
                self.assertTrue(has_extrusion(io.BytesIO(code.encode())))

    def test_each_plate_needs_deposition(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder) / 'sliced.3mf'
            make_3mf(model)
            with zipfile.ZipFile(model, 'a') as archive:
                archive.writestr('Metadata/plate_2.gcode', 'G1 E1\nG1 X1 E0')
            result = check_file(model, sliced=True)
            self.assertFalse(result['ok'])
            self.assertIn('plate_2', result['detail'])


class Changes(unittest.TestCase):
    def cmd(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(list(args)), 0)
        return out.getvalue()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.cmd('init')
        self.ident = 'misc/test'
        self.project = Path.cwd() / 'projects' / self.ident

    def new_run(self):
        self.cmd('new-run', self.ident)
        return next((self.project / 'runs').iterdir())

    def test_painted_branch_without_reference_images(self):
        from fdm.recolor import compile_paint
        from fdm.regions import SCHEMA
        self.cmd('new', 'test', '--route', 'recolor')
        parent = self.new_run()
        args = (self.ident, '--run', parent.name)
        source = Path('source.3mf')
        compile_paint(cube(Path('cube.3mf')), source, [1]*4 + [2]*8)
        self.cmd('import', *args, 'source', str(source))
        self.cmd('approve', *args, 'source', '--by', 'fixture', '--note', 'test')
        plan = dict(schema=SCHEMA, source_sha256='wrong', regions=[dict(name='正面', faces=[0, 1], slot=2)])
        path = Path('color-plan.json')
        C.dump(path, plan)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.cmd('import', *args, 'color-plan', str(path))
        self.assertFalse((parent / 'color-plan' / path).exists())
        C.dump(path, dict(plan, source_sha256=sha(source)))
        self.cmd('import', *args, 'color-plan', str(path))
        self.cmd('approve', *args, 'color-plan', '--by', 'fixture', '--note', 'test')
        self.cmd('run', *args, '--target', 'recolor')
        digest = sha(parent / 'manifest.json')
        fork = ('fork-recolor', *args, '--base-sha256', digest, '--request-id', uuid4().hex, '--painted')
        child = json.loads(self.cmd(*fork))['run_id']
        self.assertEqual(json.loads(self.cmd(*fork))['run_id'], child)
        run, manifest, _ = load_run(self.project, child)
        self.assertEqual(sha(run / 'source/source.3mf'), sha(parent / 'recolor/model.3mf'))
        self.assertEqual(manifest['stages']['source']['status'], 'awaiting_review')
        self.assertEqual(manifest['stages']['color-plan']['status'], 'pending')
        self.assertEqual(sha(parent / 'manifest.json'), digest)
        from fdm.web.server import inherited_regions
        frozen = sha(run / 'source/source.3mf')
        self.assertEqual(inherited_regions(self.project, child, frozen), plan['regions'])
        (parent / 'color-plan/color-plan.json').write_bytes(b'changed')
        self.assertEqual(inherited_regions(self.project, child, frozen), [])
        self.assertEqual(sha(run / 'source/source.3mf'), frozen)

    def test_target_skips_unrelated_gate_but_keeps_final_review(self):
        self.cmd('new', 'test')
        pipe = fixture()
        stages = pipe['stages']
        pipe['stages'] = {'other': dict(stages['generate']), **stages}
        stages['review']['depends_on'].append('other')
        C.dump(self.project / 'pipeline.json', pipe)
        run = self.new_run()
        args = (self.ident, '--run', run.name)
        before = sha(run / 'manifest.json')
        report = json.loads(self.cmd('impact', *args, '--stage', 'analyze'))
        self.assertEqual(sha(run / 'manifest.json'), before)
        self.assertEqual(report['target_order'], ['generate', 'analyze'])
        self.assertEqual(report['affected'], ['analyze', 'review'])
        self.assertEqual(scope(pipe, 'other')[1], ['other', 'review'])
        self.cmd('run', *args, '--target', 'analyze')
        state = C.load(run / 'manifest.json')['stages']
        self.assertEqual(state['other']['status'], 'pending')
        self.assertEqual(state['generate']['status'], 'awaiting_review')
        C.dump(Path('source.json'), {})
        self.cmd('import', *args, 'generate', 'source.json')
        self.cmd('approve', *args, 'generate', '--by', 'fixture', '--note', 'test')
        self.cmd('resume', *args, '--target', 'analyze')
        state = C.load(run / 'manifest.json')['stages']
        self.assertEqual(state['analyze']['status'], 'done')
        self.assertEqual(state['review']['status'], 'pending')
        self.cmd('resume', *args, '--until', 'analyze')
        self.assertEqual(C.load(run / 'manifest.json')['stages']['other']['status'], 'awaiting_review')

    def test_stale_and_changed_source_rejected(self):
        self.cmd('new', 'test', '--route', 'recolor')
        run = self.new_run()
        args = (self.ident, '--run', run.name)
        digest = sha(run / 'manifest.json')
        self.cmd('import', *args, 'source', str(cube(Path('source.3mf'))))
        self.cmd('approve', *args, 'source', '--by', 'fixture', '--note', 'test')
        for expected in (digest, sha(run / 'manifest.json')):
            if expected != digest:
                (run / 'source/source.3mf').write_bytes(b'changed')
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.cmd('fork-recolor', *args, '--base-sha256', expected, '--request-id', uuid4().hex)
        self.assertEqual(list((self.project / 'runs').iterdir()), [run])

    @unittest.skipUnless(importlib.util.find_spec('numpy') and importlib.util.find_spec('PIL'),
                         'Optional recolor dependencies not installed')
    def test_recolor_fork_replay_and_return(self):
        from PIL import Image
        self.cmd('new', 'test', '--route', 'recolor')
        ref = self.project / 'references/views/front.png'
        Image.new('RGBA', (32, 32), (255, 0, 0, 255)).save(ref)
        parent = self.new_run()
        self.cmd('import', self.ident, '--run', parent.name, 'source', str(cube(Path('source.3mf'))))
        plan = {'schema': 'fdm.recolor.views.v1',
                'views': [{'image': 'views/front.png', 'direction': 'front', 'box': [0, 0, 32, 32]}]}
        runs = [parent]
        snapshots = []
        for i in range(3):
            run = runs[-1]
            args = (self.ident, '--run', run.name)
            self.assertEqual(C.load(run / 'manifest.json')['stages']['source']['status'], 'awaiting_review')
            self.cmd('approve', *args, 'source', '--by', 'fixture', '--note', 'test')
            colors = ['#FF0000', '#0000FF'][::(-1 if i == 1 else 1)]
            plan.update(palette={'1': colors[0], '2': colors[1]}, unresolved_slot=1 if i == 1 else 2)
            C.dump(Path('color-plan.json'), plan)
            self.cmd('import', *args, 'color-plan', 'color-plan.json')
            self.cmd('approve', *args, 'color-plan', '--by', 'fixture', '--note', 'test')
            from fdm.core import execution
            with patch.object(execution, 'run_adapter', wraps=execution.run_adapter) as dispatch:
                self.cmd('run', *args, '--target', 'recolor')
            self.assertEqual([call.args[4] for call in dispatch.call_args_list], ['recolor'])
            actual = verify_paint(run / 'source/source.3mf', run / 'recolor/model.3mf')
            self.assertEqual(actual, [2, 2] + [1]*10 if i == 1 else [1, 1] + [2]*10)
            self.assertEqual(C.load(run / 'manifest.json')['stages']['slice']['status'], 'pending')
            saved = json.loads(self.cmd('version', self.ident, 'save', '--run', run.name,
                                        '--base-sha256', sha(run / 'manifest.json')))
            snapshots.append(saved['version'])
            self.cmd('version', self.ident, 'restore', saved['version'], '--revision', str(i))
            if i == 2:
                break
            ref.write_bytes(b'new project reference must not leak into the branch')
            impact = json.loads(self.cmd('impact', *args, '--stage', 'color-plan'))
            fork = ('fork-recolor', *args, '--base-sha256', impact['base_sha256'],
                    '--request-id', uuid4().hex)
            child = json.loads(self.cmd(*fork))['run_id']
            self.assertEqual(json.loads(self.cmd(*fork))['run_id'], child)
            self.assertEqual(sha(run / 'manifest.json'), impact['base_sha256'])
            runs.append(load_run(self.project, child)[0])
        selected = json.loads(self.cmd('version', self.ident, 'restore', snapshots[1], '--revision', '3'))
        snapshot = Path(selected['path'])
        self.assertEqual(verify_paint(snapshot / 'source/source.3mf', snapshot / 'recolor/model.3mf'),
                         [2, 2] + [1]*10)
        self.assertEqual(sha(snapshot / 'recolor/color-report.json'), sha(runs[1] / 'recolor/color-report.json'))
        self.assertEqual(C.load(self.project / 'session/session.json')['active_run'], runs[2].name)
        self.cmd('session', self.ident, '--use', runs[1].name)
        self.assertEqual(C.load(self.project / 'session/session.json')['active_run'], runs[1].name)
        self.assertEqual(len(list((self.project / 'runs').iterdir())), 3)
