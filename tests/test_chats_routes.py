import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from flask import Flask  # noqa: E402

import db as vdb  # noqa: E402
from routes.chats import chats_bp  # noqa: E402
from routes.personas import personas_bp  # noqa: E402


class ChatRoutesTest(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp()
        self._env = os.environ.get('VESPER_DATA_DIR')
        os.environ['VESPER_DATA_DIR'] = self.data
        app = Flask(__name__)
        app.register_blueprint(chats_bp)
        app.register_blueprint(personas_bp)
        vdb.init_app(app)
        self.client = app.test_client()

        conn = vdb.connect()
        conn.execute("INSERT INTO characters (name) VALUES ('Char')")
        conn.execute("INSERT INTO personas (name) VALUES ('P1')")
        conn.execute("INSERT INTO personas (name) VALUES ('P2')")
        conn.execute('INSERT INTO character_personas VALUES (1, 1)')
        conn.execute("INSERT INTO chats (character_id, persona_id, title) VALUES (1, 1, 'T')")
        conn.commit()
        conn.close()

    def tearDown(self):
        if self._env is None:
            os.environ.pop('VESPER_DATA_DIR', None)
        else:
            os.environ['VESPER_DATA_DIR'] = self._env
        shutil.rmtree(self.data, ignore_errors=True)

    def query(self, sql, args=()):
        conn = vdb.connect()
        try:
            return conn.execute(sql, args).fetchall()
        finally:
            conn.close()

    def test_persona_route_removed(self):
        r = self.client.put('/chat/1/persona', json={'persona_id': 2})
        self.assertIn(r.status_code, (404, 405))
        self.assertEqual(self.query('SELECT persona_id FROM chats WHERE id = 1')[0][0], 1)

    def test_chats_empty_chat_has_zero_count_and_null_last(self):
        rows = self.client.get('/character/1/chats').get_json()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['message_count'], 0)
        self.assertIsNone(rows[0]['last_message'])
        self.assertEqual(rows[0]['persona_name'], 'P1')

    def _add_messages(self, chat_id, msgs, fork_name='main', parent=None):
        conn = vdb.connect()
        cur = conn.execute('INSERT INTO forks (chat_id, parent_fork_id, name) VALUES (?, ?, ?)',
                           (chat_id, parent, fork_name))
        fid = cur.lastrowid
        for seq, (text, is_summary) in enumerate(msgs):
            conn.execute('INSERT INTO messages (fork_id, seq, text, is_user, is_summary) VALUES (?, ?, ?, 0, ?)',
                         (fid, seq, text, is_summary))
        conn.commit()
        conn.close()
        return fid

    def test_chats_message_count_and_last_message(self):
        main = self._add_messages(1, [('hello', 0), ('  line one\n\nline   two ', 0), ('sum', 1)])
        self._add_messages(1, [('x', 0)] * 5, fork_name='alt', parent=main)
        r = self.client.get('/character/1/chats').get_json()[0]
        self.assertEqual(r['message_count'], 2)
        self.assertEqual(r['last_message'], 'line one line two')

    def test_chats_last_message_truncated(self):
        self._add_messages(1, [('a' * 500, 0)])
        r = self.client.get('/character/1/chats').get_json()[0]
        self.assertEqual(len(r['last_message']), 140)
        self.assertTrue(r['last_message'].endswith('\u2026'))

    def test_persona_characters_has_avatar_field(self):
        r = self.client.get('/persona/1/characters')
        self.assertEqual(r.status_code, 200)
        rows = r.get_json()
        self.assertEqual(len(rows), 1)
        self.assertIn('has_avatar', rows[0])
        self.assertFalse(rows[0]['has_avatar'])


if __name__ == '__main__':
    unittest.main()
