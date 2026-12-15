"""Regression coverage for the v0.3.1 correctness/security review."""
import contextlib
import io
import os
from pathlib import Path
import socket
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
import zipfile

from fdm import cli, engine
from fdm.adapters.comfyui import adapter as comfy_adapter

OBJ='v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n'
VERTICES='<vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/>'
TRIANGLE='<triangle v1="0" v2="1" v3="2"/>'
STL='solid a\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid a\n'


def make_3mf(path,face=TRIANGLE,vertices=VERTICES,gcode=None):
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('[Content_Types].xml','<Types/>')
        z.writestr('3D/3dmodel.model','<model><resources><object id="1"><mesh><vertices>'+vertices+'</vertices><triangles>'+face+'</triangles></mesh></object></resources><build><item objectid="1"/></build></model>')
        z.writestr('Metadata/project_settings.config','{}')
        z.writestr('Metadata/model_settings.config','<config/>')
        if gcode is not None:
            z.writestr('Metadata/plate_1.gcode',gcode)


class Hardening(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.old=Path.cwd()
        os.chdir(self.temp.name)
        self.root=Path.cwd()
        self.cmd('init')
        self.cmd('new','cube','--series','test','--route','parametric')
        self.project=self.root/'projects/test/cube'
        self.obj=self.root/'cube.obj'
        self.obj.write_text(OBJ,encoding='utf-8')
        self.pipeline=engine.default_pipeline('parametric')
        self.pipeline['stages']['02_geometry']={'kind':'command','argv':[sys.executable,'-c',f'from pathlib import Path; Path("cube.obj").write_text({OBJ!r})']}
        self.pipeline['stages']['07_slice']={'kind':'manual'}

    def tearDown(self):
        os.chdir(self.old)
        self.temp.cleanup()

    def cmd(self,*args,fail=False):
        err=io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(err):
            if fail:
                with self.assertRaises(SystemExit) as exc:
                    cli.main(list(args))
                self.assertNotEqual(exc.exception.code,0)
                self.assertIn('Error:',err.getvalue())
                self.assertNotIn('Traceback',err.getvalue())
            else:
                self.assertEqual(cli.main(list(args)),0)
        return err.getvalue()

    def run_new(self):
        cli.dump(self.project/'pipeline.json',self.pipeline)
        self.cmd('new-run','test/cube')
        self.run=sorted((self.project/'runs').iterdir())[-1]
        self.args=('test/cube','--run',self.run.name)
        return self.run

    def record(self,stage):
        return cli.load(self.run/'manifest.json')['stages'][stage]

    def approve(self,stage,by='reviewer',fail=False):
        return self.cmd('approve',*self.args,stage,'--by',by,'--note','reviewed fixture',fail=fail)

    def imported(self,stage,path):
        self.cmd('import',*self.args,stage,str(path))
        self.approve(stage)

    def completed(self):
        self.run_new()
        self.cmd('run',*self.args)
        self.imported('mesh',self.obj)
        self.cmd('resume',*self.args)
        package=self.root/'model.3mf'
        sliced=self.root/'sliced.3mf'
        review=self.root/'review.txt'
        make_3mf(package)
        make_3mf(sliced,gcode='G1X1Y1E0.5\n')
        review.write_text('review evidence')
        self.imported('package',package)
        self.imported('slice',sliced)
        self.imported('review',review)
        self.cmd('validate',*self.args)

    def test_failed_output_cannot_approve_until_import(self):
        self.pipeline['stages']['02_geometry']['argv'][-1]+='; raise SystemExit(3)'
        self.run_new()
        self.cmd('run',*self.args,fail=True)
        stage='02_geometry'
        self.assertEqual(self.record(stage)['status'],'failed')
        (self.run/stage/'other.obj').write_text(OBJ)
        self.approve('geometry',fail=True)
        self.cmd('import',*self.args,'geometry',str(self.run/stage/'cube.obj'))
        rec=self.record(stage)
        self.assertEqual(rec['status'],'awaiting_review')
        self.assertTrue(rec['manual_override'])
        self.assertNotIn('error',rec)
        self.assertIn('3',rec['attempts'][0]['error'])
        self.assertTrue((self.run/rec['attempts'][0]['archive']/'other.obj').is_file())
        self.assertFalse((self.run/stage/'other.obj').exists())
        self.approve('geometry')
        self.assertNotIn('error',self.record(stage))

    def test_pending_direct_copy_blank_reviewer_and_tamper(self):
        self.run_new()
        self.cmd('run',*self.args,'--until','geometry')
        mesh=self.run/'03_mesh'
        direct=mesh/'direct.obj'
        direct.write_text(OBJ)
        self.approve('mesh',fail=True)
        self.cmd('resume',*self.args)
        self.assertEqual(self.record('03_mesh')['status'],'awaiting_review')
        self.approve('mesh',fail=True)
        self.cmd('import',*self.args,'mesh',str(self.obj),fail=True)
        direct.unlink()
        self.cmd('import',*self.args,'mesh',str(self.obj))
        self.approve('mesh',by='  \t ',fail=True)
        (mesh/'cube.obj').write_text(OBJ+'# changed\n')
        self.approve('mesh',fail=True)
        (mesh/'cube.obj').write_bytes(self.obj.read_bytes())
        self.approve('mesh')
        self.assertIs(self.record('03_mesh')['manual_override'],False)

    def test_release_rejects_untracked_and_legacy_unimported(self):
        self.completed()
        path=self.run/'03_mesh/extra.txt'
        path.write_text('not imported')
        self.cmd('release',*self.args,'--version','v1.0',fail=True)
        path.unlink()
        m=cli.load(self.run/'manifest.json')
        m['stages']['03_mesh'].pop('manual_override')
        cli.dump(self.run/'manifest.json',m)
        self.cmd('release',*self.args,'--version','v1.0',fail=True)
        self.assertFalse((self.project/'releases/v1.0').exists())

    def test_release_rejects_symlink_file_and_directory(self):
        self.completed()
        secret=self.root/'private.txt'
        secret.write_text('synthetic private fixture')
        link=self.run/'03_mesh/linked.txt'
        try:
            link.symlink_to(secret)
        except (OSError,NotImplementedError):
            self.skipTest('Symlinks unavailable on runner')
        self.cmd('validate',*self.args,fail=True)
        self.cmd('release',*self.args,'--version','v1.0',fail=True)
        link.unlink()
        try:
            link.symlink_to(self.root,target_is_directory=True)
        except (OSError,NotImplementedError):
            self.skipTest('Directory symlinks unavailable on runner')
        self.cmd('release',*self.args,'--version','v1.0',fail=True)
        self.assertFalse((self.project/'releases/v1.0').exists())
        link.unlink()
        self.cmd('release',*self.args,'--version','v1.0')
        self.assertFalse((self.project/'releases/v1.0/03_mesh/linked.txt').exists())

    def test_invalid_3mf_and_gcode_block_release(self):
        self.completed()
        p=self.run/'06_package/model.3mf'
        for face in ('<triangle v1="0" v2="0" v3="0"/>','<triangle v1="0" v2="1" v3="3"/>','<triangle v1="-1" v2="1" v3="2"/>','<triangle v1="0" v2="1"/>'):
            make_3mf(p,face=face)
            self.assertFalse(engine.check_file(p,package=True)['ok'])
        make_3mf(p,vertices=VERTICES.replace('y="1"','y="0"'))
        self.assertFalse(engine.check_file(p,package=True)['ok'])
        make_3mf(p,vertices=VERTICES.replace('x="1"','x="nan"'))
        self.assertFalse(engine.check_file(p,package=True)['ok'])
        m=cli.load(self.run/'manifest.json')
        m['stages']['06_package']['artifacts']=engine.entries(self.run,'06_package')
        cli.dump(self.run/'manifest.json',m)
        self.cmd('release',*self.args,'--version','v1.0',fail=True)
        sliced=self.root/'bad.3mf'
        for code in ('; G1 X1 E1\n','G28\n','G1 X1 ; E1\n','G1 X1 (E1)\n','G10 E1\n','G1 Efoo\n',''):
            make_3mf(sliced,gcode=code)
            self.assertFalse(engine.check_file(sliced,sliced=True)['ok'],code)
        make_3mf(sliced,gcode='N1 G01X1Y2E.5\n')
        self.assertTrue(engine.check_file(sliced,sliced=True)['ok'])

    def test_stl_facets(self):
        p=self.root/'model.stl'
        for content in ('solid a\nfacet normal 0 0 1\nendsolid a\n',STL.replace('vertex 0 1 0\n',''),STL.replace('vertex 0 1 0','vertex 1 0 0')):
            p.write_text(content)
            self.assertFalse(engine.check_file(p)['ok'])
        p.write_text(STL)
        self.assertTrue(engine.check_file(p)['ok'])
        p.write_bytes(b' '*80+struct.pack('<I',1)+struct.pack('<12fH',0,0,1,0,0,0,1,0,0,0,1,0,0))
        self.assertTrue(engine.check_file(p)['ok'])
        p.write_bytes(b' '*80+struct.pack('<I',1)+struct.pack('<12fH',*([0]*13)))
        self.assertFalse(engine.check_file(p)['ok'])

    def test_config_and_timeout_clean_errors(self):
        cli.dump(self.root/'config.local.json',[])
        self.cmd('doctor',fail=True)
        self.run_new()
        self.cmd('run',*self.args,fail=True)
        self.assertEqual(self.record('02_geometry')['status'],'failed')
        self.pipeline['stages']['02_geometry']['timeout']=[]
        cli.dump(self.project/'pipeline.json',self.pipeline)
        self.cmd('plan','test/cube',fail=True)
        self.cmd('new-run','test/cube',fail=True)
        self.pipeline['stages']['02_geometry']['timeout']='no'
        cli.dump(self.project/'pipeline.json',self.pipeline)
        self.cmd('plan','test/cube',fail=True)

    def test_compare_locked_and_slice_retry(self):
        self.run_new()
        with engine.lock(self.root):
            self.cmd('compare',*self.args,'--other',self.run.name,fail=True)
        self.cmd('compare',*self.args,'--other',self.run.name)
        # slice --retry is accepted, and respects earlier manual gates.
        self.cmd('slice',*self.args,'--retry')
        self.assertEqual(self.record('03_mesh')['status'],'awaiting_review')

    def comfy_setup(self):
        self.run_new()
        s='02_geometry'
        m=cli.load(self.run/'manifest.json')
        cfg={'comfyui_url':'http://127.0.0.1:8188'}
        wf=self.root/'api.json'
        cli.dump(wf,{'1':{'class_type':'Mock','inputs':{}}})
        c={'workflow':str(wf),'output_nodes':['1'],'timeout':5}
        return s,m,cfg,c

    def test_comfy_definite_failure_and_ambiguous_failure(self):
        s,m,cfg,c=self.comfy_setup()
        rec=m['stages'][s]
        for err in (URLError(ConnectionRefusedError(111,'refused')),URLError(socket.gaierror(-2,'dns'))):
            with patch.object(comfy_adapter,'jreq',side_effect=err):
                with self.assertRaises(URLError):
                    engine.comfy(self.root,self.run,s,c,cfg,m)
            self.assertFalse(rec['submission_uncertain'])
            self.assertFalse(self.record(s)['submission_uncertain'])
        with patch.object(comfy_adapter,'jreq',side_effect=TimeoutError('response timed out')):
            with self.assertRaises(TimeoutError):
                engine.comfy(self.root,self.run,s,c,cfg,m)
        self.assertTrue(rec['submission_uncertain'])
        with patch.object(comfy_adapter,'jreq') as request:
            with self.assertRaises(ValueError):
                engine.comfy(self.root,self.run,s,c,cfg,m)
            request.assert_not_called()
        rec['submission_uncertain']=False
        with patch.object(comfy_adapter,'jreq',side_effect=HTTPError('http://localhost',503,'unavailable',{},None)):
            with self.assertRaises(HTTPError):
                engine.comfy(self.root,self.run,s,c,cfg,m)
        self.assertTrue(rec['submission_uncertain'])

    def test_real_connection_refusal_clears_lock(self):
        s,m,cfg,c=self.comfy_setup()
        # Close the reserved port before connecting: a bound-but-not-listening
        # socket can drop SYNs rather than refuse them on macOS.
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port=sock.getsockname()[1]
        cfg['comfyui_url']=f'http://127.0.0.1:{port}'
        with patch.dict(os.environ,{'NO_PROXY':'127.0.0.1','no_proxy':'127.0.0.1'}):
            with self.assertRaises(URLError) as err:
                engine.comfy(self.root,self.run,s,c,cfg,m)
        self.assertIsInstance(err.exception.reason, ConnectionRefusedError)
        self.assertFalse(self.record(s)['submission_uncertain'])

    def test_slice_retry_reexecutes_failed_command(self):
        sliced=self.root/'source-sliced.3mf'
        make_3mf(sliced,gcode='G1 X1 Y1 E0.5\n')
        flag=self.root/'retry.flag'
        code=(f'from pathlib import Path; import shutil; flag=Path({str(flag)!r}); '
              f'shutil.copy2({str(sliced)!r},"sliced.3mf"); '
              'first=not flag.exists(); flag.touch(); raise SystemExit(3 if first else 0)')
        self.pipeline['stages']['07_slice']={'kind':'command','argv':[sys.executable,'-c',code]}
        self.run_new()
        self.cmd('run',*self.args)
        self.imported('mesh',self.obj)
        self.cmd('resume',*self.args)
        model=self.root/'model.3mf'
        make_3mf(model)
        self.imported('package',model)
        self.cmd('slice',*self.args,fail=True)
        self.assertEqual(self.record('07_slice')['status'],'failed')
        self.cmd('slice',*self.args,'--retry')
        self.assertEqual(self.record('07_slice')['status'],'done')
        self.assertTrue(self.record('07_slice')['attempts'])

    def test_comfy_output_collision_and_exact_run_path(self):
        s,m,cfg,c=self.comfy_setup()
        hist={'abc':{'status':{'completed':True,'status_str':'success'},'outputs':{'1':{'files':[{'filename':'same.glb','subfolder':'a','type':'output'},{'filename':'same.glb','subfolder':'b','type':'output'}]}}}}
        def download(base,path):
            return parse_qs(urlsplit(path).query)['subfolder'][0].encode()
        with patch.object(comfy_adapter,'jreq',side_effect=[{'prompt_id':'abc'},hist]),patch.object(comfy_adapter,'req',side_effect=download):
            engine.comfy(self.root,self.run,s,c,cfg,m)
        outputs=sorted((self.run/s).glob('*.glb'))
        self.assertEqual(len(outputs),2)
        self.assertEqual({x.read_bytes() for x in outputs},{b'a',b'b'})
        with patch.object(comfy_adapter,'jreq',return_value=hist),patch.object(comfy_adapter,'req',side_effect=download):
            engine.comfy(self.root,self.run,s,c,cfg,m)
        self.assertEqual(sorted((self.run/s).glob('*.glb')),outputs)
        stale=self.root/('prefix-'+self.run.name+'-suffix')/'old.glb'
        stale.parent.mkdir()
        stale.write_bytes(b'stale')
        c['local_outputs']=[str(stale)]
        with patch.object(comfy_adapter,'jreq',return_value=hist),patch.object(comfy_adapter,'req') as req:
            with self.assertRaises(ValueError):
                engine.comfy(self.root,self.run,s,c,cfg,m)
            req.assert_not_called()
        exact=self.root/self.run.name/'local.glb'
        exact.parent.mkdir()
        exact.write_bytes(b'local')
        c['local_outputs']=[str(exact)]
        with patch.object(comfy_adapter,'jreq',return_value=hist),patch.object(comfy_adapter,'req',side_effect=download):
            engine.comfy(self.root,self.run,s,c,cfg,m)
        self.assertEqual((self.run/s/'local.glb').read_bytes(),b'local')


if __name__=='__main__':
    unittest.main()
