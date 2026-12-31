from base64 import b64decode
from flask import Blueprint, abort, g, request
from auth import authenticated, devices, fields, receiver_id
from db import db

bp = Blueprint('messages', __name__)


@bp.post('/messages')
@authenticated
def send():
    name, = fields('receiver')
    data = request.get_json()
    copies = data.get('copies', [data])
    if not isinstance(copies, list) or not copies:
        abort(400, '缺少设备密文')
    try:
        for item in copies:
            if (not isinstance(item, dict)
                    or type(item.get('device_id', 0)) is not int
                    or len(b64decode(item['iv'], validate=True)) != 12
                    or len(b64decode(item['ciphertext'], validate=True)) < 16):
                raise ValueError
    except (KeyError, TypeError, ValueError):
        abort(400, '密文或 IV 格式错误')
    with db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        recipient = receiver_id(name)
        if recipient == g.uid:
            abort(400, '请选择其他用户')
        if data.get('receiver_id', recipient) != recipient:
            abort(409, '联系人已变更，请重新选择')
        targets = [d['id'] for d in devices(recipient)]
        if not g.device and (targets or devices(g.uid)):
            abort(409, '请升级客户端并重新登录')
        if g.device and not targets:
            abort(404, '对方尚未登录并生成公钥')
        # Older clients submit recipient copies only. A sync-aware client must
        # cover both sets atomically, even when a new device joins mid-send.
        sync = []
        if g.device and data.get('sync') is True:
            sync = [d['id'] for d in devices(g.uid) if d['id'] != g.device]
        recipient_devices = targets or [None]
        if [item.get('device_id') for item in copies] != recipient_devices + sync:
            abort(409, '收件设备已变化，请重新发送')
        mid = None
        for index, item in enumerate(copies):
            outgoing = index >= len(recipient_devices)
            row = conn.execute(
                'INSERT INTO messages(sender_id,receiver_id,ciphertext,iv,created_at,'
                'sender_device,receiver_device,logical_id,peer_id) VALUES(?,?,?,?,unixepoch(),?,?,?,?)',
                (g.uid, g.uid if outgoing else recipient, item['ciphertext'], item['iv'], g.device,
                 item.get('device_id'), mid, recipient if outgoing else None))
            if mid is None:
                mid = row.lastrowid
    return {'ok': True, 'message_id': mid}


@bp.get('/messages/pending')
@authenticated
def pending():
    with db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if not g.device and devices(g.uid):
            abort(409, '请升级客户端并重新登录')
        args = (g.uid, g.device, request.args.get('include_sent') == '1')
        rows = conn.execute(
            'SELECT coalesce(m.logical_id,m.id) AS id,m.sender_id,u.username AS sender,'
            'm.peer_id,p.username AS peer,d.public_key AS sender_key,m.ciphertext,m.iv,m.created_at '
            'FROM messages m JOIN users u ON u.id=m.sender_id '
            'LEFT JOIN users p ON p.id=m.peer_id LEFT JOIN devices d ON d.id=m.sender_device '
            'WHERE m.receiver_id=? AND m.receiver_device IS ? AND m.delivered=0 '
            'AND (m.peer_id IS NULL OR ?) ORDER BY m.id',
            args).fetchall()
        if rows:
            conn.execute('UPDATE messages SET delivered=1 WHERE receiver_id=? '
                         'AND receiver_device IS ? AND delivered=0 '
                         'AND (peer_id IS NULL OR ?)', args)
    return {'messages': [dict(r) for r in rows]}
