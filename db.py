"""SQLite plumbing: connections, schema and schema versioning. Nothing else.

Routes run their own SQL through get_db(). One connection per Flask request
(stored in flask.g, closed on app-context teardown), foreign keys always on,
WAL journal. Schema version lives in PRAGMA user_version.

There is deliberately no upgrade code: version 1 is the first versioned
schema. A database with user_version 0 that already has tables is an old,
obsolete file and must be renamed by the user (see init_db).
"""
import os
import sqlite3
import threading

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEMA_VERSION = 1


class DBVersionError(RuntimeError):
    pass


def data_dir():
    # VESPER_DATA_DIR lets tests and the migration script point at another dir.
    return os.environ.get('VESPER_DATA_DIR') or os.path.join(BASE_DIR, 'data')


def db_path():
    return os.path.join(data_dir(), 'vesper.db')


SCHEMA_V1 = """
CREATE TABLE characters (
    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
    legacy_id                   TEXT,          -- original id as written in the source JSON (informational)
    source_key                  TEXT UNIQUE,   -- stable migration key; NULL for rows created by the app
    name                        TEXT NOT NULL,
    description                 TEXT,
    personality                 TEXT,
    scenario                    TEXT,
    first_mes                   TEXT,
    mes_example                 TEXT,
    creator_notes               TEXT,
    system_prompt               TEXT,
    post_history_instructions   TEXT,
    alternate_greetings         TEXT,          -- JSON array
    tags                        TEXT,          -- JSON array
    creator                     TEXT,
    character_version           TEXT,
    extensions                  TEXT,          -- JSON object
    default_avatar              TEXT,          -- assigned once, never reassigned
    draft                       TEXT,
    raw                         TEXT,          -- JSON: full original record incl. unknown fields
    created_at                  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at                  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE personas (
    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
    legacy_id                   TEXT,
    source_key                  TEXT UNIQUE,
    name                        TEXT NOT NULL,
    description                 TEXT,
    default_avatar              TEXT,
    raw                         TEXT,
    created_at                  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at                  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE character_personas (
    character_id                INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    persona_id                  INTEGER NOT NULL REFERENCES personas(id)   ON DELETE CASCADE,
    PRIMARY KEY (character_id, persona_id)
);

CREATE TABLE chats (
    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
    source_key                  TEXT UNIQUE,   -- migrated 'Main' chat = its character's source_key
    character_id                INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    persona_id                  INTEGER NOT NULL REFERENCES personas(id)   ON DELETE CASCADE,
    title                       TEXT,
    notes                       TEXT,
    created_at                  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at                  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE forks (
    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id                     INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    parent_fork_id              INTEGER REFERENCES forks(id) ON DELETE CASCADE,
    name                        TEXT,
    forked_from_message_id      INTEGER,       -- historical marker, intentionally no FK
    created_at                  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE messages (
    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
    fork_id                     INTEGER NOT NULL REFERENCES forks(id) ON DELETE CASCADE,
    seq                         INTEGER NOT NULL,
    text                        TEXT NOT NULL,
    is_user                     INTEGER NOT NULL,
    versions                    TEXT,
    raw_versions                TEXT,
    active_version              INTEGER NOT NULL DEFAULT 0,
    is_archived                 INTEGER NOT NULL DEFAULT 0,
    is_summary                  INTEGER NOT NULL DEFAULT 0,
    raw                         TEXT,          -- JSON: full original message dict incl. unknown keys
    created_at                  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX idx_messages_fork_seq ON messages(fork_id, seq);

CREATE TABLE lorebooks (
    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
    name                        TEXT NOT NULL,
    is_shared                   INTEGER NOT NULL DEFAULT 0,
    auto_created_for_character_id INTEGER REFERENCES characters(id) ON DELETE SET NULL,
    scan_depth                  INTEGER NOT NULL DEFAULT 4,
    created_at                  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at                  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE lorebook_entries (
    id                          INTEGER PRIMARY KEY AUTOINCREMENT,
    lorebook_id                 INTEGER NOT NULL REFERENCES lorebooks(id) ON DELETE CASCADE,
    keys                        TEXT NOT NULL,
    secondary_keys              TEXT,
    content                     TEXT NOT NULL,
    enabled                     INTEGER NOT NULL DEFAULT 1,
    priority                    INTEGER NOT NULL DEFAULT 100,
    case_sensitive              INTEGER NOT NULL DEFAULT 0,
    position                    TEXT NOT NULL DEFAULT 'before_char',
    token_budget                INTEGER,
    constant                    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE character_lorebooks (
    character_id                INTEGER NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    lorebook_id                 INTEGER NOT NULL REFERENCES lorebooks(id)  ON DELETE CASCADE,
    PRIMARY KEY (character_id, lorebook_id)
);
"""


def connect(path=None, isolation_level='DEFERRED'):
    conn = sqlite3.connect(path or db_path(), isolation_level=isolation_level, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    conn.execute('PRAGMA journal_mode = WAL')
    conn.execute('PRAGMA busy_timeout = 10000')
    return conn


def init_db(conn):
    """Create the v1 schema on an empty database; verify the version otherwise."""
    version = conn.execute('PRAGMA user_version').fetchone()[0]
    has_tables = conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchone()[0] > 0
    if version == 0 and has_tables:
        raise DBVersionError(
            'The existing vesper.db has user_version 0 and contains tables: it is an '
            'obsolete pre-versioning database. Rename or move it (e.g. to vesper.db.old) '
            'and run migration.py again. No upgrade is attempted.')
    if version == 0:
        conn.executescript('BEGIN;\n' + SCHEMA_V1 + '\nPRAGMA user_version = %d;\nCOMMIT;' % SCHEMA_VERSION)
        return
    if version != SCHEMA_VERSION:
        raise DBVersionError('Unsupported database schema version %d (expected %d).'
                             % (version, SCHEMA_VERSION))


_checked = set()
_checked_lock = threading.Lock()


def _ensure_ready(path):
    with _checked_lock:
        if path in _checked:
            return
        conn = connect(path)
        try:
            init_db(conn)
        finally:
            conn.close()
        _checked.add(path)


def get_db():
    """Per-request connection (flask.g). Closed by close_db on teardown."""
    from flask import g
    if 'db' not in g:
        path = db_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _ensure_ready(path)
        g.db = connect(path)
    return g.db


def close_db(exc=None):
    from flask import g
    conn = g.pop('db', None)
    if conn is not None:
        conn.close()


def init_app(app):
    """Register teardown and fail fast on startup if the DB is unusable."""
    app.teardown_appcontext(close_db)
    path = db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _ensure_ready(path)
