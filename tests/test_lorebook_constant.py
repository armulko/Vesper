import json
import sqlite3
import sys
import types
import unittest
from unittest.mock import patch

stub = types.ModuleType('model_logic.model_manager')
stub.get_llm = stub.llm_lock = None
sys.modules.setdefault(stub.__name__, stub)

import db
from routes import chat, lorebooks


class ConstantEntryTest(unittest.TestCase):
    def test_constant_entry_fires_without_keys(self):
        conn = sqlite3.connect(':memory:')
        conn.row_factory = sqlite3.Row
        db.init_db(conn)
        conn.execute("INSERT INTO lorebooks (name, scan_depth) VALUES ('b', 4)")
        lorebooks._insert_entries(conn, 1, [
            {'content': 'always', 'constant': True},
            {'content': 'keyed', 'keys': ['nope']},
        ])
        conn.execute('PRAGMA foreign_keys = OFF')
        conn.execute('INSERT INTO character_lorebooks VALUES (1, 1)')
        with patch.object(chat, 'get_db', return_value=conn):
            result = chat.scan_lorebooks(1, ['hello'], len, total_token_budget=0)
        self.assertEqual(result, ('', 'always'))


if __name__ == '__main__':
    unittest.main()
