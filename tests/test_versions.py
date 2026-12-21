"""Design snapshots are independent of the active Run and never authorize printing."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fdm import cli
from fdm.core import common as C, versions
from fdm.core.artifact import sha
from test_recolor import cube


class Versions(unittest.TestCase):
    def cmd(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(list(args)), 0)
        return out.getvalue()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.root = Path.cwd()
        self.cmd('init')
        self.ident = 'misc/paint'
        self.cmd('new', 'paint', '--route', 'recolor')
        self.project = self.root / 'projects' / self.ident
        self.cmd('new-run', self.ident)
        self.run = next((self.project / 'runs').iterdir())
        self.args = (self.ident, '--run', self.run.name)
        self.source = cube(self.root / 'source.3mf')
        self.cmd('import', *self.args, 'source', str(self.source))

    def version(self, *args):
        return json.loads(self.cmd('version', self.ident, *args))

    def approve(self):
        self.cmd('approve', *self.args, 'source', '--by', 'fixture', '--note', 'test')
        return json.loads(self.cmd('impact', *self.args, '--stage', 'color-plan'))['base_sha256']

    def save(self, digest):
        return self.version('save', '--run', self.run.name, '--base-sha256', digest)

    def test_restore_after_source_changes_and_fork_from_saved_bytes(self):
        digest = self.approve()
        saved = self.save(digest)
        self.assertEqual(saved, self.save(digest))
        self.assertEqual(saved['version'], digest)
        self.assertIsNone(self.version('list')['selected_version'])
        original = self.run / 'source/source.3mf'
        original.write_bytes(b'parent no longer usable')
        self.assertTrue(self.version('verify', digest)['integrity_verified'])
        restored = self.version('restore', digest, '--revision', '0')
        self.assertEqual(sha(Path(restored['path']) / 'source/source.3mf'), sha(self.source))
        fork = ('fork-recolor', digest, '--request-id', uuid4().hex)
        result = self.version(*fork)
        self.assertEqual(self.version(*fork), result)
        child = self.project / 'runs' / result['run_id']
        manifest = C.load(child / 'manifest.json')
        self.assertEqual(manifest['stages']['source']['status'], 'awaiting_review')
        self.assertNotIn('approval', manifest['stages']['source'])
        self.assertEqual(sha(child / 'source/source.3mf'), sha(self.source))
        self.assertEqual(manifest['change_set']['base'], {'version': digest})
        session = json.loads(self.cmd('session', self.ident, '--json'))
        self.assertEqual(session['active_run'], child.name)
        self.assertEqual(session['selected_version'], digest)
        self.assertEqual(session['change_set']['parent_run'], self.run.name)
        self.assertFalse(list((self.project / 'releases').iterdir()))

    def test_session_selection_survives_process_restart(self):
        digest = self.approve()
        self.save(digest)
        self.version('restore', digest, '--revision', '0')
        output = subprocess.check_output([sys.executable, '-m', 'fdm.cli', 'session',
                                          self.ident, '--json'], cwd=self.root)
        state = json.loads(output)
        self.assertEqual(state['selected_version'], digest)
        self.assertEqual(state['version_revision'], 1)
        self.assertEqual(state['active_run'], self.run.name)

    def test_concurrent_selection_and_aba(self):
        first = self.approve()
        self.save(first)
        self.cmd('run', *self.args, '--target', 'color-plan')
        second = sha(self.run / 'manifest.json')
        self.assertNotEqual(first, second)
        self.save(second)
        for revision, version in enumerate([first, second, first]):
            self.version('restore', version, '--revision', str(revision))
        with self.assertRaisesRegex(ValueError, 'selection changed'):
            versions.restore_version(self.root, self.ident, second, 1)
        state = self.version('list')
        self.assertEqual(state['revision'], 3)
        self.assertEqual(state['selected_version'], first)
        self.assertEqual(len(state['versions']), 2)

    def test_reject_unconfirmed_stale_and_interrupted_copy(self):
        old = sha(self.run / 'manifest.json')
        with self.assertRaisesRegex(ValueError, 'Unconfirmed'):
            versions.save_version(self.root, self.ident, self.run.name, old)
        digest = self.approve()
        with self.assertRaisesRegex(ValueError, 'changed'):
            versions.save_version(self.root, self.ident, self.run.name, old)
        with patch('fdm.core.versions.shutil.copyfile', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(OSError, 'disk full'):
                versions.save_version(self.root, self.ident, self.run.name, digest)
        self.assertEqual(self.version('list')['versions'], [])
        self.assertEqual(self.save(digest)['version'], digest)

    def test_tampered_snapshot_never_selected_or_overwritten(self):
        digest = self.approve()
        self.save(digest)
        root = self.project / 'versions' / digest
        target = root / 'source/source.3mf'
        target.write_bytes(b'invalid')
        with self.assertRaises(ValueError):
            versions.restore_version(self.root, self.ident, digest, 0)
        with self.assertRaises(ValueError):
            versions.save_version(self.root, self.ident, self.run.name, digest)
        self.assertIsNone(self.version('list')['selected_version'])
        self.assertEqual(target.read_bytes(), b'invalid')
        with self.assertRaises(ValueError):
            versions.read_version(self.project, '../runs/' + self.run.name)

    def test_v2_checkpoint(self):
        self.cmd('new', 'legacy', '--route', 'parametric')
        legacy = 'misc/legacy'
        self.cmd('new-run', legacy)
        run = next((self.root / 'projects' / legacy / 'runs').iterdir())
        args = (legacy, '--run', run.name)
        self.cmd('run', *args, '--until', 'geometry')
        self.cmd('import', *args, 'geometry', str(self.source))
        self.cmd('approve', *args, 'geometry', '--by', 'fixture', '--note', 'test')
        digest = sha(run / 'manifest.json')
        result = versions.save_version(self.root, legacy, run.name, digest)
        self.assertEqual(result['stages'], ['02_geometry'])
        self.assertEqual(versions.restore_version(self.root, legacy, digest, 0)['revision'], 1)
