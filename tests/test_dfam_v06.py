"""DFAM v0.6 contract, provenance, failure behavior and CLI integration.

Blender calls are replaced with a small deterministic fixture here. They are
not evidence that the real Blender or a P3C printer was exercised.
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
from unittest.mock import patch

from fdm import cli
from fdm.adapters.dfam import DFAMAdapter
from fdm.dfam.contracts import (ANALYSIS, EXECUTION, PLAN, VERIFICATION, assess,
                                check_policy, file_sha, make_plan, validate_plan)


def sample_glb():
    doc = json.dumps({'asset': {'version': '2.0'}, 'meshes': [{'primitives': []}], 'extras': {'fixture': 'x' * 200}}).encode()
    doc += b' ' * ((-len(doc)) % 4)
    return (struct.pack('<4sII', b'glTF', 2, len(doc) + 20)
            + struct.pack('<I4s', len(doc), b'JSON') + doc)


def fixture_scan(source, *, components=1, non_manifold_edges=0):
    return {
        'schema': ANALYSIS, 'source_sha256': file_sha(source),
        'summary': {'objects': 1, 'vertices': 8, 'faces': 12,
                    'components': components,
                    'non_manifold_edges': non_manifold_edges,
                    'boundary_edges': non_manifold_edges,
                    'degenerate_faces': 0},
        'objects': [{'object': 'Cube'}]
    }


class ContractTests(unittest.TestCase):
    def test_safe_plan_and_invalid_topology(self):
        policy = check_policy(None)
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'src.glb'
            source.write_bytes(sample_glb())
            digest = file_sha(source)
            report = fixture_scan(source)
            plan = make_plan(report, digest, '0' * 64, policy)
            self.assertEqual(plan['decision'], 'automatic_conservative')
            self.assertEqual(plan['operations'], ['remove_loose', 'recalculate_normals'])
            validate_plan(plan, digest)
            bad = fixture_scan(source, components=3, non_manifold_edges=10)
            blockers = assess(bad, policy)
            self.assertIn('too_many_components', blockers)
            self.assertIn('non_manifold_edges', blockers)
            self.assertEqual(make_plan(bad, digest, '0' * 64, policy)['decision'],
                             'manual_required')
            with self.assertRaisesRegex(ValueError, 'source hash'):
                make_plan(report, 'f' * 64, '0' * 64, policy)
            with self.assertRaisesRegex(ValueError, 'stale'):
                validate_plan(plan, 'f' * 64)
            plan['operations'] = ['exec', 'unsafe']
            with self.assertRaises(ValueError):
                validate_plan(plan, digest)

    def test_policy_validation_and_missing_metrics(self):
        for value in ({'max_components': True}, {'require_closed': 1},
                      {'max_degenerate_faces': -1}, {'unexpected': 3}):
            with self.assertRaises(ValueError):
                check_policy(value)
        with self.assertRaisesRegex(ValueError, 'Invalid DFAM geometry'):
            assess({'schema': ANALYSIS, 'summary': {'objects': 1}}, check_policy(None))


class DFAMCLITests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = Path.cwd()
        os.chdir(self.tmp.name)
        self.root = Path.cwd()
        self.cmd('init')
        self.cmd('new', 'lotus', '--series', 'panda')
        self.project = self.root / 'projects/panda/lotus'
        self.pipeline = self.project / 'pipeline.json'
        shutil.copy2(self.root / 'workflows/pipelines/dfam.v3.json', self.pipeline)
        self.source = self.root / 'source.glb'
        self.source.write_bytes(sample_glb())
        self.fake_components = 1
        self.fake_non_manifold = 0
        self.fake_verify_components = None

    def tearDown(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def cmd(self, *argv, fail=False):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            if fail:
                with self.assertRaises(SystemExit) as exc:
                    cli.main(list(argv))
                self.assertNotEqual(exc.exception.code, 0)
            else:
                self.assertEqual(cli.main(list(argv)), 0, err.getvalue())
        return out.getvalue()

    def new_run(self):
        self.cmd('new-run', 'panda/lotus')
        return sorted((self.project / 'runs').iterdir())[-1]

    def approve_source(self, run):
        args = ('panda/lotus', '--run', run.name)
        self.cmd('run', *args, '--until', 'generate')
        self.cmd('import', *args, 'generate', str(self.source))
        self.cmd('approve', *args, 'generate', '--by', 'owner', '--note', 'Reviewed')

    def fake_blender(self, context, argv):
        action = argv[0]
        if action == 'analyze':
            _, source, report = argv
            components = (self.fake_verify_components
                          if context.stage == 'verify' and self.fake_verify_components is not None
                          else self.fake_components)
            cli.dump(report, fixture_scan(source, components=components,
                                         non_manifold_edges=self.fake_non_manifold))
        elif action == 'manufacture':
            _, source, output, report, plan_file = argv
            shutil.copy2(source, output)
            cli.dump(report, {
                'schema': EXECUTION, 'source_sha256': file_sha(source),
                'plan_sha256': file_sha(plan_file),
                'output_sha256': file_sha(output),
                'operations_applied': ['remove_loose', 'recalculate_normals'],
            })
        else:
            raise AssertionError('Unexpected Blender worker action')

    def test_pipeline_runs_through_verify_and_provenance(self):
        r = self.new_run()
        self.approve_source(r)
        with patch.object(DFAMAdapter, '_blender', side_effect=self.fake_blender):
            self.cmd('resume', 'panda/lotus', '--run', r.name, '--until', 'verify')
        m = cli.load(r / 'manifest.json')
        for name in ('analyze', 'plan', 'manufacture', 'verify'):
            self.assertEqual(m['stages'][name]['status'], 'done')
        self.assertEqual(m['stages']['package']['status'], 'pending')
        plan = cli.load(r / 'plan/manufacturing-plan.json')
        verify = cli.load(r / 'verify/verification.json')
        self.assertEqual(plan['schema'], PLAN)
        self.assertEqual(verify['schema'], VERIFICATION)
        self.assertTrue(verify['topology_ok'])
        self.assertFalse(verify['printability_verified'])
        self.assertEqual(verify['plan_sha256'], file_sha(r / 'plan/manufacturing-plan.json'))
        (r / 'manufacture/model.glb').write_bytes(sample_glb() + b'tamper')
        self.cmd('resume', 'panda/lotus', '--run', r.name, '--until', 'verify', fail=True)

    def test_complex_model_requires_manual_work(self):
        self.fake_components = 4
        r = self.new_run()
        self.approve_source(r)
        with patch.object(DFAMAdapter, '_blender', side_effect=self.fake_blender):
            self.cmd('resume', 'panda/lotus', '--run', r.name, '--until', 'plan')
            self.cmd('resume', 'panda/lotus', '--run', r.name, '--until', 'manufacture',
                     fail=True)
        m = cli.load(r / 'manifest.json')
        self.assertEqual(m['stages']['plan']['status'], 'done')
        self.assertEqual(m['stages']['manufacture']['status'], 'failed')
        self.assertEqual(cli.load(r / 'plan/manufacturing-plan.json')['decision'],
                         'manual_required')

    def test_topology_gate_rejects_unsafe_manufactured_result(self):
        self.fake_verify_components = 3
        r = self.new_run()
        self.approve_source(r)
        with patch.object(DFAMAdapter, '_blender', side_effect=self.fake_blender):
            self.cmd('resume', 'panda/lotus', '--run', r.name, '--until', 'verify',
                     fail=True)
        self.assertEqual(cli.load(r / 'manifest.json')['stages']['verify']['status'],
                         'failed')
        self.assertFalse(cli.load(r / 'verify/verification.json')['topology_ok'])

    def test_invalid_stage_contract_fails_before_new_run(self):
        pipe = cli.load(self.pipeline)
        pipe['stages']['verify']['inputs'] = [
            i for i in pipe['stages']['verify']['inputs']
            if i['role'] != 'execution-report'
        ]
        cli.dump(self.pipeline, pipe)
        self.cmd('new-run', 'panda/lotus', fail=True)


if __name__ == '__main__':
    unittest.main()
