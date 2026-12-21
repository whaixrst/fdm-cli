"""Local project dialogue across CLI, Web, and independent Agent processes."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

from fdm import cli
from fdm.core import dialogue
from fdm.core.artifact import sha


class Dialogue(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(folder.name)
        self.ident = 'misc/model'
        self.project = Path.cwd() / 'projects' / self.ident
        self.cmd('init')

    def cmd(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(list(args)), 0)
        return out.getvalue()

    def agent(self, *args):
        return json.loads(self.cmd('agent', self.ident, *args))

    def reject(self, *args):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            self.cmd(*args)
        self.assertEqual(error.exception.code, 1)

    def test_engineering_saves_requirements_and_blocks_mesh_fallback(self):
        self.reject('new', 'model', '--text-kind', 'engineering')
        self.assertFalse(self.project.exists())
        self.cmd('new', 'model', '--text-kind', 'engineering', '--brief', '孔径 40 mm')
        ctx = self.agent('context')
        self.assertEqual(ctx['intent'], 'text')
        self.assertEqual(ctx['messages'][0]['text'], '孔径 40 mm')
        self.assertEqual(ctx['next']['action'], 'cad_unavailable')
        self.assertIsNone(json.loads(self.cmd('plan', self.ident))['pipeline'])
        self.reject('new-run', self.ident, '--route', 'reconstruction')
        self.assertEqual(list((self.project / 'runs').iterdir()), [])
        self.assertEqual(json.loads(self.cmd('session', self.ident, '--json'))['next']['action'],
                         'cad_unavailable')

    def test_bound_reply_and_idempotency_across_processes(self):
        self.cmd('new', 'model', '--text-kind', 'art', '--brief', '原创摆件')
        ctx = self.agent('context')
        self.assertEqual(ctx['text_kind'], 'art')
        request = uuid4().hex
        payload = ('send', '--context-id', ctx['context_id'], '--request-id', request, '--text', '保持几何')
        receipt = self.agent(*payload)
        self.assertEqual(self.agent(*payload), receipt)
        self.reject('agent', self.ident, *payload[:-1], 'changed')
        updated = self.agent('context')
        reply = ('reply', '--context-id', updated['context_id'], '--request-id', uuid4().hex,
                 '--to', request, '--text', '需要多大？', '--kind', 'clarify')
        output = subprocess.check_output([sys.executable, '-m', 'fdm.cli', 'agent', self.ident, *reply])
        self.assertEqual(json.loads(output), self.agent(*reply))
        final = self.agent('context')
        self.assertIsNone(final['pending_id'])
        self.assertEqual([row['role'] for row in final['messages']], ['user', 'user', 'agent'])
        self.assertFalse(list((self.project / 'runs').iterdir()))

    def test_stale_reply_and_preview_only(self):
        self.cmd('new', 'model', '--route', 'recolor', '--brief', '换配色')
        before = self.agent('context')
        self.cmd('new-run', self.ident)
        run = next((self.project / 'runs').iterdir())
        original = sha(run / 'manifest.json')
        reply = ('reply', '--to', before['pending_id'], '--request-id', uuid4().hex,
                 '--text', '先确认原件', '--kind', 'proposal', '--target', 'color-plan', '--context-id')
        self.reject('agent', self.ident, *reply, before['context_id'])
        current = self.agent('context')
        self.assertEqual(current['intent'], 'edit')
        self.assertFalse(current['execution_authorized'])
        self.assertTrue(current['capabilities']['stage_proposal'])
        self.assertEqual(current['stages'][0]['output_roles'], ['source-project'])
        self.reject('agent', self.ident, *reply[:-2], 'not-a-stage', '--context-id', current['context_id'])
        row = self.agent(*reply, current['context_id'])['message']
        self.assertEqual(row['impact']['target_order'], ['source', 'color-plan'])
        self.assertEqual(row['impact']['affected'][-1], 'review')
        self.assertEqual(row['binding']['run_id'], run.name)
        self.assertEqual(sha(run / 'manifest.json'), original)

    def test_old_project_is_read_only_until_first_message_and_invalid_history_preserved(self):
        self.cmd('new', 'model')
        context = self.agent('context')
        self.assertEqual(context['intent'], 'reference')
        path = self.project / 'session/dialogue.json'
        self.assertFalse(path.exists())
        path.write_text('{"schema":"unknown"}')
        with self.assertRaises(ValueError):
            dialogue.send(Path.cwd(), self.ident, uuid4().hex, context['context_id'], 'hello')
        self.assertEqual(path.read_text(), '{"schema":"unknown"}')

    def test_local_model_is_opt_in_and_bound_to_original_context(self):
        from unittest.mock import patch
        from fdm.core import common as C
        self.cmd('new', 'model', '--brief', '保持尺寸')
        state = self.agent('context')
        args = ('suggest', '--request-id', uuid4().hex, '--context-id', state['context_id'])
        with patch('fdm.core.assistant._json') as http:
            self.reject('agent', self.ident, *args)
            http.assert_not_called()
        C.dump(Path('config.local.json'), {'local_agent': {'model': 'fixture:1'}})

        def change_while_thinking(*_):
            dialogue.send(Path.cwd(), self.ident, uuid4().hex, state['context_id'], '新要求')
            return '过期回复', 'answer', None

        with patch('fdm.core.assistant.infer', side_effect=change_while_thinking):
            self.reject('agent', self.ident, *args)
        current = self.agent('context')
        self.assertEqual(current['messages'][-1]['text'], '新要求')
        self.assertEqual(current['count'], 2)

    def test_structured_reply_validation_and_replay(self):
        from unittest.mock import patch
        from fdm.core import common as C
        self.cmd('new', 'model', '--text-kind', 'engineering', '--brief', '转接头')
        C.dump(Path('config.local.json'), {'local_agent': {'model': 'fixture:1'}})
        state = self.agent('context')
        args = ('suggest', '--request-id', uuid4().hex, '--context-id', state['context_id'])
        tags = {'models': [{'name': 'fixture:1'}]}
        for invalid in ({'done': False}, {'done': True, 'message': {'content': 'malformed'}},
                        {'done': True, 'message': {'content': '{"action":"recolor","text":"x"}'}},
                        {'done': True, 'message': {'content': '{"action":"answer","text":"x","argv":[]}'}}):
            with patch('fdm.core.assistant._json', side_effect=[tags, invalid]):
                self.reject('agent', self.ident, *args)
            self.assertEqual(self.agent('context')['count'], 1)
        valid = {'done': True, 'message': {'content': '{"action":"clarify","text":"内径是多少？"}'}}
        with patch('fdm.core.assistant._json', side_effect=[tags, valid]) as http:
            receipt = self.agent(*args)
            self.assertEqual(self.agent(*args), receipt)
            self.assertEqual(http.call_count, 2)
            self.assertEqual(receipt['message']['local_model'], 'fixture:1')
            request = http.call_args.args[2]
            self.assertNotIn('recolor', request['format']['properties']['action']['enum'])
            self.assertNotIn(str(self.project), json.dumps(request))
        self.assertFalse(list((self.project / 'runs').iterdir()))
