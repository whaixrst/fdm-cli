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


def source_glb(mark='x'):
    raw = json.dumps({'asset': {'version': '2.0'},
                      'meshes': [{'primitives': []}],
                      'extras': {'padding': mark * 250}}).encode()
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
        self.assertIn('fdm repair panda/huahua --run ' + self.run.name, output)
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


class _PausedPlan(unittest.TestCase):
    def setUp(self):
        RunVisibility.setUp(self)

    def tearDown(self):
        RunVisibility.tearDown(self)

    def cmd(self, *args):
        return RunVisibility.cmd(self, *args)


class GeometryRepairHandoff(_PausedPlan):
    def cli_error(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            with self.assertRaises(SystemExit) as raised:
                cli.main(list(args))
        self.assertEqual(raised.exception.code, 1, stderr.getvalue() or stdout.getvalue())
        return stderr.getvalue()

    def runs(self):
        return [path for path in (self.project / 'runs').iterdir()
                if path.is_dir() and not path.name.startswith('.')]

    def test_repair_iterates_in_current_run_and_waits_for_approval(self):
        original = (self.run / 'generate/source.glb').read_bytes()
        plan_bytes = (self.run / 'plan/manufacturing-plan.json').read_bytes()
        glb = self.root / 'repaired.glb'
        repaired = source_glb('r')
        glb.write_bytes(repaired)
        output = self.cmd('repair', 'panda/huahua', '--run', self.run.name, str(glb))
        self.assertIn('Loaded repaired GLB into run ' + self.run.name, output)
        self.assertIn('Explicit approval is required', output)
        self.assertNotIn('Approved ', output)
        self.assertEqual(len(self.runs()), 1)
        manifest = C.load(self.run / 'manifest.json')
        generate = manifest['stages']['generate']
        self.assertEqual(generate['status'], 'awaiting_review')
        self.assertNotIn('approval', generate)
        self.assertTrue(generate['manual_override'] is True)
        self.assertEqual((self.run / 'generate/source.glb').read_bytes(), repaired)
        self.assertEqual([Path(item['path']).name for item in generate['artifacts']], ['source.glb'])
        self.assertEqual(manifest['stages']['analyze']['status'], 'pending')
        self.assertEqual(manifest['stages']['analyze']['artifacts'], [])
        self.assertEqual(manifest['stages']['plan']['status'], 'pending')
        self.assertEqual(manifest['stages']['manufacture']['status'], 'pending')
        self.assertFalse((self.run / 'analyze/analysis.json').exists())
        self.assertFalse((self.run / 'plan/manufacturing-plan.json').exists())
        history = manifest['repair_history']
        self.assertEqual(len(history), 1)
        entry = history[0]
        self.assertEqual(entry['attempt'], 1)
        self.assertEqual(entry['archived'], 'repair-history/attempt-001')
        self.assertEqual(entry['previous_source_sha256'],
                         __import__('hashlib').sha256(original).hexdigest())
        self.assertEqual(entry['source_sha256'], __import__('hashlib').sha256(repaired).hexdigest())
        archive = self.run / entry['archived']
        self.assertEqual((archive / 'generate/source.glb').read_bytes(), original)
        self.assertEqual((archive / 'plan/manufacturing-plan.json').read_bytes(), plan_bytes)
        self.assertTrue((archive / 'analyze/analysis.json').is_file())
        self.assertEqual(C.load(self.project / 'session/session.json')['active_run'], self.run.name)
        report = json.loads(self.cmd('report', 'panda/huahua', '--run', self.run.name, '--json'))
        self.assertEqual(report['run_id'], self.run.name)
        self.assertEqual(report['current_stage'], 'generate')
        self.assertEqual(report['next']['action'], 'approve_repaired_source')
        self.assertTrue(report['next']['requires_human'])
        before = (self.run / 'manifest.json').read_bytes()
        resumed = self.cmd('session', 'panda/huahua', '--resume')
        self.assertIn('No stage was modified', resumed)
        self.assertIn('fdm approve panda/huahua --run ' + self.run.name, resumed)
        self.assertEqual(before, (self.run / 'manifest.json').read_bytes())
        self.cmd('approve', 'panda/huahua', '--run', self.run.name, 'generate',
                 '--by', 'tester', '--note', 'confirmed repaired source')
        manifest = C.load(self.run / 'manifest.json')
        self.assertEqual(manifest['stages']['generate']['status'], 'approved')
        self.assertEqual(manifest['stages']['analyze']['status'], 'pending')
        # Simulate the automatic re-analysis stopping at manual_required again.
        self.mark_manual_required(self.run)
        second = self.root / 'repaired2.glb'
        repaired_second = source_glb('s')
        second.write_bytes(repaired_second)
        self.cmd('repair', 'panda/huahua', '--run', self.run.name, str(second))
        manifest = C.load(self.run / 'manifest.json')
        self.assertEqual(len(manifest['repair_history']), 2)
        self.assertEqual(manifest['repair_history'][1]['attempt'], 2)
        self.assertEqual(manifest['repair_history'][1]['archived'], 'repair-history/attempt-002')
        self.assertEqual((self.run / 'generate/source.glb').read_bytes(), repaired_second)
        self.assertEqual(len(self.runs()), 1)
        self.assertEqual(C.load(self.project / 'session/session.json')['active_run'], self.run.name)

    def test_repair_refuses_unready_plan_manufacture_and_non_glb(self):
        glb = self.root / 'repaired.glb'
        glb.write_bytes(source_glb('z'))
        (self.root / 'bad.glb').write_bytes(b'not-a-glb-file!!!!!' + b'xxxx')
        self.assertIn('not a GLB', self.cli_error(
            'repair', 'panda/huahua', '--run', self.run.name, str(self.root / 'bad.glb')))
        (self.root / 'tiny.glb').write_bytes(b'glTF')
        self.assertIn('20 bytes', self.cli_error(
            'repair', 'panda/huahua', '--run', self.run.name, str(self.root / 'tiny.glb')))
        link = self.root / 'linked.glb'
        try:
            link.symlink_to(glb)
        except OSError:
            link = None
        if link is not None:
            self.assertIn('Linked path', self.cli_error(
                'repair', 'panda/huahua', '--run', self.run.name, str(link)))
        self.assertEqual(len(self.runs()), 1)
        manifest = C.load(self.run / 'manifest.json')
        manifest['stages']['manufacture']['status'] = 'running'
        C.dump(self.run / 'manifest.json', manifest)
        self.assertIn('Manufacture is running', self.cli_error(
            'repair', 'panda/huahua', '--run', self.run.name, str(glb)))
        manifest['stages']['manufacture']['status'] = 'pending'
        plan_path = self.run / 'plan/manufacturing-plan.json'
        plan = C.load(plan_path)
        plan['decision'] = 'no_change'
        C.dump(plan_path, plan)
        manifest['stages']['plan']['artifacts'] = entries(self.run, 'plan')
        manifest['stages']['plan']['typed_artifacts'] = check_outputs(
            self.run, 'plan', self.pipeline['stages']['plan'])
        C.dump(self.run / 'manifest.json', manifest)
        self.assertIn('manual_required', self.cli_error(
            'repair', 'panda/huahua', '--run', self.run.name, str(glb)))
        self.assertEqual(len(self.runs()), 1)
        self.assertNotIn('repair_history', C.load(self.run / 'manifest.json'))

    def test_failed_manufacture_can_still_accept_a_repair(self):
        manifest = C.load(self.run / 'manifest.json')
        manifest['status'] = 'failed'
        manifest['stages']['manufacture'].update(
            status='failed', error='Manufacture blocked by plan: no_safe_geometry_operator')
        C.dump(self.run / 'manifest.json', manifest)
        glb = self.root / 'repaired.glb'
        glb.write_bytes(source_glb('f'))
        output = self.cmd('repair', 'panda/huahua', '--run', self.run.name, str(glb))
        self.assertIn('Explicit approval is required', output)
        repaired = C.load(self.run / 'manifest.json')
        self.assertEqual(repaired['stages']['generate']['status'], 'awaiting_review')
        self.assertEqual(repaired['stages']['analyze']['status'], 'pending')
        self.assertEqual(repaired['stages']['plan']['status'], 'pending')
        self.assertEqual(repaired['stages']['manufacture']['status'], 'pending')
        self.assertEqual(len(repaired['repair_history']), 1)
        previous = repaired['repair_history'][0]['previous_stages']
        self.assertEqual(previous['manufacture']['status'], 'failed')
        self.assertEqual(previous['plan']['status'], 'done')
        self.assertEqual(len(self.runs()), 1)

    def test_repair_refreshes_pipeline_snapshot_and_archives_previous(self):
        old_pipeline_sha = C.load(self.run / 'manifest.json')['pipeline_sha256']
        old_snapshot_sha = __import__('hashlib').sha256(
            (self.run / 'pipeline.snapshot.json').read_bytes()).hexdigest()
        pipeline = C.load(self.project / 'pipeline.json')
        pipeline['stages']['analyze']['manufacturability']['min_wall_mm'] = 1.7
        pipeline['stages']['plan']['operator_policy']['allow_no_change'] = True
        C.dump(self.project / 'pipeline.json', pipeline)
        glb = self.root / 'repaired.glb'
        glb.write_bytes(source_glb('p'))
        self.cmd('repair', 'panda/huahua', '--run', self.run.name, str(glb))
        manifest = C.load(self.run / 'manifest.json')
        self.assertNotEqual(manifest['pipeline_sha256'], old_pipeline_sha)
        new_pipe = C.load(self.run / 'pipeline.snapshot.json')
        self.assertEqual(new_pipe['stages']['analyze']['manufacturability']['min_wall_mm'], 1.7)
        self.assertTrue(new_pipe['stages']['plan']['operator_policy']['allow_no_change'])
        entry = manifest['repair_history'][0]
        self.assertEqual(entry['previous_pipeline_sha256'], old_pipeline_sha)
        archived = self.run / entry['archived'] / 'pipeline.snapshot.json'
        self.assertTrue(archived.is_file())
        self.assertEqual(__import__('hashlib').sha256(archived.read_bytes()).hexdigest(),
                         old_snapshot_sha)

    def test_repair_without_a_file_loads_the_project_glb(self):
        self.assertIn('assets/repaired/source.glb', self.cli_error(
            'repair', 'panda/huahua', '--run', self.run.name))
        self.assertEqual(len(self.runs()), 1)
        legacy = self.project / 'assets' / 'manual-repair'
        legacy.mkdir(parents=True)
        (legacy / 'source-topology.glb').write_bytes(source_glb('l'))
        (legacy / 'extra.glb').write_bytes(source_glb('m'))
        self.assertIn('more than one GLB', self.cli_error(
            'repair', 'panda/huahua', '--run', self.run.name))
        self.assertEqual(len(self.runs()), 1)
        (legacy / 'extra.glb').unlink()
        preferred = self.project / 'assets' / 'repaired'
        preferred.mkdir()
        chosen = source_glb('y')
        (preferred / 'source.glb').write_bytes(chosen)
        output = self.cmd('repair', 'panda/huahua', '--run', self.run.name)
        self.assertIn('Loaded repaired GLB into run ' + self.run.name, output)
        self.assertIn('Explicit approval is required', output)
        self.assertNotIn('Approved ', output)
        self.assertEqual(len(self.runs()), 1)
        self.assertEqual((self.run / 'generate/source.glb').read_bytes(), chosen)
        manifest = C.load(self.run / 'manifest.json')
        self.assertEqual(manifest['stages']['generate']['status'], 'awaiting_review')
        self.assertNotIn('approval', manifest['stages']['generate'])
        self.assertEqual(len(manifest['repair_history']), 1)
        self.assertEqual(C.load(self.project / 'session/session.json')['active_run'], self.run.name)

    def test_session_resume_loads_the_repaired_glb_in_place(self):
        folder = self.project / 'assets' / 'manual-repair'
        folder.mkdir(parents=True)
        repaired = source_glb('s')
        (folder / 'source-topology.glb').write_bytes(repaired)
        output = self.cmd('session', 'panda/huahua', '--resume')
        self.assertIn('Loaded repaired GLB into run ' + self.run.name, output)
        self.assertIn('Explicit approval is still required. No manufacture was started.', output)
        self.assertNotIn('Approved ', output)
        manifest = C.load(self.run / 'manifest.json')
        self.assertEqual(manifest['stages']['generate']['status'], 'awaiting_review')
        self.assertNotIn('approval', manifest['stages']['generate'])
        self.assertEqual(manifest['stages']['analyze']['status'], 'pending')
        self.assertEqual((self.run / 'generate/source.glb').read_bytes(), repaired)
        self.assertEqual(len(self.runs()), 1)
        self.assertEqual(C.load(self.project / 'session/session.json')['active_run'], self.run.name)

    def mark_manual_required(self, run):
        pipe = C.load(run / 'pipeline.snapshot.json')
        manifest = C.load(run / 'manifest.json')
        C.dump(run / 'analyze/analysis.json', {
            'schema': 'fdm.dfam.analysis.v1',
            'summary': {'objects': 2, 'faces': 420, 'components': 2,
                        'boundary_edges': 0, 'non_manifold_edges': 0,
                        'degenerate_faces': 0}})
        C.dump(run / 'plan/manufacturing-plan.json', {
            'schema': 'fdm.dfam.plan.v2', 'decision': 'manual_required',
            'blockers': ['no_safe_geometry_operator'], 'operations': [],
            'reason': 'No narrowly admissible automatic operator'})
        for stage, status in [('generate', 'approved'), ('analyze', 'done'), ('plan', 'done')]:
            record = manifest['stages'][stage]
            record['status'] = status
            record['artifacts'] = entries(run, stage)
            record['typed_artifacts'] = check_outputs(run, stage, pipe['stages'][stage])
            if status == 'approved':
                record.update(manual_override=False,
                              approval={'by': 'tester', 'note': 'Real source review'})
        manifest['status'] = 'paused'
        C.dump(run / 'manifest.json', manifest)

    def test_identical_source_is_refused_and_does_not_loop(self):
        same = self.root / 'same.glb'
        same.write_bytes(source_glb())
        refused = self.cli_error('repair', 'panda/huahua', '--run', self.run.name, str(same))
        self.assertIn('matches the source already recorded in run ' + self.run.name, refused)
        self.assertEqual(len(self.runs()), 1)
        repaired = source_glb('r')
        folder = self.project / 'assets' / 'manual-repair'
        folder.mkdir(parents=True)
        (folder / 'source-topology.glb').write_bytes(repaired)
        glb = self.root / 'repaired.glb'
        glb.write_bytes(repaired)
        first = self.cmd('repair', 'panda/huahua', '--run', self.run.name, str(glb))
        self.assertIn(self.run.name, first)
        self.cmd('approve', 'panda/huahua', '--run', self.run.name, 'generate',
                 '--by', 'tester', '--note', 'confirmed repaired source')
        self.mark_manual_required(self.run)
        again = self.cli_error('repair', 'panda/huahua', '--run', self.run.name, str(glb))
        self.assertIn('matches the source already recorded in run ' + self.run.name, again)
        self.assertEqual(len(self.runs()), 1)
        before = (self.run / 'manifest.json').read_bytes()
        output = self.cmd('session', 'panda/huahua', '--resume')
        self.assertIn('matches the source already recorded in run ' + self.run.name, output)
        self.assertIn('No stage was modified', output)
        self.assertEqual(before, (self.run / 'manifest.json').read_bytes())
        self.assertEqual(len(self.runs()), 1)
        older = self.root / 'original.glb'
        older.write_bytes(source_glb())
        refused_old = self.cli_error('repair', 'panda/huahua', '--run', self.run.name, str(older))
        self.assertIn('matches the source already recorded in run ' + self.run.name, refused_old)
        self.assertEqual(len(self.runs()), 1)

    def test_source_refinement_after_no_change_requires_explicit_flag(self):
        from fdm.core.geometry_repair import submit_repaired_source
        glb = self.root / 'refined.glb'
        glb.write_bytes(source_glb('q'))
        plan_path = self.run / 'plan/manufacturing-plan.json'
        plan = C.load(plan_path)
        plan['decision'] = 'no_change'
        C.dump(plan_path, plan)
        manifest = C.load(self.run / 'manifest.json')
        manifest['stages']['plan']['artifacts'] = entries(self.run, 'plan')
        manifest['stages']['plan']['typed_artifacts'] = check_outputs(
            self.run, 'plan', self.pipeline['stages']['plan'])
        manifest['stages']['manufacture']['status'] = 'done'
        manifest['status'] = 'blocked'
        C.dump(self.run / 'manifest.json', manifest)
        with self.assertRaisesRegex(ValueError, 'manual_required'):
            submit_repaired_source(self.root, 'panda/huahua', self.run.name, glb)
        self.assertEqual(len(self.runs()), 1)
        self.assertNotIn('repair_history', C.load(self.run / 'manifest.json'))
        result = submit_repaired_source(self.root, 'panda/huahua', self.run.name, glb,
                                        allow_completed=True)
        self.assertEqual(result['stage_status'], 'awaiting_review')
        refined = C.load(self.run / 'manifest.json')
        self.assertEqual(refined['stages']['generate']['status'], 'awaiting_review')
        for stage in ('analyze', 'plan', 'manufacture', 'verify', 'parts', 'package'):
            self.assertEqual(refined['stages'][stage]['status'], 'pending', stage)
        self.assertEqual(len(refined['repair_history']), 1)
        self.assertEqual(refined['repair_history'][0]['previous_stages']['manufacture']['status'],
                         'done')
        self.assertEqual(len(self.runs()), 1)

    def test_refresh_pipeline_updates_pending_stage_options_in_place(self):
        old_sha = C.load(self.run / 'manifest.json')['pipeline_sha256']
        old_bytes = (self.run / 'pipeline.snapshot.json').read_bytes()
        pipeline = C.load(self.project / 'pipeline.json')
        pipeline['stages']['parts'].update({
            'material_map': {'auto:white': 'pla-white'},
            'filaments': {'pla-white': {'material': 'PLA', 'color_hex': '#EDE8DC'}},
        })
        C.dump(self.project / 'pipeline.json', pipeline)
        result = json.loads(self.cmd('refresh-pipeline', 'panda/huahua', '--run',
                                     self.run.name, '--reason', 'test config update'))
        self.assertEqual(result['schema'], 'fdm.pipeline-refresh.v1')
        self.assertEqual(result['changed_stages'], ['parts'])
        self.assertEqual(result['attempt'], 1)
        self.assertEqual(result['archived'], 'pipeline-history/attempt-001')
        manifest = C.load(self.run / 'manifest.json')
        self.assertNotEqual(manifest['pipeline_sha256'], old_sha)
        self.assertEqual(manifest['pipeline_history'][0]['reason'], 'test config update')
        self.assertEqual(manifest['pipeline_history'][0]['previous_pipeline_sha256'], old_sha)
        self.assertEqual(
            manifest['pipeline_history'][0]['previous_stage_configs']['parts']['material_map'],
            {'Test_Color': 'pla-red'})
        self.assertTrue((self.run / 'pipeline-history/attempt-001/pipeline.snapshot.json').is_file())
        self.assertEqual((self.run / 'pipeline-history/attempt-001/pipeline.snapshot.json').read_bytes(),
                         old_bytes)
        snapshot = C.load(self.run / 'pipeline.snapshot.json')
        self.assertEqual(snapshot['stages']['parts']['material_map'], {'auto:white': 'pla-white'})
        self.assertEqual(manifest['stages']['parts']['status'], 'pending')
        self.assertEqual(len(self.runs()), 1)
        refused = self.cli_error('refresh-pipeline', 'panda/huahua', '--run', self.run.name)
        self.assertIn('nothing to refresh', refused)

    def test_refresh_pipeline_rejects_completed_or_structural_changes(self):
        old_manifest = (self.run / 'manifest.json').read_bytes()
        original = C.load(self.project / 'pipeline.json')
        pipeline = C.load(self.project / 'pipeline.json')
        pipeline['stages']['analyze']['manufacturability']['min_wall_mm'] = 1.7
        C.dump(self.project / 'pipeline.json', pipeline)
        refused = self.cli_error('refresh-pipeline', 'panda/huahua', '--run', self.run.name)
        self.assertIn('analyze', refused)
        self.assertIn('create a new Run instead', refused)
        self.assertEqual(old_manifest, (self.run / 'manifest.json').read_bytes())
        pipeline = C.load(self.project / 'pipeline.json')
        C.dump(self.project / 'pipeline.json', original)
        pipeline = C.load(self.project / 'pipeline.json')
        pipeline['stages']['review']['outputs'][0]['path'] = 'review-other.md'
        C.dump(self.project / 'pipeline.json', pipeline)
        refused = self.cli_error('refresh-pipeline', 'panda/huahua', '--run', self.run.name)
        self.assertIn('structural change requires a new Run', refused)
        self.assertEqual(old_manifest, (self.run / 'manifest.json').read_bytes())


    def test_retry_refresh_preserves_frozen_config_of_completed_stages(self):
        from fdm.core.pipeline_refresh import refresh_run_pipeline_if_needed
        old_snapshot = C.load(self.run / 'pipeline.snapshot.json')
        pipeline = C.load(self.project / 'pipeline.json')
        pipeline['stages']['analyze']['manufacturability']['min_wall_mm'] = 1.7
        pipeline['stages']['parts']['material_map'] = {'auto:white': 'pla-white'}
        pipeline['stages']['parts']['filaments'] = {
            'pla-white': {'material': 'PLA', 'color_hex': '#EDE8DC'}}
        C.dump(self.project / 'pipeline.json', pipeline)
        result = refresh_run_pipeline_if_needed(
            self.root, 'panda/huahua', self.run.name, reason='retry failed stage')
        self.assertIsNotNone(result)
        self.assertEqual(result['changed_stages'], ['parts'])
        snapshot = C.load(self.run / 'pipeline.snapshot.json')
        self.assertEqual(snapshot['stages']['parts']['material_map'], {'auto:white': 'pla-white'})
        # The completed analyze stage keeps its frozen options despite project drift.
        self.assertEqual(snapshot['stages']['analyze'], old_snapshot['stages']['analyze'])
        manifest = C.load(self.run / 'manifest.json')
        self.assertEqual(manifest['pipeline_history'][0]['changed_stages'], ['parts'])
        self.assertEqual(len(self.runs()), 1)


if __name__ == '__main__':
    unittest.main()
