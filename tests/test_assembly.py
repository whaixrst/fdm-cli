"""Synthetic parts only. No printer connection or production approval."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4
from unittest.mock import patch

from fdm import cli
from fdm.adapters.assembly import verify_assembly
from fdm.core import common as C
from fdm.core.artifact import sha
from fdm.core.assembly import inspect
from fdm.core.project import create_run
from fdm.core.templates import template_json
from fdm.parts.assembly import assemble, components, verify_fit
from fdm.parts.orientation import rank
from fdm.slicing.estimate import metrics, totals


class Estimates(unittest.TestCase):
    def test_ineligible_or_failed_baseline_keeps_candidate(self):
        from fdm.slicing.estimate import compare_part
        result = dict(time_s=90, total_g=10, warning=None, material_cost=1, support_time_s=None)
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            for stage in ('split', 'orient'):
                (run/stage).mkdir()
                (run/stage/'a.stl').write_bytes(b'fixture')
            digest = sha(run/'split/a.stl')
            baseline = dict(up='+Z', eligible=False, fits=False)
            row = dict(name='a', selected='+X', file='a.stl', sha256=digest, source_sha256=digest,
                       orientations=[baseline, dict(up='+X', eligible=True, fits=True)])
            with patch('fdm.slicing.estimate.slice_one', return_value=result) as slicer:
                part = compare_part(run, row, 'fixture', {}, 100)
                self.assertEqual(slicer.call_count, 1)
                self.assertEqual(part['baseline']['status'], 'ineligible')
            baseline.update(eligible=True, fits=True)
            with patch('fdm.slicing.estimate.slice_one', side_effect=[ValueError('failed'), result]):
                part = compare_part(run, row, 'fixture', {}, 100)
                self.assertEqual(part['baseline']['status'], 'failed')
            self.assertIsNone(part['faster_up'])
            self.assertIsNone(part['lower_mass_up'])
            self.assertIsNone(totals([part])['baseline']['total_g'])
            self.assertEqual(totals([part])['candidate']['total_g'], 10)
            (run/'split/a.stl').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'digest'):
                compare_part(run, row, 'fixture', {}, 100)

    def test_slice_profile_differences(self):
        from fdm.slicing.estimate import profile_differences
        plan = dict(printer=dict(bed_mm=[200]*3, nozzle_mm=.4),
                    filament=dict(material='PLA', density_g_cm3=1.24))
        presets = {'machine.json': dict(nozzle_diameter=['0.4'], printable_height='256',
                                        printable_area=['0x0', '256x0', '256x256', '0x256']),
                   'filament.json': dict(filament_type=['PLA'], filament_density=['1.26'])}
        self.assertEqual(set(profile_differences(plan, presets)), {'bed_mm', 'density_g_cm3'})

    def test_missing_mass_is_unknown(self):
        plate = dict(objects=[{}], filaments=[dict(total_used_g=0)], total_predication=50)
        data = dict(return_code=0, sliced_plates=[plate])
        unknown = metrics(data, 100)
        self.assertIsNone(unknown['material_cost'])
        plate.update(filaments=[dict(total_used_g=12)], feature_type_times={'Support': 5, 'Support interface': 2})
        self.assertEqual(metrics(data, 100)['support_time_s'], 7)
        self.assertAlmostEqual(metrics(data, 100)['material_cost'], 1.2)
        result = totals([dict(baseline=unknown, candidate=metrics(data, 100))]*2)
        self.assertEqual(result['candidate']['total_g'], 24)
        self.assertIsNone(result['baseline']['total_g'])
        with self.assertRaises(ValueError):
            metrics(dict(data, return_code=1), 100)


@unittest.skipUnless(all(importlib.util.find_spec(x) for x in ('manifold3d', 'trimesh')), 'Needs assembly extras')
class Assembly(unittest.TestCase):
    def setUp(self):
        import trimesh as tm
        self.tm = tm
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.root = Path.cwd()
        self.source = Path('source.glb')
        tm.creation.box().export(self.source)
        self.joint = dict(x=0, y=0, radius=3, length=6, radial_gap=.25, end_gap=.4, wall=1.6)

    def cmd(self, *args):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(cli.main(list(args)), 0)
        return stream.getvalue()

    def test_independent_archive(self):
        self.cmd('init')
        self.cmd('new', 'fixture')
        ident = 'misc/fixture'
        project = self.root/'projects'/ident
        C.dump(project/'pipeline.json', template_json('workspace', 'workflows/pipelines/operators.v3.json'))
        parent = create_run(self.root, ident)
        args = (ident, '--run', parent.name)
        self.cmd('import', *args, 'generate', str(self.source))
        with self.assertRaises(ValueError):
            inspect(project, parent.name, 'generate', 80)
        self.cmd('approve', *args, 'generate', '--by', 'fixture', '--note', 'test')
        before = sha(parent/'manifest.json')
        plan = json.loads(self.cmd('assembly', *args, '--size-mm', '80'))['plan']
        plan.update(joint=self.joint)
        base = dict(run=parent.name, stage='generate', plan=plan)
        with self.assertRaises(ValueError):
            create_run(self.root, ident, assembly_base=dict(base, plan=dict(plan, source_sha256='stale')))
        C.dump(Path('plan.json'), plan)
        token = uuid4().hex
        result = self.cmd('assembly', *args, '--plan', 'plan.json', '--create', '--request-id', token)
        run = project/'runs'/json.loads(result)['run_id']
        self.assertEqual(run, create_run(self.root, ident, assembly_base=base, request_id=token))
        args = (ident, '--run', run.name)
        C.dump(self.root/'profiles/printers/assembly-example.json', {})
        self.cmd('run', *args)
        self.assertEqual(sha(parent/'manifest.json'), before)
        fit = verify_assembly(run)
        self.assertAlmostEqual(fit['joint']['measured_end_gap_mm'], .4, places=4)
        self.assertGreater(fit['joint']['min_radial_gap_bound_mm'], .24)
        printed = C.load(run/'orient/print-plan.json')
        self.assertEqual([len(p['orientations']) for p in printed['parts']], [6, 6])
        with self.assertRaises(ValueError):
            rank(self.tm.creation.box([20]*3), dict(printed['printer'], bed_mm=[10]*3), printed['filament'])
        Path('review.md').write_text('Fixture assembly checked')
        self.cmd('import', *args, 'review', 'review.md')
        self.cmd('approve', *args, 'review', '--by', 'fixture', '--note', 'test')
        self.cmd('resume', *args)
        self.cmd('validate', *args)
        self.cmd('release', *args, '--version', 'v1.0', '--include-evidence')
        release = project/'releases/v1.0'
        self.cmd('verify-release', str(release))
        self.assertEqual(C.load(release/'validation.json')['validation_grade'], 'structural_archive')
        (run/'orient/part-01.stl').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            verify_assembly(run)

    def test_shells_and_guard(self):
        plan = dict(mode='plane', names=['base', 'cap'], size_mm=80, height_mm=40,
                    source_sha256=sha(self.source), printer='test', filament='test', joint=dict(self.joint, x=39))
        with self.assertRaisesRegex(ValueError, '安全范围'):
            assemble(self.source, self.root, plan)
        a = self.tm.creation.box()
        with self.assertRaisesRegex(ValueError, '干涉'):
            verify_fit([a, a.copy()], {})
        b = a.copy().apply_translation([2, 0, 0])
        scene = self.tm.Scene()
        scene.add_geometry(b, node_name='cap')
        scene.add_geometry(a, node_name='base')
        scene.export(str(self.source))
        shells = components(self.source, 90)
        self.assertEqual([m.metadata['nodes'] for m in shells], [['base'], ['cap']])
        self.assertLess(shells[0].centroid[0], shells[1].centroid[0])
        del plan['height_mm'], plan['joint']
        plan.update(mode='shells', source_sha256=sha(self.source))
        assemble(self.source, self.root, plan)
        self.assertEqual(C.load(self.root/'assembly.json')['parts'][1]['name'], 'cap')
