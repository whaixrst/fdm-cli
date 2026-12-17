"""Durable per-project work session and full-stage terminal visibility."""
import contextlib
import io
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fdm import cli
from fdm.core import common as C, pipeline, runtime, session


def fixture():
    return {
        'schema': 'fdm.pipeline.v3', 'route': 'reconstruction',
        'stages': {
            'generate': {
                'kind': 'manual', 'depends_on': [],
                'outputs': [{'path': 'source.json', 'role': 'source-model',
                             'format': 'json', 'units': 'unitless'}],
            },
            'analyze': {
                'kind': 'command', 'depends_on': ['generate'],
                'argv': [sys.executable, '-c',
                         "from pathlib import Path; Path('result.json').write_text('{\"ok\": true}')"],
                'inputs': [{'from_stage': 'generate', 'role': 'source-model'}],
                'outputs': [{'path': 'result.json', 'role': 'analysis-report',
                             'format': 'json', 'units': 'unitless'}],
            },
            'review': {
                'kind': 'manual', 'depends_on': ['analyze'],
                'inputs': [{'from_stage': 'analyze', 'role': 'analysis-report'}],
                'outputs': [{'path': 'review.md', 'role': 'review-evidence',
                             'format': 'md', 'units': 'unitless'}],
            },
        },
    }


