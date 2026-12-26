"""Pipeline v3 lifecycle and backward compatibility regression tests."""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from fdm import cli
from fdm.core.artifact import sha
from fdm.core.v3 import stage_order, validate_pipeline
from test_slicing_audit import make_3mf


def fixture_pipeline(passing=True):
    script = ("import pathlib; pathlib.Path('report.json').write_text("
              + repr(json.dumps({'ok': passing, 'triangles': 12})) + ", encoding='utf-8')")
    return {
        'schema': 'fdm.pipeline.v3',
        'route': 'reconstruction',
        'stages': {
            # Deliberately inserted out of dependency order.
            'review': {
                'kind': 'manual', 'depends_on': ['analyze'],
                'inputs': [{'from_stage': 'analyze', 'role': 'analysis-report'}],
                'outputs': [{'path': 'review.md', 'role': 'review-evidence',
                             'format': 'md', 'units': 'unitless'}],
            },
            'analyze': {
                'kind': 'command', 'depends_on': ['generate'],
                'argv': [sys.executable, '-c', script],
                'inputs': [{'from_stage': 'generate', 'role': 'source-model'}],
                'outputs': [{'path': 'report.json', 'role': 'analysis-report',
                             'format': 'json', 'units': 'unitless'}],
                'quality_gates': [
                    {'kind': 'json_equals', 'role': 'analysis-report',
                     'field': 'ok', 'value': True},
                    {'kind': 'min_bytes', 'role': 'analysis-report', 'minimum': 10},
                ],
            },
            'generate': {
                'kind': 'manual', 'depends_on': [],
                'outputs': [{'path': 'source.json', 'role': 'source-model',
                             'format': 'json', 'units': 'unitless'}],
            },
        },
    }


