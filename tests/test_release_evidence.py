"""Integration regression: valid human approval must not launder stale slice evidence."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

from fdm.core import common as C
from fdm.core.artifact import entries, sha
from fdm.core.v3 import check_outputs, validate_pipeline
from fdm.validators.gate import report
from fdm.core.release import release, compare
from fdm import cli
from fdm.core.execution import import_artifacts
from fdm.core.agent_handoff import next_action
from fdm.slicing.audit import audit_3mf


def _glb():
    raw = json.dumps({'asset': {'version': '2.0'},
                      'meshes': [{'primitives': []}],
                      'extras': {'pad': 'x' * 250}}).encode()
    raw += b' ' * (-len(raw) % 4)
    return struct.pack('<4sII', b'glTF', 2, len(raw) + 20) + (
        struct.pack('<I4s', len(raw), b'JSON') + raw)


def _sliced(path, first=0.3):
    gcode = ('G90\nM82\nG1 Z0.2\nG1 X1 Y1 E' + str(first) +
             '\nG1 Z0.4\nG01 X2 Y1 E' + str(first + 0.2) + '\n')
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('[Content_Types].xml', '<Types/>')
        archive.writestr('3D/3dmodel.model',
                         '<model><resources><object id="1"><mesh><vertices>'
                         '<vertex x="0" y="0" z="0"/>'
                         '<vertex x="1" y="0" z="0"/>'
                         '<vertex x="0" y="1" z="0"/>'
                         '</vertices><triangles><triangle v1="0" v2="1" v3="2"/>'
                         '</triangles></mesh></object></resources>'
                         '<build><item objectid="1"/></build></model>')
        archive.writestr('Metadata/plate_1.gcode', gcode)


def _pipeline():
    data = {
        'schema': 'fdm.pipeline.v3',
        'route': 'reconstruction',
        'stages': {
            'parts': {
                'kind': 'manual', 'depends_on': [],
                'outputs': [{'path': 'parts.json', 'role': 'parts-manifest',
                             'format': 'json', 'units': 'unitless'}],
            },
            'slice': {
                'kind': 'manual', 'depends_on': ['parts'],
                'outputs': [{'path': 'sliced.3mf', 'role': 'sliced-project',
                             'format': '3mf', 'units': 'mm'}],
            },
            'slice-audit': {
                'kind': 'slice-audit', 'depends_on': ['slice', 'parts'],
                'inputs': [{'from_stage': 'slice', 'role': 'sliced-project'},
                           {'from_stage': 'parts', 'role': 'parts-manifest'}],
                'outputs': [{'path': 'slice-validation.json',
                             'role': 'slice-report', 'format': 'json', 'units': 'unitless'}],
                'max_tool': 7, 'min_layer_count': 2,
                'quality_gates': [{'kind': 'json_equals', 'role': 'slice-report',
                                   'field': 'basic_toolpath_ok', 'value': True}],
            },
            'review': {
                'kind': 'manual', 'depends_on': ['slice-audit'],
                'inputs': [{'from_stage': 'slice-audit', 'role': 'slice-report'}],
                'outputs': [{'path': 'review.md', 'role': 'review-evidence',
                             'format': 'md', 'units': 'unitless'}],
            },
        },
    }
    return validate_pipeline(data, 'reconstruction')


class ReleaseEvidence(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.workspace = Path(self.t.name)
        self.p = self.workspace / 'projects/checks/test'
        self.r = self.p / 'runs/one'
        for stage in ('parts', 'slice', 'slice-audit', 'review'):
            (self.r / stage).mkdir(parents=True, exist_ok=True)
        (self.p / 'releases').mkdir()
        part = self.r / 'parts/parts/part-001.glb'
        part.parent.mkdir()
        part.write_bytes(_glb())
        manifest = {
            'schema': 'fdm.parts.v1', 'source_sha256': 'a' * 64,
            'parts': [{'id': 'part-001', 'object': 'Sheet',
                       'path': 'parts/part-001.glb', 'sha256': sha(part),
                       'bytes': part.stat().st_size,
                       'materials': [{'name': 'Test_Color', 'filament_id': 'pla-red'}],
                       'assembly': {'status': 'requires_review',
                                    'connectors': 'not_generated'}}],
            'material_map': {'Test_Color': 'pla-red'},
            'filaments': {'pla-red': {'material': 'PLA', 'color_hex': '#C45A4B'}},
            'all_materials_mapped': True,
        }
        C.dump(self.r / 'parts/parts.json', manifest)
        _sliced(self.r / 'slice/sliced.3mf')
        audit = audit_3mf(self.r / 'slice/sliced.3mf',
                          sha(self.r / 'parts/parts.json'),
                          max_tool=7, min_layer_count=2)
        self.assertTrue(audit['basic_toolpath_ok'])
        audit['material_mapping_verified_from_toolpath'] = False
        C.dump(self.r / 'slice-audit/slice-validation.json', audit)
        (self.r / 'review/review.md').write_text('Reviewed this particular sliced print.', encoding='utf-8')
        self.pipe = _pipeline()
        C.dump(self.r / 'pipeline.snapshot.json', self.pipe)
        C.dump(self.r / 'design.snapshot.json', {'id': 'checks/test'})
        self.m = {
            'schema': 'fdm.run.v2', 'id': 'one', 'project': 'checks/test',
            'status': 'completed',
            'pipeline_sha256': sha(self.r / 'pipeline.snapshot.json'),
            'design_sha256': sha(self.r / 'design.snapshot.json'),
            'stages': {},
        }
        for stage in self.pipe['stages']:
            status = 'done' if stage == 'slice-audit' else 'approved'
            rec = {'status': status, 'artifacts': entries(self.r, stage),
                   'typed_artifacts': check_outputs(self.r, stage,
                                                    self.pipe['stages'][stage])}
            if status == 'approved':
                rec.update(manual_override=False,
                           approval={'by': 'reviewer', 'note': 'looked at source'})
            self.m['stages'][stage] = rec
        C.dump(self.r / 'manifest.json', self.m)

    def tearDown(self):
        self.t.cleanup()

    def _release(self, include_evidence=False):
        args = SimpleNamespace(version='v1.0', include_evidence=include_evidence)
        with patch('fdm.core.release.C.workspace', return_value=self.workspace), \
                patch('fdm.core.release.get',
                      return_value=(self.workspace, self.p, self.r, self.m, self.pipe)):
            release(args)
        return self.p / 'releases/v1.0'

    def test_current_valid_slice_can_release_after_human_review(self):
        result = report(self.r, self.m)
        self.assertTrue(result['ok'])
        self.assertEqual(result['validation_grade'], 'structural_archive')
        self.assertFalse(result['physical_print_verified'])
        destination = self._release()
        self.assertEqual(C.load(destination/'release.json')['validation_grade'], 'structural_archive')
        self.assertTrue((self.p / 'releases/v1.0/slice/sliced.3mf').is_file())

    def _add_frozen_inputs(self):
        reference = 'inputs/original/front.png'
        path = self.r / reference
        path.parent.mkdir(parents=True)
        path.write_bytes(b'private reference fixture')
        workflow = 'workflow-sources/generate.json'
        C.dump(self.r / workflow, {'10': {'class_type': 'Fixture', 'inputs': {}}})
        digest = sha(self.r / workflow)
        # Simulate a source run with an extra complete registered Comfy stage.
        c = {'kind': 'comfy', 'depends_on': [], 'workflow': '{run}/' + workflow,
             'workflow_sha256': digest,
             'outputs': [{'path': 'source.glb', 'role': 'source-mesh', 'format': 'glb', 'units': 'unitless'}]}
        self.pipe['stages']['generate'] = c
        self.pipe['stages']['parts']['depends_on'] = ['generate']
        (self.r / 'generate').mkdir()
        (self.r / 'generate/source.glb').write_bytes(_glb())
        self.m['stages']['generate'] = {'status': 'done', 'artifacts': entries(self.r, 'generate'),
                                       'typed_artifacts': check_outputs(self.r, 'generate', c)}
        C.dump(self.r / 'pipeline.snapshot.json', self.pipe)
        self.m['pipeline_sha256'] = sha(self.r / 'pipeline.snapshot.json')
        self.m['inputs'] = [{'path': reference, 'sha256': sha(path)}]
        C.dump(self.r / 'manifest.json', self.m)
        return reference, workflow

    def test_delivery_release_declares_omitted_inputs(self):
        reference, workflow = self._add_frozen_inputs()
        dest = self._release()
        metadata = C.load(dest / 'release.json')
        self.assertEqual(metadata['mode'], 'delivery')
        self.assertFalse(metadata['independently_verifiable'])
        self.assertEqual({item['path'] for item in metadata['omitted_evidence']}, {reference, workflow})
        self.assertFalse((dest / reference).exists())
        self.assertFalse((dest / workflow).exists())
        self.assertFalse((self.r / 'release.json').exists())
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(SystemExit):
                cli.main(['verify-release', str(dest)])
        self.assertIn('Not a complete evidence release', stderr.getvalue())

    def test_evidence_release_verifies_without_original_run_and_detects_changes(self):
        reference, workflow = self._add_frozen_inputs()
        dest = self._release(include_evidence=True)
        exported = self.workspace / 'standalone'
        shutil.move(dest, exported)
        shutil.rmtree(self.r)
        for name in (reference, workflow):
            self.assertTrue((exported / name).is_file())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(['verify-release', str(exported)]), 0)
        for relative in (workflow, reference, 'slice/sliced.3mf'):
            with self.subTest(file=relative):
                file = exported / relative
                original = file.read_bytes()
                file.write_bytes(b'{}')
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as failure:
                        cli.main(['verify-release', str(exported)])
                self.assertEqual(failure.exception.code, 1)
                file.write_bytes(original)

    def test_release_rejects_changed_frozen_workflow(self):
        _, workflow = self._add_frozen_inputs()
        (self.r / workflow).write_text('{}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self._release(include_evidence=True)
        self.assertEqual(list((self.p / 'releases').iterdir()), [])

    def test_frozen_workflow_failure_agrees_across_cli_commands(self):
        _, workflow = self._add_frozen_inputs()
        C.dump(self.workspace/'workspace.json', {'schema': 'fdm.workspace.v1'})
        C.dump(self.p/'design.json', {'id': 'checks/test', 'route': 'reconstruction'})
        self.m['route'] = 'reconstruction'
        C.dump(self.r/'manifest.json', self.m)
        (self.r/workflow).unlink()
        previous = Path.cwd()
        try:
            os.chdir(self.workspace)
            flags = ['checks/test', '--run', 'one']
            expected = 'Release evidence missing or changed: ' + workflow
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    cli.main(['validate', *flags])
            self.assertIn(expected, json.loads(out.getvalue())['issues'])
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(['next', *flags]), 0)
            action = json.loads(out.getvalue())
            self.assertEqual(action['action'], 'inspect_invalid_evidence')
            self.assertIn(expected, action['reason'])
            with contextlib.redirect_stderr(io.StringIO()) as err:
                with self.assertRaises(SystemExit):
                    cli.main(['release', *flags, '--version', 'v1.0'])
            self.assertIn(expected, err.getvalue())
        finally:
            os.chdir(previous)

    def test_archive_cannot_be_upgraded_without_full_pipeline(self):
        self.pipe['release_grade'] = 'manufacturing_evidence'
        with self.assertRaisesRegex(ValueError, 'Manufacturing evidence requires'):
            validate_pipeline(self.pipe, 'reconstruction')
        C.dump(self.r/'pipeline.snapshot.json', self.pipe)
        self.m['pipeline_sha256'] = sha(self.r/'pipeline.snapshot.json')
        self.assertFalse(report(self.r, self.m)['ok'])

    def test_recommended_template_cannot_claim_manufacturing_without_audit(self):
        from fdm.core.templates import template_json
        pipe = template_json('workspace', 'workflows/pipelines/operators.v3.json')
        del pipe['stages']['slice-audit']
        review = pipe['stages']['review']
        review['depends_on'] = ['slice']
        review['inputs'] = [item for item in review['inputs'] if item['from_stage'] != 'slice-audit']
        with self.assertRaisesRegex(ValueError, 'Manufacturing evidence requires'):
            validate_pipeline(pipe, 'reconstruction')

    def test_pre_grade_evidence_release_can_still_be_verified_as_archive(self):
        dest = self._release(include_evidence=True)
        release_json, validation_json = (dest/name for name in ('release.json', 'validation.json'))
        for path in (release_json, validation_json):
            data = C.load(path)
            data.pop('validation_grade')
            data.pop('physical_print_verified')
            if path == validation_json:
                data['limits'] = 'Prior version display text'
            C.dump(path, data)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(['verify-release', str(dest)]), 0)
        self.assertEqual(json.loads(out.getvalue())['validation_grade'], 'structural_archive')

    def test_old_audit_cannot_certify_new_sliced_3mf(self):
        # A genuine new sliced file is approved with fresh SHA/bytes; the audit
        # report from the old slice is unmodified. Legacy validation missed this.
        _sliced(self.r / 'slice/sliced.3mf', first=0.8)
        rec = self.m['stages']['slice']
        rec['artifacts'] = entries(self.r, 'slice')
        rec['typed_artifacts'] = check_outputs(self.r, 'slice',
                                               self.pipe['stages']['slice'])
        self.assertNotEqual(C.load(self.r / 'slice-audit/slice-validation.json')
                            ['sliced_sha256'], sha(self.r / 'slice/sliced.3mf'))
        outcome = report(self.r, self.m)
        self.assertFalse(outcome['ok'])
        self.assertTrue(any('stale or substituted audit' in issue
                            for issue in outcome['issues']), outcome['issues'])
        with self.assertRaisesRegex(ValueError, 'Release blocked'):
            self._release()
        self.assertFalse((self.p / 'releases/v1.0').exists())
        with patch('fdm.core.agent_handoff.get',
                   return_value=(self.workspace, self.p, self.r, self.m, self.pipe)):
            guidance = next_action(SimpleNamespace())
        self.assertEqual(guidance['action'], 'inspect_invalid_evidence')

    def test_audit_policy_and_manual_substitution_are_not_trusted(self):
        self.pipe['stages']['slice-audit']['min_layer_count'] = 3
        # The validator loads the pinned pipeline *from disk*, not this
        # in-memory dict. Simulate a new policy snapshot with stale evidence.
        C.dump(self.r / 'pipeline.snapshot.json', self.pipe)
        self.m['pipeline_sha256'] = sha(self.r/'pipeline.snapshot.json')
        outcome = report(self.r, self.m)
        self.assertFalse(outcome['ok'])
        self.assertTrue(any('Slice audit provenance:' in x for x in outcome['issues']))
        self.pipe['stages']['slice-audit']['min_layer_count'] = 2
        C.dump(self.r / 'pipeline.snapshot.json', self.pipe)
        self.m['pipeline_sha256'] = sha(self.r/'pipeline.snapshot.json')
        self.m['stages']['slice-audit']['status'] = 'approved'
        self.m['stages']['slice-audit']['manual_override'] = True
        outcome = report(self.r, self.m)
        self.assertFalse(outcome['ok'])

    def test_cli_refuses_manually_imported_slice_audit(self):
        args = SimpleNamespace(project='checks/test', run='one',
                               stage='slice-audit',
                               files=[str(self.r / 'slice-audit/slice-validation.json')])
        with patch('fdm.core.execution.C.workspace', return_value=self.workspace), \
                patch('fdm.core.execution.get',
                      return_value=(self.workspace, self.p, self.r, self.m, self.pipe)):
            with self.assertRaisesRegex(ValueError, 'cannot be imported manually'):
                import_artifacts(args)

    def test_compare_supports_non_legacy_stage_ids(self):
        other = dict(self.m)
        other['id'] = 'two'
        other['stages'] = dict(self.m['stages'])
        other['stages'].pop('slice-audit')
        results = [(self.workspace, self.p, self.r, self.m, self.pipe),
                   (self.workspace, self.p, self.r, other, self.pipe)]
        output = io.StringIO()
        with patch('fdm.core.release.C.workspace', return_value=self.workspace), \
                patch('fdm.core.release.get', side_effect=results), \
                contextlib.redirect_stdout(output):
            compare(SimpleNamespace(project='checks/test', run='one', other='two'))
        record = json.loads(output.getvalue())
        self.assertEqual(record['stages']['slice-audit']['right_status'], 'not_present')


if __name__ == '__main__':
    unittest.main()
