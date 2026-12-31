import json
import sqlite3
from flask import current_app, g
from yinhe_chat._crypto import parse_jwk, public_jwk

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL,
 password_hash BLOB NOT NULL, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
 token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS devices (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 public_key TEXT NOT NULL, UNIQUE(user_id, public_key)
);
CREATE TABLE IF NOT EXISTS messages (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 sender_id INTEGER NOT NULL REFERENCES users(id),
 receiver_id INTEGER NOT NULL REFERENCES users(id),
 ciphertext TEXT NOT NULL, iv TEXT NOT NULL, created_at INTEGER NOT NULL,
 delivered INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS pending ON messages(receiver_id,id) WHERE delivered=0;
CREATE TABLE IF NOT EXISTS space_keys (
 owner INTEGER PRIMARY KEY, secret BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS space_messages (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 owner INTEGER NOT NULL REFERENCES space_keys(owner),
 sender_id INTEGER NOT NULL REFERENCES users(id),
 ciphertext TEXT NOT NULL, iv TEXT NOT NULL, created_at INTEGER NOT NULL,
 CHECK(owner=0 OR owner=sender_id)
);
CREATE INDEX IF NOT EXISTS space_history ON space_messages(owner,id);
CREATE TABLE IF NOT EXISTS files (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 sender_id INTEGER NOT NULL REFERENCES users(id),
 receiver_id INTEGER NOT NULL REFERENCES users(id),
 filename TEXT NOT NULL, stored_name TEXT UNIQUE NOT NULL,
 size INTEGER NOT NULL, created_at INTEGER NOT NULL
);
"""


def db():
    if 'db' not in g:
        g.db = sqlite3.connect(current_app.config['DATABASE'], timeout=10)
        g.db.row_factory = sqlite3.Row
        g.db.execute('PRAGMA foreign_keys=ON')
    return g.db


def close_db(error):
    conn = g.pop('db', None)
    if conn is not None:
        conn.close()


def canonical_key(raw):
    try:
        if 'd' in json.loads(raw):
            raise ValueError
        return public_jwk(parse_jwk(raw))
    except (TypeError, KeyError, ValueError, RecursionError) as exc:
        raise ValueError('请提供 P-256 公钥') from exc


def initialize():
    conn = db()
    conn.executescript(SCHEMA)
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        version = conn.execute('PRAGMA user_version').fetchone()[0]
        if version < 2:
            # Older devices locate private keys by the name used before this upgrade.
            conn.execute('ALTER TABLE users ADD COLUMN legacy_username TEXT')
            conn.execute('UPDATE users SET legacy_username=username')
        if version < 3:
            conn.execute('ALTER TABLE messages ADD COLUMN peer_id INTEGER REFERENCES users(id)')
            conn.execute('ALTER TABLE files ADD COLUMN shared INTEGER NOT NULL DEFAULT 0')
            conn.execute('PRAGMA user_version=3')
        if version >= 1:
            return
        conn.execute('ALTER TABLE tokens ADD COLUMN device_id INTEGER REFERENCES devices(id)')
        conn.execute('ALTER TABLE messages ADD COLUMN sender_device INTEGER REFERENCES devices(id)')
        conn.execute('ALTER TABLE messages ADD COLUMN receiver_device INTEGER REFERENCES devices(id)')
        conn.execute('ALTER TABLE messages ADD COLUMN logical_id INTEGER')
        conn.execute('CREATE INDEX device_pending ON messages(receiver_device,id) WHERE delivered=0')
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_keys'").fetchone():
            for uid, raw in conn.execute('SELECT user_id,public_key FROM user_keys'):
                try:
                    public = canonical_key(raw)
                except ValueError:
                    current_app.logger.warning('跳过用户 %s 的无效旧公钥，原记录保留在 user_keys', uid)
                    continue
                conn.execute('INSERT INTO devices(user_id,public_key) VALUES(?,?)',
                             (uid, public))
            conn.execute('UPDATE messages SET '
                         'sender_device=(SELECT id FROM devices WHERE user_id=sender_id), '
                         'receiver_device=(SELECT id FROM devices WHERE user_id=receiver_id) '
                         'WHERE delivered=0')