class PipelineV3(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = Path.cwd()
        os.chdir(self.tmp.name)
        self.root = Path.cwd()
        self.cmd('init')
        self.cmd('new', 'sample', '--series', 'testing')
        self.project = self.root / 'projects/testing/sample'
        self.path = self.project / 'pipeline.json'
        self.path.write_text(json.dumps(fixture_pipeline()), encoding='utf-8')

    def tearDown(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def cmd(self, *args, fail=False):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if fail:
                with self.assertRaises(SystemExit) as raised:
                    cli.main(list(args))
                self.assertNotEqual(raised.exception.code, 0)
            else:
                self.assertEqual(cli.main(list(args)), 0, err.getvalue())
        return out.getvalue()

    def new_run(self):
        self.cmd('new-run', 'testing/sample')
        return sorted((self.project / 'runs').iterdir())[-1]

    def approve_source(self, run):
        source = self.root / 'source.json'
        source.write_text('{"name":"source"}', encoding='utf-8')
        self.cmd('run', 'testing/sample', '--run', run.name, '--until', 'generate')
        self.cmd('import', 'testing/sample', '--run', run.name, 'generate', str(source))
        self.cmd('approve', 'testing/sample', '--run', run.name, 'generate',
                 '--by', 'tester', '--note', 'Reviewed source')

    def test_cli_review_text_preserves_evidence_and_approval_note(self):
        run = self.new_run()
        self.approve_source(run)
        self.cmd('resume', 'testing/sample', '--run', run.name)
        args = ('approve', 'testing/sample', '--run', run.name, 'review', '--by', 'tester')
        evidence = run / 'review/review.md'
        self.cmd(*args, '--note', ' ', '--review-text', 'invalid', fail=True)
        self.assertFalse(evidence.exists())
        self.cmd(*args, '--note', 'Reviewed', '--review-text', 'Checked dimensions')
        original = evidence.read_text()
        self.assertIn('Checked dimensions', original)
        self.cmd(*args, '--note', 'Again', '--review-text', 'replacement', fail=True)
        self.assertEqual(evidence.read_text(), original)
        review = cli.load(run / 'manifest.json')['stages']['review']
        self.assertEqual(review['approval']['note'], 'Reviewed')
        self.assertEqual(review['status'], 'approved')
        self.cmd('validate', 'testing/sample', '--run', run.name)

    def test_full_lifecycle_and_provenance(self):
        r = self.new_run()
        m = cli.load(r / 'manifest.json')
        self.assertEqual(m['schema'], 'fdm.run.v2')
        self.assertEqual(list(m['stages']), ['generate', 'analyze', 'review'])
        self.approve_source(r)
        self.cmd('resume', 'testing/sample', '--run', r.name, '--until', 'analyze')
        m = cli.load(r / 'manifest.json')
        artifacts = m['stages']['analyze']['typed_artifacts']
        self.assertEqual(artifacts[0]['role'], 'analysis-report')
        self.assertEqual(artifacts[0]['format'], 'json')
        self.assertEqual(artifacts[0]['units'], 'unitless')
        note = self.root / 'review.md'
        note.write_text('Human reviewed the run', encoding='utf-8')
        self.cmd('import', 'testing/sample', '--run', r.name, 'review', str(note))
        self.cmd('approve', 'testing/sample', '--run', r.name, 'review',
                 '--by', 'tester', '--note', 'Final human review')
        self.cmd('validate', 'testing/sample', '--run', r.name)
        self.cmd('release', 'testing/sample', '--run', r.name, '--version', 'v1.0')
        self.assertTrue((self.project / 'releases/v1.0/analyze/report.json').is_file())
        self.assertTrue((self.project / 'releases/v1.0/review/review.md').is_file())

    def test_harness_pipeline_context(self):
        from fdm.core import harness, dialogue
        from uuid import uuid4
        r = self.new_run()
        self.approve_source(r)
        ident = 'testing/sample'
        plan, request = harness.pipeline_plan(self.root, ident, r.name)
        dialogue.send(self.root, ident, uuid4().hex, plan['context_id'], '暂停并调整')
        with self.assertRaisesRegex(ValueError, 'context changed'):
            harness.dispatch(self.root, ident, request, True)
        with self.assertRaises(ValueError):
            harness.confirm_pipeline(self.root, ident, plan)
        self.assertFalse((r/'analyze/report.json').exists())
        plan = json.loads(self.cmd('harness', ident, '--pipeline-plan', r.name))
        path = self.root / 'pipeline-plan.json'
        cli.dump(path, plan)
        self.cmd('harness', ident, '--confirm-pipeline', str(path))
        self.assertTrue((r/'analyze/report.json').exists())

    def test_dispatch_pipeline_to_gate(self):
        from fdm.core.harness import dispatch
        from fdm.core.run_service import plan_execution
        r = self.new_run()
        self.approve_source(r)
        req = plan_execution(self.root, 'testing/sample', r.name)
        with self.assertRaises(ValueError):
            dispatch(self.root, req.project, req, False)
        with self.assertRaises(ValueError):
            dispatch(self.root, 'testing/other', req, True)
        self.assertFalse((r/'analyze/report.json').exists())
        dispatch(self.root, req.project, req, True)
        self.assertTrue((r/'analyze/report.json').exists())
        with self.assertRaisesRegex(ValueError, 'Run changed'):
            dispatch(self.root, req.project, req, True)

    def test_queued_request_rejects_changed_manifest(self):
        from fdm.core.run_service import plan_execution, run_to_gate
        r = self.new_run()
        self.approve_source(r)
        request = plan_execution(self.root, 'testing/sample', r.name)
        m = cli.load(r/'manifest.json')
        m['updated_at'] = 'changed after scheduling'
        cli.dump(r/'manifest.json', m)
        with self.assertRaisesRegex(ValueError, 'Run changed'):
            run_to_gate(self.root, request)
        self.assertFalse((r/'analyze/report.json').exists())

    def test_retry_decision_and_cli_agree_before_refresh(self):
        from fdm.core.agent_handoff import action_for_run
        from fdm.core.run_service import plan_execution
        r = self.new_run()
        self.approve_source(r)
        m = cli.load(r/'manifest.json')
        m['stages']['analyze'].update(status='failed', submission_uncertain=True)
        cli.dump(r/'manifest.json', m)
        cfg = cli.load(self.path)
        cfg['stages']['analyze']['timeout'] = 123
        cli.dump(self.path, cfg)
        step = action_for_run(r, m, cli.load(r/'pipeline.snapshot.json'))
        self.assertFalse(step['retry_allowed'])
        self.assertEqual(step['action'], 'inspect_ambiguous_submission')
        with self.assertRaisesRegex(ValueError, 'uncertain'):
            plan_execution(self.root, 'testing/sample', r.name, retry=True, confirmed_stopped=True)
        self.cmd('resume', 'testing/sample', '--run', r.name, '--retry', fail=True)
        self.assertEqual(cli.load(r/'manifest.json'), m)
        self.assertFalse((r/'pipeline-history').exists())

    def test_manual_done_without_approval(self):
        from fdm.validators.gate import report
        from fdm.core.v3 import require_dependencies
        r = self.new_run()
        self.approve_source(r)
        m = cli.load(r/'manifest.json')
        record = m['stages']['generate']
        record['status'] = 'done'
        record.pop('approval')
        with self.assertRaisesRegex(ValueError, 'manual approval'):
            require_dependencies(r, m, cli.load(r/'pipeline.snapshot.json'), 'analyze')
        self.assertIn('manual approval', str(report(r, m)['issues']))
        from fdm.core.agent_handoff import action_for_run
        from fdm.core.versions import _inventory
        pipe = cli.load(r/'pipeline.snapshot.json')
        self.assertEqual(action_for_run(r, m, pipe)['action'], 'inspect_invalid_evidence')
        with self.assertRaisesRegex(ValueError, 'manual approval'):
            _inventory(r, m, pipe)

    def test_tamper_blocks_release(self):
        r = self.new_run()
        self.approve_source(r)
        self.cmd('resume', 'testing/sample', '--run', r.name, '--until', 'analyze')
        (r / 'analyze/report.json').write_text('{"ok": false}', encoding='utf-8')
        self.cmd('resume', 'testing/sample', '--run', r.name, '--until', 'analyze', fail=True)

    def bambu_fixture(self):
        template = self.root / 'workflows/pipelines/operators.v3.json'
        pipe = cli.load(template)
        pipe.pop('release_grade', None)
        pipe['stages'] = {k: pipe['stages'][k] for k in ('package', 'slice', 'review')}
        package, sliced, review = (pipe['stages'][k] for k in ('package', 'slice', 'review'))
        package.update(depends_on=[], inputs=[])
        package['outputs'] = [row for row in package['outputs'] if row['role'] != 'package-receipt']
        review.update(depends_on=['slice'], inputs=[{'from_stage': 'slice', 'role': 'sliced-project'}])
        return pipe, sliced

    def test_bambu_stage_rejects_separate_path_or_ambiguous_role(self):
        for edit in (
            lambda c: c.update(input='{workspace}/some-other-model.3mf'),
            lambda c: c.update(output='wrong.3mf'),
            lambda c: c.update(inputs=c['inputs'] * 2),
        ):
            with self.subTest(edit=edit):
                pipe, sliced = self.bambu_fixture()
                edit(sliced)
                cli.dump(self.path, pipe)
                self.cmd('new-run', 'testing/sample', fail=True)

    def test_bambu_stage_uses_typed_input_and_requires_receipt(self):
        pipe, sliced = self.bambu_fixture()
        del sliced['input']
        cli.dump(self.path, pipe)
        cli.dump(self.root / 'config.local.json', {'bambu_studio_exe': 'bambu-studio'})
        r = self.new_run()
        src = self.root / 'model.3mf'
        make_3mf(src)
        with zipfile.ZipFile(src, 'a') as archive:
            archive.writestr('Metadata/project_settings.config', '{}')
            archive.writestr('Metadata/model_settings.config', '<config/>')
        args = ('testing/sample', '--run', r.name)
        self.cmd('import', *args, 'package', str(src))
        self.cmd('approve', *args, 'package', '--by', 'tester', '--note', 'Fixture only')
        with patch('fdm.adapters.bambu.adapter.log_command',
                   side_effect=lambda argv, *_: make_3mf(Path(argv[-2]))) as engine:
            self.cmd('resume', *args, '--until', 'slice')
        self.assertEqual(Path(engine.call_args.args[0][-1]), r / 'package/model.3mf')
        m = cli.load(r / 'manifest.json')
        record = m['stages']['slice']
        self.assertEqual(record['slicer_receipt']['input']['sha256'], sha(src))
        self.assertEqual(record['slicer_receipt']['output']['sha256'], sha(r / 'slice/sliced.3mf'))
        review = self.root / 'review.md'
        review.write_text('Synthetic test-review input', encoding='utf-8')
        self.cmd('import', *args, 'review', str(review))
        self.cmd('approve', *args, 'review', '--by', 'tester', '--note', 'Fixture only')
        self.cmd('validate', *args)
        m = cli.load(r / 'manifest.json')
        receipt = m['stages']['slice'].pop('slicer_receipt')
        cli.dump(r / 'manifest.json', m)
        self.cmd('report', *args)  # Historical runs remain inspectable.
        self.cmd('validate', *args, fail=True)
        receipt['input']['sha256'] = '0' * 64
        m['stages']['slice']['slicer_receipt'] = receipt
        cli.dump(r / 'manifest.json', m)
        self.cmd('validate', *args, fail=True)
        self.cmd('release', *args, '--version', 'v1.0', fail=True)

    def test_bambu_stage_needs_execution_instead_of_manual_override(self):
        pipe, _ = self.bambu_fixture()
        cli.dump(self.path, pipe)
        r = self.new_run()
        src = self.root / 'sliced.3mf'
        make_3mf(src)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as failure:
                cli.main(['import', 'testing/sample', '--run', r.name, 'slice', str(src)])
        self.assertEqual(failure.exception.code, 1)
        self.assertIn('must execute the slicer', err.getvalue())

    def test_transitive_input_tamper_blocks_review(self):
        pipeline = fixture_pipeline()
        pipeline['stages']['review']['inputs'] = [
            {'from_stage': 'generate', 'role': 'source-model'}
        ]
        self.path.write_text(json.dumps(pipeline), encoding='utf-8')
        r = self.new_run()
        self.approve_source(r)
        self.cmd('resume', 'testing/sample', '--run', r.name, '--until', 'analyze')
        # The direct dependency (analyze) is unchanged. Its transitive input
        # (generate) is not; it must not be accepted for downstream review.
        (r / 'generate/source.json').write_text('{"modified": true}', encoding='utf-8')
        note = self.root / 'review.md'
        note.write_text('Reviewed', encoding='utf-8')
        self.cmd('import', 'testing/sample', '--run', r.name, 'review', str(note), fail=True)

    def test_quality_gate_blocks_bad_output(self):
        self.path.write_text(json.dumps(fixture_pipeline(passing=False)), encoding='utf-8')
        r = self.new_run()
        self.approve_source(r)
        self.cmd('resume', 'testing/sample', '--run', r.name, '--until', 'analyze', fail=True)
        m = cli.load(r / 'manifest.json')
        self.assertEqual(m['stages']['analyze']['status'], 'failed')

    def test_graph_rejects_invalid_contracts(self):
        d = fixture_pipeline()
        self.assertEqual(stage_order(d), ['generate', 'analyze', 'review'])
        invalid = copy.deepcopy(d)
        invalid['stages']['generate']['depends_on'] = ['review']
        with self.assertRaisesRegex(ValueError, 'Cycle'):
            validate_pipeline(invalid, 'reconstruction')
        invalid = copy.deepcopy(d)
        invalid['stages']['review']['inputs'][0]['role'] = 'missing'
        with self.assertRaisesRegex(ValueError, 'unknown input role'):
            validate_pipeline(invalid, 'reconstruction')
        invalid = copy.deepcopy(d)
        invalid['stages']['generate']['outputs'][0]['path'] = '../escape.json'
        with self.assertRaisesRegex(ValueError, 'Unsafe artifact path'):
            validate_pipeline(invalid, 'reconstruction')
        invalid = copy.deepcopy(d)
        invalid['stages']['analyze']['quality_gates'][0]['kind'] = 'shell'
        with self.assertRaisesRegex(ValueError, 'unsupported quality gate'):
            validate_pipeline(invalid, 'reconstruction')

    def test_v2_run_still_uses_legacy_stages(self):
        self.path.unlink()
        r = self.new_run()
        m = cli.load(r / 'manifest.json')
        self.assertEqual(m['schema'], 'fdm.run.v1')
        self.assertEqual(len(m['stages']), 8)


if __name__ == '__main__':
    unittest.main()
