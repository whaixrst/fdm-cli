"""P0 geometry operators: deterministic contracts and Run lifecycle regressions.

Blender execution is mocked here. Real headless Blender is covered separately.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from copy import deepcopy
from unittest.mock import patch

from fdm import cli
from fdm.adapters.dfam import DFAMAdapter
from fdm.dfam.contracts import ANALYSIS, file_sha
from fdm.dfam.plan_v2 import (PLAN_V2, EXECUTION_V2, VERIFICATION_V2,
                              make_plan_v2, options_config,
                              validate_plan_v2, verify_v2)
from fdm.dfam.manufacturability import profile_config


PROFILE = profile_config({'target_max_dimension_mm': 100, 'sample_faces': 64})


def glb_fixture(tag='f'):
    block = json.dumps({'asset': {'version': '2.0'},
                        'meshes': [{'primitives': []}],
                        'extras': {'comment': tag * 250}}).encode()
    block += b' ' * (-len(block) % 4)
    return struct.pack('<4sII', b'glTF', 2, len(block) + 20) + (
        struct.pack('<I4s', len(block), b'JSON') + block)


def mock_scan(path, *, after=False, split=False, broken=False):
    count = 2 if split else 1
    # A 4-face subdivided open sheet, or two closed boxes in one mesh.
    faces = 24 if split else (12 if after else 4)
    boundary = 0 if (after or split) else 8
    if broken:
        boundary = 8
    shells = [
        {'object': 'Sheet', 'component': i,
         'dimensions_mm': [100.0, 50.0, 1.2 if after else 0.0],
         'faces': 12 if split else faces, 'vertices': 8,
         'boundary_edges': boundary, 'non_manifold_edges': boundary}
        for i in range(count)
    ]
    return {
        'schema': ANALYSIS, 'source_sha256': file_sha(path),
        'summary': {
            'objects': count if after and split else 1, 'vertices': 16,
            'faces': faces, 'components': count, 'boundary_edges': boundary,
            'non_manifold_edges': boundary,
            'degenerate_faces': 0,
        },
        'objects': [
            {'object': 'Sheet', 'faces': faces if not split else 24,
             'components': count, 'boundary_edges': boundary,
             'non_manifold_edges': boundary, 'material_slots': 1}
        ],
        'manufacturability': {
            'profile': PROFILE, 'dimensions_mm': [100, 50, 1.2 if after else 0],
            'source_units_to_mm': 100,
            'components': shells, 'components_truncated': False,
            'overhang': {'area_ratio': 0.01},
            'wall_samples': {'samples': 64, 'opposing_hits': 0,
                             'min_opposing_surface_mm': None},
        },
    }


class PlanContract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.source = Path(self.tmp.name) / 'source.glb'
        self.source.write_bytes(glb_fixture())

    def tearDown(self):
        self.tmp.cleanup()

    def test_sheet_opt_in_creates_actual_targeted_operation(self):
        data = mock_scan(self.source)
        sha = file_sha(self.source)
        plan = make_plan_v2(data, sha, 'a' * 64, {}, {
            'allow_solidify_open_sheet': True, 'wall_thickness_mm': 1.2,
        })
        self.assertEqual(plan['schema'], PLAN_V2)
        self.assertEqual(plan['decision'], 'execute_reviewed')
        self.assertEqual(plan['operations'][0]['kind'], 'solidify_open_sheet')
        self.assertEqual(plan['operations'][0]['target']['object'], 'Sheet')
        self.assertEqual(plan['operations'][0]['preconditions']['boundary_edges'], 8)
        validate_plan_v2(plan, sha, 'a' * 64)

    def test_no_opt_in_does_not_silently_modify(self):
        plan = make_plan_v2(mock_scan(self.source), file_sha(self.source),
                            'a' * 64, {}, {})
        self.assertEqual(plan['decision'], 'manual_required')
        self.assertEqual(plan['operations'], [])

    def test_no_change_needs_complete_measurements_and_matching_profile(self):
        scan = mock_scan(self.source, after=True)
        data = scan['manufacturability']
        data.update(dimensions_mm=[100, 50, 40], total_components=1)
        data['components'][0]['dimensions_mm'] = [100, 50, 40]
        data['wall_samples'].update(samples=12, opposing_hits=12, min_opposing_surface_mm=40)
        data['overhang']['sampled_area_source_units2'] = 12
        def decision(value, profile=PROFILE, allow=True):
            return make_plan_v2(value, file_sha(self.source), 'a'*64, {'manufacturability': profile},
                                {'allow_no_change': allow})['decision']
        self.assertEqual(decision(scan), 'no_change')
        self.assertEqual(decision(scan, allow=False), 'manual_required')
        self.assertEqual(decision(scan, profile={**PROFILE, 'min_wall_mm': 2}), 'manual_required')
        for key, value in (('min_opposing_surface_mm', 0.2), ('opposing_hits', 0),
                           ('opposing_hits', 1), ('min_opposing_surface_mm', None)):
            altered = deepcopy(scan)
            altered['manufacturability']['wall_samples'][key] = value
            self.assertEqual(decision(altered), 'manual_required')
        altered = deepcopy(scan)
        altered['manufacturability']['overhang']['area_ratio'] = .9
        self.assertEqual(decision(altered), 'manual_required')

    def test_malicious_plan_or_bad_parameters_blocked(self):
        scan = mock_scan(self.source)
        p = make_plan_v2(scan, file_sha(self.source), 'a' * 64, {}, {
            'allow_solidify_open_sheet': True})
        p['operations'][0]['kind'] = 'eval_python'
        with self.assertRaises(ValueError):
            validate_plan_v2(p, file_sha(self.source))
        for value in (0, float('nan'), -1, 100):
            with self.assertRaises(ValueError):
                options_config({'wall_thickness_mm': value})
        with self.assertRaises(ValueError):
            options_config({'allow_split_disconnected': True})
        with self.assertRaises(ValueError):
            validate_plan_v2(p, 'f' * 64)

    def test_split_requires_acknowledged_multi_part_intent(self):
        scan = mock_scan(self.source, split=True)
        scan['objects'][0].update({
            'components': 2, 'faces': 24, 'boundary_edges': 0,
            'non_manifold_edges': 0,
        })
        for x in scan['manufacturability']['components']:
            x['boundary_edges'] = x['non_manifold_edges'] = 0
        safe = make_plan_v2(scan, file_sha(self.source), 'a' * 64, {}, {
            'allow_split_disconnected': True, 'acknowledge_multibody': True})
        self.assertEqual(safe['operations'][0]['kind'], 'split_disconnected')
        self.assertEqual(safe['operations'][0]['expected']['separate_objects'], 2)
        rejected = make_plan_v2(scan, file_sha(self.source), 'a' * 64, {}, {})
        self.assertEqual(rejected['decision'], 'manual_required')

    def test_split_parts_must_each_remain_watertight(self):
        before = mock_scan(self.source, split=True)
        plan = make_plan_v2(
            before, file_sha(self.source), 'a' * 64, {}, {
                'allow_split_disconnected': True,
                'acknowledge_multibody': True,
            })
        model = Path(self.tmp.name) / 'split.glb'
        model.write_bytes(glb_fixture('g'))
        after = mock_scan(model, after=True, split=True)
        after['objects'] = [
            {'object': str(index), 'faces': 12, 'components': 1,
             'boundary_edges': 0, 'non_manifold_edges': 0}
            for index in range(2)
        ]
        trace = {
            'schema': EXECUTION_V2, 'output_sha256': file_sha(model),
            'plan_sha256': 'b' * 64,
            'operations_applied': ['split_disconnected'],
            'material_slots_preserved': True,
            'uv_layers_preserved': True,
        }
        good = verify_v2(before, after, trace, plan, file_sha(model), 'b' * 64)
        self.assertTrue(good['operation_effective'], good['issues'])
        after['objects'][1]['boundary_edges'] = 8
        after['objects'][1]['non_manifold_edges'] = 8
        after['summary']['boundary_edges'] = 8
        after['summary']['non_manifold_edges'] = 8
        result = verify_v2(before, after, trace, plan, file_sha(model), 'b' * 64)
        self.assertFalse(result['operation_effective'])
        self.assertIn('split_parts_not_closed_or_degenerate', result['issues'])
        after['objects'][1]['boundary_edges'] = 0
        after['objects'][1]['non_manifold_edges'] = 0
        after['summary']['boundary_edges'] = 0
        after['summary']['non_manifold_edges'] = 0
        after['summary']['degenerate_faces'] = 2
        result = verify_v2(before, after, trace, plan, file_sha(model), 'b' * 64)
        self.assertFalse(result['operation_effective'])

    def test_verification_rejects_ineffective_or_uncolored_output(self):
        before = mock_scan(self.source)
        p = make_plan_v2(before, file_sha(self.source), 'a' * 64, {}, {
            'allow_solidify_open_sheet': True})
        model = Path(self.tmp.name) / 'model.glb'
        model.write_bytes(glb_fixture() + b'changed')
        after = mock_scan(model, after=True)
        trace = {
            'schema': EXECUTION_V2, 'output_sha256': file_sha(model),
            'plan_sha256': 'c' * 64,
            'operations_applied': ['solidify_open_sheet'],
            'material_slots_preserved': True, 'uv_layers_preserved': True,
        }
        verified = verify_v2(before, after, trace, p, file_sha(model), 'c' * 64)
        self.assertEqual(verified['schema'], VERIFICATION_V2)
        self.assertTrue(verified['operation_effective'])
        self.assertFalse(verified['printability_verified'])
        trace['uv_layers_preserved'] = False
        self.assertFalse(verify_v2(before, after, trace, p,
                                   file_sha(model), 'c' * 64)['operation_effective'])
        trace['uv_layers_preserved'] = True
        after['manufacturability']['components'][0]['dimensions_mm'][2] = 0.1
        result = verify_v2(before, after, trace, p, file_sha(model), 'c' * 64)
        self.assertIn('solidify_thickness_target_not_verified', result['issues'])


class OperatorRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = Path.cwd()
        os.chdir(self.tmp.name)
        self.root = Path.cwd()
        self.cli('init')
        self.cli('new', 'plate', '--series', 'cases')
        self.project = self.root / 'projects/cases/plate'
        shutil.copy2(self.root / 'workflows/pipelines/operators.v3.json',
                     self.project / 'pipeline.json')
        self.source = self.root / 'source.glb'
        self.source.write_bytes(glb_fixture())

    def tearDown(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def cli(self, *args, fail=False):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if fail:
                with self.assertRaises(SystemExit) as ex:
                    cli.main(list(args))
                self.assertNotEqual(ex.exception.code, 0)
            else:
                self.assertEqual(cli.main(list(args)), 0, err.getvalue())
        return out.getvalue()

    def new_run(self):
        self.cli('new-run', 'cases/plate')
        return sorted((self.project / 'runs').iterdir())[-1]

    def approve(self, run):
        arg = ('cases/plate', '--run', run.name)
        self.cli('run', *arg, '--until', 'generate')
        self.cli('import', *arg, 'generate', str(self.source))
        self.cli('approve', *arg, 'generate', '--by', 'tester', '--note', 'source')

    def fake_blender(self, context, cmd):
        if cmd[0] == 'analyze':
            cli.dump(cmd[2], mock_scan(cmd[1], after=context.stage == 'verify'))
        elif cmd[0] == 'execute_plan_v2':
            Path(cmd[2]).write_bytes(glb_fixture('g'))
            cli.dump(cmd[3], {
                'schema': EXECUTION_V2,
                'source_sha256': file_sha(cmd[1]),
                'plan_sha256': file_sha(cmd[4]),
                'output_sha256': file_sha(cmd[2]),
                'operations_applied': ['solidify_open_sheet'],
                'material_slots_preserved': True, 'uv_layers_preserved': True,
            })
        else:
            raise AssertionError('unknown Blender fake action')

    def test_run_records_operator_and_quality_provenance(self):
        run = self.new_run()
        self.approve(run)
        with patch.object(DFAMAdapter, '_blender', side_effect=self.fake_blender):
            self.cli('resume', 'cases/plate', '--run', run.name, '--until', 'verify')
        m = cli.load(run / 'manifest.json')
        self.assertEqual(m['stages']['verify']['status'], 'done')
        self.assertEqual(cli.load(run / 'plan/manufacturing-plan.json')['schema'], PLAN_V2)
        self.assertTrue(cli.load(run / 'verify/verification.json')['operation_effective'])
        self.assertEqual(m['stages']['package']['status'], 'pending')
        (run / 'plan/manufacturing-plan.json').write_text('{}')
        self.cli('validate', 'cases/plate', '--run', run.name, fail=True)

    def test_bad_source_never_executes_blender_manufacture(self):
        template = cli.load(self.project / 'pipeline.json')
        template['stages']['plan']['operator_policy']['allow_solidify_open_sheet'] = False
        cli.dump(self.project / 'pipeline.json', template)
        run = self.new_run()
        self.approve(run)
        with patch.object(DFAMAdapter, '_blender', side_effect=self.fake_blender):
            self.cli('resume', 'cases/plate', '--run', run.name, '--until', 'plan')
            self.cli('resume', 'cases/plate', '--run', run.name,
                     '--until', 'manufacture', fail=True)
        self.assertFalse((run / 'manufacture/model.glb').exists())


if __name__ == '__main__':
    unittest.main()
