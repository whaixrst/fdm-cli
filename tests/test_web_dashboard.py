"""Local browser dashboard tests: real HTTP, four PNG inputs and Run snapshot safety."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch
from uuid import uuid4
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import zlib

from fdm import cli
from fdm.core import common as C
from fdm.core.artifact import entries
from fdm.core import pipeline, session
from fdm.adapters.comfyui.registry import register
from fdm.web.server import (DashboardHandler, ThreadingHTTPServer, png_metadata,
                            refs, saved_artifact)


def make_png(width=128, height=128, *, alpha=False):
    def chunk(name, body):
        crc = zlib.crc32(name + body)
        return struct.pack('>I', len(body)) + name + body + struct.pack('>I', crc)
    rgba = b'\x44\x9a\xa5' + (b'\x00' if alpha else b'')
    data = (b'\x00' + rgba * width) * height
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6 if alpha else 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(data))
            + chunk(b'IEND', b''))


class PNGValidation(unittest.TestCase):
    def test_valid_png_dimensions(self):
        self.assertEqual(png_metadata(make_png())['width'], 128)

    def test_bad_signature_size_crc_and_trailing_data(self):
        png = make_png()
        for bad in (b'no image', png[:20], png + b'extra', png[:-5]):
            with self.subTest(bad=bad[:12]):
                with self.assertRaises(ValueError):
                    png_metadata(bad)
        corrupted = bytearray(png)
        corrupted[22] ^= 0xFF
        with self.assertRaises(ValueError):
            png_metadata(bytes(corrupted))
        with self.assertRaises(ValueError):
            png_metadata(make_png(32, 32))


class WebDashboard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.before = Path.cwd()
        os.chdir(self.tmp.name)
        with contextlib.redirect_stdout(__import__('io').StringIO()):
            self.assertEqual(cli.main(['init']), 0)
            self.assertEqual(cli.main(['new', 'huahua', '--series', 'panda']), 0)
        self.root = Path.cwd()
        self.project = C.project(self.root, 'panda/huahua')
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), DashboardHandler)
        self.server.workspace = self.root
        self.server.token = 'test-token-should-not-be-guessed'
        self.server.daemon_threads = True
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        os.chdir(self.before)
        self.tmp.cleanup()

    def request(self, path, data=None, token=True, content_type=None, origin=None):
        headers = {}
        if token and data is not None:
            headers['X-FDM-Token'] = self.server.token
        if content_type:
            headers['Content-Type'] = content_type
        if origin:
            headers['Origin'] = origin
        req = Request('http://127.0.0.1:' + str(self.port) + path,
                      data=data, headers=headers, method='POST' if data is not None else 'GET')
        try:
            with urlopen(req, timeout=5) as response:
                return response.status, response.read(), dict(response.headers)
        except HTTPError as error:
            return error.code, error.read(), dict(error.headers)

    def post_json(self, path, payload, **kwargs):
        code, body, _ = self.request(path, json.dumps(payload).encode(),
                                     content_type='application/json', **kwargs)
        return code, json.loads(body)

    def test_delivery_requires_current_run_and_confirmation(self):
        project='panda/huahua'
        self.post_json('/api/new-run', {'project':project})
        active=json.loads(self.request('/api/session?project=panda%2Fhuahua')[1])['session']['active_run']
        data=dict(project=project,run=active)
        self.assertEqual(self.request('/delivery.js')[0],200)
        self.assertEqual(self.post_json('/api/delivery',data,token=False)[0],403)
        code,value=self.post_json('/api/delivery',data)
        self.assertEqual(code,200,value)
        self.assertFalse(value['manufacturing'])
        self.assertFalse(value['physical_print_verified'])
        self.assertEqual(self.post_json('/api/delivery-diagnose',dict(data,baseline=value['baseline']))[0],400)
        self.assertEqual(self.post_json('/api/delivery-optimize',dict(data,baseline=value['baseline']))[0],400)
        self.assertEqual(self.post_json('/api/delivery-toolpath',dict(data,baseline=value['baseline'],source='comparison',index=0,plate=0))[0],400)
        self.assertEqual(self.post_json('/api/delivery-production-draft',dict(data,baseline=value['baseline']))[0],400)
        self.assertEqual(self.post_json('/api/delivery-production-draft',dict(data,baseline=value['baseline'],confirmed=True))[0],400)
        self.assertEqual(self.post_json('/api/delivery-risk',data,token=False)[0],403)
        self.assertEqual(self.post_json('/api/delivery-risk',dict(data,risk={}))[0],400)
        self.assertEqual(self.post_json('/api/delivery-feedback',dict(data,feedback={}))[0],400)
        self.post_json('/api/new-run', {'project':project})
        self.assertEqual(self.post_json('/api/delivery',data)[0],400)

    def test_mechanical_plan_confirmation(self):
        from test_mechanical import sample
        code, created = self.post_json('/api/projects', dict(route='text', title='Test', name='joint',
            text_kind='mechanical', brief='旋转零件'))
        self.assertEqual(code, 200)
        ident = created['project']
        code, plan = self.post_json('/api/design-plan', dict(project=ident, params=sample()))
        self.assertEqual(code, 200)
        self.assertEqual(plan['actions'], ['csg.build', 'csg.measure', 'csg.rotate'])
        self.assertEqual(json.loads(self.request('/api/design-external?project=misc/joint')[1]), plan)
        for payload in [dict(plan=plan), dict(plan=dict(plan, checks=[]), confirmed=True)]:
            self.assertEqual(self.post_json('/api/design-execute', dict(project=ident, **payload))[0], 400)
        self.assertFalse(list((C.project(self.root, ident) / 'runs').iterdir()))

    def test_design_plan_requires_separate_confirmation(self):
        code, created = self.post_json('/api/projects', dict(route='text', title='Desk', name='desk',
            text_kind='organizer', brief='宽180毫米两个隔层'))
        self.assertEqual(code, 200)
        ident = created['project']
        payload = dict(project=ident, params=dict(bed=[220]*3, program=[['box',0,0,0,180,100,60]]))
        self.assertEqual(self.post_json('/api/design-plan', payload, token=False)[0], 403)
        code, plan = self.post_json('/api/design-plan', payload)
        self.assertEqual(code, 200)
        self.assertEqual(plan['goal']['width'], 180)
        self.assertEqual(json.loads(self.request('/api/design-external?project=misc/desk')[1]), plan)
        self.assertEqual(self.request('/api/capabilities?action=check&name=solid.build')[0], 200)
        for body in (dict(plan=plan), dict(plan=dict(plan, seconds=1000), confirmed=True)):
            self.assertEqual(self.post_json('/api/design-execute', dict(project=ident, **body))[0], 400)
        self.assertFalse(list((C.project(self.root, ident) / 'runs').iterdir()))

    def test_web_setup_outside_workspace_and_switch(self):
        from fdm.core import locations
        from tests.test_run_visibility import source_glb
        with tempfile.TemporaryDirectory() as tmp, patch.object(locations, 'preferences', return_value=self.root/'prefs.json'):
            base = Path(tmp).resolve()
            root, projects = base/'工作空间', base/'model files'
            self.server.workspace = None
            self.assertIsNone(json.loads(self.request('/api/bootstrap')[1])['workspace'])
            self.assertEqual(self.request('/api/projects')[0], 400)
            config = dict(workspace=str(root), projects=str(projects))
            self.assertEqual(self.post_json('/api/workspace', config, token=False)[0], 403)
            self.assertFalse(root.exists())
            self.assertEqual(self.post_json('/api/workspace', config)[0], 200)
            self.assertEqual(json.loads(self.request('/api/bootstrap')[1])['projects'], str(projects))
            data = dict(route='reconstruction', name='huahua', series='panda', title='新项目')
            self.assertEqual(self.post_json('/api/projects', data)[0], 200)
            ident = 'panda/huahua'
            self.assertEqual(C.project(root, ident), projects/ident)
            self.assertEqual(self.post_json('/api/workspace', dict(workspace=str(root)))[0], 200)
            token = self.server.token
            self.assertEqual(self.post_json('/api/projects', dict(data, name='new', directory=''))[0], 200)
            self.assertEqual(C.project(root, 'panda/new'), root/'projects/panda/new')
            self.assertEqual(C.project(root, ident), projects/ident)
            code, result = self.post_json('/api/new-run', dict(project=ident))
            self.assertEqual(code, 200, result)
            run = result['session']['active_run']
            media, body = self.multipart_body(dict(project=ident, run=run, stage='generate'),
                                              [('source.glb', source_glb('i'))])
            self.assertEqual(self.request('/api/import', body, content_type=media)[0], 200)
            self.assertFalse((self.project/'runs'/run).exists())
            with patch.object(Path, 'cwd', return_value=base):
                self.assertEqual(locations.startup(), root)
            with patch.object(Path, 'cwd', return_value=projects/ident):
                self.assertEqual(C.workspace(), root)
            self.assertEqual(self.post_json('/api/workspace', dict(workspace=str(self.root)))[0], 200)
            self.assertNotEqual(token, self.server.token)
            req = Request(f'http://127.0.0.1:{self.port}/api/new-run', b'{}', {'X-FDM-Token': token})
            with self.assertRaises(HTTPError) as error:
                urlopen(req, timeout=5)
            self.assertEqual(error.exception.code, 403)
            self.assertTrue((projects/ident/'runs'/run).is_dir())

    def test_web_setup_rejects_unsafe_or_busy_directory(self):
        from fdm.core import locations
        from fdm.core.runtime import lock
        with patch.object(locations, 'preferences', return_value=self.root/'prefs.json'):
            for path in ('.', str(self.project), str(self.root/'workflows')):
                self.assertEqual(self.post_json('/api/workspace', dict(workspace=path))[0], 400)
            with lock(self.root):
                self.assertEqual(self.post_json('/api/workspace', dict(workspace=str(self.root)))[0], 409)
            self.assertFalse(locations.preferences().exists())
            self.assertEqual(self.server.workspace, self.root)

    def test_web_setup_defers_project_directories_to_creation(self):
        from fdm.core import locations
        from fdm.core.log_policy import log_directories
        from fdm.core.runtime import lock, read_run, WorkspaceLocked
        from fdm.core.run_update import PENDING

        with tempfile.TemporaryDirectory() as tmp, patch.object(locations, 'preferences', return_value=self.root/'prefs.json'):
            base = Path(tmp).resolve()
            root, first, second = base/'workspace', base/'first model', base/'second model'
            second.mkdir()
            self.server.workspace = None
            self.assertEqual(self.post_json('/api/workspace', dict(workspace=str(root)))[0], 200)
            self.assertTrue((root/'workspace.json').is_file())
            self.assertFalse((root/'projects').exists())
            self.assertFalse(first.exists())
            project = dict(route='reconstruction', series='models', title='Model')
            for name, destination in [('first', first), ('second', second)]:
                code, result = self.post_json('/api/projects', dict(project, name=name, directory=str(destination)))
                self.assertEqual(code, 200, result)
                self.assertEqual(result['project'], f'models/{name}')
                self.assertEqual(C.load(destination/'design.json')['id'], result['project'])
                self.assertEqual(C.project(root, result['project']), destination)
            self.assertFalse((root/'projects').exists())
            code, result = self.post_json('/api/projects', dict(project, name='default', directory=''))
            self.assertEqual(code, 200, result)
            self.assertEqual(C.project(root, 'models/default'), root/'projects/models/default')
            self.assertEqual(self.post_json('/api/workspace', dict(workspace=str(self.root)))[0], 200)
            self.assertEqual(self.post_json('/api/workspace', dict(workspace=str(root)))[0], 200)
            code, body, _ = self.request('/api/projects')
            self.assertEqual(code, 200)
            listed = json.loads(body)['projects']
            self.assertEqual({item['id'] for item in listed}, {'models/first', 'models/second', 'models/default'})
            code, result = self.post_json('/api/new-run', dict(project='models/first'))
            self.assertEqual(code, 200, result)
            run_id = result['session']['active_run']
            run = first/'runs'/run_id
            self.assertIn(run/'logs', list(log_directories(root)))
            with patch.object(Path, 'cwd', return_value=first/'references'):
                self.assertEqual(C.workspace(), root)
            (run/PENDING).mkdir()
            with lock(root):
                # Bypass the in-thread shortcut to simulate a separate reader.
                with patch('fdm.core.runtime._held_workspace') as held:
                    held.get.return_value = None
                    with self.assertRaises(WorkspaceLocked):
                        read_run(first, run_id)
            with patch('fdm.core.run_update.recover') as recover:
                read_run(first, run_id)
                recover.assert_called_once()

    def test_web_project_directory_rejects_conflicts(self):
        from fdm.core import locations

        with tempfile.TemporaryDirectory() as tmp, patch.object(locations, 'preferences', return_value=self.root/'prefs.json'):
            base = Path(tmp).resolve()
            taken, stored, link = base/'taken', base/'stored', base/'link'
            taken.mkdir()
            (taken/'keep.txt').write_text('keep', encoding='utf-8')
            project = dict(route='reconstruction', series='panda', title='Model')
            invalid = ['relative', 42, str(taken), str(base/'missing'/'nested'),
                       str(self.root/'profiles'/'model')]
            try:
                link.symlink_to(taken, target_is_directory=True)
            except (OSError, NotImplementedError):
                pass
            else:
                invalid.append(str(link/'nested'))
            for directory in invalid:
                with self.subTest(directory=directory):
                    self.assertEqual(self.post_json('/api/projects', dict(project, name='first', directory=directory))[0], 400)
            self.assertEqual(self.post_json('/api/projects', dict(project, name='first', directory=str(stored)))[0], 200)
            for name, directory in [('first', base/'unused'), ('second', stored), ('parent', base), ('child', stored/'nested')]:
                self.assertEqual(self.post_json('/api/projects', dict(project, name=name, directory=str(directory)))[0], 400)
            self.assertFalse((base/'unused').exists())
            self.assertFalse((base/'missing').exists())
            self.assertEqual([item.name for item in taken.iterdir()], ['keep.txt'])
            self.assertEqual((taken/'keep.txt').read_text(encoding='utf-8'), 'keep')

    def test_web_project_creation_and_snapshot_selection(self):
        payload = dict(title='花花', series='panda', name='new-model', route='reconstruction')
        self.assertEqual(self.post_json('/api/projects', payload, token=False)[0], 403)
        for change in (dict(route='unknown'), dict(name='../bad'), dict(series='CON'), dict(title='  ')):
            self.assertEqual(self.post_json('/api/projects', {**payload, **change})[0], 400)
        for preset, count in [('manual', 10), ('workspace', 8), ('comfy', 10)]:
            data = dict(payload, name=preset, preset=preset)
            if preset == 'comfy':
                self.assertEqual(self.post_json('/api/projects', data)[0], 400)
                self.assertFalse((self.root/'projects/panda/comfy').exists())
                self.configure_comfy(('front', 'left', 'back', 'right'))
                original = (self.project/'pipeline.json').read_bytes()
            status, result = self.post_json('/api/projects', data)
            self.assertEqual(status, 200, result)
            self.assertEqual(self.post_json('/api/projects', data)[0], 400)
            project = C.project(self.root, result['project'])
            self.assertEqual(C.load(project/'design.json')['title'], '花花')
            self.assertFalse(list((project/'runs').iterdir()))
            pipe = pipeline.pipeline(self.root, project, 'reconstruction')
            self.assertEqual(len(pipe['stages']), count)
            if preset == 'comfy':
                self.assertEqual(pipe['stages']['generate']['kind'], 'comfy')
        self.assertEqual((self.project/'pipeline.json').read_bytes(), original)

    def test_web_reference_intake_selects_workflow_before_first_run(self):
        payload = dict(route='reconstruction', title='参考图草模')
        code, result = self.post_json('/api/projects', payload)
        self.assertEqual(code, 200, result)
        ident = result['project']
        self.assertRegex(ident, r'^misc/model-[0-9a-f]{12}$')
        p = C.project(self.root, ident)
        start = dict(project=ident)
        choose = dict(start, expected='manual', mode='comfy')
        status = f'/api/session?project={ident}'
        self.assertEqual(json.loads(self.request(status)[1])['reference_setup'], 'manual')
        self.assertEqual(self.post_json('/api/reference-workflow', choose, token=False)[0], 403)
        before = (p/'pipeline.json').read_bytes()
        self.assertEqual(self.post_json('/api/reference-workflow', choose)[0], 400)
        self.assertEqual((p/'pipeline.json').read_bytes(), before)
        self.assertEqual(self.post_json('/api/reference-workflow', dict(choose, mode='workspace'))[0], 200)
        self.assertEqual(json.loads(self.request(status)[1])['reference_setup'], 'workspace')
        self.assertFalse((p/'pipeline.json').exists())
        self.assertEqual(self.post_json('/api/new-run', dict(start, expected_reference_mode='manual'))[0], 400)
        self.assertFalse(list((p/'runs').iterdir()))

        self.configure_comfy(('front', 'left', 'back', 'right'))
        self.assertEqual(self.post_json('/api/reference-workflow', choose)[0], 400)
        self.assertEqual(self.post_json('/api/reference-workflow', dict(choose, expected='workspace'))[0], 200)
        session = json.loads(self.request(status)[1])
        self.assertEqual(session['reference_setup'], 'comfy')
        required = {item['path'] for item in session['references']['items'] if item['required']}
        self.assertEqual(required, {f'original/{side}.png' for side in ('front','left','back','right')})
        for path in required:
            params = urlencode(dict(project=ident, path=path))
            self.assertEqual(self.request('/api/reference?' + params, make_png(), content_type='image/png')[0], 200)
        code, result = self.post_json('/api/new-run', dict(start, expected_reference_mode='comfy'))
        self.assertEqual(code, 200, result)
        snapshot = p/'runs'/result['run_id']/'pipeline.snapshot.json'
        self.assertEqual(C.load(snapshot)['stages']['generate']['kind'], 'comfy')
        self.assertIsNone(json.loads(self.request(status)[1])['reference_setup'])
        self.assertEqual(self.post_json('/api/reference-workflow', dict(choose, expected='comfy', mode='manual'))[0], 400)
        self.assertEqual(C.load(p/'pipeline.json')['stages']['generate']['kind'], 'comfy')
        self.assertEqual(self.post_json('/api/reference-workflow', dict(choose, project='panda/huahua'))[0], 400)

    def test_visual_plan_http(self):
        from test_candidates import EXTRAS, reference_fixture
        if not EXTRAS:
            self.skipTest('Requires reference extras')
        reference_fixture(self.project / 'references/original')
        fields = dict(project='panda/huahua', params=dict(views=['front','left'],depth=.15,min_iou=.9))
        code, plan = self.post_json('/api/design-plan',fields)
        self.assertEqual(code,200)
        payload = dict(project=fields["project"],plan=plan,confirmed=True)
        self.assertEqual(self.post_json('/api/design-execute',payload,token=False)[0],403)
        self.assertEqual(self.post_json('/api/design-execute',dict(payload,confirmed=False))[0],400)
        code,result=self.post_json('/api/design-execute',payload)
        self.assertEqual(code,200)
        self.assertEqual(result["status"],"candidate")
        self.assertEqual(len(result["trace"]),2)

    def test_reference_candidate_creation_preview_and_selection(self):
        from test_candidates import EXTRAS, reference_fixture
        if not EXTRAS:
            self.skipTest('Requires reference extras')
        reference_fixture(self.project / 'references/original')
        fields = dict(project='panda/huahua', engine='hull', views=['front', 'left'])
        self.assertEqual(self.post_json('/api/candidate-create', fields, token=False)[0], 403)
        self.assertEqual(self.post_json('/api/candidate-create', dict(fields, engine='external'))[0], 400)
        status, result = self.post_json('/api/candidate-create', fields)
        self.assertEqual(status, 200, result)
        key = dict(project=fields['project'], id=result['id'])
        url = '/api/candidate-file?' + urlencode(key)
        self.assertEqual(self.request(url+'&file=design.json')[0], 400)
        self.assertEqual(self.request(url+'&file=source.glb')[1][:4], b'glTF')
        self.assertEqual(self.request(url+'&file=left.png')[1][:4], b'\x89PNG')
        self.assertEqual(self.post_json('/api/candidate-select', key)[0], 400)
        code, selected = self.post_json('/api/candidate-select', dict(key, request_id=uuid4().hex))
        self.assertEqual(code, 200, selected)
        self.assertEqual(selected['session']['active_run'], selected['run_id'])
        self.assertEqual(selected['session']['progress']['stages'][0]['status'], 'awaiting_review')

    def create_assembly_child(self):
        import importlib.util
        if not importlib.util.find_spec('manifold3d'):
            self.skipTest('Requires assembly extras')
        import trimesh
        from fdm.core.project import create_run
        from fdm.core.templates import template_json
        ident = 'panda/huahua'
        C.dump(self.project/'pipeline.json', template_json('workspace', 'workflows/pipelines/operators.v3.json'))
        run = create_run(self.root, ident)
        trimesh.creation.box().export(self.root/'source.glb')
        args = [ident, '--run', run.name]
        with contextlib.redirect_stdout(__import__('io').StringIO()):
            self.assertEqual(cli.main(['import', *args, 'generate', 'source.glb']), 0)
            self.assertEqual(cli.main(['approve', *args, 'generate', '--by', 'fixture', '--note', 'test']), 0)
        body = dict(project=ident, run=run.name, stage='generate', size_mm=60)
        self.assertEqual(self.post_json('/api/assembly-inspect', body, token=False)[0], 403)
        code, result = self.post_json('/api/assembly-inspect', body)
        self.assertEqual(code, 200, result)
        self.assertEqual(result['plan']['height_mm'], 30)
        body.update(plan=result['plan'], request_id=uuid4().hex)
        self.assertEqual(self.post_json('/api/assembly-create', body, token=False)[0], 403)
        code, child = self.post_json('/api/assembly-create', body)
        self.assertEqual(code, 200, child)
        self.assertEqual(child['session']['assembly']['parent_run'], run.name)
        self.assertEqual(self.post_json('/api/assembly-create', body)[1]['run_id'], child['run_id'])
        return child['run_id']

    def test_assembly_inspect_and_fork(self):
        self.create_assembly_child()

    def test_delivery_assembly_layout_uses_verified_parts(self):
        run_id = self.create_assembly_child()
        payload = dict(project='panda/huahua',run=run_id)
        with contextlib.redirect_stdout(__import__('io').StringIO()):
            self.assertEqual(cli.main(['run',payload['project'],'--run',run_id]),0)
        code,data = self.post_json('/api/delivery', payload)
        self.assertEqual(code,200,data)
        self.assertEqual(self.post_json('/api/delivery-prepare',dict(payload,baseline=data['baseline']))[0],400)
        self.assertEqual(self.post_json('/api/delivery-prepare',dict(payload,baseline=data['baseline'],confirmed=True))[0],400)
        self.assertEqual(self.request('/api/delivery-prepared?'+urlencode(dict(payload,baseline=data['baseline'],index=0,digest='stale')))[0],400)
        layout=data['layout']
        self.assertEqual(len(layout['plates']),1)
        left,right=layout['plates'][0]
        self.assertGreaterEqual(right['x_mm'],left['x_mm']+left['size_mm'][0]+layout['spacing_mm'])
        self.assertFalse(data['manufacturing'])
        self.assertFalse(layout['profile_verified'])
        from zipfile import ZipFile
        from xml.etree import ElementTree as ET
        from io import BytesIO
        url='/api/delivery-plate?'+urlencode(dict(payload,baseline=data['baseline'],plate=1))
        self.assertEqual(self.request(url.replace(data['baseline'],'bad'))[0],400)
        self.assertEqual(self.request(url.replace('plate=1','plate=0'))[0],400)
        status,body,_=self.request(url)
        self.assertEqual(status,200,body[:120])
        with ZipFile(BytesIO(body)) as z:
            doc=ET.fromstring(z.read('3D/3dmodel.model'))
            self.assertEqual(doc.get('unit'),'millimeter')
            self.assertEqual(len(doc.findall('.//{*}item')),2)
            for obj,part in zip(doc.findall('.//{*}object'),layout['plates'][0],strict=True):
                points=obj.findall('.//{*}vertex')
                for axis,lo,extent in zip('xyz',[part['x_mm'],part['y_mm'],0],part['size_mm']):
                    values=[float(v.get(axis)) for v in points]
                    self.assertAlmostEqual(min(values),lo)
                    self.assertAlmostEqual(max(values),lo+extent)
        (self.project/'runs'/run_id/'orient/part-01.stl').write_bytes(b'changed')
        self.assertEqual(self.request(url)[0],400)
        self.assertEqual(self.post_json('/api/delivery',payload)[0],400)

    def test_trial_matches_cli_and_rechecks_artifacts(self):
        import sys
        run_id = self.create_assembly_child()
        run = self.project/'runs'/run_id
        args = ['panda/huahua', '--run', run_id]
        C.dump(self.root/'config.local.json', {'bambu_studio_exe': sys.executable})
        for key in ('machine', 'process', 'filament'):
            C.dump(self.root/(key+'.json'), {})
        with contextlib.redirect_stdout(__import__('io').StringIO()):
            self.assertEqual(cli.main(['run', *args]), 0)
        before = (run/'manifest.json').read_bytes()
        with patch('fdm.slicing.estimate.slice_one', return_value=dict(total_g=10, time_s=60,
                   warning=None, support_time_s=None, material_cost=1)), contextlib.redirect_stdout(
                       __import__('io').StringIO()) as out:
            self.assertEqual(cli.main(['assembly', *args, '--estimate', '--presets', '.']), 0)
        payload = dict(project=args[0], run=run_id, estimates='\ufeff'+out.getvalue())
        url = '/api/assembly-trial'
        self.assertEqual(self.post_json(url, payload, token=False)[0], 403)
        for invalid in (None, 'estimates.json', {}, '[]'):
            self.assertEqual(self.post_json(url, dict(payload, estimates=invalid))[0], 400)
        code, sheet = self.post_json(url, payload)
        self.assertEqual(code, 200, sheet)
        self.assertEqual(sheet['estimate_sha256'], hashlib.sha256(payload['estimates'].encode()).hexdigest())
        sheet.update(operator='测试', fit='fits')
        for part in sheet['parts']:
            part.update(choice='candidate', total_g=12, time_s=70)
        payload['measurements'] = json.dumps(sheet, ensure_ascii=False)
        code, result = self.post_json(url, payload)
        self.assertEqual(code, 200, result)
        self.assertEqual(result['totals']['total_g']['delta'], 4)
        for key in ('estimates', 'measurements'):
            (self.root/key).write_bytes(payload[key].encode())
        with contextlib.redirect_stdout(__import__('io').StringIO()) as out:
            self.assertEqual(cli.main(['assembly', *args, '--trial', 'estimates',
                                       '--measurements', 'measurements']), 0)
        self.assertEqual(result, json.loads(out.getvalue()))
        self.assertEqual(self.post_json(url, dict(payload, estimates=payload['estimates']+' '))[0], 400)
        self.assertEqual((run/'manifest.json').read_bytes(), before)
        (run/'orient/part-01.stl').write_bytes(b'changed')
        self.assertEqual(self.post_json(url, payload)[0], 400)

    def test_cad_preview_and_explicit_creation(self):
        from test_cad import BRIEF
        payload = dict(title='转接头', name='duct', route='text', text_kind='engineering', brief=BRIEF)
        _, created = self.post_json('/api/projects', payload)
        ident = created['project']
        fields = dict(project=ident, text=BRIEF)
        self.assertEqual(self.post_json('/api/cad-preview', fields, token=False)[0], 403)
        status, preview = self.post_json('/api/cad-preview', fields)
        self.assertEqual(status, 200)
        runs = self.root / 'projects' / ident / 'runs'
        self.assertFalse(list(runs.iterdir()))
        create = dict(project=ident, cad=preview['cad'], request_id=uuid4().hex)
        stale = dict(create, cad=dict(create['cad'], parameters={}))
        self.assertEqual(self.post_json('/api/cad-create', stale)[0], 400)
        self.assertFalse(list(runs.iterdir()))
        with patch('fdm.core.cad.available', return_value=True):
            code, result = self.post_json('/api/cad-create', create)
            self.assertEqual(code, 200, result)
            self.assertEqual(self.post_json('/api/cad-create', create)[1]['run_id'], result['run_id'])
        manifest = C.load(runs / result['run_id'] / 'manifest.json')
        self.assertTrue(all(s['status'] == 'pending' for s in manifest['stages'].values()))

    def test_text_projects_and_dialogue_only_accept_user_messages(self):
        for kind in ('art', 'engineering'):
            payload = dict(title='示例', name=kind, route='text', text_kind=kind, brief='保持尺寸')
            code, created = self.post_json('/api/projects', payload)
            self.assertEqual(code, 200, created)
            ident = created['project']
            url = '/api/session?' + urlencode({'project': ident})
            state = json.loads(self.request(url)[1])
            self.assertEqual(state['dialogue']['text_kind'], kind)
            self.assertEqual(state['dialogue']['messages'][0]['text'], '保持尺寸')
            body = dict(project=ident, request_id=uuid4().hex,
                        context_id=state['dialogue']['context_id'], text='高度 100 mm')
            self.assertEqual(self.post_json('/api/dialogue', body, token=False)[0], 403)
            self.assertEqual(self.post_json('/api/dialogue', dict(body, role='agent'))[0], 400)
            self.assertEqual(self.post_json('/api/dialogue', body)[0], 200)
            self.assertEqual(self.post_json('/api/dialogue', body)[0], 200)
            self.assertEqual(self.post_json('/api/dialogue', dict(body, request_id=uuid4().hex))[0], 400)
            self.assertEqual(json.loads(self.request(url)[1])['dialogue']['count'], 2)
            status, _ = self.post_json('/api/new-run', {'project': ident})
            self.assertEqual(status, 400 if kind == 'engineering' else 200)

    @unittest.skipUnless(__import__('importlib.util').util.find_spec('numpy')
                         and __import__('importlib.util').util.find_spec('PIL'), 'Needs recolor extras')
    def test_confirmed_proposal_only_runs_frozen_paint(self):
        from PIL import Image
        from tests.test_recolor import cube
        from fdm.recolor import verify_paint
        from fdm.core.execution import execute
        from types import SimpleNamespace
        ident = 'misc/proposal'
        self.cmd_create_paint_fixture(ident, cube, Image)
        project = C.project(self.root, ident)
        run = next((project/'runs').iterdir())
        url = '/api/session?' + urlencode({'project': ident})

        def suggest():
            context_id = json.loads(self.request(url)[1])['dialogue']['context_id']
            msg = dict(project=ident, context_id=context_id, request_id=uuid4().hex, text='按方案上色')
            self.assertEqual(self.post_json('/api/dialogue', msg)[0], 200)
            context_id = json.loads(self.request(url)[1])['dialogue']['context_id']
            data = dict(project=ident, context_id=context_id, request_id=uuid4().hex)
            with patch('fdm.core.assistant.infer', return_value=('按方案上色', 'proposal', 'recolor')):
                code, reply = self.post_json('/api/suggest', data)
                self.assertEqual(code, 200, reply)
            state = json.loads(self.request(url)[1])['dialogue']
            self.assertEqual(state['confirmable_id'], reply['message']['id'])
            return dict(project=ident, run=run.name, context_id=state['context_id'],
                        message_id=state['confirmable_id'], confirmed=True)

        stale = suggest()
        current = suggest()
        endpoint = '/api/confirm-proposal'
        self.assertEqual(self.post_json(endpoint, stale)[0], 400)
        proof = {k: stale[k] for k in ('context_id', 'message_id')}
        with self.assertRaises(ValueError):
            execute(SimpleNamespace(project=ident, run=run.name, target='recolor', proposal=proof))
        self.assertEqual(self.post_json(endpoint, dict(current, confirmed=False))[0], 400)
        self.assertEqual(self.post_json(endpoint, dict(current, target='slice'))[0], 400)
        self.assertEqual(self.post_json(endpoint, current, token=False)[0], 403)
        self.assertFalse((run/'recolor/model.3mf').exists())
        code, job = self.post_json(endpoint, current)
        self.assertEqual(code, 200, job)
        deadline = time.monotonic() + 10
        while job['status'] == 'running' and time.monotonic() < deadline:
            time.sleep(0.03)
            job = json.loads(self.request('/api/job?' + urlencode({'id': job['id']}))[1])
        self.assertEqual(job['status'], 'done', job)
        self.assertEqual(verify_paint(run/'source/source.3mf', run/'recolor/model.3mf'), [1,1]+[2]*10)
        stages = C.load(run/'manifest.json')['stages']
        self.assertEqual(stages['recolor']['confirmed_proposal']['message_id'], current['message_id'])
        self.assertEqual(stages['slice']['status'], 'pending')
        self.assertEqual(self.post_json(endpoint, current)[0], 400)

    def cmd_create_paint_fixture(self, ident, cube, image, *, approve_plan=True):
        C.dump(self.root/'config.local.json', {'local_agent': {'model': 'fixture:1'}})
        self.assertEqual(cli.main(['new', ident.split('/')[1], '--route', 'recolor']), 0)
        project = C.project(self.root, ident)
        image.new('RGBA', (32, 32), (255, 0, 0, 255)).save(project/'references/views/front.png')
        self.assertEqual(cli.main(['new-run', ident]), 0)
        run = next((project/'runs').iterdir())
        cube(self.root/'source.3mf')
        C.dump(self.root/'color-plan.json', {'schema': 'fdm.recolor.views.v1', 'unresolved_slot': 2,
               'palette': {'1': '#FF0000', '2': '#0000FF'},
               'views': [{'image': 'views/front.png', 'direction': 'front', 'box': [0,0,32,32]}]})
        for stage, path in [('source', 'source.3mf'), ('color-plan', 'color-plan.json')]:
            args = [ident, '--run', run.name, stage]
            self.assertEqual(cli.main(['import', *args, path]), 0)
            if stage != 'color-plan' or approve_plan:
                self.assertEqual(cli.main(['approve', *args, '--by', 'fixture', '--note', 'test']), 0)

    @unittest.skipUnless(__import__('importlib.util').util.find_spec('numpy')
                         and __import__('importlib.util').util.find_spec('PIL'), 'Needs recolor extras')
    def test_dashboard_paint_stops_before_separate_slice_confirmation(self):
        from PIL import Image
        from test_recolor import cube
        from fdm.core import dialogue, run_service
        from fdm.recolor import verify_paint

        for auto in (False, True):
            with self.subTest(continue_after_approval=auto):
                ident = 'misc/' + ('with-approval' if auto else 'paint-only')
                self.cmd_create_paint_fixture(ident, cube, Image, approve_plan=not auto)
                project = C.project(self.root, ident)
                run = next((project/'runs').iterdir())
                fields = dict(project=ident, run=run.name)
                context = dialogue.conversation(project)['context_id']
                with patch('fdm.adapters.bambu.adapter.BambuAdapter.execute', side_effect=AssertionError('unexpected slice')) as slicer:
                    if auto:
                        code, body = self.post_json('/api/approve', dict(fields, stage='color-plan',
                                                   context_id=context, **{'continue': True}))
                        job = body.get('job')
                    else:
                        code, job = self.post_json('/api/execute', dict(fields, expected_stage='recolor', context_id=context, confirmed=True))
                    self.assertEqual(code, 200)
                    self.assertIsNotNone(job)
                    deadline = time.monotonic() + 10
                    while job['status'] == 'running' and time.monotonic() < deadline:
                        time.sleep(.03)
                        job = json.loads(self.request('/api/job?' + urlencode({'id': job['id']}))[1])
                    self.assertEqual((job['status'], job['until']), ('done', 'recolor'), job)
                    self.assertEqual(verify_paint(run/'source/source.3mf', run/'recolor/model.3mf'), [1,1]+[2]*10)
                    preview = '/api/paint-preview?' + urlencode(fields)
                    self.assertEqual(self.request(preview+'&source=stale')[0], 400)
                    self.assertEqual(self.request(preview+'&source='+hashlib.sha256((run/'recolor/model.3mf').read_bytes()).hexdigest())[0], 200)
                    before = (run/'manifest.json').read_bytes()
                    self.assertEqual(json.loads(before)['stages']['slice']['status'], 'pending')
                    for extra in ({}, {'expected_stage':'recolor','context_id':context,'confirmed':True},
                                  {'expected_stage':'slice','context_id':context,'confirmed':True}, {'expected_stage':'slice'}):
                        self.assertEqual(self.post_json('/api/execute', dict(fields, **extra))[0], 400)
                    self.assertEqual((run/'manifest.json').read_bytes(), before)
                    slicer.assert_not_called()
                # Building the newly confirmed slicing request alone does not run the slicer.
                current = dialogue.conversation(project)['context_id']
                request = run_service.plan_execution(self.root, ident, run.name, workbench=True,
                                                     expected_stage='slice', context_id=current)
                self.assertEqual((request.context_id, request.until), (current, 'review'))
                dialogue.send(self.root, ident, uuid4().hex, current, '先换耗材')
                with self.assertRaisesRegex(ValueError, 'context changed'):
                    run_service.run_to_gate(self.root, request)
                self.assertEqual((run/'manifest.json').read_bytes(), before)

    def test_region_selection_and_review_bind_source_and_plan(self):
        from importlib.util import find_spec
        from test_recolor import cube
        from fdm.recolor import compile_paint
        from fdm.regions import SCHEMA
        from fdm.core.artifact import sha
        if not find_spec('numpy'):
            self.skipTest('GLB preview requires numpy')
        _, project = self.post_json('/api/projects', dict(title='局部', name='paint', route='recolor'))
        _, run = self.post_json('/api/new-run', {'project': project['project'], 'start': True})
        fields = dict(project=project['project'], run=run['run_id'])
        source = self.root / 'source.3mf'
        compile_paint(cube(self.root / 'blank.3mf'), source, [1]*4 + [2]*8)

        def upload(stage, path):
            mime, data = self.multipart_body(dict(fields, stage=stage), [(path.name, path.read_bytes())])
            self.assertEqual(self.request('/api/import', data, content_type=mime)[0], 200)

        upload('source', source)
        self.assertEqual(self.post_json('/api/approve', dict(fields, stage='source'))[0], 200)
        meta = json.loads(self.request('/api/filaments?' + urlencode(fields))[1])
        self.assertEqual(meta['face_count'], 12)
        query = urlencode(dict(fields, source=sha(source)))
        self.assertEqual(self.request('/api/region-component?' + urlencode(fields) + '&face=0')[0], 400)
        self.assertEqual(json.loads(self.request('/api/region-component?' + query + '&face=0')[1])['faces'], [0, 1])
        spatial = json.loads(self.request('/api/spatial-model?'+urlencode(fields))[1])
        self.assertEqual(spatial['count'], 12)
        def chat():
            return json.loads(self.request('/api/session?'+urlencode(fields))[1])['dialogue']
        status, message = self.post_json('/api/dialogue',dict(project=fields['project'],context_id=chat()['context_id'],
            request_id=uuid4().hex,text='这里改成蓝色',selection=dict(model=spatial['id'],faces=[0,1],protected=[2,3])))
        self.assertEqual(status,200)
        ref = message['message']['selection_id']
        self.assertEqual(json.loads(self.request('/api/selection?'+urlencode(dict(fields,id=ref)))[1])['faces'],[0,1])
        status, candidate = self.post_json('/api/spatial-preview',dict(project=fields['project'],context_id=chat()['context_id']))
        self.assertEqual(status,200)
        self.assertIn('10 面',candidate['summary'])
        self.assertEqual(candidate['comparison']['protected'],2)
        self.assertEqual(candidate['comparison']['painted'],2)
        path = self.root / 'color-plan.json'
        C.dump(path, dict(schema=SCHEMA, source_sha256=sha(source),
                          regions=[dict(name='正面', faces=[0, 1], slot=2)]))
        upload('color-plan', path)
        self.assertEqual(self.request('/api/region-review?' + query + '&plan=old')[0], 400)

        def buffers(url):
            status, glb, _ = self.request(url)
            self.assertEqual(status, 200)
            size = struct.unpack_from('<I', glb, 12)[0]
            start = 28 + size
            return glb[start:start+432], glb[start+432:]

        points, colors = buffers('/api/region-preview?' + query)
        after, preview = buffers('/api/region-review?' + query + '&plan=' + sha(path))
        self.assertEqual(points, after)
        self.assertEqual(preview[:72], struct.pack('<fff', 0, 0, 1)*6)
        self.assertNotEqual(preview[:72], colors[:72])
        self.assertEqual(preview[72:], colors[72:])

    def test_recolor_source_intake_and_legacy_review(self):
        from zipfile import ZipFile
        from test_recolor import cube
        from fdm.core.artifact import sha
        from fdm.core.stage_transactions import commit_stage

        _, created = self.post_json('/api/projects', dict(route='recolor', name='intake', title='导入样件'))
        ident = created['project']
        _, started = self.post_json('/api/new-run', dict(project=ident, start=False))
        fields = dict(project=ident, run=started['run_id'], stage='source')
        session = json.loads(self.request('/api/session?' + urlencode(dict(project=ident)))[1])
        self.assertTrue(session['stage_info']['source']['recolor_source'])
        run = C.project(self.root, ident) / 'runs' / fields['run']
        manifest = run / 'manifest.json'
        blank = cube(self.root / 'blank.3mf')
        multi = self.root / 'source.3mf'
        with ZipFile(blank) as src, ZipFile(multi, 'w') as dest:
            for name in src.namelist():
                raw = src.read(name)
                if name.endswith('.model'):
                    raw = raw.replace(b'<item objectid="1"/>', b'<item objectid="1"/><item objectid="1"/>')
                dest.writestr(name, raw)

        def upload(source):
            mime, data = self.multipart_body(fields, [('source.3mf', source.read_bytes())])
            return self.request('/api/import', data, content_type=mime)

        before = manifest.read_bytes()
        status, body, _ = upload(multi)
        self.assertEqual(status, 400)
        self.assertIn('1 个网格、2 个打印实例', json.loads(body)['error'])
        self.assertEqual(manifest.read_bytes(), before)
        self.assertFalse((run / 'source/source.3mf').exists())

        # An older client could already have registered this source as awaiting_review.
        commit_stage(run, C.load(manifest), 'source', sources=[multi])
        before = manifest.read_bytes()
        def check_source(file):
            return self.request('/api/recolor-source?' + urlencode(dict(fields, source=sha(file))))
        status, body, _ = check_source(multi)
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)['compatible'])
        self.assertEqual(check_source(blank)[0], 400)
        self.assertEqual(upload(multi)[0], 400)  # A retry of the old receipt is still an invalid import.
        self.assertEqual(self.post_json('/api/approve', fields)[0], 400)
        self.assertEqual(before, manifest.read_bytes())

        _, started = self.post_json('/api/new-run', dict(project=ident, start=False))
        fields['run'] = started['run_id']
        self.assertEqual(upload(blank)[0], 200)
        status, body, _ = check_source(blank)
        info = json.loads(body)
        self.assertEqual((status, info['compatible'], info['whole_paint'], info['faces']), (200, True, False, 12))
        self.assertEqual(self.post_json('/api/approve', fields)[0], 200)
        self.assertEqual(before, manifest.read_bytes())

    def test_web_paint_project_and_filaments(self):
        from tests.test_recolor import cube
        payload = dict(title='上色', name='paint', route='recolor')
        code, result = self.post_json('/api/projects', payload)
        self.assertEqual(code, 200)
        ident = result['project']
        path = '/api/reference?' + urlencode({'project': ident, 'path': 'views/front.png'})
        self.assertEqual(self.request(path, make_png(alpha=True), content_type='image/png')[0], 200)
        code, result = self.post_json('/api/new-run', {'project': ident, 'start': True})
        self.assertEqual(code, 200, result)
        fields = dict(project=ident, run=result['run_id'])
        endpoint = '/api/filaments?' + urlencode(fields)
        self.assertEqual(self.request(endpoint)[0], 400)
        source = cube(self.root/'example.3mf')
        mime, body = self.multipart_body(dict(fields, stage='source'), [('source.3mf', source.read_bytes())])
        code, result, _ = self.request('/api/import', body, content_type=mime)
        self.assertEqual(code, 200, result)
        self.assertEqual(json.loads(self.request(endpoint)[1])['colors'], ['#FF0000', '#0000FF'])
        data = json.loads(self.request('/api/session?' + urlencode({'project': ident}))[1])
        self.assertEqual(data['run_references']['items'][0]['path'], 'views/front.png')
        self.assertEqual(data['session']['progress']['total'], 6)
        self.assertEqual(data['session']['progress']['stages'][0]['status'], 'awaiting_review')
        self.assertEqual(self.post_json('/api/approve', dict(fields, stage='source'))[0], 200)
        code, impact = self.post_json('/api/recolor-impact', fields)
        self.assertEqual(code, 200, impact)
        url = '/api/versions?' + urlencode(fields)
        initial = json.loads(self.request(url)[1])
        self.assertEqual(initial['base_sha256'], impact['base_sha256'])
        save = dict(fields, base_sha256=impact['base_sha256'])
        self.assertEqual(self.post_json('/api/version-save', save, token=False)[0], 403)
        code, saved = self.post_json('/api/version-save', save)
        self.assertEqual(code, 200, saved)
        restore = dict(project=ident, version=saved['version'], revision=0)
        self.assertEqual(self.post_json('/api/version-restore', restore)[0], 200)
        self.assertEqual(self.post_json('/api/version-restore', restore)[0], 400)
        self.assertEqual(json.loads(self.request(url)[1])['selected_version'], saved['version'])
        payload = dict(fields, request_id='a'*32, base_sha256=impact['base_sha256'])
        code, branch = self.post_json('/api/fork-recolor', payload)
        self.assertEqual(code, 200, branch)
        self.assertNotEqual(fields['run'], branch['run_id'])
        self.assertEqual(self.post_json('/api/fork-recolor', payload)[1]['run_id'], branch['run_id'])
        child = C.load(C.project(self.root, ident)/'runs'/branch['run_id']/'manifest.json')
        self.assertEqual(child['stages']['source']['status'], 'awaiting_review')
        self.assertEqual(child['stages']['color-plan']['status'], 'pending')
        (C.project(self.root, ident)/'runs'/fields['run']/'source/source.3mf').write_bytes(b'edited')
        self.assertEqual(self.request(endpoint)[0], 400)
        snapshot_fork = dict(project=ident, version=saved['version'], request_id='b'*32)
        code, created = self.post_json('/api/version-fork', snapshot_fork)
        self.assertEqual(code, 200, created)
        self.assertEqual(self.post_json('/api/version-fork', snapshot_fork)[1]['run_id'], created['run_id'])
        restored = C.project(self.root, ident)/'runs'/created['run_id']
        self.assertEqual((restored/'source/source.3mf').read_bytes(), source.read_bytes())

    @unittest.skipUnless(__import__('importlib.util').util.find_spec('numpy'), 'Needs numpy')
    def test_preview_reads_face_colors_not_thumbnail(self):
        from tests.test_recolor import cube
        from fdm.recolor import compile_paint
        from fdm.web.paint_preview import paint_data
        source = cube(self.root/'example.3mf')
        with self.assertRaises(ValueError):
            paint_data(source, preview=True)
        dest = self.root/'painted.3mf'
        compile_paint(source, dest, [1, 1] + [2]*10)
        glb = paint_data(dest, preview=True)
        magic, version, length, size = struct.unpack_from('<4sIII', glb)
        self.assertEqual((magic, version, length), (b'glTF', 2, len(glb)))
        doc = json.loads(glb[20:20 + size])
        offset = 28 + size + doc['bufferViews'][1]['byteOffset']
        self.assertEqual(struct.unpack_from('<3f', glb, offset), (1, 0, 0))
        self.assertEqual(struct.unpack_from('<3f', glb, offset + 6*12), (0, 0, 1))

    def test_bootstrap_and_read_only_session(self):
        code, body, _ = self.request('/api/bootstrap')
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)['token'], self.server.token)
        code, body, _ = self.request('/api/projects')
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)['projects'][0]['id'], 'panda/huahua')
        code, body, _ = self.request('/api/session?project=panda%2Fhuahua')
        data = json.loads(body)
        self.assertEqual(code, 200)
        self.assertEqual(data['session']['progress']['total'], 8)
        self.assertEqual(data['session']['progress']['current_stage'], '01_views')
        self.assertFalse(data['references']['complete'])
        code, body, _ = self.request('/')
        self.assertEqual(code, 200)
        self.assertIn(b'FDM Workbench', body)
        code, body, _ = self.request('/app.js')
        self.assertEqual(code, 200)
        self.assertIn(b'upload', body)

    def test_four_view_upload_run_snapshot_and_safe_replacement(self):
        png = make_png()
        for side in ('front', 'left', 'back', 'right'):
            code, body, _ = self.request('/api/reference?' + urlencode(
                {'project': 'panda/huahua', 'view': side}),
                png, content_type='image/png')
            self.assertEqual(code, 200, body)
            self.assertEqual(json.loads(body)['width'], 128)
        reference = refs(self.project)
        self.assertTrue(reference['complete'])
        self.assertTrue(reference['consistent'])
        code, data = self.post_json('/api/new-run', {'project': 'panda/huahua'})
        self.assertEqual(code, 200, data)
        run_id = data['run_id']
        snapshot = self.project / 'runs' / run_id / 'inputs/original/front.png'
        self.assertEqual(snapshot.read_bytes(), png)
        self.assertEqual(data['session']['active_run'], run_id)
        updated = make_png(160, 160)
        code, body, _ = self.request('/api/reference?' + urlencode(
            {'project': 'panda/huahua', 'view': 'front'}),
            updated, content_type='image/png')
        self.assertEqual(code, 200, body)
        self.assertFalse(json.loads(body)['references']['consistent'])
        self.assertEqual(snapshot.read_bytes(), png)
        history = sorted((self.project / 'assets/reference-history').glob('*/front.png'))
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].read_bytes(), png)
        code, body, _ = self.request('/api/reference?project=panda%2Fhuahua&view=front')
        self.assertEqual(code, 200)
        self.assertEqual(body, updated)
        self.post_json('/api/new-run', {'project': 'panda/huahua'})
        self.post_json('/api/select-run', {'project': 'panda/huahua', 'run': run_id})
        code, session_body, _ = self.request('/api/session?project=panda%2Fhuahua')
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(session_body)['run_references']['items'][0]['path'], 'original/back.png')
        frozen = '/api/reference?' + urlencode({'project': 'panda/huahua', 'run': run_id,
                                               'path': 'original/front.png'})
        self.assertEqual(self.request(frozen)[:2], (200, png))
        self.assertEqual(self.request(frozen, updated, content_type='image/png')[0], 400)
        snapshot.write_bytes(updated)
        self.assertEqual(self.request(frozen)[0], 400)

    def test_real_v3_ten_stage_run_uses_uploaded_views(self):
        from fdm.resources import __file__ as resources
        template = (Path(resources).parent /
                    'templates/workspace/workflows/pipelines/operators.v3.json')
        C.dump(self.project / 'pipeline.json', C.load(template))
        png = make_png()
        for side in ('front', 'left', 'back', 'right'):
            code, body, _ = self.request(
                '/api/reference?' + urlencode({'project': 'panda/huahua', 'view': side}),
                png, content_type='image/png')
            self.assertEqual(code, 200, body)
        code, created = self.post_json('/api/new-run', {'project': 'panda/huahua'})
        self.assertEqual(code, 200, created)
        progress = created['session']['progress']
        self.assertEqual(progress['total'], 10)
        self.assertEqual(progress['stages'][0]['id'], 'generate')
        self.assertEqual(progress['stages'][-1]['id'], 'review')
        self.assertEqual(progress['current_stage'], 'generate')
        self.assertEqual(
            (self.project / 'runs' / created['run_id'] /
             'inputs/original/front.png').read_bytes(), png)

    def configure_comfy(self, names):
        from fdm.resources import __file__ as resources
        template = (Path(resources).parent /
                    'templates/workspace/workflows/pipelines/auto-generation.v3.json')
        graph = {'372': {'class_type': 'FixtureSave', 'inputs': {}}}
        contract = {'schema': 'fdm.comfy.contract.v1', 'inputs': {}, 'outputs': {'nodes': ['372']}}
        for name in names:
            graph[name] = {'class_type': 'LoadImage', 'inputs': {'image': 'fixture.png'}}
            contract['inputs'][name] = {'kind': 'image', 'target': name + '.inputs.image'}
        api = self.root / 'graph.json'
        spec = self.root / 'contract.json'
        C.dump(api, graph)
        C.dump(spec, contract)
        register(self.root, 'pixal3d@1.0.0', api, spec)
        plan = C.load(template)
        if names == ('front',):
            plan['stages']['generate']['bindings'] = {'front': '{inputs}/custom/contact.png'}
            plan['stages']['generate'].pop('equal_size_refs', None)
        C.dump(self.project / 'pipeline.json', plan)

    def test_comfy_pipeline_requires_only_declared_matching_views_before_new_run(self):
        self.configure_comfy(('front', 'left', 'back', 'right'))
        code, err = self.post_json('/api/new-run', {'project': 'panda/huahua'})
        self.assertEqual(code, 400)
        self.assertIn('original/front.png', err['error'])
        with contextlib.redirect_stderr(__import__('io').StringIO()) as stderr:
            with self.assertRaises(SystemExit):
                cli.main(['new-run', 'panda/huahua'])
        self.assertIn(err['error'], stderr.getvalue())
        for side in ('front', 'left', 'back'):
            self.request('/api/reference?' + urlencode(
                {'project': 'panda/huahua', 'view': side}),
                make_png(), content_type='image/png')
        self.request('/api/reference?project=panda%2Fhuahua&view=right',
                     make_png(160, 160), content_type='image/png')
        code, err = self.post_json('/api/new-run', {'project': 'panda/huahua'})
        self.assertEqual(code, 400)
        self.assertIn('same pixel dimensions', err['error'])

    def test_single_view_custom_binding_and_recolor_inputs(self):
        self.configure_comfy(('front',))
        code, body, _ = self.request('/api/session?project=panda%2Fhuahua')
        self.assertEqual(code, 200)
        data = json.loads(body)
        self.assertEqual([x['path'] for x in data['references']['items'] if x['required']],
                         ['custom/contact.png'])
        custom = '/api/reference?' + urlencode({'project': 'panda/huahua', 'path': 'custom/contact.png'})
        self.assertEqual(self.request(custom, make_png(), content_type='image/png')[0], 200)
        self.assertEqual(self.post_json('/api/new-run', {'project': 'panda/huahua'})[0], 200)
        with contextlib.redirect_stdout(__import__('io').StringIO()):
            cli.main(['new', 'ace', '--series', 'ultraman', '--route', 'recolor'])
        top = '/api/reference?' + urlencode({'project': 'ultraman/ace', 'path': 'views/top.png'})
        self.assertEqual(self.request(top, make_png(), content_type='image/png')[0], 400)
        self.assertEqual(self.request(top, make_png(alpha=True), content_type='image/png')[0], 200)
        code, rc = self.post_json('/api/new-run', {'project': 'ultraman/ace'})
        self.assertEqual(code, 200, rc)
        self.assertEqual(self.request(top + '&run=' + rc['run_id'])[0], 200)

    def test_post_commit_session_read_failure_returns_saved_run_id(self):
        payload = {'project': 'panda/huahua', 'request_id': uuid4().hex}
        with patch.object(DashboardHandler, 'session_view', side_effect=OSError('readback failed')):
            code, result = self.post_json('/api/new-run', payload)
        self.assertEqual(code, 200)
        self.assertIn('warning', result)
        self.assertEqual(self.post_json('/api/new-run', payload)[1]['run_id'], result['run_id'])
        self.assertEqual(len(session.runs(self.project)), 1)

    def test_run_poll_does_not_hash_large_artifacts_or_invoke_final_validation(self):
        _, data = self.post_json('/api/new-run', {'project': 'panda/huahua'})
        run = self.project / 'runs' / data['run_id']
        artifact = run / '01_views/generated.txt'
        artifact.write_bytes(b'large-output-test')
        manifest = C.load(run / 'manifest.json')
        manifest['status'] = 'completed'
        for row in manifest['stages'].values():
            row['status'] = 'done'
        manifest['stages']['01_views']['artifacts'] = entries(run, '01_views')
        C.dump(run / 'manifest.json', manifest)
        with patch('fdm.core.run_view.sha', side_effect=AssertionError('unexpected file hash')), \
                patch('fdm.validators.gate.report', side_effect=AssertionError('unexpected deep validation')):
            code, body, _ = self.request('/api/session?project=panda%2Fhuahua')
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)['session']['next']['action'], 'inspect_invalid_evidence')
            pipe = C.load(run / 'pipeline.snapshot.json')
            for name, config in pipe['stages'].items():
                if config['kind'] == 'manual':
                    manifest['stages'][name].update(status='approved', manual_override=False,
                                                    approval={'by': 'fixture', 'note': 'fixture'})
                elif config['kind'] == 'skip':
                    manifest['stages'][name]['status'] = 'skipped'
            C.dump(run / 'manifest.json', manifest)
            code, body, _ = self.request('/api/session?project=panda%2Fhuahua')
        self.assertEqual(code, 200)
        result = json.loads(body)['session']
        self.assertIsNone(result['progress']['stages'][0]['artifacts'][0]['valid'])
        self.assertEqual(result['next']['action'], 'validate_run')

    def test_run_creation_serializes_with_upload_and_replays_request(self):
        original = pipeline.snapshot
        copying = threading.Event()
        release = threading.Event()
        payload = {'project': 'panda/huahua', 'request_id': uuid4().hex}
        url = '/api/reference?project=panda%2Fhuahua&view=front'
        self.assertEqual(self.request(url, make_png(), content_type='image/png')[0], 200)

        def pause(*args, **kwargs):
            original(*args, **kwargs)
            copying.set()
            if not release.wait(timeout=5):
                raise OSError('test timeout')

        with patch.object(pipeline, 'snapshot', pause), ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.post_json, '/api/new-run', payload)
            try:
                self.assertTrue(copying.wait(timeout=4))
                self.assertEqual(session.runs(self.project), [])
                self.assertEqual(self.request(url, make_png(160, 160), content_type='image/png')[0], 409)
                self.assertEqual(self.post_json('/api/new-run', payload)[0], 409)
            finally:
                release.set()
            code, first = pending.result(timeout=6)
        self.assertEqual(code, 200)
        self.assertEqual(self.post_json('/api/new-run', payload)[1]['run_id'], first['run_id'])
        self.assertEqual(len(session.runs(self.project)), 1)

    def test_run_selection_and_reported_artifact_download(self):
        self.post_json('/api/new-run', {'project': 'panda/huahua'})
        first = json.loads(self.request('/api/session?project=panda%2Fhuahua')[1])['session']['active_run']
        self.post_json('/api/new-run', {'project': 'panda/huahua'})
        code, chosen = self.post_json('/api/select-run', {'project': 'panda/huahua', 'run': first})
        self.assertEqual(code, 200)
        self.assertEqual(chosen['session']['active_run'], first)
        run = self.project / 'runs' / first
        source = run / '01_views/results.json'
        source.write_text('{"ok":true}', encoding='utf-8')
        manifest = C.load(run / 'manifest.json')
        manifest['stages']['01_views']['artifacts'] = entries(run, '01_views')
        C.dump(run / 'manifest.json', manifest)
        path = '/api/document?' + urlencode({'project': 'panda/huahua',
                                              'run': first, 'path': '01_views/results.json'})
        code, payload, _ = self.request(path)
        self.assertEqual(code, 200, payload)
        self.assertEqual(json.loads(payload)['text'], '{"ok":true}')
        path = '/api/artifact?' + urlencode({'project': 'panda/huahua',
                                              'run': first, 'path': '01_views/results.json'})
        code, payload, _ = self.request(path)
        self.assertEqual(code, 200)
        self.assertEqual(payload, b'{"ok":true}')
        source.write_text('{"ok":false}', encoding='utf-8')
        self.assertEqual(self.request(path)[0], 400)
        with self.assertRaises(ValueError):
            saved_artifact(self.project, first, '01_views/../design.snapshot.json')

    def test_csrf_origin_and_input_rejection(self):
        body = make_png()
        path = '/api/reference?project=panda%2Fhuahua&view=front'
        self.assertEqual(self.request(path, body, token=False,
                                      content_type='image/png')[0], 403)
        self.assertEqual(self.request(path, body, origin='http://bad.example',
                                      content_type='image/png')[0], 403)
        self.assertEqual(self.request(path, b'not a png',
                                      content_type='image/png')[0], 400)
        self.assertEqual(self.request(path, body,
                                      content_type='application/octet-stream')[0], 400)
        self.assertEqual(self.request('/api/session?project=..%2Fhuahua')[0], 400)
        self.assertEqual(self.request('/api/artifact?project=panda%2Fhuahua'
                                      '&run=bad&path=../../README.md')[0], 400)
        code, body = self.post_json('/api/select-run',
                                    {'project': 'panda/huahua', 'run': '../other'})
        self.assertEqual(code, 400, body)

    def pause_manual_plan(self, *, independent=False):
        from fdm.core.v3 import check_outputs
        from fdm.resources import __file__ as resources
        from tests.test_run_visibility import source_glb
        template = (Path(resources).parent /
                    'templates/workspace/workflows/pipelines/operators.v3.json')
        config = C.load(template)
        if independent:
            stages = config['stages']
            review = stages.pop('review')
            stages['notes'] = {'kind': 'manual', 'depends_on': [], 'outputs': [
                {'path': 'notes.md', 'role': 'notes', 'format': 'md', 'units': 'unitless'}]}
            review['depends_on'].append('notes')
            stages['review'] = review
        C.dump(self.project / 'pipeline.json', config)
        with contextlib.redirect_stdout(__import__('io').StringIO()):
            self.assertEqual(cli.main(['new-run', 'panda/huahua']), 0)
        run = sorted(path for path in (self.project / 'runs').iterdir()
                     if path.is_dir() and not path.name.startswith('.'))[-1]
        pipe = C.load(run / 'pipeline.snapshot.json')
        manifest = C.load(run / 'manifest.json')
        run.joinpath('generate/source.glb').write_bytes(source_glb())
        C.dump(run / 'analyze/analysis.json', {
            'schema': 'fdm.dfam.analysis.v1',
            'summary': {'objects': 2, 'faces': 420, 'components': 2,
                        'boundary_edges': 0, 'non_manifold_edges': 0,
                        'degenerate_faces': 0}})
        C.dump(run / 'plan/manufacturing-plan.json', {
            'schema': 'fdm.dfam.plan.v2', 'decision': 'manual_required',
            'blockers': ['no_safe_geometry_operator'], 'operations': [],
            'reason': 'No narrowly admissible automatic operator'})
        for stage, status in [('generate', 'approved'), ('analyze', 'done'), ('plan', 'done')]:
            record = manifest['stages'][stage]
            record['status'] = status
            record['artifacts'] = entries(run, stage)
            record['typed_artifacts'] = check_outputs(run, stage, pipe['stages'][stage])
            if status == 'approved':
                record.update(manual_override=False,
                              approval={'by': 'tester', 'note': 'Real source review'})
        manifest['status'] = 'paused'
        C.dump(run / 'manifest.json', manifest)
        return run

    def test_repair_confirmation_binds_preview(self):
        from tests.test_run_visibility import source_glb
        from fdm.core.artifact import sha
        run = self.pause_manual_plan()
        candidate = self.project/'assets/repaired/source.glb'
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.write_bytes(source_glb('r'))
        proof = dict(source_sha256=sha(candidate), base_sha256=sha(run/'manifest.json'))
        url = '/api/repair-source?project=panda%2Fhuahua&run='+run.name
        candidate.write_bytes(source_glb('b'))
        with patch('fdm.web.server.continuation_job', return_value=None) as job:
            for body in [{}, proof, dict(proof, source_sha256=sha(candidate), base_sha256='old')]:
                self.assertEqual(self.post_json(url, body)[0], 400)
            job.assert_not_called()
        self.assertEqual(sha(run/'manifest.json'), proof['base_sha256'])
        self.assertFalse((run/'repair-history').exists())
        self.assertEqual(self.request('/api/repair-model?project=panda%2Fhuahua&v='+proof['source_sha256'])[0], 400)

    def test_repair_rename_interruption_and_tampered_replay(self):
        from tests.test_run_visibility import source_glb
        from fdm.core.geometry_repair import submit_repaired_source
        from fdm.core.runtime import load_run
        run = self.pause_manual_plan()
        candidate = self.root/'candidate.glb'
        candidate.write_bytes(source_glb('r'))
        rename = Path.rename

        def interrupt(path, dest):
            if path == run/'.run-update/next/generate':
                raise OSError('after archive rename')
            return rename(path, dest)

        with patch.object(Path, 'rename', interrupt):
            with self.assertRaisesRegex(OSError, 'after archive'):
                submit_repaired_source(self.root, 'panda/huahua', run.name, candidate)
        prepared = run/'.run-update/next/generate/source.glb'
        prepared.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'contents changed'):
            load_run(self.project, run.name)
        self.assertTrue((run/'repair-history/attempt-001/generate/source.glb').exists())
        prepared.write_bytes(candidate.read_bytes())
        _, m, _ = load_run(self.project, run.name)
        self.assertEqual(m['stages']['generate']['status'], 'awaiting_review')
        self.assertEqual((run/'generate/source.glb').read_bytes(), candidate.read_bytes())
        self.assertFalse((run/'.run-update').exists())

    def test_refresh_replay_after_manifest_commit(self):
        from fdm.core.pipeline_refresh import refresh_run_pipeline_if_needed
        from fdm.core.runtime import load_run
        run = self.pause_manual_plan()
        cfg = C.load(self.project/'pipeline.json')
        cfg['stages']['manufacture']['timeout'] = 321
        C.dump(self.project/'pipeline.json', cfg)
        rename = Path.rename

        def interrupt(path, dest):
            if path == run/'.run-update':
                raise OSError('retirement failed')
            return rename(path, dest)

        with patch.object(Path, 'rename', interrupt):
            with self.assertRaisesRegex(OSError, 'retirement'):
                refresh_run_pipeline_if_needed(self.root, 'panda/huahua', run.name)
        saved = (run/'manifest.json').read_bytes()
        _, m, pipe = load_run(self.project, run.name)
        self.assertEqual((run/'manifest.json').read_bytes(), saved)
        self.assertEqual(len(m['pipeline_history']), 1)
        self.assertEqual(pipe['stages']['manufacture']['timeout'], 321)
        self.assertFalse((run/'.run-update').exists())

    def test_interrupted_repair_and_refresh(self):
        from tests.test_run_visibility import source_glb
        from fdm.core.geometry_repair import submit_repaired_source
        from fdm.core.pipeline_refresh import refresh_run_pipeline_if_needed
        from fdm.core.runtime import load_run, lock
        from fdm.core.artifact import sha, checked_artifacts
        run = self.pause_manual_plan()
        candidate = self.root/'candidate.glb'
        candidate.write_bytes(source_glb('r'))
        old = sha(run/'generate/source.glb')
        with patch('fdm.core.geometry_repair.save', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                submit_repaired_source(self.root, 'panda/huahua', run.name, candidate)
        with lock(self.root):
            _, m, _ = load_run(self.project, run.name)
        self.assertEqual(m['stages']['generate']['status'], 'awaiting_review')
        checked_artifacts(run, 'generate', m['stages']['generate']['artifacts'])
        self.assertEqual(sha(run/m['repair_history'][0]['archived']/'generate/source.glb'), old)
        self.assertEqual(m['stages']['plan']['status'], 'pending')
        cfg = C.load(self.project/'pipeline.json')
        cfg['stages']['manufacture']['timeout'] = 123
        C.dump(self.project/'pipeline.json', cfg)
        with patch('fdm.core.pipeline_refresh.save', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                refresh_run_pipeline_if_needed(self.root, 'panda/huahua', run.name)
        _, m, pipe = load_run(self.project, run.name)
        self.assertEqual(pipe['stages']['manufacture']['timeout'], 123)
        self.assertEqual(len(m['pipeline_history']), 1)
        self.assertIsNone(refresh_run_pipeline_if_needed(self.root, 'panda/huahua', run.name))

    def test_repair_preserves_independent_branch_after_source(self):
        from fdm.core.geometry_repair import submit_repaired_source
        from tests.test_run_visibility import source_glb
        run = self.pause_manual_plan(independent=True)
        note = self.root / 'notes.md'
        note.write_text('keep this input')
        self.assertEqual(cli.main(['import', 'panda/huahua', '--run', run.name,
                                  'notes', str(note)]), 0)
        prior = C.load(run / 'manifest.json')['stages']['notes']
        candidate = self.root / 'candidate.glb'
        candidate.write_bytes(source_glb('r'))
        submit_repaired_source(self.root, 'panda/huahua', run.name, candidate)
        current = C.load(run / 'manifest.json')
        self.assertEqual(current['stages']['notes'], prior)
        self.assertEqual((run / 'notes/notes.md').read_bytes(), note.read_bytes())
        self.assertEqual(current['stages']['analyze']['status'], 'pending')

    def test_repair_source_confirms_auto_detected_candidate_in_place(self):
        from tests.test_run_visibility import source_glb
        run = self.pause_manual_plan()
        original = (run / 'generate/source.glb').read_bytes()
        folder = self.project / 'assets' / 'repaired'
        folder.mkdir(parents=True)
        payload = source_glb('r')
        candidate = folder / 'source.glb'
        candidate.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        code, body, _ = self.request('/api/session?project=panda%2Fhuahua')
        info = json.loads(body)['repaired_source']
        self.assertTrue(info['available'])
        self.assertEqual(info['path'], 'assets/repaired/source.glb')
        self.assertEqual(info['bytes'], len(payload))
        self.assertEqual(info['sha256'], digest)
        self.assertFalse(info['matches_source'])
        png = make_png()
        preview_file = self.root / 'candidate_preview.png'
        preview_file.write_bytes(png)
        calls = []

        def fake_views(root, artifact, candidate_digest):
            calls.append((Path(root), Path(artifact), candidate_digest))
            return {name: preview_file for name in ('front', 'left', 'back', 'right')}

        with patch('fdm.web.server.glb_views', side_effect=fake_views):
            code, body, headers = self.request('/api/repair-preview?' + urlencode({
                'project': 'panda/huahua', 'run': run.name, 'view': 'front'}))
            self.assertEqual(code, 200, body)
            self.assertEqual(body, png)
            self.assertEqual(headers.get('Content-Type'), 'image/png')
        self.assertEqual(calls, [(self.root, candidate, digest)])
        code, body, headers = self.request('/api/repair-model?' + urlencode({
            'project': 'panda/huahua', 'run': run.name, 'v': digest}))
        self.assertEqual(code, 200, body)
        self.assertEqual(body, payload)
        self.assertEqual(headers.get('Content-Type'), 'model/gltf-binary')
        path = '/api/repair-source?' + urlencode({'project': 'panda/huahua', 'run': run.name})
        seen = {}

        def fake_execute(args, **kwargs):
            seen.update({'project': args.project, 'run': args.run,
                         'until': args.until, 'retry': args.retry})

        with patch('fdm.core.run_service.execute', side_effect=fake_execute):
            code, data = self.post_json(path, dict(source_sha256=digest, base_sha256=info['base_sha256']))
            self.assertEqual(code, 200, data)
            self.assertEqual(data['run_id'], run.name)
            self.assertTrue(data['approved'])
            self.assertEqual(data['attempt'], 1)
            self.assertEqual(data['source_stage'], 'generate')
            self.assertEqual(data['job']['until'], 'plan')
            deadline = time.time() + 5
            job = data['job']
            while job['status'] == 'running' and time.time() < deadline:
                time.sleep(0.02)
                code, job_body, _ = self.request('/api/job?id=' + job['id'])
                job = json.loads(job_body)
            self.assertEqual(job['status'], 'done', job)
        self.assertEqual(seen, {'project': 'panda/huahua', 'run': run.name,
                                'until': 'plan', 'retry': False})
        self.assertEqual(data['session']['active_run'], run.name)
        manifest = C.load(run / 'manifest.json')
        generate = manifest['stages']['generate']
        self.assertEqual(generate['status'], 'approved')
        self.assertEqual(generate['approval']['by'], 'web')
        self.assertEqual(generate['approval']['note'], '网页人工确认加载修复模型')
        self.assertEqual((run / 'generate/source.glb').read_bytes(), payload)
        self.assertEqual(manifest['stages']['analyze']['status'], 'pending')
        self.assertEqual(manifest['stages']['plan']['status'], 'pending')
        history = manifest['repair_history']
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['previous_source_sha256'],
                         hashlib.sha256(original).hexdigest())
        self.assertEqual(history[0]['source_sha256'], digest)
        archived = run / history[0]['archived'] / 'generate/source.glb'
        self.assertEqual(archived.read_bytes(), original)
        runs = [item for item in (self.project / 'runs').iterdir()
                if item.is_dir() and not item.name.startswith('.')]
        self.assertEqual(len(runs), 1)
        code, body, _ = self.request('/api/session?project=panda%2Fhuahua')
        info = json.loads(body)['repaired_source']
        self.assertTrue(info['matches_source'])
        code, body, _ = self.request(path, b'{}', content_type='application/json')
        self.assertEqual(code, 400, body)
        self.assertIn(b'manual_required', body)
        self.assertEqual(self.request(path, b'{}', token=False,
                                      content_type='application/json')[0], 403)
        self.assertEqual(self.request(path, b'x', content_type='text/plain')[0], 400)
        script = self.request('/app.js')[1]
        for marker in (b'assets/repaired/source.glb', b'/api/repair-source',
                       b'/api/repair-preview', b'/api/repair-model', b'FdmViewer',
                       b'renderSourceCandidateCard', b'renderGenerateSourceCandidate',
                       b'confirmLoadRepair', b'matches_source'):
            self.assertIn(marker, script)
        self.assertNotIn('选择修复后的 GLB'.encode('utf-8'), script)
        self.assertNotIn(b'uploadRepairSource', script)

    def test_repair_source_binary_upload_and_missing_candidate(self):
        from tests.test_run_visibility import source_glb
        run = self.pause_manual_plan()
        original = (run / 'generate/source.glb').read_bytes()
        path = '/api/repair-source?' + urlencode({'project': 'panda/huahua', 'run': run.name})
        code, body, _ = self.request(path, b'{}', content_type='application/json')
        self.assertEqual(code, 400, body)
        self.assertIn(b'assets/repaired/source.glb', body)
        payload = source_glb('b')
        seen = {}

        def fake_execute(args, **kwargs):
            seen.update({'until': args.until, 'retry': args.retry})

        with patch('fdm.core.run_service.execute', side_effect=fake_execute):
            code, body, _ = self.request(path, payload, content_type='model/gltf-binary')
            self.assertEqual(code, 200, body)
            data = json.loads(body)
            self.assertEqual(data['run_id'], run.name)
            self.assertTrue(data['approved'])
            deadline = time.time() + 5
            job = data['job']
            while job['status'] == 'running' and time.time() < deadline:
                time.sleep(0.02)
                code, job_body, _ = self.request('/api/job?id=' + job['id'])
                job = json.loads(job_body)
            self.assertEqual(job['status'], 'done', job)
        self.assertEqual(seen, {'until': 'plan', 'retry': False})
        manifest = C.load(run / 'manifest.json')
        self.assertEqual((run / 'generate/source.glb').read_bytes(), payload)
        self.assertEqual(len(manifest['repair_history']), 1)
        archived = run / manifest['repair_history'][0]['archived'] / 'generate/source.glb'
        self.assertEqual(archived.read_bytes(), original)
        runs = [item for item in (self.project / 'runs').iterdir()
                if item.is_dir() and not item.name.startswith('.')]
        self.assertEqual(len(runs), 1)

    def test_repair_source_refuses_identical_source(self):
        from tests.test_run_visibility import source_glb
        run = self.pause_manual_plan()
        folder = self.project / 'assets' / 'manual-repair'
        folder.mkdir(parents=True)
        payload = source_glb()
        (folder / 'source-topology.glb').write_bytes(payload)
        code, body, _ = self.request('/api/session?project=panda%2Fhuahua')
        info = json.loads(body)['repaired_source']
        self.assertTrue(info['available'])
        self.assertTrue(info['matches_source'])
        path = '/api/repair-source?' + urlencode({'project': 'panda/huahua', 'run': run.name})
        proof = dict(source_sha256=info['sha256'], base_sha256=info['base_sha256'])
        code, body, _ = self.request(path, json.dumps(proof).encode(), content_type='application/json')
        self.assertEqual(code, 400, body)
        self.assertIn(b'matches the source already recorded in run ' + run.name.encode(), body)
        code, body, _ = self.request(path, payload, content_type='model/gltf-binary')
        self.assertEqual(code, 400, body)
        runs = [item for item in (self.project / 'runs').iterdir()
                if item.is_dir() and not item.name.startswith('.')]
        self.assertEqual(len(runs), 1)
        self.assertNotIn('repair_history', C.load(run / 'manifest.json'))
        script = self.request('/app.js')[1]
        self.assertIn(b'matches_source', script)

    def test_session_reports_repair_harness_progress(self):
        run = self.pause_manual_plan()
        code, body, _ = self.request('/api/session?project=panda%2Fhuahua')
        progress = json.loads(body)['repair_progress']
        self.assertEqual(progress['attempts'], 0)
        self.assertIsNone(progress['latest'])
        folder = self.project / 'assets' / 'repair-harness' / ('a' * 64)
        folder.mkdir(parents=True)
        C.dump(folder / 'evaluation.json', {
            'schema': 'fdm.repair-harness.v1', 'ready': True,
            'candidate': {'sha256': 'a' * 64, 'path': 'candidate.glb'},
            'plan': {'decision': 'no_change', 'blockers': []},
            'screen_blockers': [],
            'manufacturability': {
                'wall_samples': {'min_opposing_surface_mm': 1.87},
                'overhang': {'area_ratio': 0.0716}}})
        C.dump(self.project / 'assets' / 'repair-harness' / ('b' * 64) / 'evaluation.json', {
            'schema': 'fdm.repair-harness.v1', 'ready': False,
            'candidate': {'sha256': 'b' * 64},
            'plan': {'decision': 'manual_required', 'blockers': ['wall_thickness_candidate']},
            'screen_blockers': ['wall_thickness_candidate'],
            'manufacturability': {
                'wall_samples': {'min_opposing_surface_mm': 0.25},
                'overhang': {'area_ratio': 0.08}}})
        code, body, _ = self.request('/api/session?project=panda%2Fhuahua')
        progress = json.loads(body)['repair_progress']
        self.assertEqual(progress['attempts'], 2)
        self.assertEqual(progress['ready'], 1)
        self.assertTrue(progress['latest']['ready'] in (True, False))
        self.assertEqual(progress['latest_ready']['sha256'], 'a' * 64)
        self.assertEqual(progress['latest_ready']['wall_min_mm'], 1.87)
        self.assertEqual(progress['latest_ready']['overhang_ratio'], 0.0716)
        self.assertEqual(run.name, json.loads(body)['session']['active_run'])

    def multipart_body(self, fields, files):
        boundary = '----fdmworkbenchtests'
        chunks = []
        for key, value in fields.items():
            chunks.append(('--' + boundary + '\r\n'
                           'Content-Disposition: form-data; name="' + key + '"\r\n\r\n'
                           + value + '\r\n').encode('utf-8'))
        for name, payload in files:
            chunks.append(('--' + boundary + '\r\n'
                           'Content-Disposition: form-data; name="files"; filename="' + name + '"\r\n'
                           'Content-Type: application/octet-stream\r\n\r\n').encode('utf-8'))
            chunks.append(payload)
            chunks.append(b'\r\n')
        chunks.append(('--' + boundary + '--\r\n').encode('utf-8'))
        return 'multipart/form-data; boundary=' + boundary, b''.join(chunks)

    def manual_template_run(self):
        from fdm.resources import __file__ as resources
        template = (Path(resources).parent /
                    'templates/workspace/workflows/pipelines/operators.v3.json')
        C.dump(self.project / 'pipeline.json', C.load(template))
        code, data = self.post_json('/api/new-run', {'project': 'panda/huahua'})
        self.assertEqual(code, 200, data)
        return data['run_id']

    def test_web_import_approve_and_execute_wire_manual_gates(self):
        from tests.test_run_visibility import source_glb
        run_id = self.manual_template_run()
        code, body, _ = self.request('/api/session?project=panda%2Fhuahua')
        session = json.loads(body)
        self.assertEqual(session['stage_info']['generate']['kind'], 'manual')
        self.assertEqual([row['path'] for row in session['stage_info']['generate']['outputs']],
                         ['source.glb'])
        self.assertEqual(session['session']['progress']['stages'][0]['status'], 'pending')
        code, err = self.post_json('/api/execute', {'project': 'panda/huahua', 'run': run_id})
        self.assertEqual(code, 400, err)
        self.assertIn('Cannot execute the next stage now', err['error'])
        media, payload = self.multipart_body(
            {'project': 'panda/huahua', 'run': run_id, 'stage': 'generate'},
            [('other.glb', source_glb('o'))])
        code, body, _ = self.request('/api/import', payload, content_type=media)
        self.assertEqual(code, 400, body)
        self.assertIn(b'Files must match stage outputs', body)
        media, payload = self.multipart_body(
            {'project': 'panda/huahua', 'run': run_id, 'stage': 'generate'},
            [('../source.glb', source_glb('o'))])
        code, body, _ = self.request('/api/import', payload, content_type=media)
        self.assertEqual(code, 400, body)
        glb = source_glb('i')
        media, payload = self.multipart_body(
            {'project': 'panda/huahua', 'run': run_id, 'stage': 'generate'},
            [('source.glb', glb)])
        code, body, _ = self.request('/api/import', payload, content_type=media)
        self.assertEqual(code, 200, body)
        result = json.loads(body)
        self.assertEqual(result['stage'], 'generate')
        self.assertEqual(result['imported'], ['source.glb'])
        self.assertEqual(result['session']['progress']['stages'][0]['status'], 'awaiting_review')
        self.assertEqual(result['session']['next']['action'], 'human_import_and_approve')
        run = self.project / 'runs' / run_id
        self.assertEqual((run / 'generate/source.glb').read_bytes(), glb)
        manifest = C.load(run / 'manifest.json')
        self.assertEqual(manifest['stages']['generate']['status'], 'awaiting_review')
        self.assertEqual(manifest['stages']['generate']['manual_override'], False)
        self.assertNotIn('approval', manifest['stages']['generate'])
        media, payload = self.multipart_body(
            {'project': 'panda/huahua', 'run': run_id, 'stage': 'analyze'},
            [('analysis.json', b'{}')])
        code, body, _ = self.request('/api/import', payload, content_type=media)
        self.assertEqual(code, 400, body)
        self.assertIn(b'Only manual stages', body)
        for bad in ({'project': 'panda/huahua', 'run': run_id, 'stage': 'analyze'},
                    {'project': 'panda/huahua', 'run': run_id, 'stage': 'generate', 'note': 'x' * 2001}):
            code, err = self.post_json('/api/approve', bad)
            self.assertEqual(code, 400, err)
        code, err = self.post_json('/api/approve', {'project': 'panda/huahua', 'run': run_id,
                                                    'stage': 'generate'},
                                   token=False)
        self.assertEqual(code, 403)
        code, body, _ = self.request('/api/approve', json.dumps({
            'project': 'panda/huahua', 'run': run_id, 'stage': 'generate'}).encode(),
            content_type='application/json')
        self.assertEqual(code, 200, body)
        result = json.loads(body)
        self.assertTrue(result['approved'])
        self.assertEqual(result['session']['progress']['stages'][0]['status'], 'approved')
        self.assertEqual(result['session']['next']['action'], 'execute_pending_stage')
        approved = C.load(run / 'manifest.json')['stages']['generate']
        self.assertEqual(approved['approval']['by'], 'web')
        self.assertEqual(approved['approval']['note'], '网页人工确认')
        seen = {}

        def fake_execute(args, **kwargs):
            seen.update({'project': args.project, 'run': args.run, 'until': args.until})
            print('fake stage output line')

        with patch('fdm.core.run_service.execute', side_effect=fake_execute):
            code, err = self.post_json('/api/execute', {'project': 'panda/huahua', 'run': run_id})
            self.assertEqual(code, 200, err)
            job_id = err['id']
            self.assertEqual(err['until'], 'plan')
            deadline = time.time() + 5
            job = err
            while job['status'] == 'running' and time.time() < deadline:
                time.sleep(0.02)
                code, body, _ = self.request('/api/job?id=' + job_id)
                self.assertEqual(code, 200, body)
                job = json.loads(body)
            self.assertEqual(job['status'], 'done', job)
            self.assertIn('fake stage output line', job['output'])
            self.assertEqual(seen, {'project': 'panda/huahua', 'run': run_id, 'until': 'plan'})
        code, body, _ = self.request('/api/session?project=panda%2Fhuahua')
        data = json.loads(body)
        self.assertEqual(data['execution']['id'], job_id)
        self.assertEqual(data['execution']['status'], 'done')
        script = self.request('/app.js')[1]
        for marker in (b'/api/approve', b'/api/import', b'/api/execute', b'/api/job', b'/api/preview',
                       b'/api/validate', b'/api/release', b'renderFinalActions', b'renderRetryForm',
                       b'confirmLoadRepair', b'/api/repair-preview', b'min_opposing_surface_mm'):
            self.assertIn(marker, script)
        self.assertIn('人工确认通过'.encode('utf-8'), script)
        self.assertNotIn('审核人（必填）'.encode('utf-8'), script)

    def test_preview_endpoint_serves_recorded_glb_views_and_rejects_unknown(self):
        from tests.test_run_visibility import source_glb
        run_id = self.manual_template_run()
        media, payload = self.multipart_body(
            {'project': 'panda/huahua', 'run': run_id, 'stage': 'generate'},
            [('source.glb', source_glb('v'))])
        code, body, _ = self.request('/api/import', payload, content_type=media)
        self.assertEqual(code, 200, body)
        run = self.project / 'runs' / run_id
        entry = C.load(run / 'manifest.json')['stages']['generate']['artifacts'][0]
        png = make_png()
        views = {}

        def fake_glb_views(root, artifact, digest):
            self.assertEqual(digest, entry['sha256'])
            folder = self.root / 'runtime' / 'previews' / digest
            folder.mkdir(parents=True, exist_ok=True)
            for name in ('front', 'left', 'back', 'right'):
                path = folder / (name + '.png')
                path.write_bytes(png)
                views[name] = path
            return views

        with patch('fdm.web.server.glb_views', side_effect=fake_glb_views):
            for view in ('front', 'left', 'back', 'right'):
                code, body, headers = self.request('/api/preview?' + urlencode({
                    'project': 'panda/huahua', 'run': run_id,
                    'path': 'generate/source.glb', 'view': view}))
                self.assertEqual(code, 200)
                self.assertEqual(body, png)
                self.assertEqual(headers.get('Content-Type'), 'image/png')
            code, body, _ = self.request('/api/preview?' + urlencode({
                'project': 'panda/huahua', 'run': run_id,
                'path': 'generate/source.glb', 'view': 'top'}))
            self.assertEqual(code, 400)
        code, body, _ = self.request('/api/preview?' + urlencode({
            'project': 'panda/huahua', 'run': run_id,
            'path': 'generate/other.glb', 'view': 'front'}))
        self.assertEqual(code, 400)
        self.assertIn(b'Only recorded Run artifacts', body)
        code, body, headers = self.request('/api/model?' + urlencode({
            'project': 'panda/huahua', 'run': run_id,
            'path': 'generate/source.glb'}))
        self.assertEqual(code, 200)
        self.assertEqual(headers.get('Content-Type'), 'model/gltf-binary')
        self.assertEqual(body, (run / 'generate/source.glb').read_bytes())
        code, body, _ = self.request('/api/model?' + urlencode({
            'project': 'panda/huahua', 'run': run_id,
            'path': 'generate/other.glb'}))
        self.assertEqual(code, 400)
        self.assertIn(b'Only recorded Run artifacts', body)
        # Extra query parameters are ignored; static viewer assets are served locally.
        code, body, _ = self.request('/api/model?' + urlencode({
            'project': 'panda/huahua', 'run': run_id,
            'path': 'generate/source.glb', 'extra': 'x'}))
        self.assertEqual(code, 200)
        for path, marker in (('/viewer.js', b'window.FdmViewer'),
                             ('/vendor/fdm-three.js', b'FdmThree')):
            code, body, headers = self.request(path)
            self.assertEqual(code, 200, path)
            self.assertEqual(headers.get('Content-Type'), 'text/javascript; charset=utf-8')
            self.assertIn(marker, body)
        code, body, headers = self.request('/')
        self.assertIn("connect-src 'self' blob: data:", headers.get('Content-Security-Policy', ''))

    def minimal_manual_pipeline(self):
        C.dump(self.project / 'pipeline.json', {
            'schema': 'fdm.pipeline.v3',
            'route': 'reconstruction',
            'stages': {
                'generate': {
                    'kind': 'manual', 'depends_on': [],
                    'outputs': [{'path': 'source.glb', 'role': 'source-mesh',
                                 'format': 'glb', 'units': 'unitless'}],
                },
                'review': {
                    'kind': 'manual', 'depends_on': ['generate'],
                    'inputs': [{'from_stage': 'generate', 'role': 'source-mesh'}],
                    'outputs': [{'path': 'review.md', 'role': 'review-evidence',
                                 'format': 'md', 'units': 'unitless'}],
                },
            },
        })
        code, data = self.post_json('/api/new-run', {'project': 'panda/huahua'})
        self.assertEqual(code, 200, data)
        return data['run_id']

    def test_review_confirmation_generates_review_md_and_publishes(self):
        from tests.test_run_visibility import source_glb
        run_id = self.minimal_manual_pipeline()
        run = self.project / 'runs' / run_id
        media, payload = self.multipart_body(
            {'project': 'panda/huahua', 'run': run_id, 'stage': 'generate'},
            [('source.glb', source_glb('m'))])
        code, body, _ = self.request('/api/import', payload, content_type=media)
        self.assertEqual(code, 200, body)
        code, body, _ = self.request('/api/approve', json.dumps({
            'project': 'panda/huahua', 'run': run_id, 'stage': 'generate'}).encode(),
            content_type='application/json')
        self.assertEqual(code, 200, body)
        code, body, _ = self.request('/api/approve', json.dumps({
            'project': 'panda/huahua', 'run': run_id, 'stage': 'review',
            'text': '外观、颜色与支撑确认通过'}).encode(),
            content_type='application/json')
        self.assertEqual(code, 200, body)
        result = json.loads(body)
        self.assertEqual(result['review_file'], 'review.md')
        self.assertEqual(result['session']['progress']['stages'][-1]['status'], 'approved')
        review = (run / 'review/review.md').read_text(encoding='utf-8')
        self.assertIn('外观、颜色与支撑确认通过', review)
        self.assertIn(run_id, review)
        self.assertEqual(C.load(run / 'manifest.json')['status'], 'completed')
        self.assertEqual(result['session']['next']['action'], 'validate_run')
        code, body, _ = self.request('/api/validate', json.dumps({
            'project': 'panda/huahua', 'run': run_id}).encode(),
            content_type='application/json')
        self.assertEqual(code, 200, body)
        validation = json.loads(body)['validation']
        self.assertTrue(validation['ok'], validation)
        self.assertTrue((run / 'validation.json').is_file())
        code, body, _ = self.request('/api/release', json.dumps({
            'project': 'panda/huahua', 'run': run_id, 'version': 'v1.0'}).encode(),
            content_type='application/json')
        self.assertEqual(code, 200, body)
        released = json.loads(body)
        self.assertEqual(released['version'], 'v1.0')
        release_dir = self.project / 'releases' / 'v1.0'
        self.assertTrue((release_dir / 'release.json').is_file())
        self.assertTrue((release_dir / 'review/review.md').is_file())
        code, body, _ = self.request('/api/release', json.dumps({
            'project': 'panda/huahua', 'run': run_id, 'version': 'v1.0'}).encode(),
            content_type='application/json')
        self.assertEqual(code, 400, body)
        self.assertIn(b'Release exists', body)

    def test_busy_retry_cannot_refresh_pipeline(self):
        run_id = self.manual_template_run()
        run = self.project/'runs'/run_id
        manifest = C.load(run/'manifest.json')
        manifest['stages']['generate'].update(status='approved', manual_override=False,
                                               approval={'by':'fixture', 'note':'fixture'})
        manifest['stages']['analyze'].update(status='failed', error='interrupted')
        C.dump(run/'manifest.json', manifest)
        cfg = C.load(self.project/'pipeline.json')
        cfg['stages']['analyze']['timeout'] = 876
        C.dump(self.project/'pipeline.json', cfg)
        prior = (run/'pipeline.snapshot.json').read_bytes()
        active = dict(status='running', root=str(self.root))
        with patch.dict('fdm.web.server._JOBS', busy=active):
            code, error = self.post_json('/api/execute', dict(project='panda/huahua', run=run_id,
                                                             retry=True, confirmed_stopped=True))
        self.assertEqual(code, 409, error)
        self.assertEqual(prior, (run/'pipeline.snapshot.json').read_bytes())
        self.assertEqual(manifest, C.load(run/'manifest.json'))
        self.assertFalse((run/'pipeline-history').exists())

    def test_execute_retry_requires_confirmation_and_runs_with_retry(self):
        from fdm.resources import __file__ as resources
        template = (Path(resources).parent /
                    'templates/workspace/workflows/pipelines/operators.v3.json')
        C.dump(self.project / 'pipeline.json', C.load(template))
        code, created = self.post_json('/api/new-run', {'project': 'panda/huahua'})
        self.assertEqual(code, 200, created)
        run_id = created['run_id']
        run = self.project / 'runs' / run_id
        manifest = C.load(run / 'manifest.json')
        manifest['status'] = 'failed'
        manifest['stages']['generate'].update(status='approved', manual_override=False,
                                              approval={'by':'fixture', 'note':'fixture'})
        manifest['stages']['analyze'].update(status='failed', error='Blender failed')
        C.dump(run / 'manifest.json', manifest)
        code, err = self.post_json('/api/execute', {'project': 'panda/huahua', 'run': run_id,
                                                    'retry': True, 'confirmed_stopped': False})
        self.assertEqual(code, 400, err)
        self.assertIn('Confirm the external process', err['error'])
        seen = {}

        def fake_execute(args, **kwargs):
            seen.update({'retry': args.retry, 'until': args.until, 'run': args.run})

        with patch('fdm.core.run_service.execute', side_effect=fake_execute):
            code, job = self.post_json('/api/execute', {'project': 'panda/huahua', 'run': run_id,
                                                        'retry': True, 'confirmed_stopped': True})
            self.assertEqual(code, 200, job)
            deadline = time.time() + 5
            while job['status'] == 'running' and time.time() < deadline:
                time.sleep(0.02)
                code, body, _ = self.request('/api/job?id=' + job['id'])
                job = json.loads(body)
            self.assertEqual(job['status'], 'done', job)
        self.assertEqual(seen, {'retry': True, 'until': 'plan', 'run': run_id})
        manifest = C.load(run / 'manifest.json')
        manifest['stages']['analyze']['prompt_id'] = 'still-running'
        C.dump(run / 'manifest.json', manifest)
        code, err = self.post_json('/api/execute', {'project': 'panda/huahua', 'run': run_id,
                                                    'retry': True, 'confirmed_stopped': True})
        self.assertEqual(code, 400, err)
        self.assertIn('uncertain', err['error'])

    def test_retry_refreshes_changed_failed_stage_pipeline_in_place(self):
        run = self.pause_manual_plan()
        run_id = run.name
        manifest = C.load(run / 'manifest.json')
        outputs = {}
        for stage in ('analyze', 'plan'):
            paths = [run / entry['path'] for entry in manifest['stages'][stage]['artifacts']]
            outputs[stage] = [(path, path.read_bytes()) for path in paths]
            for path in paths:
                path.unlink()
        manifest['status'] = 'failed'
        manifest['stages']['analyze'] = dict(status='failed', error='Blender failed', artifacts=[])
        manifest['stages']['plan'] = dict(status='pending', artifacts=[])
        C.dump(run / 'manifest.json', manifest)
        pipeline = C.load(self.project / 'pipeline.json')
        pipeline['stages']['analyze']['manufacturability']['min_wall_mm'] = 1.7
        C.dump(self.project / 'pipeline.json', pipeline)
        seen = []

        def fake_adapter(w, p, r, m, stage, config):
            seen.append(stage)
            for path, content in outputs[stage]:
                path.write_bytes(content)

        with patch('fdm.core.execution.run_adapter', side_effect=fake_adapter):
            code, job = self.post_json('/api/execute', {'project': 'panda/huahua', 'run': run_id,
                                                        'retry': True, 'confirmed_stopped': True})
            self.assertEqual(code, 200, job)
            deadline = time.time() + 5
            while job['status'] == 'running' and time.time() < deadline:
                time.sleep(0.02)
                code, body, _ = self.request('/api/job?id=' + job['id'])
                job = json.loads(body)
            self.assertEqual(job['status'], 'done', job)
        self.assertEqual(seen, ['analyze', 'plan'])
        self.assertEqual(job['until'], 'plan')
        self.assertEqual(job['run_id'], run_id)
        manifest = C.load(run / 'manifest.json')
        self.assertEqual(len(manifest['pipeline_history']), 1)
        snapshot = C.load(run / 'pipeline.snapshot.json')
        self.assertEqual(snapshot['stages']['analyze']['manufacturability']['min_wall_mm'], 1.7)
        self.assertEqual(manifest['pipeline_history'][0]['changed_stages'], ['analyze'])
        self.assertEqual(manifest['pipeline_history'][0]['reason'], 'retry failed stage')
        self.assertTrue((run / 'pipeline-history/attempt-001/pipeline.snapshot.json').is_file())

    def test_review_rechecks_dialogue_and_run_before_writing(self):
        from tests.test_run_visibility import source_glb
        from fdm.core import dialogue

        run_id = self.manual_template_run()
        fields = dict(project="panda/huahua", run=run_id, stage="generate")
        media, payload = self.multipart_body(fields, [("source.glb", source_glb("c"))])
        self.assertEqual(
            self.request("/api/import", payload, content_type=media)[0], 200
        )
        project = C.project(self.root, fields["project"])
        manifest = project / "runs" / run_id / "manifest.json"
        before = manifest.read_bytes()
        token = dialogue.conversation(project)["context_id"]
        dialogue.send(
            self.root, fields["project"], uuid4().hex, token, "等等，调整孔距"
        )
        with patch("fdm.core.run_service.approve") as approve:
            for old in (token, "", None):
                code, _ = self.post_json("/api/approve", dict(fields, context_id=old))
                self.assertEqual(code, 400)
            self.post_json("/api/new-run", {"project": fields["project"]})
            current = dialogue.conversation(project)["context_id"]
            code, _ = self.post_json("/api/approve", dict(fields, context_id=current))
            self.assertEqual(code, 400)
            approve.assert_not_called()
        self.assertEqual(manifest.read_bytes(), before)

    def test_approval_continue_starts_background_execution_server_side(self):
        from tests.test_run_visibility import source_glb
        run_id = self.manual_template_run()
        media, payload = self.multipart_body(
            {'project': 'panda/huahua', 'run': run_id, 'stage': 'generate'},
            [('source.glb', source_glb('c'))])
        code, body, _ = self.request('/api/import', payload, content_type=media)
        self.assertEqual(code, 200, body)
        seen = {}

        def fake_execute(args, **kwargs):
            seen.update({'retry': args.retry, 'until': args.until, 'run': args.run})

        with patch('fdm.core.run_service.execute', side_effect=fake_execute):
            code, body, _ = self.request('/api/approve', json.dumps({
                'project': 'panda/huahua', 'run': run_id, 'stage': 'generate',
                'continue': True}).encode(), content_type='application/json')
            self.assertEqual(code, 200, body)
            result = json.loads(body)
            self.assertTrue(result['approved'])
            self.assertIsNotNone(result['job'])
            job_id = result['job']['id']
            deadline = time.time() + 5
            job = result['job']
            while job['status'] == 'running' and time.time() < deadline:
                time.sleep(0.02)
                code, body, _ = self.request('/api/job?id=' + job_id)
                job = json.loads(body)
            self.assertEqual(job['status'], 'done', job)
        self.assertEqual(seen, {'retry': False, 'until': 'plan', 'run': run_id})


if __name__ == '__main__':
    unittest.main()
