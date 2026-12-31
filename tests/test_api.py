import hashlib
import io
import sqlite3
from pathlib import Path
import tempfile
import unittest

from app import create_app
from db import db, SCHEMA
from yinhe_chat import _crypto


class ChatTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.app = create_app(dict(TESTING=True, DATABASE=root/'test.db', UPLOADS=root/'files'))
        self.client = self.app.test_client()
        self.headers = {}
        for name in ('alice', 'bob', 'eve'):
            data = dict(username=name, password='temp-secret')
            self.assertEqual(self.client.post('/api/register', json=data).status_code, 200)
            token = self.client.post('/api/login', json=data).json['token']
            self.headers[name] = {'Authorization': 'Bearer ' + token}

    def test_auth(self):
        with self.app.app_context():
            digests = [r[0] for r in db().execute('SELECT password_hash FROM users')]
            self.assertEqual(len(set(digests)), 3)
            for digest in digests:
                self.assertEqual(len(digest), 48)
                self.assertEqual(digest[16:], hashlib.pbkdf2_hmac(
                    'sha256', b'temp-secret', digest[:16], 200000))
        data = dict(username='alice', password='wrong')
        self.assertEqual(self.client.post('/api/register', json=data).status_code, 409)
        self.assertEqual(self.client.post('/api/login', json=data).status_code, 401)
        h = self.headers['alice']
        self.assertEqual(self.client.get('/api/users', headers=h).json['users'], ['alice','bob','eve'])
        self.assertEqual(self.client.post('/api/logout', headers=h).status_code, 200)
        self.assertEqual(self.client.get('/api/users', headers=h).status_code, 401)

    def test_files(self):
        data = dict(receiver='bob', filename='../../a', file=(io.BytesIO(b'opaque'), 'x'))
        result = self.client.post('/api/files', data=data, headers=self.headers['alice'])
        url = '/api/files/' + str(result.json['file_id'])
        for name in ('alice', 'bob'):
            with self.client.get(url, headers=self.headers[name]) as response:
                self.assertEqual(response.data, b'opaque')
        self.assertEqual(self.client.get(url, headers=self.headers['eve']).status_code, 403)
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get('/api/files/999', headers=self.headers['eve']).status_code, 404)
        self.app.config['MAX_CONTENT_LENGTH'] = 100
        result = self.client.post('/api/files', headers=self.headers['alice'],
                                  data={'file': (io.BytesIO(bytes(150)), 'x')})
        self.assertEqual(result.status_code, 413)

    def test_delivery(self):
        body = dict(receiver='bob', iv='A'*16, ciphertext='B'*32)
        result = self.client.post('/api/messages', json=body, headers=self.headers['alice'])
        self.assertTrue(result.json['ok'])

        def pending(name):
            return self.client.get('/api/messages/pending', headers=self.headers[name]).json['messages']

        self.assertEqual(pending('eve'), [])
        batch = pending('bob')
        self.assertEqual(batch[0]['sender'], 'alice')
        self.assertEqual(batch[0]['ciphertext'], body['ciphertext'])
        self.assertEqual(pending('bob'), [])

    def test_upgrade_pending_messages(self):
        path = self.app.config['DATABASE'].with_name('old.db')
        keys = [_crypto.public_jwk(_crypto.private_key(path.with_suffix(ext), create=True))
                for ext in ('.alice', '.bob')]
        conn = sqlite3.connect(path)
        with conn:
            conn.executescript(SCHEMA)
            conn.execute('CREATE TABLE user_keys(user_id INTEGER PRIMARY KEY, public_key TEXT, updated_at INTEGER)')
            for uid, name in enumerate(('alice', 'bob'), 1):
                conn.execute('INSERT INTO users VALUES(?,?,?,0)', (uid, name, b''))
                conn.execute('INSERT INTO user_keys VALUES(?,?,0)', (uid, keys[uid-1]))
            conn.execute("INSERT INTO users VALUES(3,'eve',X'',0)")
            conn.execute('INSERT INTO user_keys VALUES(3,?,0)',
                         ('{"kty":"EC","crv":"P-256","x":"bad","y":"bad"}',))
            conn.execute("INSERT INTO tokens VALUES('old',2,0)")
            conn.execute("INSERT INTO messages VALUES(1,1,2,'encrypted','iv',0,0)")
        conn.close()
        config = dict(TESTING=True, DATABASE=path, UPLOADS=self.app.config['UPLOADS'])
        create_app(config)
        client = create_app(config).test_client()
        headers = {'Authorization': 'Bearer old'}
        self.assertEqual(client.get('/api/devices/eve', headers=headers).status_code, 404)
        self.assertEqual(client.post('/api/devices', headers=headers,
                                     json={'public_key': keys[1]}).status_code, 200)
        batch = client.get('/api/messages/pending', headers=headers).json['messages']
        self.assertEqual([(m['id'], m['sender_key']) for m in batch], [(1, keys[0])])

    def test_account_auth_and_confirmation(self):
        for action in ('rename', 'password', 'delete'):
            self.assertEqual(self.client.post('/api/account/' + action, json={}).status_code, 401)
        h = self.headers['alice']
        for confirm in (False, None, "true", 1):
            res = self.client.post('/api/account/delete', headers=h,
                                   json=dict(current_password='temp-secret', confirm=confirm))
            self.assertEqual(res.status_code, 400)
        self.assertEqual(self.client.get('/api/account', headers=h).json['username'], 'alice')
        self.assertEqual(self.client.post('/api/account/delete', headers=h,
                         json=dict(current_password='temp-secret', confirm=True)).status_code, 200)
        self.assertEqual(self.client.get('/api/users', headers=h).status_code, 401)

    def test_legacy_key_slot_survives_rename(self):
        with self.app.app_context(), db() as conn:
            conn.execute('ALTER TABLE users DROP COLUMN legacy_username')
            conn.execute('ALTER TABLE messages DROP COLUMN peer_id')
            conn.execute('ALTER TABLE files DROP COLUMN shared')
            conn.execute('PRAGMA user_version=1')
        config = {k: self.app.config[k] for k in ('DATABASE', 'UPLOADS', 'TESTING')}
        client = create_app(config).test_client()
        res = client.post('/api/account/rename', headers=self.headers['alice'],
                          json=dict(new_username='alice2', current_password='temp-secret'))
        self.assertEqual(res.status_code, 200)
        client = create_app(config).test_client()
        data = client.post('/api/login', json=dict(username='alice2', password='temp-secret')).json
        self.assertEqual(data['legacy_username'], 'alice')
        client.post('/api/register', json=dict(username='alice', password='another'))
        data = client.post('/api/login', json=dict(username='alice', password='another')).json
        self.assertIsNone(data['legacy_username'])

    def test_space_boundaries(self):
        url = '/api/spaces/assistant'
        a, b = self.headers['alice'], self.headers['bob']
        for space in ('assistant', 'shared'):
            endpoint = '/api/spaces/' + space
            self.assertEqual(self.client.get(endpoint).status_code, 401)
            self.assertEqual(self.client.post(endpoint, json={}).status_code, 401)
        self.assertEqual(self.client.get('/api/spaces/unknown', headers=a).status_code, 404)
        key = self.client.get(url, headers=a).json['key']
        other = self.client.get(url+'?owner=1', headers=b).json
        self.assertNotEqual(other['key'], key)
        self.assertEqual(self.client.post(url, headers=a, json=dict(ciphertext='!!', iv='?')).status_code, 400)
        data = dict(owner=1, sender_id=1, ciphertext='A'*32, iv='A'*16)
        self.assertEqual(self.client.post(url, headers=b, json=data).status_code, 200)
        self.assertEqual(self.client.get(url, headers=a).json['messages'], [])
        self.assertEqual(self.client.get(url, headers=b).json['messages'][0]['sender'], 'bob')
        with self.app.app_context(), db() as conn:
            conn.executemany('INSERT INTO space_messages(owner,sender_id,ciphertext,iv,created_at) '
                             'VALUES(1,1,?,?,unixepoch())', [('A'*32, 'A'*16)]*101)
        page = self.client.get(url, headers=a).json
        self.assertTrue(page['more'])
        self.assertEqual(len(page['messages']), 100)
        last = page['messages'][-1]['id']
        next_page = self.client.get(f'{url}?after={last}', headers=a).json
        self.assertFalse(next_page['more'])
        self.assertEqual(len(next_page['messages']), 1)
