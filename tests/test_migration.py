import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import db as vdb  # noqa: E402
import migration  # noqa: E402

JPG_A = b'\xff\xd8\xff\xe0CHARACTER-1001'
JPG_S = b'\xff\xd8\xff\xe0CHARACTER-STR'
JPG_P = b'\xff\xd8\xff\xe0PERSONA-2001'
JPG_PS = b'\xff\xd8\xff\xe0PERSONA-STR'
NOTES = 'Заметка: не забывать про {{char}}.\r\nВторая строка — ёжик\n'

CHARS = [
    {"vesper": {"id": 1001, "has_avatar": True, "default_avatar": "2.svg", "draft": "черновик"},
     "spec": "chara_card_v2", "spec_version": "2.0", "future_field": {"a": [1, 2]},
     "data": {"name": "Алиса", "description": "Описание ✨", "personality": "", "scenario": "Сцена",
              "first_mes": "Привет!", "mes_example": "", "creator_notes": "", "system_prompt": "",
              "post_history_instructions": "", "alternate_greetings": ["Здравствуй", "Hello"],
              "character_book": {"entries": [
                  {"keys": ["меч"], "content": "Старый меч", "enabled": True, "priority": 5}]},
              "tags": ["тег"], "creator": "me", "character_version": "1",
              "extensions": {"depth_prompt": {"depth": 0, "prompt": ""}, "x_unknown": {"k": "значение"}},
              "unknown_data_key": 42},
     "id": 1001, "has_avatar": True, "name": "Алиса"},
    {"id": "abc-старый", "name": "Строковый", "description": "flat card", "tags": ["a"]},
    {"name": "Безымянный"},
    {"vesper": {"id": 1001}, "data": {"name": "Дубликат", "description": "dup id"}},
    {"name": "Безымянный"},
]
PERSONAS = [
    {"name": "Тео", "description": "Студент", "id": 2001, "has_avatar": True, "default_avatar": "1.svg"},
    {"name": "Строка", "description": "", "id": "p-x"},
]
HISTORY = [
    {"isUser": False, "rawVersions": ["Привет!"], "text": "Привет!", "mood": "радость"},
    {"isUser": True, "text": "тест"},
    {"activeVersion": 1, "isUser": False, "text": "*Здравствуй*", "versions": ["Привет", "*Здравствуй*"],
     "isArchived": True, "custom": {"deep": ["x"]}},
]


def write(path, content, binary=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb' if binary else 'w', **({} if binary else {'encoding': 'utf-8', 'newline': ''})) as f:
        f.write(content)


def make_data(root):
    write(os.path.join(root, 'characters.json'), json.dumps(CHARS, ensure_ascii=False, indent=2))
    write(os.path.join(root, 'personas.json'), json.dumps(PERSONAS, ensure_ascii=False))
    write(os.path.join(root, 'app_state.json'), json.dumps({"currentPersonaId": 2001}))
    write(os.path.join(root, 'histories', '1001.json'), json.dumps(HISTORY, ensure_ascii=False))
    write(os.path.join(root, 'histories', 'abc-старый.json'), '[{"isUser": true, "text": "да"}, "junk"]')
    write(os.path.join(root, 'histories', 'orphan.json'), '[]')
    write(os.path.join(root, 'notes', '1001.txt'), NOTES)
    write(os.path.join(root, 'avatars', 'characters', '1001.jpg'), JPG_A, True)
    write(os.path.join(root, 'avatars', 'characters', 'abc-старый.jpg'), JPG_S, True)
    write(os.path.join(root, 'avatars', 'personas', '2001.jpg'), JPG_P, True)
    write(os.path.join(root, 'avatars', 'personas', 'p-x.jpg'), JPG_PS, True)
    for n in (1, 2, 3):
        write(os.path.join(root, 'avatars', 'default', '%d.svg' % n), '<svg/>')


def tree_hashes(root, skip=('vesper.db', 'vesper.db-wal', 'vesper.db-shm')):
    out = {}
    for d, _, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            rel = os.path.relpath(p, root)
            with open(p, 'rb') as fh:
                out[rel] = hashlib.sha1(fh.read()).hexdigest()
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='vesper-test-')
        self.data = os.path.join(self.tmp, 'data')
        make_data(self.data)
        self._env = os.environ.get('VESPER_DATA_DIR')
        os.environ['VESPER_DATA_DIR'] = self.data
        vdb._checked.clear()

    def tearDown(self):
        if self._env is None:
            os.environ.pop('VESPER_DATA_DIR', None)
        else:
            os.environ['VESPER_DATA_DIR'] = self._env
        shutil.rmtree(self.tmp, ignore_errors=True)

    def con(self):
        c = vdb.connect(os.path.join(self.data, 'vesper.db'))
        self.addCleanup(c.close)
        return c

    def migrate(self, **kw):
        return migration.migrate(self.data, **kw)


