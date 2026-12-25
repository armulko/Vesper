"""Vesper: legacy JSON/txt files -> SQLite (data/vesper.db).

    python migration.py [--data-dir DIR] [--dry-run]

Reads (never writes, renames or deletes):
    characters.json, personas.json, app_state.json,
    histories/<character id>.json, notes/<character id>.txt,
    avatars/characters/<id>.jpg, avatars/personas/<id>.jpg
Writes only: vesper.db (+ its -wal/-shm) and, for records that had to get a
NEW id, a *copy* of their avatar under the new id (existing files are never
overwritten).

Repeatable: every migrated character/persona carries a deterministic
`source_key`; rows whose key already exists are skipped, never changed.
All inserts run in one transaction; any error rolls everything back.
Exit code is non-zero on error or when the final verification fails.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys

import db as vdb

CARD_FIELDS = ('name', 'description', 'personality', 'scenario', 'first_mes',
               'mes_example', 'creator_notes', 'system_prompt',
               'post_history_instructions', 'alternate_greetings', 'tags',
               'creator', 'character_version', 'extensions')


class Report:
    def __init__(self):
        self.lines = []
        self.counts = {}

    def warn(self, msg):
        self.lines.append('WARN  ' + msg)

    def bump(self, key, n=1):
        self.counts[key] = self.counts.get(key, 0) + n


# ---------------------------------------------------------------- reading

def read_json(path, report):
    """Returns (found, value). Broken files are reported and treated as absent."""
    if not os.path.exists(path):
        return False, None
    try:
        with open(path, 'r', encoding='utf-8-sig') as f:
            return True, json.load(f)
    except (OSError, ValueError) as e:
        report.warn('cannot read %s: %s (skipped)' % (os.path.basename(path), e))
        return False, None


def read_text(path):
    """Verbatim (no newline translation), BOM stripped."""
    if not os.path.isfile(path):
        return None
    with open(path, 'r', encoding='utf-8-sig', newline='') as f:
        return f.read()


def as_records(value, name, report):
    if value is None:
        return []
    if not isinstance(value, list):
        report.warn('%s is not a list (skipped)' % name)
        return []
    out = [v for v in value if isinstance(v, dict)]
    if len(out) != len(value):
        report.warn('%s: %d non-object entries skipped' % (name, len(value) - len(out)))
    return out


def canon(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha1(obj):
    return hashlib.sha1(canon(obj).encode('utf-8')).hexdigest()


def safe_name(value):
    """File-name component: reject anything that could leave the directory."""
    s = str(value)
    return s if s and s == os.path.basename(s) and s not in ('.', '..') and '\\' not in s else None


def clean_id(value):
    """Valid numeric id -> int (> 0); anything else -> None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float) and value.is_integer() and value > 0:
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        n = int(value.strip())
        return n if n > 0 else None
    return None


def assign_source_keys(records, get_id):
    """Deterministic, unique key per record (see plan): id:<id> for the first
    record with an id, dup:<id>:<sha1> for later repeats, noid:<sha1> without
    id; identical content repeated gets #2, #3 by occurrence order."""
    seen_ids, seen_keys, out = set(), {}, []
    for rec in records:
        rid = get_id(rec)
        sid = None if rid is None or str(rid).strip() == '' else str(rid).strip()
        digest = sha1(rec)
        if sid is None:
            key = 'noid:' + digest
        elif sid not in seen_ids:
            key = 'id:' + sid
        else:
            key = 'dup:%s:%s' % (sid, digest)
        if sid is not None:
            seen_ids.add(sid)
        n = seen_keys.get(key, 0) + 1
        seen_keys[key] = n
        out.append((key if n == 1 else '%s#%d' % (key, n), sid))
    return out


# ---------------------------------------------------------------- avatars

def copy_avatar(src_dir, legacy_id, new_id, kind, report):
    """Copy <legacy>.jpg -> <new>.jpg (never move, never overwrite)."""
    name = safe_name(legacy_id) if legacy_id is not None else None
    if not name:
        return
    src = os.path.join(src_dir, name + '.jpg')
    dst = os.path.join(src_dir, '%d.jpg' % new_id)
    if os.path.isfile(src) and not os.path.exists(dst):
        shutil.copyfile(src, dst)
        report.bump('avatars_copied_' + kind)


