"""Real Blender Headless acceptance for two bounded manufacturing operators.

Skipped on hosts without Blender; the dedicated CI job installs Blender.
"""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from fdm.dfam.contracts import file_sha
from fdm.dfam.manufacturability import profile_config
from fdm.dfam.plan_v2 import make_plan_v2, verify_v2

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tests' / 'blender_geometry_fixture.py'
WORKER = ROOT / 'src' / 'fdm' / 'dfam' / 'blender_worker.py'
BLENDER = shutil.which('blender')
PROFILE = profile_config({
    'target_max_dimension_mm': 100,
    'min_wall_mm': 1.2,
    'min_feature_mm': 1.0,
    'sample_faces': 96,
})


@unittest.skipUnless(BLENDER, 'Real Blender is not installed on this host')
class BlenderOperatorLive(unittest.TestCase):
    def run_blender(self, script, *args):
        result = subprocess.run(
            [BLENDER, '--background', '--factory-startup', '--python-exit-code',
             '1', '--python', str(script), '--', *[str(x) for x in args]],
            capture_output=True, text=True, timeout=150, check=False)
        if result.returncode:
            self.fail('Real Blender execution failed:\n' +
                      result.stdout[-2500:] + '\n' + result.stderr[-2500:])

    def exercise(self, kind, policy):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            source = folder / 'source.glb'
            scan = folder / 'scan.json'
            plan_file = folder / 'plan.json'
            out = folder / 'manufactured.glb'
            execution_file = folder / 'execution.json'
            after_scan = folder / 'after.json'
            self.run_blender(FIXTURE, kind, source)
            self.assertTrue(source.exists())
            source_hash = file_sha(source)
            self.run_blender(WORKER, 'analyze', source, scan, json.dumps(PROFILE))
            initial = json.loads(scan.read_text(encoding='utf-8'))
            plan = make_plan_v2(initial, source_hash, file_sha(scan), {}, policy)
            self.assertEqual(
                plan['decision'], 'execute_reviewed',
                json.dumps({'plan': plan, 'source_summary': initial['summary'],
                            'object_rows': initial.get('objects'),
                            'shell_rows': initial.get('manufacturability', {}).get('components')},
                           indent=2))
            plan_file.write_text(json.dumps(plan), encoding='utf-8')
            self.run_blender(WORKER, 'execute_plan_v2', source, out,
                             execution_file, plan_file)
            self.run_blender(WORKER, 'analyze', out, after_scan, json.dumps(PROFILE))
            after = json.loads(after_scan.read_text(encoding='utf-8'))
            execution = json.loads(execution_file.read_text(encoding='utf-8'))
            verified = verify_v2(initial, after, execution, plan,
                                 file_sha(out), file_sha(plan_file))
            self.assertTrue(
                verified['operation_effective'],
                json.dumps({'issues': verified['issues'], 'before': initial['summary'],
                            'after': after['summary'], 'operations': execution.get('operation_results'),
                            'material_slots': (execution.get('appearance_before'),
                                               execution.get('appearance_after')),
                            'dimensions': after.get('manufacturability', {}).get('dimensions_mm')},
                           indent=2))
            self.assertTrue(execution['material_slots_preserved'])
            self.assertTrue(execution['uv_layers_preserved'])
            self.assertEqual(source_hash, file_sha(source))
            self.assertFalse(verified['printability_verified'])
            return initial, after, execution

    def test_export_real_independent_part_and_material_mapping(self):
        from fdm.parts.contracts import verify_manifest
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source.glb'
            part_dir = root / 'parts'
            manifest_path = root / 'parts.json'
            configuration = root / 'material-config.json'
            configuration.write_text(json.dumps({
                'material_map': {'Test_Color': 'pla-red'},
                'filaments': {'pla-red': {'material': 'PLA', 'color_hex': '#C45A4B'}}
            }))
            self.run_blender(FIXTURE, 'sheet', source)
            self.run_blender(ROOT / 'src/fdm/parts/blender_worker.py',
                             source, part_dir, manifest_path, configuration)
            manifest = verify_manifest(manifest_path)
            self.assertEqual(len(manifest['parts']), 1)
            self.assertTrue(manifest['all_materials_mapped'])
            self.assertFalse(manifest['assembly_verified'])
            self.assertTrue((part_dir / 'part-001.glb').is_file())

    def test_closed_cube_through_real_cli_no_change_and_parts(self):
        from fdm import cli
        from fdm.core import common as C
        import contextlib
        import io
        import os
        previous = Path.cwd()
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            source = root/'source.glb'
            self.run_blender(FIXTURE, 'cube', source)
            def command(*args):
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                    try:
                        self.assertEqual(cli.main(list(args)), 0)
                    except SystemExit as exc:
                        self.fail(err.getvalue() or str(exc))
            try:
                os.chdir(root)
                command('init')
                command('new', 'cube', '--series', 'test')
                project = root/'projects/test/cube'
                shutil.copy2(root/'workflows/pipelines/operators.v3.json', project/'pipeline.json')
                C.dump(root/'config.local.json', {'blender_exe': BLENDER})
                command('new-run', 'test/cube')
                run = next(path for path in (project/'runs').iterdir() if not path.name.startswith('.'))
                flags = ('test/cube', '--run', run.name)
                command('import', *flags, 'generate', str(source))
                command('approve', *flags, 'generate', '--by', 'test fixture', '--note', 'Software regression only')
                command('resume', *flags, '--until', 'parts')
                proof = C.load(run/'verify/verification.json')
                self.assertEqual(proof['decision'], 'no_change')
                self.assertTrue(proof['ready_for_parts'])
                self.assertTrue(proof['source_preserved_unchanged'])
                self.assertFalse(proof['operation_effective'])
                self.assertFalse(proof['printability_verified'])
                self.assertEqual(file_sha(source), file_sha(run/'manufacture/model.glb'))
                self.assertTrue((run/'parts/parts.json').is_file())
            finally:
                os.chdir(previous)

    def test_solidify_an_actual_open_sheet(self):
        before, after, trace = self.exercise('sheet', {
            'allow_solidify_open_sheet': True, 'wall_thickness_mm': 1.2,
        })
        self.assertGreater(after['summary']['faces'], before['summary']['faces'])
        self.assertEqual(after['summary']['boundary_edges'], 0)
        self.assertEqual(after['summary']['non_manifold_edges'], 0)
        self.assertGreaterEqual(after['manufacturability']['dimensions_mm'][2], 1.15)
        self.assertEqual(trace['operations_applied'], ['solidify_open_sheet'])

    def test_reject_an_open_volume_and_a_closed_thin_beam(self):
        for kind in ('open_cube', 'beam'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, report = root / 'source.glb', root / 'scan.json'
                self.run_blender(FIXTURE, kind, source)
                self.run_blender(WORKER, 'analyze', source, report, json.dumps(PROFILE))
                scan = json.loads(report.read_text(encoding='utf-8'))
                plan = make_plan_v2(scan, file_sha(source), file_sha(report), {}, {
                    'allow_solidify_open_sheet': True,
                    'wall_thickness_mm': 1.2,
                })
                self.assertEqual(plan['decision'], 'manual_required', kind)
                self.assertEqual(plan['operations'], [])

    def test_split_real_closed_disconnected_shells(self):
        before, after, trace = self.exercise('multi', {
            'allow_split_disconnected': True,
            'acknowledge_multibody': True,
        })
        self.assertEqual(before['summary']['objects'], 1)
        self.assertEqual(after['summary']['objects'], 2)
        self.assertEqual(before['summary']['faces'], after['summary']['faces'])
        self.assertEqual(after['summary']['components'], 2)
        self.assertEqual(trace['operations_applied'], ['split_disconnected'])


if __name__ == '__main__':
    unittest.main()