class MigrationTests(Base):
    def test_counts_and_contents(self):
        rep = self.migrate()
        c = self.con()
        self.assertEqual(c.execute('select count(*) from characters').fetchone()[0], 5)
        self.assertEqual(c.execute('select count(*) from personas').fetchone()[0], 2)
        self.assertEqual(c.execute('select count(*) from chats').fetchone()[0], 2)
        self.assertEqual(c.execute('select count(*) from messages').fetchone()[0], 4)  # 3 + 1 (junk skipped)
        a = c.execute('select * from characters where id = 1001').fetchone()
        self.assertEqual(a['name'], 'Алиса')
        self.assertEqual(a['draft'], 'черновик')
        self.assertEqual(a['default_avatar'], '2.svg')
        self.assertEqual(json.loads(a['alternate_greetings']), ['Здравствуй', 'Hello'])
        self.assertEqual(json.loads(a['extensions'])['x_unknown'], {'k': 'значение'})
        self.assertEqual(json.loads(a['raw']), CHARS[0])          # nothing lost, incl. unknown keys
        self.assertEqual(json.loads(a['raw'])['data']['unknown_data_key'], 42)
        lb = c.execute('select * from lorebooks').fetchall()
        self.assertEqual(len(lb), 1)
        self.assertEqual(c.execute('select content from lorebook_entries').fetchone()[0], 'Старый меч')
        chat = c.execute("select * from chats where source_key = 'id:1001'").fetchone()
        self.assertEqual(chat['notes'], NOTES)                   # verbatim, CRLF kept
        self.assertEqual(chat['persona_id'], 2001)               # from app_state
        msgs = c.execute('select * from messages where fork_id = (select id from forks where chat_id = ?) order by seq',
                         (chat['id'],)).fetchall()
        self.assertEqual([json.loads(m['raw']) for m in msgs], HISTORY)
        self.assertEqual(json.loads(msgs[2]['versions']), ['Привет', '*Здравствуй*'])
        self.assertEqual(msgs[2]['active_version'], 1)
        self.assertEqual(msgs[2]['is_archived'], 1)
        self.assertTrue(any('orphan.json' in w for w in rep.lines))
        self.assertEqual(c.execute('pragma user_version').fetchone()[0], 1)

    def test_old_and_odd_records(self):
        self.migrate()
        c = self.con()
        rows = {r['source_key']: r for r in c.execute('select * from characters')}
        self.assertEqual(set(rows), {'id:1001', 'id:abc-старый', rows_key_noid(CHARS[2]),
                                     rows_key_noid(CHARS[2]) + '#2', 'dup:1001:' + migration.sha1(CHARS[3])})
        flat = rows['id:abc-старый']
        self.assertEqual((flat['name'], flat['description']), ('Строковый', 'flat card'))
        self.assertEqual(json.loads(flat['tags']), ['a'])
        self.assertNotIn(flat['id'], (1001,))
        self.assertIsNotNone(flat['default_avatar'])             # assigned for old record lacking it
        self.assertEqual(rows['id:1001']['id'], 1001)
        self.assertEqual(rows['dup:1001:' + migration.sha1(CHARS[3])]['name'], 'Дубликат')
        self.assertEqual(len({r['id'] for r in rows.values()}), 5)

    def test_rerun_is_noop_even_for_new_ids(self):
        self.migrate()
        c = self.con()
        snap = {t: [tuple(r) for r in c.execute('select * from %s order by 1' % t)]
                for t in ('characters', 'personas', 'chats', 'forks', 'messages', 'lorebooks', 'lorebook_entries',
                          'character_personas', 'character_lorebooks')}
        rep = self.migrate()
        self.assertEqual(rep.counts.get('characters_inserted', 0), 0)
        self.assertEqual(rep.counts.get('personas_inserted', 0), 0)
        for t, rows in snap.items():
            self.assertEqual([tuple(r) for r in c.execute('select * from %s order by 1' % t)], rows, t)

    def test_source_files_untouched(self):
        before = tree_hashes(self.data)
        self.migrate()
        self.migrate()
        after = tree_hashes(self.data)
        new = {k for k in after if k not in before}
        self.assertTrue(all(k.startswith('vesper.db') or k.startswith(os.path.join('avatars', '')) for k in new), new)
        for k, v in before.items():
            self.assertEqual(after.get(k), v, k)

    def test_dry_run_writes_nothing(self):
        before = tree_hashes(self.data)
        self.migrate(dry_run=True)
        self.assertEqual(tree_hashes(self.data), before)
        self.assertFalse(os.path.exists(os.path.join(self.data, 'vesper.db')))

    def test_error_rolls_back(self):
        # a history whose chat insert fails midway: break notes persona fk by patching
        orig = migration._migrate_chats
        def boom(*a, **k):
            orig(*a, **k)
            raise RuntimeError('boom')
        migration._migrate_chats = boom
        try:
            with self.assertRaises(RuntimeError):
                self.migrate()
        finally:
            migration._migrate_chats = orig
        c = self.con()
        for t in ('characters', 'personas', 'chats', 'messages'):
            self.assertEqual(c.execute('select count(*) from %s' % t).fetchone()[0], 0, t)
        self.assertFalse(os.path.exists(os.path.join(self.data, 'avatars', 'characters', '1002.jpg')))

    def test_broken_files_are_skipped(self):
        write(os.path.join(self.data, 'histories', '1001.json'), '{broken')
        rep = self.migrate()
        self.assertTrue(any('cannot read' in w for w in rep.lines))
        c = self.con()
        self.assertEqual(c.execute("select notes from chats where source_key = 'id:1001'").fetchone()[0], NOTES)

    def test_old_vesper_db_stops(self):
        p = os.path.join(self.data, 'vesper.db')
        x = sqlite3.connect(p); x.execute('create table old(a)'); x.commit(); x.close()
        self.assertEqual(migration.main(['--data-dir', self.data]), 2)
        with self.assertRaises(vdb.DBVersionError):
            vdb.init_db(self.con())

    def test_pragmas(self):
        self.migrate()
        c = self.con()
        self.assertEqual(c.execute('pragma foreign_keys').fetchone()[0], 1)
        self.assertEqual(c.execute('pragma journal_mode').fetchone()[0], 'wal')
        self.assertEqual(c.execute('pragma user_version').fetchone()[0], 1)


