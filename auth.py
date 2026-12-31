import hashlib
import secrets
import sqlite3
from functools import wraps
from pathlib import Path

from flask import Blueprint, abort, current_app, g, request
from db import db, canonical_key

bp = Blueprint('auth', __name__)


def fields(*names):
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or any(
        not isinstance(data.get(k), str) or not data[k] for k in names
    ):
        abort(400, '请填写所有必填字段')
    return tuple(data[k] for k in names)


def authenticated(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        scheme, _, token = request.headers.get('Authorization', '').partition(' ')
        row = db().execute('SELECT user_id,device_id FROM tokens WHERE token=?', (token,)).fetchone()
        if scheme.lower() != 'bearer' or not row:
            abort(401, '请重新登录')
        g.uid, g.device, g.token = row[0], row[1], token
        return fn(*args, **kwargs)
    return wrapped


def receiver_id(name):
    row = db().execute('SELECT id FROM users WHERE username=?', (name,)).fetchone()
    if not row:
        abort(404, '用户不存在')
    return row[0]


def password_hash(password, salt):
    return salt + hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 200000)


def validate_name(name):
    if (name != name.strip() or not name.isprintable() or '/' in name
            or name in ('.', '..')):
        abort(400, '用户名无效，请去掉首尾空格、斜杠或特殊路径字符')


@bp.post('/register')
def register():
    name, password = fields('username', 'password')
    validate_name(name)
    digest = password_hash(password, secrets.token_bytes(16))
    try:
        with db() as conn:
            uid = conn.execute('INSERT INTO users(username,password_hash,created_at) '
                               'VALUES(?,?,unixepoch())', (name, digest)).lastrowid
    except sqlite3.IntegrityError:
        abort(409, '用户名已存在')
    return {'ok': True, 'user_id': uid}


@bp.post('/login')
def login():
    name, password = fields('username', 'password')
    row = db().execute('SELECT id,password_hash,legacy_username FROM users WHERE username=?', (name,)).fetchone()
    stored = row['password_hash'] if row else bytes(48)
    if not secrets.compare_digest(password_hash(password, stored[:16]), stored) or not row:
        abort(401, '用户名或密码错误')
    token = secrets.token_urlsafe(32)
    with db() as conn:
        # Credentials may have changed while checking the password.
        if not conn.execute('INSERT INTO tokens(token,user_id,created_at) '
                            'SELECT ?,id,unixepoch() FROM users '
                            'WHERE id=? AND username=? AND password_hash=?',
                            (token, row['id'], name, stored)).rowcount:
            abort(401, '请使用最新的用户名和密码登录')
    return {'ok': True, 'token': token, 'user_id': row['id'],
            'legacy_username': row['legacy_username']}


@bp.post('/logout')
@authenticated
def logout():
    with db() as conn:
        conn.execute('DELETE FROM tokens WHERE token=?', (g.token,))
    return {'ok': True}


@bp.get('/users')
@authenticated
def users():
    accounts = [dict(r) for r in db().execute('SELECT id,username FROM users ORDER BY id')]

    def latest(owner):
        return db().execute('SELECT max(id) FROM space_messages WHERE owner=?', (owner,)).fetchone()[0] or 0

    return {'users': [a['username'] for a in accounts], 'accounts': accounts,
            'latest': {'assistant': latest(g.uid), 'shared': latest(0)}}


def devices(uid):
    return [dict(r) for r in db().execute(
        'SELECT id,public_key FROM devices WHERE user_id=? ORDER BY id', (uid,))]


@bp.post('/devices')
@authenticated
def publish():
    raw, = fields('public_key')
    try:
        public = canonical_key(raw)
    except ValueError as exc:
        abort(400, str(exc))
    with db() as conn:
        conn.execute('INSERT INTO devices(user_id,public_key) VALUES(?,?) '
                     'ON CONFLICT DO NOTHING', (g.uid, public))
        device = conn.execute('SELECT id FROM devices WHERE user_id=? AND public_key=?',
                              (g.uid, public)).fetchone()[0]
        if not conn.execute('UPDATE tokens SET device_id=? WHERE token=? '
                            'AND (device_id IS NULL OR device_id=?)',
                            (device, g.token, device)).rowcount:
            abort(409, '请重新登录后登记设备')
    return {'ok': True, 'device_id': device}


