import sqlite3
from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL,
 password_hash BLOB NOT NULL, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
 token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
 created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS user_keys (
 user_id INTEGER PRIMARY KEY REFERENCES users(id), public_key TEXT NOT NULL,
 updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 sender_id INTEGER NOT NULL REFERENCES users(id),
 receiver_id INTEGER NOT NULL REFERENCES users(id),
 ciphertext TEXT NOT NULL, iv TEXT NOT NULL, created_at INTEGER NOT NULL,
 delivered INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS pending ON messages(receiver_id,id) WHERE delivered=0;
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
