"""Rotation/retention tests including active sessions and dry run safety."""
import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from fdm import cli
from fdm.core.log_policy import LogPolicy, append_segment, mark_active, prune_directory, rotate_process


class LogRetention(unittest.TestCase):
    def test_whole_record_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / ('cli-' + 'a' * 32 + '.jsonl')
            i = 0
            expected = [{'i': n, 'payload': 'x' * 480} for n in range(5)]
            for record in expected:
                i = append_segment(path, json.dumps(record), 1024, i)
            self.assertGreater(i, 0)
            segments = [path, *sorted(root.glob('*.????.jsonl'))]
            records = [json.loads(line) for f in segments for line in f.read_text().splitlines()]
            self.assertEqual(expected, records)
            self.assertTrue(all(f.stat().st_size <= 1024 for f in segments))

    def test_prune_only_expired_closed_known_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = time.time() - 3 * 86400
            a = root / ('cli-' + 'a' * 32 + '.jsonl')
            b = root / ('cli-' + 'b' * 32 + '.jsonl')
            c = root / ('cli-' + 'c' * 32 + '.jsonl')
            segment = c.with_name(c.stem + '.0001.jsonl')
            raw = root / '02_geometry.log'
            archive = rotate_process(raw) if raw.exists() else None
            self.assertIsNone(archive)
            for f in (a, b, c, raw, root/'model.glb'):
                f.write_text('fixture')
                os.utime(f, (old, old))
            archive = rotate_process(raw)
            self.assertEqual(archive.read_text(), 'fixture')
            os.utime(archive, (old, old))
            raw.write_text('latest')
            os.utime(raw, (old, old))
            marker = mark_active(b)
            segment.write_text('newer segment')
            self.assertEqual(set(prune_directory(root, LogPolicy(1024, 1), dry_run=True)), {a, archive})
            self.assertTrue(a.exists())
            self.assertEqual(set(prune_directory(root, LogPolicy(1024, 1))), {a, archive})
            for p in (b, c, segment, raw, root/'model.glb', marker):
                self.assertTrue(p.exists())

    def test_cli_dry_run_does_not_prune_early(self):
        old_cwd = Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                with contextlib.redirect_stdout(io.StringIO()):
                    cli.main(['init'])
                root = Path('runtime/logs')
                p = root / ('cli-' + 'f'*32 + '.jsonl')
                p.write_text('old')
                old = time.time() - 40 * 86400
                os.utime(p, (old, old))
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(cli.main(['logs-prune', '--dry-run']), 0)
                self.assertTrue(p.exists())
                self.assertIn(p.name, out.getvalue())
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(['logs-prune']), 0)
                self.assertFalse(p.exists())
            finally:
                os.chdir(old_cwd)

    def test_invalid_policy_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for value in ({'retention_days': 0}, {'max_bytes': True}, [], {'unknown': 1}):
                (root/'config.local.json').write_text(json.dumps({'logging': value}))
                with self.assertRaises(ValueError):
                    LogPolicy.from_config(root)
