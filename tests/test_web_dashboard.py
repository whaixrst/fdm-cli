"""Local browser dashboard tests: real HTTP, four PNG inputs and Run snapshot safety."""
import contextlib
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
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


if __name__ == '__main__':
    unittest.main()
