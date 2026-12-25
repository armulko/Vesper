import json
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import requests  # noqa: E402,F401
from flask import Flask  # noqa: E402

import db as vdb  # noqa: E402
import jobs  # noqa: E402
from routes.chats import chats_bp  # noqa: E402

# Stubbed so the import neither loads torch nor reads data/.
llm_lock = threading.Lock()
LLM_CFG = {}
_settings = types.ModuleType('settings')
_settings.cfg = lambda section, key: '{content}' if section == 'prompts' else None
_settings.get_active_llm_cfg = lambda: LLM_CFG
_manager = types.ModuleType('model_logic.model_manager')
_manager.get_llm = lambda: True
_manager.llm_lock = llm_lock
with mock.patch.dict(sys.modules, {'settings': _settings, 'model_logic.model_manager': _manager}):
    from routes import chat as chat_module


class FakeLlama:
    """requests.post stand-in. The test pushes tokens (or an exception) one at a time."""
    status_code = 200

    def __init__(self):
        self.q = queue.Queue()

    def __call__(self, url, *args, **kwargs):
        if url.endswith('/tokenize'):
            raise OSError('no tokenizer')
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_lines(self):
        while True:
            item = self.q.get(timeout=5)
            if isinstance(item, Exception):
                raise item
            if item is None:
                yield b'data: {"content": "", "stop": true}'
                return
            yield b'data: ' + json.dumps({'content': item}).encode()

    def send(self, *items):
        for item in items:
            self.q.put(item)


