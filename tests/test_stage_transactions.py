"""Fault-injection regressions for staging, redo, and preserved attempt data."""
import contextlib
import io
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from fdm import cli
from fdm.core import common as C, stage_transactions as T
import test_project_session


class StageTransactions(TestCase):
    def setUp(self):
        self.fixture = test_project_session.ProjectSession('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.fixture.cmd('new-run', 'panda/huahua')
        run_id = self.fixture.run_data()['active_run']
        self.run = self.fixture.project/'runs'/run_id
        self.a, self.b = self.fixture.root/'source.json', self.fixture.root/'note.txt'
        self.a.write_text('{"fixture":true}', encoding='utf8')
        self.b.write_text('Fixture', encoding='utf8')
        self.flags = ('panda/huahua', '--run', run_id)
        self.command = ('import', *self.flags, 'generate', str(self.a), str(self.b))

    def expect_failed_cli(self, command):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as result:
                cli.main(list(command))
        self.assertEqual(result.exception.code, 1)

    def test_failed_second_copy_has_no_visible_files_and_can_retry(self):
        copy = T.shutil.copy2
        def fail_second(source, path):
            if source == self.b:
                raise OSError('injected write failure')
            return copy(source, path)
        with patch.object(T.shutil, 'copy2', side_effect=fail_second):
            self.expect_failed_cli(self.command)
        self.assertEqual(list((self.run/'generate').iterdir()), [])
        self.assertEqual(T.pending_transactions(self.run), [])
        self.fixture.cmd(*self.command)
        self.assertEqual(C.load(self.run/'manifest.json')['stages']['generate']['status'], 'awaiting_review')

    def test_retry_after_directory_rename_before_manifest_is_idempotent(self):
        with patch.object(T, 'save', side_effect=OSError('injected Manifest failure')):
            self.expect_failed_cli(self.command)
        self.assertEqual(T.pending_transactions(self.run), ['generate'])
        self.assertEqual(C.load(self.run/'manifest.json')['stages']['generate']['status'], 'pending')
        self.assertTrue((self.run/'generate/source.json').is_file())
        self.assertIn('Recovered import', self.fixture.cmd(*self.command))
        self.assertEqual(T.pending_transactions(self.run), [])
        record = C.load(self.run/'manifest.json')['stages']['generate']
        self.assertEqual(record['status'], 'awaiting_review')
        self.assertEqual(len(record['artifacts']), 2)

    def test_failed_attempt_archive_survives_interrupted_directory_swap(self):
        manifest = C.load(self.run/'manifest.json')
        record = manifest['stages']['generate']
        record.update(status='failed', error='failed fixture')
        C.dump(self.run/'manifest.json', manifest)
        failed = self.run/'generate/failure.txt'
        failed.write_text('preserve this failed evidence', encoding='utf8')
        rename = Path.rename
        def interrupt(path, dest):
            if path.name == 'next':
                raise OSError('interrupted after moving the old directory')
            return rename(path, dest)
        with patch.object(Path, 'rename', interrupt):
            self.expect_failed_cli(self.command)
        self.assertFalse((self.run/'generate').exists())
        self.fixture.cmd(*self.command)
        record = C.load(self.run/'manifest.json')['stages']['generate']
        self.assertEqual(len(record['attempts']), 1)
        self.assertEqual((self.run/record['attempts'][0]['archive']/failed.name).read_text(),
                         'preserve this failed evidence')

    def test_exact_import_replay_does_not_modify_approval_or_manifest(self):
        self.fixture.cmd(*self.command)
        original = (self.run/'manifest.json').read_bytes()
        self.fixture.cmd(*self.command)
        self.assertEqual((self.run/'manifest.json').read_bytes(), original)
        self.a.write_text('{"different":true}', encoding='utf8')
        self.expect_failed_cli(self.command)
        self.assertEqual((self.run/'manifest.json').read_bytes(), original)

    def test_manifest_already_committed_when_journal_retirement_is_interrupted(self):
        rename = Path.rename
        def interrupt(path, dest):
            if dest.name.startswith('.committed-'):
                raise OSError('interrupted after publishing the Manifest')
            return rename(path, dest)
        with patch.object(Path, 'rename', interrupt):
            self.expect_failed_cli(self.command)
        self.assertEqual(C.load(self.run/'manifest.json')['stages']['generate']['status'], 'awaiting_review')
        self.assertEqual(T.pending_transactions(self.run), ['generate'])
        self.assertIn('Recovered import receipt', self.fixture.cmd(*self.command))
        self.assertEqual(T.pending_transactions(self.run), [])
