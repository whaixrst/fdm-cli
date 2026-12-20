"""AI repair harness: brief, evaluation gate simulation, fidelity and promotion."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from fdm import cli
from fdm.core import common as C
from fdm.core.artifact import entries
from fdm.core.repair_harness import evaluate_repair_candidate, repair_brief
from fdm.core.v3 import check_outputs
from fdm.dfam.manufacturability import profile_config


def source_glb(mark='x'):
    raw = json.dumps({'asset': {'version': '2.0'},
                      'meshes': [{'primitives': []}],
                      'extras': {'padding': mark * 250}}).encode()
    raw += b' ' * (-len(raw) % 4)
    import struct
    return (struct.pack('<4sII', b'glTF', 2, len(raw) + 20) +
            struct.pack('<I4s', len(raw), b'JSON') + raw)


def synthetic_analysis(digest, profile, *, wall=2.5, overhang=0.05):
    faces = 1000
    return {
        'schema': 'fdm.dfam.analysis.v1',
        'source_sha256': digest,
        'summary': {'objects': 1, 'faces': faces, 'components': 1, 'boundary_edges': 0,
                    'non_manifold_edges': 0, 'degenerate_faces': 0, 'vertices': 520,
                    'dimensions_source_units': [0.8, 0.8, 1.0]},
        'objects': [{'object': 'Mesh_0', 'vertices': 520, 'faces': faces, 'components': 1,
                     'boundary_edges': 0, 'non_manifold_edges': 0, 'degenerate_faces': 0,
                     'material_slots': 0}],
        'manufacturability': {
            'profile': profile,
            'dimensions_mm': [80.0, 80.0, 100.0],
            'source_units_to_mm': 100.0,
            'scale_applied_to_output': False,
            'build_direction': '+Z',
            'components': [{'object': 'Mesh_0', 'component': 0, 'faces': faces,
                            'vertices': 520, 'dimensions_mm': [80.0, 80.0, 100.0],
                            'boundary_edges': 0, 'non_manifold_edges': 0}],
            'total_components': 1,
            'components_truncated': False,
            'overhang': {'area_ratio': overhang, 'sampled_downward_faces': 10,
                         'sampled_area_source_units2': 0.01, 'method': 'sampled'},
            'wall_samples': {'samples': 256, 'opposing_hits': 200,
                             'min_opposing_surface_mm': wall, 'method': 'sampled'},
            'limits': {},
        },
    }


class RepairHarness(unittest.TestCase):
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
        self.pipeline = C.load(self.run / 'pipeline.snapshot.json')
        self.manifest = C.load(self.run / 'manifest.json')
        self.run.joinpath('generate/source.glb').write_bytes(source_glb('source'))
        C.dump(self.run / 'analyze/analysis.json', {
            'schema': 'fdm.dfam.analysis.v1',
            'summary': {'objects': 2, 'faces': 420, 'components': 2, 'boundary_edges': 0,
                        'non_manifold_edges': 0, 'degenerate_faces': 0}})
        C.dump(self.run / 'plan/manufacturing-plan.json', {
            'schema': 'fdm.dfam.plan.v2', 'decision': 'manual_required',
            'blockers': ['no_safe_geometry_operator'], 'operations': [],
            'reason': 'No narrowly admissible automatic operator'})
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
        self.profile = profile_config(
            self.pipeline['stages']['analyze']['manufacturability'])

    def tearDown(self):
        os.chdir(self.cwd)
        self.temp.cleanup()

    def cmd(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            self.assertEqual(cli.main(list(args)), 0, stderr.getvalue())
        return stdout.getvalue()

    def runner(self, wall=2.5, overhang=0.05, seen=None):
        def run(candidate, output, profile):
            digest = hashlib.sha256(Path(candidate).read_bytes()).hexdigest()
            if seen is not None:
                seen.append({'digest': digest, 'profile': profile})
            Path(output).write_text(json.dumps(
                synthetic_analysis(digest, profile, wall=wall, overhang=overhang)), encoding='utf-8')
        return run

    def test_brief_exposes_requirements_and_passing_candidate_promotes(self):
        brief = repair_brief(self.root, 'panda/huahua', self.run.name)
        self.assertEqual(brief['schema'], 'fdm.repair-harness.v1')
        self.assertTrue(brief['allow_no_change'])
        self.assertEqual(brief['profile']['min_wall_mm'], 1.2)
        self.assertEqual(brief['plan']['decision'], 'manual_required')
        self.assertEqual(brief['source']['sha256'],
                         hashlib.sha256(source_glb('source')).hexdigest())
        self.assertIn('design', brief)
        candidate = self.root / 'candidate.glb'
        payload = source_glb('candidate')
        candidate.write_bytes(payload)
        seen = []
        report = evaluate_repair_candidate(
            self.root, 'panda/huahua', self.run.name, candidate,
            render=False, promote=True, analyze_runner=self.runner(seen=seen))
        self.assertTrue(report['ready'], report)
        self.assertEqual(report['plan']['decision'], 'no_change')
        self.assertEqual(report['screen_blockers'], [])
        self.assertTrue(report['fidelity']['textures_preserved'])
        self.assertTrue(report['fidelity']['uv_preserved'])
        self.assertEqual(report['promoted_path'], 'assets/repaired/source.glb')
        self.assertEqual((self.project / 'assets/repaired/source.glb').read_bytes(), payload)
        digest = hashlib.sha256(payload).hexdigest()
        self.assertTrue((self.project / 'assets/repair-harness' / digest / 'evaluation.json').is_file())
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0]['profile'], self.profile)

    def test_failing_screen_reports_blockers_and_refuses_promotion(self):
        candidate = self.root / 'thin.glb'
        candidate.write_bytes(source_glb('thin'))
        report = evaluate_repair_candidate(
            self.root, 'panda/huahua', self.run.name, candidate,
            analyze_runner=self.runner(wall=0.5, overhang=0.3))
        self.assertFalse(report['ready'])
        self.assertEqual(report['plan']['decision'], 'manual_required')
        self.assertIn('wall_thickness_candidate', report['screen_blockers'])
        self.assertIn('support_risk', report['screen_blockers'])
        with self.assertRaises(ValueError) as raised:
            evaluate_repair_candidate(
                self.root, 'panda/huahua', self.run.name, candidate,
                promote=True, analyze_runner=self.runner(wall=0.5, overhang=0.3))
        self.assertIn('not ready to promote', str(raised.exception))
        self.assertFalse((self.project / 'assets/repaired/source.glb').exists())

    def test_candidate_matching_recorded_source_is_refused(self):
        same = self.root / 'same.glb'
        same.write_bytes(source_glb('source'))
        with self.assertRaises(ValueError) as raised:
            evaluate_repair_candidate(self.root, 'panda/huahua', self.run.name, same,
                                      analyze_runner=self.runner())
        self.assertIn('matches the source already recorded', str(raised.exception))

    def test_cli_repair_brief_prints_machine_readable_json(self):
        output = self.cmd('repair-brief', 'panda/huahua', '--run', self.run.name)
        data = json.loads(output)
        self.assertEqual(data['schema'], 'fdm.repair-harness.v1')
        self.assertEqual(data['run_id'], self.run.name)
        self.assertIn('workflow', data)


if __name__ == '__main__':
    unittest.main()