def pick_default(default_dir, seed):
    try:
        files = sorted(f for f in os.listdir(default_dir) if f.lower().endswith('.svg'))
    except OSError:
        files = []
    if not files:
        return None
    return files[int(hashlib.sha1(seed.encode('utf-8')).hexdigest(), 16) % len(files)]


# ---------------------------------------------------------------- id allocation

def allocate_id(conn, table, wanted, taken):
    """Use `wanted` if it is free; otherwise a fresh id above everything used."""
    if wanted is not None and wanted not in taken \
            and conn.execute('SELECT 1 FROM %s WHERE id = ?' % table, (wanted,)).fetchone() is None:
        taken.add(wanted)
        return wanted, True
    top = conn.execute('SELECT COALESCE(MAX(id), 0) FROM %s' % table).fetchone()[0]
    seq = conn.execute('SELECT COALESCE((SELECT seq FROM sqlite_sequence WHERE name = ?), 0)',
                       (table,)).fetchone()[0]
    new = max(top, seq, max(taken) if taken else 0) + 1
    taken.add(new)
    return new, False


# ---------------------------------------------------------------- field helpers

def card_data(rec):
    data = rec.get('data') if isinstance(rec.get('data'), dict) else None
    return data if data is not None else rec  # flat (non-v2) cards keep fields at top level


def s(value):
    return '' if value is None else (value if isinstance(value, str) else str(value))


def jlist(value):
    return json.dumps(value if isinstance(value, list) else [], ensure_ascii=False)


def jobj(value):
    return json.dumps(value if isinstance(value, dict) else {}, ensure_ascii=False)


def char_columns(rec):
    data = card_data(rec)
    vesper = rec.get('vesper') if isinstance(rec.get('vesper'), dict) else {}
    name = data.get('name') or rec.get('name') or 'Unknown'
    return {
        'name': s(name), 'description': s(data.get('description')),
        'personality': s(data.get('personality')), 'scenario': s(data.get('scenario')),
        'first_mes': s(data.get('first_mes')), 'mes_example': s(data.get('mes_example')),
        'creator_notes': s(data.get('creator_notes')), 'system_prompt': s(data.get('system_prompt')),
        'post_history_instructions': s(data.get('post_history_instructions')),
        'alternate_greetings': jlist(data.get('alternate_greetings')),
        'tags': jlist(data.get('tags')), 'creator': s(data.get('creator')),
        'character_version': s(data.get('character_version')),
        'extensions': jobj(data.get('extensions')),
        'default_avatar': vesper.get('default_avatar') or rec.get('default_avatar'),
        'draft': s(vesper.get('draft')),
    }


def msg_columns(msg):
    versions = msg.get('versions')
    raw_versions = msg.get('rawVersions')
    av = msg.get('activeVersion', 0)
    return (
        s(msg.get('text')), 1 if msg.get('isUser') else 0,
        json.dumps(versions, ensure_ascii=False) if versions else None,
        json.dumps(raw_versions, ensure_ascii=False) if raw_versions else None,
        av if isinstance(av, int) and not isinstance(av, bool) else 0,
        1 if msg.get('isArchived') else 0, 1 if msg.get('isSummary') else 0,
    )


# ---------------------------------------------------------------- migration

def migrate(data_dir, dry_run=False, report=None):
    report = report or Report()
    paths = {
        'characters': os.path.join(data_dir, 'characters.json'),
        'personas': os.path.join(data_dir, 'personas.json'),
        'state': os.path.join(data_dir, 'app_state.json'),
        'histories': os.path.join(data_dir, 'histories'),
        'notes': os.path.join(data_dir, 'notes'),
        'char_avatars': os.path.join(data_dir, 'avatars', 'characters'),
        'persona_avatars': os.path.join(data_dir, 'avatars', 'personas'),
        'default_avatars': os.path.join(data_dir, 'avatars', 'default'),
    }

    _, chars = read_json(paths['characters'], report)
    _, personas = read_json(paths['personas'], report)
    _, state = read_json(paths['state'], report)
    chars = as_records(chars, 'characters.json', report)
    personas = as_records(personas, 'personas.json', report)
    state = state if isinstance(state, dict) else {}

    db_file = os.path.join(data_dir, 'vesper.db')
    os.makedirs(data_dir, exist_ok=True)
    if dry_run and not os.path.exists(db_file):
        # Dry run on an empty in-memory DB: exercises all logic, writes nothing.
        conn = vdb.connect(':memory:', isolation_level=None)
    else:
        conn = vdb.connect(db_file, isolation_level=None)
    try:
        vdb.init_db(conn)
        conn.execute('BEGIN IMMEDIATE')
        pending_copies = []
        try:
            persona_ids, new_personas = _migrate_personas(conn, personas, paths, report, pending_copies)
            char_info = _migrate_characters(conn, chars, paths, report, pending_copies)
            created = _migrate_chats(conn, char_info, persona_ids, personas, state, paths, report)
            problems = verify(conn, personas, char_info, persona_ids, new_personas, created)
            if problems:
                raise VerifyError(problems)
            if dry_run:
                conn.execute('ROLLBACK')
            else:
                conn.execute('COMMIT')
        except BaseException:
            if conn.in_transaction:
                conn.execute('ROLLBACK')
            raise
        if not dry_run:
            for args in pending_copies:   # file copies only after a successful commit
                copy_avatar(*args, report=report)
    finally:
        conn.close()
    return report


