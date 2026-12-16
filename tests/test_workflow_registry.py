"""Workflow registry contracts, immutable snapshots and HTTP integration."""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from fdm import cli
from fdm.adapters.comfyui import registry as R
from fdm.adapters.comfyui.compatibility import compatibility

GRAPH = {
    '12': {'class_type': 'LoadImage', 'inputs': {'image': 'old.png'}},
    '20': {'class_type': 'MockGeometry', 'inputs': {'image': ['12', 0], 'seed': 1, 'checkpoint': 'model.safetensors'}},
    '99': {'class_type': 'MockExporter', 'inputs': {'mesh': ['20', 0]}},
}
CONTRACT = {
    'schema': R.SCHEMA,
    'inputs': {
        'front': {'kind': 'image', 'target': '12.inputs.image'},
        'seed': {'kind': 'value', 'type': 'integer', 'target': '20.inputs.seed', 'default': 42},
    },
    'outputs': {'nodes': ['99'], 'local_files': [], 'required_extensions': ['.glb']},
}
CATALOG = {
    'LoadImage': {'input': {'required': {'image': [['old.png'], {}]}}},
    'MockGeometry': {'input': {'required': {'image': ['IMAGE'], 'seed': ['INT'], 'checkpoint': [['model.safetensors'], {}]}}},
    'MockExporter': {'input': {'required': {'mesh': ['MESH']}}, 'output_node': True},
}


def triangle_glb():
    """Minimal real glTF triangle, with positions, indices, and binary buffer."""
    binary = struct.pack('<9f3H', 0,0,0, 1,0,0, 0,1,0, 0,1,2)
    binary += b'\0' * ((-len(binary)) % 4)
    doc = {'asset': {'version':'2.0'}, 'scene':0, 'scenes':[{'nodes':[0]}], 'nodes':[{'mesh':0}],
           'meshes':[{'primitives':[{'attributes':{'POSITION':0},'indices':1}]}],
           'buffers':[{'byteLength':len(binary)}],
           'bufferViews':[{'buffer':0,'byteOffset':0,'byteLength':36},
                          {'buffer':0,'byteOffset':36,'byteLength':6}],
           'accessors':[{'bufferView':0,'componentType':5126,'count':3,'type':'VEC3','min':[0,0,0],'max':[1,1,0]},
                        {'bufferView':1,'componentType':5123,'count':3,'type':'SCALAR'}]}
    data=json.dumps(doc).encode()
    data+=b' '*((-len(data))%4)
    return (struct.pack('<4sII',b'glTF',2,12+8+len(data)+8+len(binary))
            +struct.pack('<I4s',len(data),b'JSON')+data
            +struct.pack('<I4s',len(binary),b'BIN\0')+binary)


@contextlib.contextmanager
def fake_comfy(state):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, value, status=200):
            payload = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.send_response(status)
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            state['requests'].append(('GET', self.path))
            if self.path == '/object_info':
                self.respond(state['catalog'])
            elif self.path == '/history/prompt-test':
                name=state.get('filename','triangle.glb')
                self.respond({'prompt-test': {'status': {'completed':True,'status_str':'success'},
                    'outputs':{'99':{'files':[{'filename':name,'subfolder':'fdm','type':'output'}]}}}})
            elif self.path.startswith('/view?'):
                self.respond(triangle_glb())
            else:
                self.respond({},404)

        def do_POST(self):
            state['requests'].append(('POST', self.path))
            data=self.rfile.read(int(self.headers['Content-Length']))
            if self.path == '/upload/image':
                state['upload_seen']=b'fixture-image' in data
                self.respond({'name':'uploaded.png','subfolder':'fdm'})
            elif self.path == '/prompt':
                state['prompt']=json.loads(data)['prompt']
                self.respond({'prompt_id':'prompt-test'})
            else:
                self.respond({},404)

    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    try:
        with patch.dict(os.environ,{'NO_PROXY':'127.0.0.1','no_proxy':'127.0.0.1'}):
            yield f'http://127.0.0.1:{server.server_port}'
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


