import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from flask import Flask  # noqa: E402

import db as vdb  # noqa: E402
from routes.lorebooks import lorebooks_bp  # noqa: E402


class LorebookListTest(unittest.TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp()
        self._env = os.environ.get('VESPER_DATA_DIR')
        os.environ['VESPER_DATA_DIR'] = self.data
        app = Flask(__name__)
        app.register_blueprint(lorebooks_bp)
        vdb.init_app(app)
        self.client = app.test_client()

    def tearDown(self):
        if self._env is None:
            os.environ.pop('VESPER_DATA_DIR', None)
        else:
            os.environ['VESPER_DATA_DIR'] = self._env
        shutil.rmtree(self.data, ignore_errors=True)

    def save(self, name, entries=()):
        r = self.client.post('/save_lorebook', json={'name': name, 'entries': list(entries)})
        return r.get_json()['id']

    def test_empty_book(self):
        self.save('Empty')
        row = self.client.get('/get_lorebooks').get_json()[0]
        self.assertEqual((row['entry_count'], row['character_count'], row['keywords']), (0, 0, []))

    def test_counts_and_keywords(self):
        book = self.save('World', [
            {'keys': ['low', 'dup'], 'priority': 1},
            {'keys': ['high', 'dup'], 'priority': 200, 'enabled': False},
        ])
        self.save('Other', [{'keys': ['x']}])
        conn = vdb.connect()
        conn.execute("INSERT INTO characters (name) VALUES ('A')")
        conn.execute("INSERT INTO characters (name) VALUES ('B')")
        conn.commit()
        conn.close()
        for character in (1, 2):
            self.client.post('/connect_lorebook', json={'character_id': character, 'lorebook_id': book})

        world, other = self.client.get('/get_lorebooks').get_json()
        self.assertEqual((world['entry_count'], world['character_count']), (2, 2))
        self.assertEqual(world['keywords'], ['high', 'dup', 'low'])
        self.assertEqual((other['entry_count'], other['character_count']), (1, 0))
        self.assertEqual(other['keywords'], ['x'])


if __name__ == '__main__':
    unittest.main()
