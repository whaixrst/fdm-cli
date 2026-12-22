"""Operator trial sheets use synthetic observations, never manufacturing approvals."""
from copy import deepcopy
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from fdm.core import common as C
from fdm.core.artifact import sha
from fdm.slicing.trial import trial


class Trial(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.run = Path(folder.name)
        self.file = self.run/'estimate.json'
        self.sheet = self.run/'measurements.json'
        self.plan = dict(currency='CNY', filament=dict(price_per_kg=100), parts=[])
        parts = []
        for i in (1, 2):
            name = f'part-{i}'
            self.plan['parts'].append(dict(file=name+'.stl', name=name, selected='+X',
                                           source_sha256='a'*64, sha256='b'*64,
                                           orientations=[dict(up=up, eligible=True) for up in ('+Z', '+X')]))
            baseline = dict(status='sliced', warning='', sha256='a'*64, up='+Z', total_g=10, time_s=60)
            parts.append(dict(name=name, selected='+X', baseline=baseline,
                              candidate=dict(baseline, sha256='b'*64, up='+X', total_g=8, time_s=90)))
        assembly = self.run/'split/assembly.json'
        printed = self.run/'orient/print-plan.json'
        C.dump(assembly, dict(plan=dict(joint=dict(radial_gap=.25, end_gap=.4))))
        C.dump(printed, self.plan)
        self.estimate = dict(schema='fdm.assembly.estimate.v1', run=self.run.name, parts=parts,
                             currency='CNY', price_per_kg=100, estimate_only=True, physical_print_verified=False,
                             assembly_sha256=sha(assembly), print_plan_sha256=sha(printed), slicer_sha256='c'*64,
                             profile_differences={}, presets={name+'.json': dict(sha256='d'*64)
                                                             for name in ['machine','process','filament']})
        C.dump(self.file, self.estimate)
        mock = patch('fdm.slicing.trial.verified_plan', return_value=(self.run, self.plan))
        mock.start()
        self.addCleanup(mock.stop)
        self.args = (self.run.parent, self.run.name, self.file)
        self.draft = trial(*self.args)
        self.data = deepcopy(self.draft)
        self.data.update(operator='test', fit='too_tight',
                         joint=dict(pin_diameter_mm=6.2, hole_diameter_mm=6, pin_length_mm=6, hole_depth_mm=6.3))
        for row, choice in zip(self.data['parts'], ['baseline', 'candidate']):
            row.update(choice=choice, total_g=10, time_s=70)

    def compare(self, data):
        C.dump(self.sheet, data)
        return trial(*self.args, self.sheet)

    def test_mixed_directions_and_signed_clearances(self):
        result = self.compare(self.data)
        self.assertEqual([row['up'] for row in result['parts']], ['+Z', '+X'])
        self.assertEqual(result['totals']['total_g']['delta'], 2)
        self.assertEqual(result['totals']['time_s']['delta'], -10)
        self.assertAlmostEqual(result['totals']['material_cost']['delta'], .2)
        self.assertAlmostEqual(result['clearance']['radial_gap_mm']['measured'], -.1)
        self.assertAlmostEqual(result['clearance']['end_gap_mm']['delta'], -.1)
        self.assertFalse(result['physical_print_verified'])
        self.assertEqual(result['measurements_sha256'], sha(self.sheet))

    def test_invalid_or_incomplete_sheet(self):
        for field, value in [('total_g', None), ('total_g', True), ('time_s', float('nan')),
                             ('time_s', -1), ('choice', 'unknown'), ('name', 'other')]:
            data = deepcopy(self.data)
            data['parts'][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.compare(data)
        for data in (self.draft, dict(self.data, joint=None), dict(self.data, parts=self.data['parts'][:1]),
                     dict(self.data, fit='approved'), dict(self.data, estimate_sha256='stale')):
            with self.assertRaises(ValueError):
                self.compare(data)

    def test_changed_estimate_or_run(self):
        for key in ['run', 'assembly_sha256', 'print_plan_sha256']:
            C.dump(self.file, dict(self.estimate, **{key: 'stale'}))
            with self.assertRaises(ValueError):
                trial(*self.args)
        self.estimate['parts'][0]['candidate']['time_s'] = 80
        C.dump(self.file, self.estimate)
        with self.assertRaises(ValueError):
            self.compare(self.data)
        self.estimate['parts'][1]['baseline']['sha256'] = 'changed'
        C.dump(self.file, self.estimate)
        with self.assertRaises(ValueError):
            trial(*self.args)

    def test_warning_and_no_remaining_slice(self):
        part = self.estimate['parts'][0]
        part['baseline']['warning'] = 'Check support'
        C.dump(self.file, self.estimate)
        self.assertEqual(list(trial(*self.args)['parts'][0]['choices']), ['candidate'])
        part['candidate']['status'] = 'failed'
        C.dump(self.file, self.estimate)
        with self.assertRaisesRegex(ValueError, 'No usable slice'):
            trial(*self.args)