def rows_key_noid(rec):
    return 'noid:' + migration.sha1(rec)


class ApiTests(Base):
    def setUp(self):
        super().setUp()
        from flask import Flask
        from routes import characters, personas, chats, forks, default_avatars
        self.mods = (characters, personas)
        self._old = (characters.AVATARS_DIR, personas.AVATARS_DIR, default_avatars.DEFAULT_AVATARS_DIR)
        characters.AVATARS_DIR = os.path.join(self.data, 'avatars', 'characters')
        personas.AVATARS_DIR = os.path.join(self.data, 'avatars', 'personas')
        default_avatars.DEFAULT_AVATARS_DIR = os.path.join(self.data, 'avatars', 'default')
        self.da = default_avatars
        app = Flask(__name__)
        for bp in (characters.characters_bp, personas.personas_bp, chats.chats_bp, forks.forks_bp,
                   default_avatars.default_avatars_bp):
            app.register_blueprint(bp)
        vdb.init_app(app)
        self.app = app
        self.migrate()
        self.client = app.test_client()

    def tearDown(self):
        self.mods[0].AVATARS_DIR, self.mods[1].AVATARS_DIR, self.da.DEFAULT_AVATARS_DIR = self._old
        super().tearDown()

    def raw(self, table, id_):
        return json.loads(self.con().execute('select raw from %s where id = ?' % table, (id_,)).fetchone()[0])

    # --- avatars (the reported bug)
    def test_avatars_resolve(self):
        r = self.client.get('/get_characters')
        by_id = {c['id']: c for c in r.get_json()}
        self.assertTrue(by_id[1001]['has_avatar'])
        self.assertEqual(self.client.get('/character_avatar/1001').data, JPG_A)
        str_id = next(c['id'] for c in by_id.values() if c['name'] == 'Строковый')
        self.assertTrue(by_id[str_id]['has_avatar'])              # copied to the new id
        self.assertEqual(self.client.get('/character_avatar/%d' % str_id).data, JPG_S)
        self.assertFalse(by_id[next(i for i, c in by_id.items() if c['name'] == 'Дубликат')]['has_avatar'])
        pers = {p['id']: p for p in self.client.get('/get_personas').get_json()}
        self.assertTrue(pers[2001]['has_avatar'])
        self.assertEqual(self.client.get('/persona_avatar/2001').data, JPG_P)
        p_str = next(i for i, p in pers.items() if p['name'] == 'Строка')
        self.assertEqual(self.client.get('/persona_avatar/%d' % p_str).data, JPG_PS)
        # default avatars resolve through the default-avatar route for everyone
        for e in list(by_id.values()) + list(pers.values()):
            self.assertTrue(e['default_avatar'], e['name'])
            resp = self.client.get('/default_avatar/' + e['default_avatar'])
            self.assertEqual(resp.status_code, 200, e['name'])
        self.assertEqual(pers[2001]['default_avatar'], '1.svg')
        self.assertEqual(by_id[1001]['default_avatar'], '2.svg')
        # source avatar files are still there, byte-identical
        with open(os.path.join(self.data, 'avatars', 'characters', '1001.jpg'), 'rb') as f:
            self.assertEqual(f.read(), JPG_A)

    def test_api_hides_internal_columns(self):
        c = self.client.get('/get_characters').get_json()[0]
        self.assertNotIn('raw', c); self.assertNotIn('source_key', c)
        self.assertEqual(c['extensions']['x_unknown'], {'k': 'значение'})
        self.assertNotIn('raw', self.client.get('/get_personas').get_json()[0])
        chat_id = self.con().execute("select id from chats where source_key='id:1001'").fetchone()[0]
        h = self.client.get('/get_chat_history/%d' % chat_id).get_json()
        self.assertEqual(len(h), 3)
        self.assertTrue(all('raw' not in m for m in h))

    # --- unknown fields survive API edits
    def test_update_character_keeps_unknown_fields(self):
        r = self.client.put('/update_character/1001', json={'name': 'Алиса 2', 'description': 'нов', 'mood': 'x'})
        self.assertEqual(r.get_json(), {'success': True})
        raw = self.raw('characters', 1001)
        self.assertEqual(raw['future_field'], {'a': [1, 2]})
        self.assertEqual(raw['data']['unknown_data_key'], 42)
        self.assertEqual(raw['data']['name'], 'Алиса 2')
        self.assertEqual(raw['name'], 'Алиса 2')
        self.assertEqual(raw['mood'], 'x')
        self.assertEqual(raw['data']['character_book']['entries'][0]['content'], 'Старый меч')
        self.assertEqual(self.con().execute('select default_avatar, draft from characters where id=1001').fetchone()[:],
                         ('2.svg', 'черновик'))

    def test_update_persona_keeps_unknown_fields(self):
        self.client.put('/update_persona/2001', json={'name': 'Тео2', 'description': 'd'})
        raw = self.raw('personas', 2001)
        self.assertEqual(raw['has_avatar'], True)
        self.assertEqual(raw['name'], 'Тео2')

    def test_new_character_stores_raw(self):
        new = self.client.post('/save_character', json={'name': 'Новый', 'extra_key': 1}).get_json()['id']
        self.assertGreater(new, 1001)                             # autoincrement continues above legacy ids
        self.assertEqual(self.raw('characters', new)['extra_key'], 1)

    # --- messages.raw across save_chat_history (delete + reinsert)
    def _chat(self):
        return self.con().execute("select id from chats where source_key='id:1001'").fetchone()[0]

    def _save(self, history):
        r = self.client.post('/save_chat_history/%d' % self._chat(), json={'history': history})
        self.assertEqual(r.get_json(), {'success': True})

    def _raws(self):
        rows = self.con().execute(
            'select raw from messages where fork_id = (select id from forks where chat_id=? and parent_fork_id is null) order by seq',
            (self._chat(),)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def test_raw_survives_identical_save(self):
        self._save(HISTORY[:1] + [{'isUser': True, 'text': 'тест'}] + HISTORY[2:])  # frontend sends known keys only
        fe = [{k: v for k, v in m.items() if k not in ('mood', 'custom')} for m in HISTORY]
        self._save(fe)
        self.assertEqual(self._raws(), HISTORY)                   # unknown keys mood/custom still there
        self._save(fe)                                            # and again
        self.assertEqual(self._raws(), HISTORY)

    def test_raw_survives_insert_delete_edit(self):
        fe = [{k: v for k, v in m.items() if k not in ('mood', 'custom')} for m in HISTORY]
        new = {'isUser': True, 'text': 'вставка'}
        self._save([new] + fe)                                    # inserted before: matching is by content
        raws = self._raws()
        self.assertEqual(raws[0], new)
        self.assertEqual(raws[1:], HISTORY)
        self._save([fe[0], fe[2]])                                # middle message deleted
        raws = self._raws()
        self.assertEqual(raws, [HISTORY[0], HISTORY[2]])
        edited = dict(fe[0], text='Привет (правка)')              # edited text, same position and role
        self._save([edited, fe[2]])
        raws = self._raws()
        self.assertEqual(raws[0]['mood'], 'радость')
        self.assertEqual(raws[0]['text'], 'Привет (правка)')
        self.assertEqual(raws[1]['custom'], {'deep': ['x']})
        self._save([])                                            # cleared: nothing left, no crash
        self.assertEqual(self._raws(), [])

    def test_fork_copies_raw(self):
        chat = self._chat()
        mid = self.con().execute(
            'select m.id from messages m join forks f on f.id=m.fork_id where f.chat_id=? and m.seq=2', (chat,)).fetchone()[0]
        r = self.client.post('/create_fork', json={'chat_id': chat, 'from_message_id': mid, 'name': 'ветка'}).get_json()
        self.assertTrue(r['success'])
        rows = self.con().execute('select raw from messages where fork_id=? order by seq', (r['fork_id'],)).fetchall()
        self.assertEqual([json.loads(x[0]) for x in rows], HISTORY)
        fh = self.client.get('/fork/%d/history' % r['fork_id']).get_json()
        self.assertTrue(all('raw' not in m for m in fh))

    # --- one connection per request
    def test_connection_closed_per_request(self):
        opened = []
        orig = vdb.connect
        class Spy:
            def __init__(s, c): s.c = c; s.closed = False
            def __getattr__(s, n): return getattr(s.c, n)
            def close(s): s.closed = True; s.c.close()
        def spy(*a, **k):
            x = Spy(orig(*a, **k)); opened.append(x); return x
        vdb.connect = spy
        try:
            self.client.get('/get_characters'); self.client.get('/get_personas')
        finally:
            vdb.connect = orig
        self.assertEqual(len(opened), 2)
        self.assertTrue(all(o.closed for o in opened))


if __name__ == '__main__':
    unittest.main()