class VerifyError(Exception):
    def __init__(self, problems):
        super().__init__('verification failed:\n  ' + '\n  '.join(problems))
        self.problems = problems


def _migrate_personas(conn, personas, paths, report, pending_copies):
    keyed = assign_source_keys(personas, lambda r: r.get('id'))
    taken, result = set(), []   # result: list of db ids parallel to `personas`
    new_personas = set()
    for rec, (key, sid) in zip(personas, keyed):
        row = conn.execute('SELECT id FROM personas WHERE source_key = ?', (key,)).fetchone()
        if row:
            result.append(row['id'])
            report.bump('personas_skipped')
            if key.startswith('id:') and str(row['id']) != sid:   # earlier run may have died before copying
                pending_copies.append((paths['persona_avatars'], sid, row['id'], 'personas'))
            continue
        wanted = clean_id(rec.get('id')) if key.startswith('id:') else None
        new_id, kept = allocate_id(conn, 'personas', wanted, taken)
        default = rec.get('default_avatar') or pick_default(paths['default_avatars'], key)
        conn.execute(
            'INSERT INTO personas (id, legacy_id, source_key, name, description, default_avatar, raw) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            (new_id, sid, key, s(rec.get('name') or 'Unknown'), s(rec.get('description')),
             default, json.dumps(rec, ensure_ascii=False)))
        result.append(new_id)
        new_personas.add(new_id)
        report.bump('personas_inserted')
        if not kept and key.startswith('id:'):   # duplicates never inherit the owner's avatar
            pending_copies.append((paths['persona_avatars'], sid, new_id, 'personas'))
    return result, new_personas


def _migrate_characters(conn, chars, paths, report, pending_copies):
    """Returns list of dicts parallel to `chars`: db id, source key, legacy id string."""
    def get_id(rec):
        v = rec.get('vesper')
        return (v.get('id') if isinstance(v, dict) and v.get('id') not in (None, '') else rec.get('id'))
    keyed = assign_source_keys(chars, get_id)
    taken, info = set(), []
    for rec, (key, sid) in zip(chars, keyed):
        row = conn.execute('SELECT id FROM characters WHERE source_key = ?', (key,)).fetchone()
        if row:
            info.append({'id': row['id'], 'key': key, 'sid': sid, 'new': False, 'rec': rec})
            report.bump('characters_skipped')
            if key.startswith('id:') and str(row['id']) != sid:
                pending_copies.append((paths['char_avatars'], sid, row['id'], 'characters'))
            continue
        wanted = clean_id(sid) if key.startswith('id:') else None
        new_id, kept = allocate_id(conn, 'characters', wanted, taken)
        cols = char_columns(rec)
        if not cols['default_avatar']:
            cols['default_avatar'] = pick_default(paths['default_avatars'], key)
        names = list(cols)
        conn.execute(
            'INSERT INTO characters (id, legacy_id, source_key, raw, %s) VALUES (?, ?, ?, ?, %s)'
            % (', '.join(names), ', '.join('?' * len(names))),
            [new_id, sid, key, json.dumps(rec, ensure_ascii=False)] + [cols[n] for n in names])
        report.bump('characters_inserted')
        if not kept and key.startswith('id:'):
            pending_copies.append((paths['char_avatars'], sid, new_id, 'characters'))
        info.append({'id': new_id, 'key': key, 'sid': sid, 'new': True, 'rec': rec})
        _migrate_character_book(conn, rec, new_id, report)
    return info


