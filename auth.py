import hashlib
import secrets
import sqlite3
from functools import wraps

from flask import Blueprint, abort, g, request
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
        conn.execute('INSERT INTO tokens(token,user_id,created_at) VALUES(?,?,unixepoch())', (token, row['id']))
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
    keys = devices(receiver_id(username))
    if not keys:
        abort(404, '对方尚未登录并生成公钥')
    return {'devices': keys}
