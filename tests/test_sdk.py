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
        path = _crypto.key_path(self.root / "keys", self.url, "\0uid:2")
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

    def test_rename_and_password_across_devices(self):
        with Client(self.url, key_dir=self.root/"second") as other:
            other.login("bob", "temp")
            self.alice.send_message("bob", "改名前的消息")
            for name, password, code in [("小星 #1", "temp", 409), ("bad/name", "temp", 400),
                                         ("new", "wrong", 403), ("bob", "temp", 400)]:
                with self.assertRaises(APIError) as error:
                    self.bob.rename(name, password)
                self.assertEqual(error.exception.status_code, code)
                self.assertEqual(self.bob.username, "bob")
            self.bob.rename("小月", "temp")
            self.assertEqual(self.bob.username, "小月")
            self.assertEqual(self.bob.poll()[0].text, "改名前的消息")
            self.assertEqual(self.alice.users(), ["小星 #1", "小月"])
            with self.assertRaises(APIError):
                other.poll()
            self.assertIsNone(other.username)
            with self.assertRaises(APIError):
                other.login("bob", "temp")
            other.login("小月", "temp")
            self.assertEqual(other.poll()[0].text, "改名前的消息")
            with self.assertRaises(APIError):
                self.bob.change_password("wrong", "new")
            self.bob.change_password("temp", "new")
            with self.assertRaises(APIError):
                other.users()
            with self.assertRaises(APIError):
                other.login("小月", "temp")
            other.login("小月", "new")
            self.bob.send_message("小星 #1", "改密后")
            self.assertEqual(self.alice.poll()[0].sender, "小月")
            self.bob.logout()
            self.alice.send_message("小月", "离线")
            self.bob.login("小月", "new")
            self.assertEqual(self.bob.poll()[0].text, "离线")

    def test_delete_only_own_data(self):
        other = self.account("other")
        path = self.root / "file.txt"
        path.write_text("hello")
        self.alice.send_file("bob", path)
        self.bob.send_file("小星 #1", path)
        self.alice.send_file("other", path)
        with self.assertRaises(ValueError):
            self.bob.delete_account("temp")
        with self.assertRaises(APIError):
            self.bob.delete_account("wrong", confirm=True)
        self.assertEqual(len(list((self.root/"uploads").iterdir())), 3)
        self.bob.delete_account("temp", confirm=True)
        self.assertIsNone(self.bob.username)
        self.assertEqual(self.alice.users(), ["小星 #1", "other"])
        self.assertEqual(self.alice.poll(), [])
        self.assertEqual(len(list((self.root/"uploads").iterdir())), 1)
        self.assertEqual(other.download_file(other.poll()[0]), path.read_bytes())
        with self.app.app_context():
            self.assertEqual(db().execute("PRAGMA foreign_key_check").fetchall(), [])
        with self.assertRaises(APIError):
            self.bob.login("bob", "temp")
        replacement = self.account("bob")
        self.assertEqual(replacement.poll(), [])

    def test_sent_copy_on_other_device(self):
        path = self.root / "sent.bin"
        path.write_bytes(os.urandom(5000))
        with Client(self.url, key_dir=self.root/"second") as second:
            stale_keys = self.bob._shared_keys("小星 #1")
            second.login("bob", "temp")
            second.logout()
            mid = self.bob._send("小星 #1", {"type": "text", "text": "新消息"}, stale_keys)
            fid = self.bob.send_file("小星 #1", path)
            self.assertEqual(self.bob.poll(include_sent=True), [])
            incoming, attachment = self.alice.poll(include_sent=True)
            self.assertFalse(incoming.outgoing)
            self.assertEqual((incoming.id, attachment.id), (mid, fid))
            self.alice.rename("新名字", "temp")
            second.login("bob", "temp")
            self.assertEqual(second.poll(), [])
            sent, file = second.poll(include_sent=True)
            self.assertTrue(sent.outgoing and file.outgoing)
            self.assertEqual((sent.id, sent.sender, sent.peer, sent.text), (mid, "bob", "新名字", "新消息"))
            self.assertEqual(file.id, fid)
            self.assertEqual(second.download_file(file), path.read_bytes())
            self.assertEqual(second.poll(include_sent=True), [])
            self.alice.delete_account("temp", confirm=True)
            with self.app.app_context():
                self.assertEqual(db().execute("SELECT count(*) FROM messages").fetchone()[0], 0)

    def test_spaces_privacy_and_history(self):
        path = self.root / "private.bin"
        path.write_bytes(os.urandom(500))
        self.bob.send_space_message("assistant", "备忘录")
        self.bob.send_space_file("assistant", path)
        self.assertEqual(self.alice.space_history("assistant"), [])
        self.bob.send_space_message("shared", "所有人")
        mid = self.alice.send_space_file("shared", path)
        with Client(self.url, key_dir=self.root/"new") as other:
            other.login("bob", "temp")
            note, file = other.space_history("assistant")
            self.assertEqual(note.text, "备忘录")
            self.assertEqual(other.download_file(file), path.read_bytes())
            with self.assertRaises(APIError) as error:
                self.alice.download_file(file)
            self.assertEqual(error.exception.status_code, 403)
            self.assertEqual(other.space_history("assistant", after=note.id), [file])
        newcomer = self.account("第三人")
        public, attachment = newcomer.space_history("shared")
        self.assertEqual((public.sender, public.text), ("bob", "所有人"))
        self.assertEqual(attachment.id, mid)
        self.assertEqual(newcomer.download_file(attachment), path.read_bytes())
        self.assertEqual(newcomer.poll(include_sent=True), [])
        self.bob.delete_account("temp", confirm=True)
        self.assertEqual(newcomer.space_history("shared"), [attachment])
        self.assertEqual(self.account("bob").space_history("assistant"), [])
        with self.app.app_context():
            self.assertEqual(db().execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(db().execute("SELECT count(*) FROM space_keys WHERE owner=2").fetchone()[0], 0)
