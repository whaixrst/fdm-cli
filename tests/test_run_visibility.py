"""Human CLI visibility regression for a real Run with DFAM manual_required.

No Blender or network required: this simulates the exact *saved* v3 artifacts
seen after the Huahua generate/analyze/plan run.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest

from fdm import cli
from fdm.core import common as C
from fdm.core.artifact import entries
from fdm.core.v3 import check_outputs


def source_glb():
    raw = json.dumps({'asset': {'version': '2.0'},
                      'meshes': [{'primitives': []}],
                      'extras': {'padding': 'x' * 250}}).encode()
    raw += b' ' * (-len(raw) % 4)
    return (struct.pack('<4sII', b'glTF', 2, len(raw) + 20) +
            struct.pack('<I4s', len(raw), b'JSON') + raw)


class RunVisibility(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.cwd = Path.cwd()
        os.chdir(self.temp.name)
        self.root = Path.cwd()
        self.cmd('init')
        self.cmd('new', 'huahua', '--series', 'panda')
        self.project = self.root / 'projects/panda/huahua'
        from fdm.resources import __file__ as resources
        template = (Path(resources).parent /
                    'templates/workspace/workflows/pipelines/operators.v3.json')
        C.dump(self.project / 'pipeline.json', C.load(template))
        self.cmd('new-run', 'panda/huahua')
        self.run = sorted((self.project / 'runs').iterdir())[-1]
        self.manifest = C.load(self.run / 'manifest.json')
        self.pipeline = C.load(self.run / 'pipeline.snapshot.json')
        self.run.joinpath('generate/source.glb').write_bytes(source_glb())
        C.dump(self.run / 'analyze/analysis.json', {
            'schema': 'fdm.dfam.analysis.v1',
            'summary': {'objects': 2, 'faces': 420, 'components': 2,
                        'boundary_edges': 0, 'non_manifold_edges': 0,
                        'degenerate_faces': 0}})
        C.dump(self.run / 'plan/manufacturing-plan.json', {
            'schema': 'fdm.dfam.plan.v2', 'decision': 'manual_required',
            'blockers': ['no_safe_geometry_operator'],
            'operations': [], 'reason': 'No narrowly admissible automatic operator'})
        for stage, status in [('generate', 'approved'), ('analyze', 'done'), ('plan', 'done')]:
            record = self.manifest['stages'][stage]
            record['status'] = status
            record['artifacts'] = entries(self.run, stage)
            record['typed_artifacts'] = check_outputs(self.run, stage, self.pipeline['stages'][stage])
            if status == 'approved':
                record.update(manual_override=False,
                              approval={'by': 'tester', 'note': 'Real source review'})
        self.manifest['status'] = 'paused'
        C.dump(self.run / 'manifest.json', self.manifest)

    def tearDown(self):
        os.chdir(self.cwd)
        self.temp.cleanup()

    def cmd(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.main(list(args))
        self.assertEqual(code, 0, stderr.getvalue())
        return stdout.getvalue()

    def test_report_shows_progress_files_and_actual_blocker(self):
        output = self.cmd('report', 'panda/huahua', '--run', self.run.name)
        self.assertIn('3/10 stages', output)
        self.assertIn('generate/source.glb', output)
        self.assertIn('analyze/analysis.json', output)
        self.assertIn('plan/manufacturing-plan.json', output)
        self.assertNotIn('[CHANGED / MISSING]', output)
        self.assertIn('objects=2', output)
        self.assertIn('manual_required', output)
        self.assertIn('no_safe_geometry_operator', output)
        self.assertIn('ACTION: Manual geometry review required', output)
        self.assertIn(str(self.run / 'logs'), output)
        self.assertEqual(self.cmd('report', 'panda/huahua'), output)

    def test_session_displays_all_ten_stages_and_manual_plan(self):
        output = self.cmd('session', 'panda/huahua')
        self.assertIn('STAGES  3/10 completed', output)
        for i, stage in enumerate(self.pipeline['stages'], 1):
            self.assertIn(f'{i:02}/10', output)
            self.assertIn(stage, output)
        self.assertIn('MANUAL REQUIRED', output)
        self.assertIn('Current: plan', output)
        # Resuming without an operator must not record an artificial failure.
        before = (self.run / 'manifest.json').read_bytes()
        output = self.cmd('session', 'panda/huahua', '--resume')
        self.assertIn('Automatic manufacture is blocked', output)
        self.assertEqual(before, (self.run / 'manifest.json').read_bytes())

    def test_report_json_is_machine_readable(self):
        value = json.loads(self.cmd('report', 'panda/huahua',
                                    '--run', self.run.name, '--json'))
        self.assertEqual(value['completed'], 3)
        self.assertEqual(value['total'], 10)
        self.assertEqual(value['plan']['decision'], 'manual_required')
        self.assertEqual(value['next']['action'], 'manual_manufacturing_required')
        self.assertTrue(value['next']['requires_human'])

    def test_status_exposes_plan_blocker(self):
        value = self.cmd('status', 'panda/huahua')
        self.assertIn('Progress: 3/10', value)
        self.assertIn('manual_required', value)
        self.assertIn('fdm report panda/huahua --run', value)

    def test_resume_rejects_manufacture_but_preserves_plan(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as raised:
                cli.main(['resume', 'panda/huahua', '--run', self.run.name,
                          '--until', 'verify'])
        self.assertNotEqual(raised.exception.code, 0)
        self.assertIn('MANUAL GEOMETRY REVIEW REQUIRED', stdout.getvalue())
        self.assertIn('fdm report panda/huahua', stdout.getvalue())
        self.assertIn('Manufacture blocked by plan', stderr.getvalue())
        m = C.load(self.run / 'manifest.json')
        self.assertEqual(m['status'], 'failed')
        self.assertEqual(m['stages']['manufacture']['status'], 'failed')
        self.assertEqual(m['stages']['plan']['status'], 'done')
        self.assertFalse((self.run / 'manufacture/model.glb').exists())
        self.assertEqual(C.load(self.run / 'plan/manufacturing-plan.json')['decision'],
                         'manual_required')


if __name__ == '__main__':
    unittest.main()
