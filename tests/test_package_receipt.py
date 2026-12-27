"""Synthetic metadata fixtures check orchestration, not real printing or approval."""
import contextlib
import io
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from fdm import cli
from fdm.core import common as C
from fdm.core.artifact import entries, sha
from fdm.core.v3 import check_outputs
from fdm.validators.gate import report
from test_geometry_operators import glb_fixture
from test_slicing_audit import make_3mf
import test_pipeline_v3


def package_3mf(path, *, color='#C45A4B'):
    model = ('<model unit="millimeter"><metadata name="Application">BambuStudio-02.09.02.62</metadata>'
             '<resources><object id="1"><mesh><vertices><vertex x="0" y="0" z="0"/>'
             '<vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/></vertices>'
             '<triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object></resources>'
             '<build><item objectid="1"/></build></model>')
    layout = ('<config><object id="1"><metadata key="name" value="Test"/>'
              '<metadata key="extruder" value="1"/><part id="1" subtype="normal_part"/></object>'
              '<plate><metadata key="plater_id" value="1"/><model_instance>'
              '<metadata key="object_id" value="1"/></model_instance></plate></config>')
    profile = {'printer_model': 'Bambu Lab Fixture', 'printer_settings_id': 'Fixture 0.4',
               'print_settings_id': 'Fixture 0.2', 'nozzle_diameter': ['0.4'], 'filament_type': ['PLA'],
               'filament_colour': [color], 'filament_settings_id': ['Fixture PLA']}
    with ZipFile(path, 'w') as file:
        file.writestr('[Content_Types].xml', '<Types/>')
        file.writestr('3D/3dmodel.model', model)
        file.writestr('Metadata/model_settings.config', layout)
        file.writestr('Metadata/project_settings.config', json.dumps(profile))


