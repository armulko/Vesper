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

    def test_set_persona_ok_and_auto_connects(self):
        r = self.client.put('/chat/1/persona', json={'persona_id': 2})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()['success'])
        self.assertEqual(self.query('SELECT persona_id FROM chats WHERE id = 1')[0][0], 2)
        links = {tuple(x) for x in self.query('SELECT character_id, persona_id FROM character_personas')}
        self.assertIn((1, 2), links)

    def test_set_persona_already_connected_no_duplicate(self):
        r = self.client.put('/chat/1/persona', json={'persona_id': 1})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(self.query('SELECT * FROM character_personas')), 1)

    def test_set_persona_missing_id(self):
        for body in ({}, {'persona_id': None}, {'persona_id': 'x'}, {'persona_id': 0}):
            r = self.client.put('/chat/1/persona', json=body)
            self.assertEqual(r.status_code, 400, body)

    def test_set_persona_unknown_chat(self):
        r = self.client.put('/chat/99/persona', json={'persona_id': 2})
        self.assertEqual(r.status_code, 404)

    def test_set_persona_unknown_persona(self):
        r = self.client.put('/chat/1/persona', json={'persona_id': 99})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.query('SELECT persona_id FROM chats WHERE id = 1')[0][0], 1)

    def test_persona_characters_has_avatar_field(self):
        r = self.client.get('/persona/1/characters')
        self.assertEqual(r.status_code, 200)
        rows = r.get_json()
        self.assertEqual(len(rows), 1)
        self.assertIn('has_avatar', rows[0])
        self.assertFalse(rows[0]['has_avatar'])


if __name__ == '__main__':
    unittest.main()
