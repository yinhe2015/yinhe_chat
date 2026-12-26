import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from werkzeug.serving import WSGIRequestHandler, make_server

from app import create_app
from db import db
from yinhe_chat import APIError, ChatError, Client, KeyConflict, _crypto


class QuietHandler(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


@contextmanager
def serve(app):
    with make_server("127.0.0.1", 0, app, request_handler=QuietHandler) as server:
        thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


class SDKTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.app = create_app(dict(TESTING=True, DATABASE=self.root / "db",
                                   UPLOADS=self.root / "uploads"))
        self.url = self.enterContext(serve(self.app))
        self.alice = self.account("小星 #1")
        self.bob = self.account("bob")

    def account(self, name):
        client = self.enterContext(Client(self.url, key_dir=self.root / "keys"))
        uid = client.register(name, "temp")
        self.assertEqual(client.login(name, "temp"), uid)
        return client

    def test_login_on_another_device(self):
        self.assertEqual(self.bob.users(), ["小星 #1", "bob"])
        with Client(self.url, key_dir=self.root/"different") as other:
            with self.assertRaises(APIError) as error:
                other.login("bob", "bad")
            self.assertEqual(error.exception.status_code, 401)
            self.alice.send_message("bob", "登记前")
            other.login("bob", "temp")
            self.assertEqual(other.poll(), [])
            self.assertEqual(self.bob.poll()[0].text, "登记前")
            mid = self.alice.send_message("bob", "两端")
            for client in (other, self.bob):
                msg, = client.poll()
                self.assertEqual((msg.id, msg.text), (mid, "两端"))
                self.assertEqual(client.poll(), [])
            other.send_message("小星 #1", "电脑二")
            self.bob.send_message("小星 #1", "电脑一")
            self.assertEqual([m.text for m in self.alice.poll()], ["电脑二", "电脑一"])
        with self.app.app_context():
            self.assertEqual(db().execute("SELECT count(*) FROM tokens").fetchone()[0], 2)
        self.alice.send_message("bob", "still works")
        self.assertEqual(self.bob.poll()[0].text, "still works")

        with Client(self.url, key_dir=self.root/"different") as restarted:
            restarted.login("bob", "temp")
            self.assertEqual([m.text for m in restarted.poll()], ["still works"])
            with self.app.app_context():
                self.assertEqual(db().execute("SELECT count(*) FROM devices").fetchone()[0], 3)

    def test_corrupt_key_is_not_replaced(self):
        self.bob.logout()
        path = _crypto.key_path(self.root / "keys", self.url, "bob")
        path.write_bytes(b"invalid")
        with self.assertRaises(KeyConflict):
            self.bob.login("bob", "temp")
        self.assertEqual(path.read_bytes(), b"invalid")

    def test_device_added_during_send(self):
        keys = self.alice._shared_keys("bob")
        with Client(self.url, key_dir=self.root/"extra") as extra:
            extra.login("bob", "temp")
            mid = self.alice._send("bob", {"type": "text", "text": "race"}, keys)
            for client in (extra, self.bob):
                self.assertEqual([m.id for m in client.poll()], [mid])

    def test_offline_file_and_invalid_message(self):
        self.bob.logout()
        with self.assertRaises(APIError):
            self.bob.users()
        self.alice.send_message("bob", "damaged")
        mid = self.alice.send_message("bob", "离线 🌏")
        path = self.root / "收件.bin"
        path.write_bytes(os.urandom(8192))
        self.alice.send_file("bob", path)
        with self.app.app_context(), db() as conn:
            conn.execute("UPDATE messages SET ciphertext='AAAA' WHERE id=1")
            for row in conn.execute("SELECT ciphertext FROM messages"):
                self.assertNotIn("离线", row[0])
            blob = next((self.root / "uploads").iterdir())
            self.assertNotEqual(blob.read_bytes(), path.read_bytes())
        with Client(self.url + "/", key_dir=self.root / "keys") as restarted:
            restarted.login("bob", "temp")
            bad, text, attachment = restarted.poll()
            self.assertEqual(bad.type, "error")
            self.assertEqual((text.text, text.id, text.sender), ("离线 🌏", mid, "小星 #1"))
            self.assertEqual(attachment.filename, path.name)
            self.assertEqual(restarted.download_file(attachment), path.read_bytes())
            blob.write_bytes(b"corrupted")
            with self.assertRaises(ChatError):
                restarted.download_file(attachment)
            self.assertEqual(restarted.poll(), [])

    def test_listen_finishes_batch_without_automatic_replies(self):
        stop = Event()
        first = self.alice.send_message("bob", "第一条")
        second = self.alice.send_message("bob", "第二条")
        incoming = self.bob.listen(interval=0.1, stop=stop)
        self.assertEqual(next(incoming).id, first)
        stop.set()
        third = self.alice.send_message("bob", "下一批")
        self.assertEqual([msg.id for msg in incoming], [second])
        self.assertEqual([msg.id for msg in self.bob.poll()], [third])
        self.assertEqual(self.alice.poll(), [])

    def test_reply_from_application(self):
        self.alice.send_message("bob", "你好")
        msg, = self.bob.poll()
        self.bob.send_message(msg.sender, f"收到 {msg.text}")
        reply, = self.alice.poll()
        self.assertEqual((reply.sender, reply.text), ("bob", "收到 你好"))

    def test_listen_rejects_bad_interval_and_invalid_session(self):
        with self.assertRaises(ValueError):
            next(self.bob.listen(interval=0))
        self.bob.logout()
        with self.assertRaises(APIError) as error:
            next(self.bob.listen())
        self.assertEqual(error.exception.status_code, 401)
