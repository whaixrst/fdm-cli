import unittest
import tempfile
import os
import struct
import zipfile
import sys
import io
import contextlib
from unittest.mock import patch
from pathlib import Path
from fdm import cli,engine
from fdm.adapters.blender import adapter as blender_adapter
from fdm.adapters.bambu import adapter as bambu_adapter
from fdm.adapters.comfyui import adapter as comfy_adapter

class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory()
        self.old=Path.cwd()
        os.chdir(self.t.name)
        self.root=Path.cwd()
    def tearDown(self):
        os.chdir(self.old)
        self.t.cleanup()
    def cmd(self,*args,fail=False):
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            if fail:
                with self.assertRaises(SystemExit) as e:
                    cli.main(list(args))
                self.assertNotEqual(e.exception.code,0)
            else:
                self.assertEqual(cli.main(list(args)),0)
    def make(self):
        self.cmd('init')
        self.cmd('init')
        self.cmd('new','cube','--series','test','--route','parametric')
        p=self.root/'projects/test/cube'
        d=engine.default_pipeline('parametric')
        d['stages']['02_geometry']={'kind':'command','argv':[sys.executable,'-c',"from pathlib import Path; Path('cube.obj').write_text('v 0 0 0\\nv 1 0 0\\nv 0 1 0\\nf 1 2 3\\n')"]}
        d['stages']['07_slice']={'kind':'manual'}
        cli.dump(p/'pipeline.json',d)
        self.cmd('new-run','test/cube')
        r=next((p/'runs').iterdir())
        return p,r
    def three(self,path,sliced=False):
        with zipfile.ZipFile(path,'w') as z:
            z.writestr('[Content_Types].xml','<Types/>')
            z.writestr('3D/3dmodel.model','<model><resources><object id="1"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/></vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object></resources><build><item objectid="1"/></build></model>')
            z.writestr('Metadata/project_settings.config','{}')
            z.writestr('Metadata/model_settings.config','<config/>')
            if sliced:
                z.writestr('Metadata/plate_1.gcode','G28\nG1 X1 Y1 E0.5\n')
    def test_lifecycle(self):
        p,r=self.make()
        a=('test/cube','--run',r.name)
        self.cmd('plan','test/cube')
        self.cmd('run',*a)
        self.assertEqual(cli.load(r/'manifest.json')['stages']['02_geometry']['status'],'done')
        self.cmd('release',*a,'--version','v1.0',fail=True)
        self.cmd('validate',*a,fail=True)
        self.cmd('import',*a,'mesh',str(r/'02_geometry/cube.obj'))
        self.cmd('approve',*a,'mesh','--by','tester','--note','fixture only')
        self.cmd('resume',*a)
        self.three(self.root/'model.3mf')
        self.cmd('import',*a,'package',str(self.root/'model.3mf'))
        self.cmd('approve',*a,'package','--by','tester','--note','fixture')
        self.cmd('slice',*a)
        self.three(self.root/'sliced.3mf',True)
        self.cmd('import',*a,'slice',str(self.root/'sliced.3mf'))
        self.cmd('approve',*a,'slice','--by','tester','--note','fixture')
        self.cmd('resume',*a)
        (self.root/'review.txt').write_text('fixture review')
        self.cmd('import',*a,'review',str(self.root/'review.txt'))
        self.cmd('approve',*a,'review','--by','tester','--note','fixture')
        self.cmd('validate',*a)
        self.cmd('release',*a,'--version','v1.0')
        self.assertTrue((p/'releases/v1.0/release.json').exists())
        self.cmd('release',*a,'--version','v1.0',fail=True)
        self.cmd('new-run','test/cube')
        r2=next(x for x in (p/'runs').iterdir() if x!=r)
        self.cmd('compare',*a,'--other',r2.name)
        (r/'02_geometry/cube.obj').write_text('tamper')
        self.cmd('validate',*a,fail=True)
    def test_import_duplicate(self):
        p,r=self.make()
        a=('test/cube','--run',r.name)
        self.cmd('run',*a)
        self.cmd('import',*a,'mesh',str(r/'02_geometry/cube.obj'))
        self.cmd('import',*a,'mesh',str(r/'02_geometry/cube.obj'))
        # Exact-byte replay recovers a lost receipt, not an overwrite.
        self.assertEqual(len(cli.load(r/'manifest.json')['stages']['03_mesh']['artifacts']),1)
        modified=self.root/'cube.obj'
        modified.write_text('different bytes',encoding='utf-8')
        self.cmd('import',*a,'mesh',str(modified),fail=True)
    def test_retry_external(self):
        p,r=self.make()
        a=('test/cube','--run',r.name)
        m=cli.load(r/'manifest.json')
        m['stages']['01_views']['status']='skipped'
        m['stages']['02_geometry']['status']='failed'
        cli.dump(r/'manifest.json',m)
        (r/'02_geometry/partial.txt').write_text('partial')
        self.cmd('resume',*a,fail=True)
        self.cmd('resume',*a,'--retry')
        self.assertEqual(cli.load(r/'manifest.json')['stages']['02_geometry']['status'],'done')
        self.assertTrue(list((r/'attempts/02_geometry').glob('*/partial.txt')))
    def test_adapter_argv_mock(self):
        p,r=self.make()
        m=cli.load(r/'manifest.json')
        cli.dump(self.root/'config.local.json',{'blender_exe':'C:/Blender/blender.exe','bambu_studio_exe':'C:/Bambu/bambu.exe','comfyui_url':'http://localhost:8188'})
        src=r/'06_package/model.3mf'
        self.three(src)
        with patch.object(bambu_adapter,'log_command') as log, patch.object(blender_adapter,'log_command',log):
            engine.run_adapter(self.root,p,r,m,'07_slice',{'kind':'bambu','input':str(src),'output':'sliced.3mf'})
            argv=log.call_args.args[0]
            self.assertIn('--slice',argv)
            self.assertIn('--export-3mf',argv)
            engine.run_adapter(self.root,p,r,m,'03_mesh',{'kind':'blender','input':'{run}/02_geometry/cube.obj'})
            argv=log.call_args.args[0]
            self.assertIn('--background',argv)
            self.assertIn('--python-exit-code',argv)
    def test_lock_and_slug(self):
        self.cmd('init')
        self.cmd('new','CON',fail=True)
        with engine.lock(self.root):
            with self.assertRaises(ValueError):
                with engine.lock(self.root):
                    pass
    def test_comfy_resume_mock(self):
        p,r=self.make()
        s='02_geometry'
        m=cli.load(r/'manifest.json')
        base='http://localhost:8188'
        wf=self.root/'api.json'
        cli.dump(wf,{'1':{'class_type':'Mock','inputs':{'seed':1}}})
        cfg={'comfyui_url':base}
        c={'workflow':str(wf),'patches':{'1.inputs.seed':7},'output_nodes':['1'],'timeout':5}
        payload=b'{"meshes":[{}]}'
        payload+=b' '*((-len(payload))%4)
        blob=struct.pack('<4sII',b'glTF',2,20+len(payload))+struct.pack('<I4s',len(payload),b'JSON')+payload
        hist={'abc':{'status':{'completed':True,'status_str':'success'},'outputs':{'1':{'files':[{'filename':'result.glb','type':'output','subfolder':''}]}}}}
        with patch.object(comfy_adapter,'jreq',side_effect=[{'prompt_id':'abc'},hist]) as request,patch.object(comfy_adapter,'req',return_value=blob):
            engine.comfy(self.root,r,s,c,cfg,m)
            self.assertEqual(request.call_count,2)
        with patch.object(comfy_adapter,'jreq',return_value=hist) as request,patch.object(comfy_adapter,'req',return_value=blob):
            engine.comfy(self.root,r,s,c,cfg,m)
            self.assertEqual(request.call_count,1)
        self.assertTrue(engine.check_file(r/s/'1-result.glb')['ok'])
    def test_invalid_file(self):
        p=self.root/'invalid.glb'
        p.write_bytes(b'no')
        self.assertFalse(engine.check_file(p)['ok'])
        self.three(self.root/'not-sliced.3mf')
        self.assertFalse(engine.check_file(self.root/'not-sliced.3mf',sliced=True)['ok'])

if __name__=='__main__':
    unittest.main()