class WorkflowRegistry(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.old=Path.cwd()
        os.chdir(self.temp.name)
        self.root=Path.cwd()
        self.cmd('init')
        self.cmd('new','cube','--series','test','--route','parametric')
        self.project=self.root/'projects/test/cube'
        self.api=self.root/'graph.json'
        self.contract=self.root/'contract.json'
        self.bindings=self.root/'bindings.json'
        cli.dump(self.api,GRAPH)
        cli.dump(self.contract,CONTRACT)
        cli.dump(self.bindings,{'front':'{inputs}/original/front.png'})
        (self.project/'references/original/front.png').write_bytes(b'fixture-image')

    def tearDown(self):
        os.chdir(self.old)
        self.temp.cleanup()

    def cmd(self,*args,fail=False):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            if fail:
                with self.assertRaises(SystemExit) as exc:
                    cli.main(list(args))
                self.assertNotEqual(exc.exception.code,0)
                self.assertNotIn('Traceback',err.getvalue())
            else:
                self.assertEqual(cli.main(list(args)),0,err.getvalue())
        return out.getvalue(),err.getvalue()

    def register(self, ref='pixal-test@1.0.0', fail=False, **extra):
        args=['workflow','register',ref,'--api',str(self.api),'--contract',str(self.contract)]
        if extra.get('ui'):
            args+=['--ui',str(extra['ui'])]
        return self.cmd(*args,fail=fail)

    def bind(self,fail=False):
        return self.cmd('workflow','bind','test/cube','geometry','pixal-test@1.0.0','--bindings',str(self.bindings),fail=fail)

    def new_run(self):
        self.cmd('new-run','test/cube')
        return sorted((self.project/'runs').iterdir())[-1]

    def test_inspect_register_list_and_integrity(self):
        data=json.loads(self.cmd('workflow','inspect',str(self.api))[0])
        self.assertEqual(data['node_count'],3)
        self.assertNotIn('old.png',json.dumps(data))
        ui=self.root/'ui.json'
        cli.dump(ui,{'nodes':[]})
        self.register(ui=ui)
        self.register(fail=True)
        data=json.loads(self.cmd('workflow','show','pixal-test@1.0.0')[0])
        self.assertEqual(set(data['metadata']['hashes']),{'api.json','contract.json','ui.json'})
        self.assertTrue(json.loads(self.cmd('workflow','check','pixal-test@1.0.0','--offline')[0])['ok'])
        self.assertEqual(len(json.loads(self.cmd('workflow','list')[0])),1)
        dest=R.directory(self.root,'pixal-test@1.0.0')
        self.assertEqual((dest/'api.json').read_bytes(),self.api.read_bytes())
        (dest/'api.json').write_text('{}',encoding='utf-8')
        self.cmd('workflow','show','pixal-test@1.0.0',fail=True)
        self.assertFalse(json.loads(self.cmd('workflow','list')[0])[0]['ok'])

    def test_bad_api_contract_and_version_rejected(self):
        cli.dump(self.api,{'nodes':[],'links':[]})
        self.register(fail=True)
        cli.dump(self.api,GRAPH)
        for index, edit in enumerate((
            lambda c: c['inputs']['front'].update(target='404.inputs.image'),
            lambda c: c['inputs']['front'].update(target='20.inputs.image'),
            lambda c: c['inputs']['seed'].update(default=True),
            lambda c: c['outputs'].update(nodes=['404']),
            lambda c: c['outputs'].update(local_files=['/tmp/prefix-{run_id}-suffix.glb']),
        )):
            contract=copy.deepcopy(CONTRACT)
            edit(contract)
            cli.dump(self.contract,contract)
            self.register(ref=f'bad@1.0.{index}',fail=True)
        cli.dump(self.contract,CONTRACT)
        self.register(ref='../bad@1.0.0',fail=True)
        self.register(ref='pixal-test@latest',fail=True)
        self.assertEqual(json.loads(self.cmd('workflow','list')[0]),[])

    def test_bind_types_and_snapshot_pin(self):
        self.register()
        cli.dump(self.bindings,{})
        self.bind(fail=True)
        cli.dump(self.bindings,{'front':'{inputs}/original/front.png','seed':'42'})
        self.bind(fail=True)
        cli.dump(self.bindings,{'front':'{inputs}/original/front.png','unknown':1})
        self.bind(fail=True)
        cli.dump(self.bindings,{'front':'{inputs}/original/front.png'})
        self.bind()
        self.cmd('workflow','bind','test/cube','review','pixal-test@1.0.0','--bindings',str(self.bindings),fail=True)
        options=cli.load(self.project/'pipeline.json')['stages']['02_geometry']
        self.assertEqual(options['workflow_ref'],'pixal-test@1.0.0')
        self.assertIn('workflow_registry_sha256',options)
        r=self.new_run()
        snap=cli.load(r/'pipeline.snapshot.json')['stages']['02_geometry']
        self.assertEqual(snap['patches'],{'20.inputs.seed':42})
        self.assertEqual(snap['uploads'],{'12.inputs.image':'{inputs}/original/front.png'})
        self.assertEqual(snap['workflow_registry']['ref'],'pixal-test@1.0.0')
        self.assertEqual((r/'workflow-sources/02_geometry.json').read_bytes(),self.api.read_bytes())
        dest=R.directory(self.root,'pixal-test@1.0.0')
        (dest/'api.json').write_text('{}',encoding='utf-8')
        self.cmd('new-run','test/cube',fail=True)
        self.assertEqual(len(list((self.project/'runs').iterdir())),1)
        self.assertEqual(cli.load(r/'workflow-sources/02_geometry.json'),GRAPH)

    def test_catalog_checks(self):
        self.assertTrue(compatibility(GRAPH,CONTRACT,CATALOG)['ok'])
        catalog=copy.deepcopy(CATALOG)
        catalog.pop('MockGeometry')
        report=compatibility(GRAPH,CONTRACT,catalog)
        self.assertFalse(report['ok'])
        self.assertIn('missing node class',report['issues'][0])
        catalog=copy.deepcopy(CATALOG)
        catalog['MockGeometry']['input']['required']['checkpoint']=[['different.safetensors'],{}]
        self.assertFalse(compatibility(GRAPH,CONTRACT,catalog)['ok'])
        catalog=copy.deepcopy(CATALOG)
        catalog['MockGeometry']['input']['required']['new_field']=['INT']
        self.assertFalse(compatibility(GRAPH,CONTRACT,catalog)['ok'])

    def test_http_registered_run_and_resume_output_contract(self):
        self.register()
        self.bind()
        r=self.new_run()
        args=('test/cube','--run',r.name)
        state={'requests':[],'catalog':copy.deepcopy(CATALOG),'filename':'wrong.obj'}
        with fake_comfy(state) as url:
            cli.dump(self.root/'config.local.json',{'comfyui_url':url})
            report=json.loads(self.cmd('workflow','check','pixal-test@1.0.0','--bindings',str(self.bindings))[0])
            self.assertTrue(report['ok'])
            self.assertEqual(state['requests'],[('GET','/object_info')])
            # Existing run must use its own immutable snapshot even if the registry is now invalid.
            (R.directory(self.root,'pixal-test@1.0.0')/'api.json').write_text('{}',encoding='utf-8')
            self.cmd('run',*args,'--until','geometry',fail=True)
            self.assertTrue(state['upload_seen'])
            self.assertEqual(state['prompt']['12']['inputs']['image'],'fdm/uploaded.png')
            self.assertEqual(state['prompt']['20']['inputs']['seed'],42)
            self.assertEqual(cli.load(r/'manifest.json')['stages']['02_geometry']['prompt_id'],'prompt-test')
            self.assertTrue(cli.load(r/'preflight.02_geometry.json')['ok'])
            self.assertFalse(any(method=='GET' and path.startswith('/view?') for method,path in state['requests']))
            state['filename']='triangle.glb'
            self.cmd('resume',*args,'--until','geometry')
            self.assertEqual(state['requests'].count(('POST','/prompt')),1)
            self.assertEqual(state['requests'].count(('POST','/upload/image')),1)
            self.assertEqual(state['requests'].count(('GET','/object_info')),2)
            self.assertEqual(cli.load(r/'manifest.json')['stages']['02_geometry']['status'],'done')
            self.assertEqual((r/'02_geometry/99-triangle.glb').read_bytes(),triangle_glb())

    def test_v3_generate_source_glb_then_dfam_analysis(self):
        from fdm.adapters.dfam import DFAMAdapter
        from fdm.resources import __file__ as resources
        self.register()
        template=cli.load(Path(resources).parent /
            'templates/workspace/workflows/pipelines/operators.v3.json')
        template['route']='parametric'
        template['stages']['generate']={
            'kind':'comfy', 'depends_on':[],
            'workflow_ref':'pixal-test@1.0.0',
            'bindings':{'front':'{inputs}/original/front.png'},
            'output_bindings':{'source.glb':{'node':'99'}},
            'outputs':[{'path':'source.glb','role':'source-mesh',
                        'format':'glb','units':'unitless'}],
            'timeout':30
        }
        cli.dump(self.project/'pipeline.json',template)
        r=self.new_run()
        state={'requests':[],'catalog':copy.deepcopy(CATALOG),'filename':'triangle.glb'}
        before=json.loads(self.cmd('next','test/cube','--run',r.name)[0])
        self.assertEqual(before['stage'],'generate')
        self.assertEqual(before['action'],'execute_pending_stage')
        self.assertFalse(before['requires_human'])
        def fake_blender(context,args):
            self.assertEqual(args[0],'analyze')
            self.assertEqual(args[1],r/'generate/source.glb')
            cli.dump(args[2],{'schema':'fdm.dfam.analysis.v1',
                               'source_sha256':__import__('hashlib').sha256(
                                   (r/'generate/source.glb').read_bytes()).hexdigest(),
                               'summary':{'objects':1,'vertices':3,'faces':1,
                                          'components':1,'boundary_edges':3,
                                          'non_manifold_edges':3,'degenerate_faces':0}})
        with fake_comfy(state) as url:
            cli.dump(self.root/'config.local.json',{'comfyui_url':url})
            with patch.object(DFAMAdapter,'_blender',side_effect=fake_blender):
                self.cmd('run','test/cube','--run',r.name,'--until','analyze')
        self.assertTrue(state['upload_seen'])
        self.assertEqual((r/'generate/source.glb').read_bytes(),triangle_glb())
        manifest=cli.load(r/'manifest.json')
        self.assertEqual(manifest['stages']['generate']['status'],'done')
        self.assertEqual(manifest['stages']['analyze']['status'],'done')
        self.assertEqual(manifest['stages']['generate']['typed_artifacts'][0]['role'],
                         'source-mesh')
        self.assertEqual(state['requests'].count(('POST','/prompt')),1)
        next_step=json.loads(self.cmd('next','test/cube','--run',r.name)[0])
        self.assertEqual(next_step['stage'],'plan')
        self.assertEqual(next_step['action'],'execute_pending_stage')

    def test_output_mapping_is_fail_closed(self):
        from fdm.adapters.comfyui.output_contract import (
            validate_bindings, resolve_aliases)
        spec={'output_bindings':{'source.glb':{'node':'99'}}}
        outputs=[{'path':'source.glb'}]
        self.assertEqual(validate_bindings(spec,outputs,['99']),{'source.glb':'99'})
        with self.assertRaises(ValueError):
            validate_bindings(spec,outputs,['7'])
        with self.assertRaises(ValueError):
            validate_bindings({'output_bindings':{'../bad.glb':{'node':'99'}}},
                              outputs,['99'])
        with self.assertRaisesRegex(ValueError,'exactly one'):
            resolve_aliases({('99','a'):('99-first.glb',{}),
                             ('99','b'):('99-second.glb',{})},{'source.glb':'99'})
        with self.assertRaisesRegex(ValueError,'exactly one'):
            resolve_aliases({('99','a'):('99-image.png',{})},{'source.glb':'99'})

    def test_preflight_failure_does_not_submit(self):
        self.register()
        self.bind()
        r=self.new_run()
        state={'requests':[],'catalog':{'LoadImage':CATALOG['LoadImage']}}
        with fake_comfy(state) as url:
            cli.dump(self.root/'config.local.json',{'comfyui_url':url})
            self.cmd('run','test/cube','--run',r.name,'--until','geometry',fail=True)
        self.assertEqual(state['requests'],[('GET','/object_info')])
        rec=cli.load(r/'manifest.json')['stages']['02_geometry']
        self.assertEqual(rec['status'],'failed')
        self.assertFalse(rec.get('submission_uncertain'))
        self.assertFalse(cli.load(r/'preflight.02_geometry.json')['ok'])

    def test_untracked_external_image_rejected_before_http(self):
        self.register()
        cli.dump(self.bindings,{'front':str(self.api)})
        self.bind()
        r=self.new_run()
        state={'requests':[],'catalog':CATALOG}
        with fake_comfy(state) as url:
            cli.dump(self.root/'config.local.json',{'comfyui_url':url})
            self.cmd('run','test/cube','--run',r.name,'--until','geometry',fail=True)
        self.assertEqual(state['requests'],[])


if __name__=='__main__':
    unittest.main()
