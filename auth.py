import hashlib
import json
import secrets
import sqlite3
from functools import wraps

from flask import Blueprint, abort, g, request
from db import db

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
        row = db().execute('SELECT user_id FROM tokens WHERE token=?', (token,)).fetchone()
        if scheme.lower() != 'bearer' or not row:
            abort(401, '请重新登录')
        g.uid, g.token = row[0], token
        return fn(*args, **kwargs)
    return wrapped


def receiver_id(name):
    row = db().execute('SELECT id FROM users WHERE username=?', (name,)).fetchone()
    if not row:
        abort(404, '用户不存在')
    return row[0]


def password_hash(password, salt):
    return salt + hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 200000)


@bp.post('/register')
def register():
    name, password = fields('username', 'password')
    if (name != name.strip() or not name.isprintable() or '/' in name
            or name in ('.', '..')):
        abort(400, '用户名无效，请去掉首尾空格、斜杠或特殊路径字符')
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
    row = db().execute('SELECT id,password_hash FROM users WHERE username=?', (name,)).fetchone()
    stored = row['password_hash'] if row else bytes(48)
    if not secrets.compare_digest(password_hash(password, stored[:16]), stored) or not row:
        abort(401, '用户名或密码错误')
    token = secrets.token_urlsafe(32)
    with db() as conn:
        conn.execute('INSERT INTO tokens VALUES(?,?,unixepoch())', (token, row['id']))
    return {'ok': True, 'token': token, 'user_id': row['id']}


@bp.post('/logout')
@authenticated
def logout():
    with db() as conn:
        conn.execute('DELETE FROM tokens WHERE token=?', (g.token,))
    return {'ok': True}


@bp.get('/users')
@authenticated
def users():
    return {'users': [r[0] for r in db().execute('SELECT username FROM users ORDER BY id')]}


@bp.post('/keys')
@authenticated
def publish():
    raw, = fields('public_key')
    try:
        key = json.loads(raw)
    except ValueError:
        abort(400, '公钥格式错误')
    if (not isinstance(key, dict) or 'd' in key or key.get('kty') != 'EC'
            or key.get('crv') != 'P-256'
            or not all(isinstance(key.get(k), str) and key[k] for k in ('x', 'y'))):
        abort(400, '请提供 P-256 公钥')
    with db() as conn:
        conn.execute('INSERT INTO user_keys VALUES(?,?,unixepoch()) '
                     'ON CONFLICT(user_id) DO UPDATE SET public_key=excluded.public_key, '
                     'updated_at=excluded.updated_at', (g.uid, raw))
    return {'ok': True}


@bp.get('/keys/<username>')
@authenticated
def lookup(username):
    row = db().execute('SELECT public_key FROM user_keys WHERE user_id=?',
                       (receiver_id(username),)).fetchone()
    if not row:
        abort(404, '对方尚未登录并生成公钥')
    return {'public_key': row[0]}
