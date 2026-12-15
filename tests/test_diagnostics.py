"""CLI diagnostics persist and correlate failures without exposing raw argv."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from fdm import cli, engine


class Diagnostics(unittest.TestCase):
    def test_failed_command_has_correlated_logs(self):
        old=Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
                    cli.main(['init'])
                    cli.main(['new','cube','--series','test','--route','parametric'])
                    p=Path('projects/test/cube')
                    pipe=engine.default_pipeline('parametric')
                    pipe['stages']['02_geometry']={'kind':'command','argv':[sys.executable,'-c','print("engine output"); raise SystemExit(3)','SECRET_ARG_FIXTURE']}
                    cli.dump(p/'pipeline.json',pipe)
                    cli.main(['new-run','test/cube'])
                    r=next((p/'runs').iterdir())
                    with self.assertRaises(SystemExit) as exc:
                        cli.main(['run','test/cube','--run',r.name])
                    self.assertEqual(exc.exception.code,1)
                logs=[(x,[json.loads(line) for line in x.read_text(encoding='utf-8').splitlines()]) for x in (r/'logs').glob('cli-*.jsonl')]
                path,rows=next((x,rows) for x,rows in logs if rows[0]['command']=='run')
                self.assertEqual(rows[0]['event'],'cli.start')
                self.assertEqual(rows[-1]['event'],'cli.failed')
                self.assertTrue(all(x['invocation_id']==rows[0]['invocation_id'] and x['run_id']==r.name for x in rows))
                self.assertEqual((Path('runtime/logs')/path.name).read_bytes(),path.read_bytes())
                failed=next(x for x in rows if x['event']=='process.failed')
                self.assertEqual(failed['returncode'],3)
                self.assertTrue(failed['traceback'])
                self.assertNotIn('SECRET_ARG_FIXTURE',path.read_text())
                self.assertIn('engine output',(r/'logs/02_geometry.log').read_text())
            finally:
                os.chdir(old)

    def test_verbose_keeps_stdout_unchanged(self):
        old=Path.cwd()
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                out,err=io.StringIO(),io.StringIO()
                with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
                    self.assertEqual(cli.main(['--verbose','init']),0)
                self.assertIn('Workspace ready:',out.getvalue())
                self.assertNotIn('cli.start',out.getvalue())
                self.assertIn('cli.start',err.getvalue())
            finally:
                os.chdir(old)

if __name__=='__main__':
    unittest.main()