class PackageReceipt(TestCase):
    def setUp(self):
        self.fixture = test_pipeline_v3.PipelineV3('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        C.dump(self.fixture.path, C.load(self.fixture.root/'workflows/pipelines/operators.v3.json'))
        C.dump(self.fixture.root/'config.local.json', {'bambu_studio_exe': 'not-a-real-slicer'})
        self.run = self.fixture.new_run()
        self.flags = ('testing/sample', '--run', self.run.name)
        self.pipe = C.load(self.run/'pipeline.snapshot.json')
        manifest = C.load(self.run/'manifest.json')
        for stage in ('generate', 'analyze', 'plan', 'manufacture', 'verify'):
            for spec in self.pipe['stages'][stage]['outputs']:
                path = self.run/stage/spec['path']
                if path.suffix == '.glb':
                    path.write_bytes(glb_fixture())
                else:
                    C.dump(path, {})
        model_hash = sha(self.run/'manufacture/model.glb')
        C.dump(self.run/'verify/verification.json', {'ready_for_parts': True, 'manufactured_sha256': model_hash})
        part = self.run/'parts/parts/part-001.glb'
        part.parent.mkdir()
        part.write_bytes(glb_fixture('x'))
        C.dump(self.run/'parts/parts.json', {'schema': 'fdm.parts.v1', 'source_sha256': model_hash,
                 'parts': [{'id': 'part-001', 'object': 'Test', 'path': 'parts/part-001.glb',
                            'sha256': sha(part), 'bytes': part.stat().st_size,
                            'materials': [{'name': 'Test_Color', 'filament_id': 'pla-red'}],
                            'assembly': {'status': 'requires_review'}}],
                 'material_map': {'Test_Color': 'pla-red'},
                 'filaments': {'pla-red': {'material': 'PLA', 'color_hex': '#C45A4B'}},
                 'all_materials_mapped': True})
        for stage in ('generate', 'analyze', 'plan', 'manufacture', 'verify', 'parts'):
            record = manifest['stages'][stage]
            record.update(status='done', artifacts=entries(self.run, stage),
                          typed_artifacts=check_outputs(self.run, stage, self.pipe['stages'][stage]))
        manifest['stages']['generate'].update(status='approved', manual_override=False,
            approval={'by': 'test fixture', 'note': 'Software test, not real user review'})
        C.dump(self.run/'manifest.json', manifest)
        self.project_file = self.fixture.root/'model.3mf'
        self.receipt_file = self.fixture.root/'package-receipt.json'
        package_3mf(self.project_file)

    def draft(self):
        output = self.fixture.cmd('package-receipt', *self.flags, str(self.project_file))
        result = json.loads(output)
        self.assertIsNone(result['receipt']['assembly_review'])
        self.assertIsNone(result['receipt']['parts'][0]['object_id'])
        receipt = result['receipt']
        receipt['parts'][0].update(result['project_objects'][0])
        receipt['assembly_review'] = 'Software test fixture: simulated human comparison only'
        return receipt

    def approve_package(self, receipt, *, fail=False):
        C.dump(self.receipt_file, receipt)
        self.fixture.cmd('import', *self.flags, 'package', str(self.project_file), str(self.receipt_file))
        self.fixture.cmd('approve', *self.flags, 'package', '--by', 'test fixture', '--note', 'Software test only', fail=fail)

    def test_glb_assembly_receipt_flows_to_graded_release_and_offline_verify(self):
        self.approve_package(self.draft())
        def fake_engine(argv, *_):
            make_3mf(Path(argv[-2]))
        with patch('fdm.adapters.bambu.adapter.log_command', side_effect=fake_engine):
            self.fixture.cmd('resume', *self.flags, '--until', 'slice-audit')
        review = self.fixture.root/'review.md'
        review.write_text('Synthetic fixture: check orchestration only', encoding='utf8')
        self.fixture.cmd('import', *self.flags, 'review', str(review))
        self.fixture.cmd('approve', *self.flags, 'review', '--by', 'test fixture', '--note', 'Software test only')
        result = json.loads(self.fixture.cmd('validate', *self.flags))
        self.assertEqual(result['validation_grade'], 'manufacturing_evidence')
        self.assertFalse(result['physical_print_verified'])
        proof = result['checks']['package_handoffs']['package']
        self.assertEqual(proof['checks']['glb_mesh_equivalence'], 'human_review_only')
        self.fixture.cmd('release', *self.flags, '--version', 'v1.0', '--include-evidence')
        dest = self.fixture.project/'releases/v1.0'
        self.assertEqual(json.loads(self.fixture.cmd('verify-release', str(dest)))['validation_grade'], 'manufacturing_evidence')
        saved = C.load(dest/'manifest.json')
        binding = saved['stages']['review']['approval']['delivery_binding']
        self.assertEqual(binding, result['checks']['delivery_binding'])
        self.assertIn('manufacture', binding['artifacts'])
        self.assertIn('package', binding['artifacts'])
        self.assertTrue(binding['executions'])
        binding['run'] = 'wrong'
        C.dump(dest/'manifest.json', saved)
        self.assertFalse(report(dest, saved)['ok'])
        self.fixture.cmd('verify-release', str(dest), fail=True)
        binding['run'] = saved['id']
        C.dump(dest/'manifest.json', saved)
        original = C.load(dest/'release.json')
        C.dump(dest/'release.json', {**original, 'physical_print_verified': True})
        self.fixture.cmd('verify-release', str(dest), fail=True)

    def test_final_review_rechecks_manufacturing_chain_before_save(self):
        self.approve_package(self.draft())
        def fake_engine(argv, *_):
            make_3mf(Path(argv[-2]))
        with patch('fdm.adapters.bambu.adapter.log_command', side_effect=fake_engine):
            self.fixture.cmd('resume', *self.flags, '--until', 'slice-audit')
        review = self.fixture.root/'review.md'
        review.write_text('Synthetic fixture only')
        self.fixture.cmd('import', *self.flags, 'review', str(review))
        path = self.run/'manifest.json'
        manifest = C.load(path)
        stage = next(r for r in manifest['stages'].values() if r.get('slicer_receipt'))
        stage['slicer_receipt']['input']['sha256'] = '0'*64
        C.dump(path, manifest)
        before = sha(path)
        self.fixture.cmd('approve', *self.flags, 'review', '--by', 'fixture', '--note', 'test only', fail=True)
        self.assertEqual(sha(path), before)
        self.assertEqual(C.load(path)['stages']['review']['status'], 'awaiting_review')

    def test_changed_project_rejected_before_approval(self):
        receipt = self.draft()
        package_3mf(self.project_file, color='#000000')
        self.approve_package(receipt, fail=True)
        status = C.load(self.run/'manifest.json')['stages']['package']['status']
        self.assertEqual(status, 'awaiting_review')

    def test_wrong_configured_color_rejected_for_matching_file_digest(self):
        package_3mf(self.project_file, color='#000000')
        self.approve_package(self.draft(), fail=True)

    def test_wrong_slot_rejected(self):
        receipt = self.draft()
        receipt['parts'][0]['slot'] = 2
        C.dump(self.receipt_file, receipt)
        self.fixture.cmd('import', *self.flags, 'package', str(self.project_file), str(self.receipt_file))
        self.fixture.cmd('approve', *self.flags, 'package', '--by', 'fixture', '--note', 'fixture', fail=True)
        result = report(self.run, C.load(self.run/'manifest.json'))
        self.assertFalse(result['ok'])

    def test_mismatched_receipt_fails_with_confirmation_reason(self):
        receipt = self.draft()
        receipt['parts'][0]['build_transform'][0] = 2
        C.dump(self.receipt_file, receipt)
        self.fixture.cmd('import', *self.flags, 'package', str(self.project_file), str(self.receipt_file))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit):
                cli.main(['approve', *self.flags, 'package', '--by', 'test fixture', '--note', 'Software test only'])
        self.assertIn('object, plate, transform or slot differs', err.getvalue())
