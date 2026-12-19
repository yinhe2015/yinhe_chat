from base64 import b64decode
from flask import Blueprint, abort, g
from auth import authenticated, fields, receiver_id
from db import db

bp = Blueprint('messages', __name__)


@bp.post('/messages')
@authenticated
def send():
    name, ciphertext, iv = fields('receiver', 'ciphertext', 'iv')
    recipient = receiver_id(name)
    if recipient == g.uid:
        abort(400, '请选择其他用户')
    try:
        if len(b64decode(iv, validate=True)) != 12 or len(b64decode(ciphertext, validate=True)) < 16:
            raise ValueError
    except ValueError:
        abort(400, '密文或 IV 格式错误')
    with db() as conn:
        mid = conn.execute(
            'INSERT INTO messages(sender_id,receiver_id,ciphertext,iv,created_at) '
            'VALUES(?,?,?,?,unixepoch())', (g.uid, recipient, ciphertext, iv)
        ).lastrowid
    return {'ok': True, 'message_id': mid}


@bp.get('/messages/pending')
@authenticated
def pending():
    with db() as conn:
        # Serialize competing polls so a batch can only be claimed once.
        conn.execute('BEGIN IMMEDIATE')
        rows = conn.execute(
            'SELECT m.id,u.username AS sender,m.ciphertext,m.iv,m.created_at '
            'FROM messages m JOIN users u ON u.id=m.sender_id '
            'WHERE m.receiver_id=? AND m.delivered=0 ORDER BY m.id', (g.uid,)
        ).fetchall()
        if rows:
            conn.execute('UPDATE messages SET delivered=1 WHERE receiver_id=? AND delivered=0',
                         (g.uid,))
    return {'messages': [dict(r) for r in rows]}
