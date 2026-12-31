"""Persistent, authenticated histories. Only the server chooses the owner."""
import secrets
from base64 import b64decode, b64encode

from flask import Blueprint, abort, g, request

from auth import authenticated, fields
from db import db

bp = Blueprint('spaces', __name__)


def owner_id(space):
    if space == 'assistant':
        return g.uid
    if space == 'shared':
        return 0
    abort(404, '会话不存在')


@bp.get('/spaces/<space>')
@authenticated
def history(space):
    owner = owner_id(space)
    try:
        after = int(request.args.get('after', 0))
    except ValueError:
        abort(400, '消息位置无效')
    if not 0 <= after <= 2**63 - 1:
        abort(400, '消息位置无效')
    conn = db()
    key = conn.execute('SELECT secret FROM space_keys WHERE owner=?', (owner,)).fetchone()
    if not key:
        with conn:
            conn.execute('INSERT OR IGNORE INTO space_keys(owner,secret) '
                         'SELECT ?,? WHERE EXISTS (SELECT 1 FROM users WHERE id=?)',
                         (owner, secrets.token_bytes(32), g.uid))
            key = conn.execute('SELECT secret FROM space_keys WHERE owner=?', (owner,)).fetchone()
            if not key:
                abort(401, '请重新登录')
    encoded = b64encode(key[0]).decode()
    if request.args.get('key_only') == '1':
        return {'key': encoded}
    rows = conn.execute(
        'SELECT m.id,m.sender_id,u.username AS sender,m.created_at,m.ciphertext,m.iv '
        'FROM space_messages m JOIN users u ON u.id=m.sender_id '
        'WHERE m.owner=? AND m.id>? ORDER BY m.id LIMIT 101', (owner, after)).fetchall()
    return {'key': encoded, 'messages': [dict(r) for r in rows[:100]],
            'more': len(rows) > 100}


@bp.post('/spaces/<space>')
@authenticated
def post(space):
    owner = owner_id(space)
    ciphertext, iv = fields('ciphertext', 'iv')
    try:
        if len(b64decode(iv, validate=True)) != 12 or len(b64decode(ciphertext, validate=True)) < 16:
            raise ValueError
    except ValueError:
        abort(400, '密文或 IV 格式错误')
    with db() as conn:
        if not conn.execute('SELECT 1 FROM space_keys WHERE owner=?', (owner,)).fetchone():
            abort(409, '请先打开会话')
        mid = conn.execute('INSERT INTO space_messages(owner,sender_id,ciphertext,iv,created_at) '
                           'VALUES(?,?,?,?,unixepoch())', (owner, g.uid, ciphertext, iv)).lastrowid
    return {'ok': True, 'message_id': mid}
