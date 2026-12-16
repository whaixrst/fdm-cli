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

from fdm import cli
from fdm.core.v3 import stage_order, validate_pipeline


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

    def test_tamper_blocks_release(self):
        r = self.new_run()
        self.approve_source(r)
        self.cmd('resume', 'testing/sample', '--run', r.name, '--until', 'analyze')
        (r / 'analyze/report.json').write_text('{"ok": false}', encoding='utf-8')
        self.cmd('resume', 'testing/sample', '--run', r.name, '--until', 'analyze', fail=True)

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
