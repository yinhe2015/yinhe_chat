from pathlib import Path
from uuid import uuid4
from flask import Blueprint, abort, current_app, g, request, send_file
from auth import authenticated, receiver_id
from db import db

bp = Blueprint('files', __name__)


@bp.post('/files')
@authenticated
def upload():
    part = request.files.get('file')
    name = request.form.get('filename')
    space = request.form.get('space')
    if space is not None and space not in ('assistant', 'shared'):
        abort(400, '会话无效')
    if part is None or not name or (not space and not request.form.get('receiver')):
        abort(400, '请选择文件和接收人')
    path = Path(current_app.config['UPLOADS']) / uuid4().hex
    try:
        part.save(path)
        with db() as conn:
            conn.execute('BEGIN IMMEDIATE')
            uid = g.uid if space else receiver_id(request.form['receiver'])
            if request.form.get('receiver_id', str(uid)) != str(uid):
                abort(409, '联系人已变更，请重新选择')
            fid = conn.execute(
                'INSERT INTO files(sender_id,receiver_id,filename,stored_name,size,created_at,shared) '
                'VALUES(?,?,?,?,?,unixepoch(),?)',
                (g.uid, uid, name, path.name, path.stat().st_size, space == 'shared')
            ).lastrowid
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return {'ok': True, 'file_id': fid}


@bp.get('/files/<int:fid>')
@authenticated
def download(fid):
    row = db().execute('SELECT * FROM files WHERE id=?', (fid,)).fetchone()
    if not row:
        abort(404, '文件不存在')
    if not row['shared'] and g.uid not in (row['sender_id'], row['receiver_id']):
        abort(403, '无权下载此文件')
    path = Path(current_app.config['UPLOADS']) / row['stored_name']
    if not path.is_file():
        abort(404, '文件不存在')
    return send_file(path, mimetype='application/octet-stream', as_attachment=True)
