"""Manufacturability v0.7: real measurements are Blender-only; these tests
cover contract validation, deterministic strategies and CLI control flow.
"""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch

from fdm import cli
from fdm.adapters.dfam import DFAMAdapter
from fdm.dfam.contracts import (ANALYSIS, EXECUTION, PLAN, check_policy,
                                file_sha, make_plan, make_verification)
from fdm.dfam.manufacturability import profile_config, inspect_risks


PROFILE = profile_config({
    'target_max_dimension_mm': 100,
    'min_feature_mm': 1,
    'min_wall_mm': 1.2,
    'max_overhang_angle_deg': 45,
    'max_downward_area_ratio': 0.15,
    'sample_faces': 256,
})


def scanned_model(path, profile=PROFILE, *, thin=False, multiple=False):
    count = 2 if multiple else 1
    shells = [{
        'object': 'mesh', 'component': i,
        'dimensions_mm': [100.0, 20.0, 0.4 if thin else 10.0],
        'faces': 12, 'vertices': 8, 'boundary_edges': 0, 'non_manifold_edges': 0,
    } for i in range(count)]
    return {
        'schema': ANALYSIS,
        'source_sha256': file_sha(path),
        'summary': {
            'objects': 1, 'vertices': 8, 'faces': 12, 'components': count,
            'non_manifold_edges': 0, 'boundary_edges': 0, 'degenerate_faces': 0,
        },
        'manufacturability': {
            'profile': profile, 'dimensions_mm': [100.0, 20.0, 10.0],
            'components': shells, 'components_truncated': False,
            'overhang': {'area_ratio': 0.3 if thin else 0.02},
            'wall_samples': {
                'samples': 100,
                'opposing_hits': 60,
                'min_opposing_surface_mm': 0.5 if thin else 3.2,
            },
        },
    }


def fixture_glb():
    scene = json.dumps({
        'asset': {'version': '2.0'}, 'meshes': [{'primitives': []}],
        'extras': {'test': 'a' * 300},
    }).encode()
    scene += b' ' * (-len(scene) % 4)
    return (struct.pack('<4sII', b'glTF', 2, len(scene) + 20)
            + struct.pack('<I4s', len(scene), b'JSON') + scene)


class StrategyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'source.glb'
        self.path.write_bytes(fixture_glb())

    def tearDown(self):
        self.tmp.cleanup()

    def test_invalid_profiles_are_rejected(self):
        for key, value in (
            ('target_max_dimension_mm', 0), ('min_feature_mm', -1),
            ('min_wall_mm', float('nan')),
            ('max_overhang_angle_deg', 90), ('max_downward_area_ratio', 3),
            ('sample_faces', True), ('sample_faces', 4096),
        ):
            with self.subTest(key=key, value=value):
                with self.assertRaises(ValueError):
                    profile_config({key: value})
        with self.assertRaises(ValueError):
            profile_config({'unknown': 123})

    def test_clean_object_can_continue_but_not_claim_printability(self):
        scan = scanned_model(self.path)
        self.assertEqual(inspect_risks(scan, PROFILE), [])
        policy = check_policy({'max_components': None, 'manufacturability': PROFILE})
        plan = make_plan(scan, file_sha(self.path), '1' * 64, policy)
        self.assertEqual(plan['decision'], 'automatic_conservative')
        self.assertEqual(plan['operations'], ['remove_loose', 'recalculate_normals'])
        verified = make_verification(scan, file_sha(self.path), '2' * 64, plan)
        self.assertTrue(verified['manufacturing_screening_ok'])
        self.assertFalse(verified['printability_verified'])

    def test_multiple_shells_not_assumed_to_be_corrupt(self):
        scan = scanned_model(self.path, multiple=True)
        policy = check_policy({'max_components': None, 'manufacturability': PROFILE})
        plan = make_plan(scan, file_sha(self.path), '1' * 64, policy)
        self.assertNotIn('too_many_components', plan['blockers'])
        self.assertEqual(plan['decision'], 'manual_required')
        self.assertIn('multiple_shells', plan['blockers'])
        self.assertIn('classify_components',
                      plan['manufacturing_risks'][0]['candidate_strategies'])
        self.assertEqual(plan['operations'], [])

    def test_thin_feature_overhang_and_wall_propose_generic_strategies(self):
        scan = scanned_model(self.path, thin=True)
        issues = inspect_risks(scan, PROFILE)
        kinds = {x['kind'] for x in issues}
        self.assertEqual(kinds, {
            'thin_feature_candidate', 'support_risk', 'wall_thickness_candidate'
        })
        self.assertTrue(all(x['status'] == 'requires_review' for x in issues))
        self.assertTrue(any('local_thickening' in x['candidate_strategies'] for x in issues))
        policy = check_policy({'max_components': None, 'manufacturability': PROFILE})
        plan = make_plan(scan, file_sha(self.path), '1' * 64, policy)
        self.assertEqual(plan['decision'], 'manual_required')
        self.assertEqual(plan['operations'], [])
        checked = make_verification(scan, file_sha(self.path), '2' * 64, plan)
        self.assertTrue(checked['topology_ok'])
        self.assertFalse(checked['manufacturing_screening_ok'])

    def test_missing_profile_is_not_interpreted_as_pass(self):
        scan = scanned_model(self.path)
        scan.pop('manufacturability')
        result = inspect_risks(scan, PROFILE)
        self.assertEqual(result[0]['kind'], 'incomplete_analysis')
        # The legacy v0.6 pipeline is still allowed to omit a profile.
        self.assertEqual(inspect_risks(scan, None), [])


class GenericPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.before = Path.cwd()
        os.chdir(self.tmp.name)
        self.root = Path.cwd()
        self.command('init')
        self.command('new', 'model', '--series', 'demo')
        self.project = self.root / 'projects/demo/model'
        self.pipeline = self.project / 'pipeline.json'
        shutil.copy2(self.root / 'workflows/pipelines/manufacturability.v3.json',
                     self.pipeline)
        self.source = self.root / 'source.glb'
        self.source.write_bytes(fixture_glb())
        self.thin = False
        self.multiple = False

    def tearDown(self):
        os.chdir(self.before)
        self.tmp.cleanup()

    def command(self, *args, fail=False):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if fail:
                with self.assertRaises(SystemExit) as error:
                    cli.main(list(args))
                self.assertNotEqual(error.exception.code, 0)
            else:
                self.assertEqual(cli.main(list(args)), 0, err.getvalue())
        return out.getvalue()

    def new_run(self):
        self.command('new-run', 'demo/model')
        return sorted((self.project / 'runs').iterdir())[-1]

    def approve_source(self, run):
        arguments = ('demo/model', '--run', run.name)
        self.command('run', *arguments, '--until', 'generate')
        self.command('import', *arguments, 'generate', str(self.source))
        self.command('approve', *arguments, 'generate', '--by', 'owner',
                     '--note', 'source approved')

    def fake_blender(self, ctx, arguments):
        if arguments[0] == 'analyze':
            self.assertEqual(len(arguments), 4)
            profile = json.loads(arguments[3])
            self.assertEqual(profile, PROFILE)
            cli.dump(arguments[2], scanned_model(
                arguments[1], profile=profile, thin=self.thin, multiple=self.multiple))
        elif arguments[0] == 'manufacture':
            self.assertEqual(len(arguments), 5)
            _, source, dest, report, plan = arguments
            shutil.copy2(source, dest)
            cli.dump(report, {
                'schema': EXECUTION, 'source_sha256': file_sha(source),
                'plan_sha256': file_sha(plan), 'output_sha256': file_sha(dest),
                'operations_applied': ['remove_loose', 'recalculate_normals'],
            })
        else:
            raise AssertionError('Unknown fake Blender operation')

    def test_complete_generic_screening_path(self):
        r = self.new_run()
        self.approve_source(r)
        with patch.object(DFAMAdapter, '_blender', side_effect=self.fake_blender):
            self.command('resume', 'demo/model', '--run', r.name, '--until', 'verify')
        m = cli.load(r / 'manifest.json')
        self.assertEqual(m['stages']['verify']['status'], 'done')
        result = cli.load(r / 'verify/verification.json')
        self.assertTrue(result['manufacturing_screening_ok'])
        self.assertFalse(result['printability_verified'])

    def test_risk_blocks_manufacturing_before_blender_modification(self):
        self.thin = True
        r = self.new_run()
        self.approve_source(r)
        with patch.object(DFAMAdapter, '_blender', side_effect=self.fake_blender):
            self.command('resume', 'demo/model', '--run', r.name, '--until', 'plan')
            self.command('resume', 'demo/model', '--run', r.name,
                         '--until', 'manufacture', fail=True)
        plan = cli.load(r / 'plan/manufacturing-plan.json')
        self.assertEqual(plan['schema'], PLAN)
        self.assertEqual(plan['decision'], 'manual_required')
        self.assertIn('wall_thickness_candidate', plan['blockers'])
        self.assertFalse((r / 'manufacture/model.glb').exists())

    def test_profile_validation_fails_on_run_creation(self):
        pipe = cli.load(self.pipeline)
        pipe['stages']['analyze']['manufacturability']['sample_faces'] = 0
        cli.dump(self.pipeline, pipe)
        self.command('new-run', 'demo/model', fail=True)


if __name__ == '__main__':
    unittest.main()