def _migrate_character_book(conn, rec, char_id, report):
    book = card_data(rec).get('character_book')
    entries = book.get('entries') if isinstance(book, dict) else None
    if not isinstance(entries, list) or not entries:
        return
    cur = conn.execute(
        'INSERT INTO lorebooks (name, is_shared, auto_created_for_character_id) VALUES (?, 0, ?)',
        (s(book.get('name')) or 'Imported lorebook', char_id))
    lb = cur.lastrowid
    for e in entries:
        if not isinstance(e, dict):
            continue
        keys = e.get('keys') if isinstance(e.get('keys'), list) else []
        sec = e.get('secondary_keys') if isinstance(e.get('secondary_keys'), list) else None
        pos = e.get('position') if e.get('position') in ('before_char', 'after_char', 'at_depth') else 'before_char'
        prio = e.get('priority', e.get('insertion_order', 100))
        conn.execute(
            'INSERT INTO lorebook_entries (lorebook_id, keys, secondary_keys, content, enabled, '
            'priority, case_sensitive, position, token_budget, constant) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (lb, json.dumps(keys, ensure_ascii=False),
             json.dumps(sec, ensure_ascii=False) if sec else None, s(e.get('content')),
             0 if e.get('enabled') is False else 1,
             prio if isinstance(prio, int) and not isinstance(prio, bool) else 100,
             1 if e.get('case_sensitive') else 0, pos,
             e.get('token_budget') if isinstance(e.get('token_budget'), int) else None,
             1 if e.get('constant') else 0))
    conn.execute('INSERT OR IGNORE INTO character_lorebooks (character_id, lorebook_id) VALUES (?, ?)',
                 (char_id, lb))
    report.bump('lorebooks_created')


def _pick_persona(conn, personas, persona_ids, state):
    wanted = clean_id(state.get('currentPersonaId'))
    if wanted is not None and conn.execute('SELECT 1 FROM personas WHERE id = ?', (wanted,)).fetchone():
        return wanted
    if persona_ids:
        return persona_ids[0]
    row = conn.execute("SELECT id FROM personas WHERE source_key = 'legacy-user'").fetchone()
    if row:
        return row['id']
    cur = conn.execute(
        "INSERT INTO personas (source_key, name, description, default_avatar) VALUES ('legacy-user', ?, ?, NULL)",
        ('Legacy User', 'Auto-created during migration: no persona existed.'))
    return cur.lastrowid