@bp.get('/devices/<username>')
@authenticated
def lookup(username):
    uid = receiver_id(username)
    keys = devices(uid)
    if not keys:
        abort(404, '对方尚未登录并生成公钥')
    return {'devices': keys, 'user_id': uid,
            'sync_devices': [d for d in devices(g.uid) if d['id'] != g.device]}


@bp.get('/account')
@authenticated
def account():
    row = db().execute('SELECT id AS user_id,username,legacy_username FROM users WHERE id=?',
                       (g.uid,)).fetchone()
    if not row:
        abort(401, '请重新登录')
    return dict(row)


def verify_account(conn, password):
    row = conn.execute('SELECT password_hash, username FROM users WHERE id=?', (g.uid,)).fetchone()
    if not row:
        abort(401, '请重新登录')
    stored = row['password_hash']
    if not secrets.compare_digest(password_hash(password, stored[:16]), stored):
        abort(403, '当前密码错误')
    # Recheck under the write lock in case a concurrent request revoked this session.
    conn.execute('BEGIN IMMEDIATE')
    current = conn.execute('SELECT username FROM users JOIN tokens ON users.id=tokens.user_id '
                           'WHERE token=? AND user_id=? AND password_hash=?',
                           (g.token, g.uid, stored)).fetchone()
    if not current:
        abort(401, '请重新登录')
    return current['username']


def revoke_others(conn):
    conn.execute('DELETE FROM tokens WHERE user_id=? AND token<>?', (g.uid, g.token))


@bp.post('/account/rename')
@authenticated
def rename():
    password, name = fields('current_password', 'new_username')
    validate_name(name)
    with db() as conn:
        if verify_account(conn, password) == name:
            abort(400, '请填写不同的新用户名')
        try:
            conn.execute('UPDATE users SET username=? WHERE id=?', (name, g.uid))
        except sqlite3.IntegrityError:
            abort(409, '用户名已存在')
        revoke_others(conn)
    return {'ok': True, 'username': name}


@bp.post('/account/password')
@authenticated
def change_password():
    password, new = fields('current_password', 'new_password')
    if new == password:
        abort(400, '新密码不能与当前密码相同')
    digest = password_hash(new, secrets.token_bytes(16))
    with db() as conn:
        verify_account(conn, password)
        conn.execute('UPDATE users SET password_hash=? WHERE id=?', (digest, g.uid))
        revoke_others(conn)
    return {'ok': True}


@bp.post('/account/delete')
@authenticated
def delete_account():
    password, = fields('current_password')
    if request.get_json().get('confirm') is not True:
        abort(400, '请确认永久注销账号')
    with db() as conn:
        verify_account(conn, password)
        ids = (g.uid, g.uid)
        blobs = conn.execute('SELECT stored_name FROM files WHERE sender_id=? OR receiver_id=?',
                             ids).fetchall()
        conn.execute('DELETE FROM space_messages WHERE sender_id=?', (g.uid,))
        conn.execute('DELETE FROM space_keys WHERE owner=?', (g.uid,))
        conn.execute('DELETE FROM messages WHERE sender_id=? OR receiver_id=? OR peer_id=?', ids + (g.uid,))
        conn.execute('DELETE FROM files WHERE sender_id=? OR receiver_id=?', ids)
        conn.execute('DELETE FROM tokens WHERE user_id=?', (g.uid,))
        conn.execute('DELETE FROM devices WHERE user_id=?', (g.uid,))
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_keys'").fetchone():
            conn.execute('DELETE FROM user_keys WHERE user_id=?', (g.uid,))
        conn.execute('DELETE FROM users WHERE id=?', (g.uid,))
    for (name,) in blobs:
        try:
            (Path(current_app.config['UPLOADS']) / name).unlink(missing_ok=True)
        except OSError:
            current_app.logger.exception('清理已注销账号的附件失败')
    return {'ok': True}
