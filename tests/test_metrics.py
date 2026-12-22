"""Workspace metrics remain separate from run evidence and raw process output."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

from fdm import cli, engine
from fdm.core.metrics import summarize
from fdm.core.runtime import lock


class Metrics(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.root = Path.cwd()
        self.cmd('init')

    def cmd(self, *args, fail=False):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            if fail:
                with self.assertRaises(SystemExit):
                    cli.main(list(args))
            else:
                self.assertEqual(cli.main(list(args)), 0)
        return output.getvalue()

    def test_conflict_failure_and_retry(self):
        self.cmd('new', 'cube', '--series', 'test', '--route', 'parametric')
        project = self.root/'projects/test/cube'
        pipe = engine.default_pipeline('parametric')
        script = ("from pathlib import Path; flag=Path('../../retry-test'); "
                  "first=not flag.exists(); flag.touch(); "
                  "first and exit(3); "
                  "Path('cube.obj').write_text('v 0 0 0\\nv 1 0 0\\nv 0 1 0\\nf 1 2 3\\n')")
        pipe['stages']['02_geometry'] = dict(kind='command', argv=[sys.executable, '-c', script, 'SECRET_ARG'])
        cli.dump(project/'pipeline.json', pipe)
        self.cmd('new-run', 'test/cube')
        run = next((project/'runs').iterdir())
        args = ('test/cube', '--run', run.name)
        with lock(self.root):
            self.cmd('run', *args, fail=True)
        self.cmd('run', *args, fail=True)
        self.cmd('resume', *args, '--retry', '--until', '02_geometry')
        before = (run/'manifest.json').read_bytes()
        raw = self.cmd('metrics', *args)
        self.assertNotIn('SECRET_ARG', raw)
        self.assertEqual(before, (run/'manifest.json').read_bytes())
        data = json.loads(raw)
        self.assertEqual(data['lock_conflicts'], 1)
        self.assertEqual(data['recoveries'], [dict(stage='02_geometry', reason='previous_failure', count=1)])
        self.assertEqual(data['stage_failures'][0]['reason'], 'CalledProcessError')
        for scope in ('stage', 'adapter', 'process'):
            row, = [r for r in data['timings'] if r['scope'] == scope and r['stage'] == '02_geometry']
            self.assertEqual((row['count'], row['failed']), (2, 1))
            self.assertGreaterEqual(row['total_ms'], row['max_ms'])
        self.assertEqual({r['name'] for r in data['timings'] if r['scope'] == 'lock'} & {'run','resume'},
                         {'run','resume'})

    def test_rotated_partial_and_old_records(self):
        folder = self.root/'runtime/logs'
        ident = 'a'*32
        def record(event, **values):
            return json.dumps(dict(invocation_id=ident, event=event, project='a/b', run_id='one', **values))+'\n'
        (folder/f'cli-{ident}.jsonl').write_text(record('lock.released') + record('lock.released', duration_ms=7))
        (folder/f'cli-{ident}.0001.jsonl').write_text(
            record('lock.released', duration_ms=12) +
            record('stage.resuming', stage='generate', reason='existing_prompt') +
            record('stage.retrying', stage='slice', reason='interrupted') + '{"torn"')
        (folder/'other.jsonl').write_text(record('lock.conflict'))
        data = summarize(self.root, 'a/b', 'one')
        self.assertEqual(data['timings'][0]['total_ms'], 19)
        self.assertEqual(data['timings'][0]['max_ms'], 12)
        self.assertEqual(data['lock_conflicts'], 0)
        self.assertEqual([r['reason'] for r in data['recoveries']], ['existing_prompt', 'interrupted'])
        self.assertEqual(data['skipped'], dict(invalid_records=1, missing_or_invalid_duration=1))
        self.assertFalse(summarize(self.root, 'a/b', 'two')['timings'])
        self.assertFalse(summarize(self.root, 'other/project')['timings'])
        self.cmd('metrics', '--run', 'one', fail=True)