def _migrate_chats(conn, char_info, persona_ids, personas, state, paths, report):
    """One 'Main' chat per character that owns a history and/or notes file.
    Returns {source_key: (history or None, notes or None)} for chats created now."""
    matched, created = set(), {}
    for ci in char_info:
        sid = ci['sid']
        name = safe_name(sid) if sid is not None else None
        # Files are keyed by the character's legacy id; with duplicate ids only
        # the first record (key id:<id>) owns them.
        if name is None or ci['key'] != 'id:' + sid:
            continue
        matched.add(name)
        hist_found, history = read_json(os.path.join(paths['histories'], name + '.json'), report)
        notes = read_text(os.path.join(paths['notes'], name + '.txt'))
        if hist_found and not isinstance(history, list):
            report.warn('history of %s is not a list (skipped)' % sid)
            hist_found, history = False, None
        if not hist_found and notes is None:
            continue
        if conn.execute('SELECT 1 FROM chats WHERE source_key = ?', (ci['key'],)).fetchone():
            report.bump('chats_skipped')
            continue
        persona = _pick_persona(conn, personas, persona_ids, state)
        chat_id = conn.execute(
            'INSERT INTO chats (source_key, character_id, persona_id, title, notes) VALUES (?, ?, ?, ?, ?)',
            (ci['key'], ci['id'], persona, 'Main', notes)).lastrowid
        conn.execute('INSERT OR IGNORE INTO character_personas (character_id, persona_id) VALUES (?, ?)',
                     (ci['id'], persona))
        fork = conn.execute('INSERT INTO forks (chat_id, parent_fork_id, name) VALUES (?, NULL, ?)',
                            (chat_id, 'main')).lastrowid
        report.bump('chats_inserted')
        seq = 0
        for msg in history or []:
            if not isinstance(msg, dict):
                report.warn('history of %s: non-object message skipped' % sid)
                continue
            conn.execute(
                'INSERT INTO messages (fork_id, seq, text, is_user, versions, raw_versions, '
                'active_version, is_archived, is_summary, raw) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (fork, seq) + msg_columns(msg) + (json.dumps(msg, ensure_ascii=False),))
            seq += 1
            report.bump('messages_inserted')
        if notes is not None:
            report.bump('notes_inserted')
        created[ci['key']] = (history, notes)
    for folder, ext in ((paths['histories'], '.json'), (paths['notes'], '.txt')):
        if os.path.isdir(folder):
            for f in sorted(os.listdir(folder)):
                if f.endswith(ext) and f[:-len(ext)] not in matched:
                    report.warn('%s/%s matches no character (not migrated)' % (os.path.basename(folder), f))
    return created


# ---------------------------------------------------------------- verification

def verify(conn, personas, char_info, persona_ids, new_personas, created):
    """Compare the DB against the source for records handled in this run."""
    bad = []
    pkeyed = assign_source_keys(personas, lambda r: r.get('id'))
    for rec, (key, sid), pid in zip(personas, pkeyed, persona_ids):
        row = conn.execute('SELECT * FROM personas WHERE id = ?', (pid,)).fetchone()
        if row is None or row['source_key'] != key:
            bad.append('persona %s missing/mismatched' % key)
        elif pid in new_personas and (json.loads(row['raw']) != rec
                                      or row['name'] != s(rec.get('name') or 'Unknown')
                                      or row['description'] != s(rec.get('description'))):
            bad.append('persona %s differs from source' % key)
    for ci in char_info:
        row = conn.execute('SELECT * FROM characters WHERE id = ?', (ci['id'],)).fetchone()
        if row is None or row['source_key'] != ci['key']:
            bad.append('character %s missing/mismatched' % ci['key'])
            continue
        if not ci['new']:
            continue  # pre-existing row: skipped, may have been edited since
        if json.loads(row['raw']) != ci['rec']:
            bad.append('character %s raw differs from source' % ci['key'])
        for k, v in char_columns(ci['rec']).items():
            if k != 'default_avatar' and row[k] != v:
                bad.append('character %s column %s differs' % (ci['key'], k))
    for key, (history, notes) in created.items():
        chat = conn.execute('SELECT * FROM chats WHERE source_key = ?', (key,)).fetchone()
        if chat is None or chat['notes'] != notes:
            bad.append('chat %s missing or notes differ' % key)
            continue
        msgs = conn.execute(
            'SELECT m.* FROM messages m JOIN forks f ON f.id = m.fork_id '
            'WHERE f.chat_id = ? AND f.parent_fork_id IS NULL ORDER BY m.seq', (chat['id'],)).fetchall()
        src = [m for m in (history or []) if isinstance(m, dict)]
        if len(msgs) != len(src):
            bad.append('chat %s: %d messages in DB vs %d in source' % (key, len(msgs), len(src)))
            continue
        for row_m, m in zip(msgs, src):
            if (row_m['text'], row_m['is_user'], row_m['versions'], row_m['raw_versions'],
                    row_m['active_version'], row_m['is_archived'], row_m['is_summary']) != msg_columns(m) \
                    or json.loads(row_m['raw']) != m:
                bad.append('chat %s: message %d differs' % (key, row_m['seq']))
    return bad


# ---------------------------------------------------------------- cli

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--data-dir', default=vdb.data_dir())
    ap.add_argument('--dry-run', action='store_true', help='run everything, then roll back; copies no files')
    args = ap.parse_args(argv)
    report = Report()
    try:
        migrate(os.path.abspath(args.data_dir), args.dry_run, report)
    except vdb.DBVersionError as e:
        print('ERROR: %s' % e, file=sys.stderr)
        return 2
    except VerifyError as e:
        print('ERROR (rolled back): %s' % e, file=sys.stderr)
        return 3
    except Exception as e:  # rolled back by migrate()
        print('ERROR (rolled back): %s: %s' % (type(e).__name__, e), file=sys.stderr)
        return 1
    for line in report.lines:
        print(line)
    print(('DRY RUN (rolled back) ' if args.dry_run else 'OK ') +
          ', '.join('%s=%d' % kv for kv in sorted(report.counts.items())))
    return 0


if __name__ == '__main__':
    sys.exit(main())