class ProjectSession(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous = Path.cwd()
        os.chdir(self.tmp.name)
        self.root = Path.cwd()
        self.cmd('init')
        self.cmd('new', 'huahua', '--series', 'panda')
        self.project = self.root / 'projects/panda/huahua'
        C.dump(self.project / 'pipeline.json', fixture())

    def tearDown(self):
        os.chdir(self.previous)
        self.tmp.cleanup()

    def cmd(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(list(argv)), 0, err.getvalue())
        return out.getvalue()

    def run_data(self):
        return json.loads(self.cmd('session', 'panda/huahua', '--json'))

    def test_new_project_has_session_and_full_stage_map(self):
        path = self.project / 'session/session.json'
        self.assertTrue(path.is_file())
        # New project template may still be v2; session must show *every* stage.
        data = self.run_data()
        self.assertIsNone(data['active_run'])
        self.assertEqual(data['run_count'], 0)
        self.assertEqual(data['progress']['total'], 3)
        table = self.cmd('session', 'panda/huahua')
        self.assertIn('01/03', table)
        self.assertIn('02/03', table)
        self.assertIn('03/03', table)
        self.assertIn('Current: generate', table)

    def test_resume_project_and_keep_run_history(self):
        self.cmd('session', 'panda/huahua', '--new-run')
        first = self.run_data()['active_run']
        output = self.cmd('session', 'panda/huahua', '--resume')
        self.assertIn('WAITING FOR HUMAN REVIEW', output)
        self.assertIn('01/03', output)
        self.assertIn('03/03', output)
        self.assertIn('Current: generate', output)
        data = self.run_data()
        self.assertEqual(data['progress']['current_stage'], 'generate')
        self.assertEqual(data['progress']['stages'][0]['status'], 'awaiting_review')

        source = self.root / 'source.json'
        source.write_text('{"name":"source"}', encoding='utf-8')
        self.cmd('import', 'panda/huahua', '--run', first, 'generate', str(source))
        self.cmd('approve', 'panda/huahua', '--run', first, 'generate',
                 '--by', 'user', '--note', 'source checked')
        self.cmd('session', 'panda/huahua', '--note', 'Keep ears and face unchanged')

        # A fresh CLI process recovers the saved Run, not an in-memory handle.
        output = self.cmd('session', 'panda/huahua', '--resume',
                          '--until', 'analyze')
        self.assertIn('02/03', output)
        self.assertIn('Current: review', output)
        data = self.run_data()
        self.assertEqual(data['progress']['completed'], 2)
        self.assertEqual(data['progress']['current_stage'], 'review')
        self.assertEqual(data['progress']['stages'][1]['status'], 'done')
        self.assertEqual(data['notes'][-1]['text'], 'Keep ears and face unchanged')
        self.assertGreater(data['history_count'], 4)
        self.assertTrue((self.project / 'session/history.jsonl').is_file())
        context = self.cmd('session', 'panda/huahua', '--context')
        self.assertIn('Keep ears and face unchanged', context)
        self.assertIn('Current: review', context)

        self.cmd('session', 'panda/huahua', '--new-run')
        second = self.run_data()['active_run']
        self.assertNotEqual(first, second)
        self.assertEqual(self.run_data()['run_count'], 2)
        self.cmd('session', 'panda/huahua', '--use', first)
        self.assertEqual(self.run_data()['active_run'], first)
        self.assertEqual(self.run_data()['progress']['completed'], 2)

    def test_legacy_project_rebuilds_session_from_saved_runs(self):
        self.cmd('session', 'panda/huahua', '--new-run')
        existing = self.run_data()['active_run']
        # Simulate a project created before this Session feature.
        import shutil
        shutil.rmtree(self.project / 'session')
        value = self.run_data()
        self.assertEqual(value['active_run'], existing)
        self.assertEqual(value['run_count'], 1)
        self.assertTrue((self.project / 'session/session.json').exists())

    def test_projects_have_isolated_sessions(self):
        self.cmd('new', 'ace', '--series', 'ultraman')
        other = self.root / 'projects/ultraman/ace'
        C.dump(other / 'pipeline.json', fixture())
        self.cmd('session', 'ultraman/ace', '--note', 'red and silver')
        self.cmd('session', 'panda/huahua', '--note', 'black and white')
        self.assertEqual(self.run_data()['notes'][-1]['text'], 'black and white')
        result = json.loads(self.cmd('session', 'ultraman/ace', '--json'))
        self.assertEqual(result['notes'][-1]['text'], 'red and silver')
        self.assertNotEqual(result['session_dir'], self.run_data()['session_dir'])

    def test_creation_lock_and_incomplete_snapshot_is_invisible(self):
        with runtime.lock(self.root), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as failure:
                self.cmd('new-run', 'panda/huahua')
            self.assertEqual(failure.exception.code, 1)
        self.assertEqual(self.run_data()['run_count'], 0)

        original = pipeline.snapshot
        def interrupted(*args, **kwargs):
            original(*args, **kwargs)
            self.assertEqual(session.runs(self.project), [])
            raise KeyboardInterrupt()

        with patch.object(pipeline, 'snapshot', interrupted):
            with self.assertRaises(SystemExit) as failure:
                self.cmd('new-run', 'panda/huahua')
            self.assertEqual(failure.exception.code, 130)
        self.assertFalse(list((self.project / 'runs').iterdir()))
        self.assertFalse((self.root / 'runtime/fdm.lock').exists())

    def test_committed_create_and_manifest_survive_session_projection_failure(self):
        self.cmd('new-run', 'panda/huahua')
        previous = self.run_data()['active_run']
        with patch.object(session, 'record_new_run', side_effect=OSError('session disk error')):
            self.assertIn('Run created:', self.cmd('new-run', 'panda/huahua'))
        data = self.run_data()
        self.assertEqual(data['run_count'], 2)
        self.assertNotEqual(data['active_run'], previous)
        run = data['active_run']
        with patch.object(session, 'append_event', side_effect=OSError('history disk error')):
            self.cmd('run', 'panda/huahua', '--run', run, '--until', 'generate')
        self.assertEqual(self.run_data()['progress']['stages'][0]['status'], 'awaiting_review')
        self.cmd('session', 'panda/huahua', '--use', previous)
        self.cmd('run', 'panda/huahua', '--run', run, '--until', 'generate')
        self.assertEqual(self.run_data()['active_run'], previous)

    def test_hard_stop_after_manifest_before_rename_leaves_no_visible_run(self):
        request_id = uuid4().hex
        code = '''
import os
import sys
from fdm import cli
from fdm.core import pipeline
snapshot = pipeline.snapshot
def stop(*args, **kwargs):
    snapshot(*args, **kwargs)
    os._exit(77)
pipeline.snapshot = stop
cli.main(['new-run', 'panda/huahua', '--request-id', sys.argv[1]])
'''
        stopped = subprocess.run([sys.executable, '-c', code, request_id], cwd=self.root,
                                 capture_output=True, timeout=10)
        self.assertEqual(stopped.returncode, 77, stopped.stderr)
        self.assertEqual(self.run_data()['run_count'], 0)
        abandoned = list((self.project / 'runs/.staging').glob('*/manifest.json'))
        self.assertEqual(len(abandoned), 1)
        self.assertTrue((self.root / 'runtime/fdm.lock').is_file())
        # The test owns the dead child and can safely remove its stale lock.
        (self.root / 'runtime/fdm.lock').unlink()
        self.cmd('new-run', 'panda/huahua', '--request-id', request_id)
        self.cmd('new-run', 'panda/huahua', '--request-id', request_id)
        self.assertEqual(self.run_data()['run_count'], 1)

    def test_torn_history_is_not_the_run_state_and_new_notes_are_readable(self):
        self.cmd('new-run', 'panda/huahua')
        self.cmd('session', 'panda/huahua', '--note', 'first note')
        with (self.project / 'session/history.jsonl').open('ab') as stream:
            stream.write(b'{"type":"note","text":"\xe4')
        self.assertEqual(self.run_data()['notes'][-1]['text'], 'first note')
        self.cmd('session', 'panda/huahua', '--note', 'next note')
        self.assertEqual([row['text'] for row in self.run_data()['notes']], ['first note', 'next note'])

    def test_session_does_not_approve_or_override_human_stages(self):
        self.cmd('session', 'panda/huahua', '--new-run')
        run = self.run_data()['active_run']
        self.cmd('session', 'panda/huahua', '--resume')
        m = C.load(self.project / 'runs' / run / 'manifest.json')
        self.assertEqual(m['stages']['generate']['status'], 'awaiting_review')
        self.assertNotIn('approval', m['stages']['generate'])
        self.assertEqual(self.run_data()['next']['action'],
                         'human_import_and_approve')


if __name__ == '__main__':
    unittest.main()