class GenerationTest(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp()
        env = mock.patch.dict(os.environ, {'VESPER_DATA_DIR': self.data})
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(shutil.rmtree, self.data, True)
        self.llama = FakeLlama()
        for p in (mock.patch.object(chat_module.requests, 'post', self.llama),
                  mock.patch.object(chat_module, '_LlamaStream', self.llama),
                  mock.patch.object(chat_module, 'FLUSH_INTERVAL', 0),
                  mock.patch.dict(LLM_CFG, clear=True)):
            p.start()
            self.addCleanup(p.stop)

        app = Flask(__name__)
        app.register_blueprint(chats_bp)
        app.register_blueprint(chat_module.chat_bp)
        vdb.init_app(app)
        self.client = app.test_client()

        conn = vdb.connect()
        conn.execute("INSERT INTO characters (name) VALUES ('Char')")
        conn.execute("INSERT INTO personas (name) VALUES ('P')")
        conn.execute("INSERT INTO chats (character_id, persona_id) VALUES (1, 1)")
        conn.commit()
        conn.close()
        self.save([{'isUser': True, 'text': 'hi'}])

    def save(self, history):
        r = self.client.post('/save_chat_history/1', json={'history': history})
        self.assertEqual(r.status_code, 200)

    def history(self):
        return self.client.get('/get_chat_history/1').get_json()

    def start(self, **extra):
        r = self.client.post('/chat', json={'chatId': 1, 'conversationHistory': 'P: hi\n', **extra},
                             buffered=False)
        self.assertEqual(r.status_code, 200)
        return r

    def events(self, response):
        body = b''.join(response.response).decode()
        return [json.loads(line[6:]) for line in body.split('\n') if line.startswith('data: ')]

    def wait_for(self, condition):
        deadline = time.time() + 5
        while not condition():
            self.assertLess(time.time(), deadline, 'timed out')
            time.sleep(0.01)

    def assert_cleaned_up(self):
        self.wait_for(lambda: jobs.get(1) is None)
        self.assertFalse(llm_lock.locked())

    def reply(self):
        h = self.history()
        return h[1]['text'] if len(h) > 1 else None

    def test_disconnect_does_not_stop_generation(self):
        self.start().close()
        self.llama.send('Hel')
        self.wait_for(lambda: self.reply() == 'Hel')     # partial reply is saved
        self.llama.send('lo', None)
        self.assert_cleaned_up()
        self.assertEqual(self.reply(), 'Hello')

    def test_reattach_replays_from_the_start(self):
        self.start().close()
        self.llama.send('a')
        self.wait_for(lambda: self.reply() == 'a')
        self.assertEqual(self.client.get('/chat/status/1').get_json(),
                         {'running': True, 'regenerate': False, 'index': 1})
        stream = self.client.get('/chat/stream/1', buffered=False)
        self.llama.send('b', None)
        events = self.events(stream)
        self.assertEqual(''.join(e.get('token', '') for e in events), 'ab')
        self.assertTrue(events[-1]['done'])
        self.assertEqual(self.client.get('/chat/status/1').get_json(), {'running': False})
        self.assertEqual(self.client.get('/chat/stream/1').status_code, 404)

    def test_saves_and_new_generations_are_rejected_while_running(self):
        stream = self.start()
        for url, body in (('/save_chat_history/1', {'history': []}), ('/clear_chat_history/1', {}),
                          ('/chat', {'chatId': 1, 'conversationHistory': 'x'})):
            self.assertEqual(self.client.post(url, json=body).status_code, 409, url)
        self.llama.send('ok', None)
        self.events(stream)
        self.assertEqual([m['text'] for m in self.history()], ['hi', 'ok'])
        self.save([])

    def test_stop_keeps_partial_text(self):
        stream = self.start()
        self.llama.send('part')
        self.wait_for(lambda: self.reply() == 'part')
        self.assertTrue(self.client.post('/chat/stop/1').get_json()['running'])
        self.llama.send('ignored')
        self.assertTrue(self.events(stream)[-1]['stopped'])
        self.assert_cleaned_up()
        self.assertEqual(self.reply(), 'part')

    def test_regenerate_adds_a_version(self):
        self.save([{'isUser': True, 'text': 'hi'}, {'isUser': False, 'text': 'old', 'mood': 'x'}])
        stream = self.start(regenerate=True)
        self.llama.send('n', 'ew\n\n\nline ', None)
        self.events(stream)
        msg = self.history()[1]
        self.assertEqual((msg['versions'], msg['activeVersion'], msg['text']),
                         (['old', 'new\nline'], 1, 'new\nline'))
        self.assertEqual(len(self.history()), 2)

    def test_error_keeps_partial_text_and_cleans_up(self):
        for error in (RuntimeError('boom'), requests.exceptions.ReadTimeout('slow')):
            with self.subTest(error=error):
                self.save([{'isUser': True, 'text': 'hi'}])
                stream = self.start()
                self.llama.send('half', error)
                self.assertEqual(self.events(stream)[-1], {'error': str(error)})
                self.assert_cleaned_up()
                self.assertEqual(self.reply(), 'half')

    def test_failure_before_any_token_leaves_history_untouched(self):
        self.save([{'isUser': True, 'text': 'hi'}, {'isUser': False, 'text': 'old'}])
        stream = self.start(regenerate=True)
        self.llama.send(RuntimeError('boom'))
        self.events(stream)
        self.assert_cleaned_up()
        self.assertIsNone(self.history()[1]['versions'])

    def test_busy_model(self):
        LLM_CFG['lock_acquire_timeout'] = 0
        with llm_lock:
            events = self.events(self.start())
        self.assertIn('busy', events[-1]['error'])
        self.assert_cleaned_up()

    def test_stop_while_waiting_for_the_model(self):
        with llm_lock:
            stream = self.start()
            self.client.post('/chat/stop/1')
            self.assertTrue(self.events(stream)[-1]['stopped'])
        self.assert_cleaned_up()

    def test_prompt_failure_releases_the_job(self):
        with mock.patch.object(chat_module, 'build_prompt', side_effect=ValueError('bad template')):
            r = self.client.post('/chat', json={'chatId': 1, 'conversationHistory': 'x'})
        self.assertEqual(r.status_code, 500)
        self.assert_cleaned_up()

    def test_db_write_failure_cleans_up(self):
        with mock.patch.object(chat_module._ReplyWriter, 'write', side_effect=OSError('disk full')):
            stream = self.start()
            self.llama.send('x')
            self.assertIn('disk full', self.events(stream)[-1]['error'])
        self.assert_cleaned_up()

    def test_deleted_chat_ends_the_job(self):
        stream = self.start()
        self.client.delete('/delete_chat/1')
        self.llama.send('x')
        self.events(stream)
        self.assert_cleaned_up()

    def test_suggestion_without_chat_id_saves_nothing(self):
        self.llama.send('s', None)
        r = self.client.post('/chat', json={'conversationHistory': 'x'}, buffered=False)
        self.assertEqual(self.events(r)[0], {'token': 's'})
        self.assertFalse(llm_lock.locked())
        self.assertEqual(len(self.history()), 1)


if __name__ == '__main__':
    unittest.main()
