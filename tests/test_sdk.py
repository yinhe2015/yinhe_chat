import os
import subprocess
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from flask import Flask, request
from werkzeug.serving import WSGIRequestHandler, make_server

from app import create_app
from db import db
from yinhe_chat import AIResponder, APIError, ChatError, Client, KeyConflict, Message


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
        self.bot = self.account("bot")

    def account(self, name):
        client = self.enterContext(Client(self.url, key_dir=self.root / "keys"))
        uid = client.register(name, "temp")
        self.assertEqual(client.login(name, "temp"), uid)
        return client

    def test_login_and_key_conflict(self):
        self.assertEqual(self.bot.users(), ["小星 #1", "bot"])
        with Client(self.url, key_dir=self.root/"different") as other:
            with self.assertRaises(APIError) as error:
                other.login("bot", "bad")
            self.assertEqual(error.exception.status_code, 401)
            with self.assertRaises(KeyConflict):
                other.login("bot", "temp")
        with self.app.app_context():
            self.assertEqual(db().execute("SELECT count(*) FROM tokens").fetchone()[0], 2)
        self.alice.send_message("bot", "still works")
        self.assertEqual(self.bot.poll()[0].text, "still works")

    def test_offline_file_and_invalid_message(self):
        self.bot.logout()
        with self.assertRaises(APIError):
            self.bot.users()
        self.alice.send_message("bot", "damaged")
        mid = self.alice.send_message("bot", "离线 🌏")
        path = self.root / "收件.bin"
        path.write_bytes(os.urandom(8192))
        self.alice.send_file("bot", path)
        with self.app.app_context(), db() as conn:
            conn.execute("UPDATE messages SET ciphertext='AAAA' WHERE id=1")
            for row in conn.execute("SELECT ciphertext FROM messages"):
                self.assertNotIn("离线", row[0])
            blob = next((self.root / "uploads").iterdir())
            self.assertNotEqual(blob.read_bytes(), path.read_bytes())
        with Client(self.url + "/", key_dir=self.root / "keys") as restarted:
            restarted.login("bot", "temp")
            bad, text, attachment = restarted.poll()
            self.assertEqual(bad.type, "error")
            self.assertEqual((text.text, text.id, text.sender), ("离线 🌏", mid, "小星 #1"))
            self.assertEqual(attachment.filename, path.name)
            self.assertEqual(restarted.download_file(attachment), path.read_bytes())
            blob.write_bytes(b"corrupted")
            with self.assertRaises(ChatError):
                restarted.download_file(attachment)
            self.assertEqual(restarted.poll(), [])

    def test_handler_failure_and_automated_messages(self):
        stop = Event()
        errors = []
        self.alice.send_message("bot", "ignore", automated=True)
        self.alice.send_message("bot", "fail")
        self.alice.send_message("bot", "ping")

        def handle(msg):
            if msg.text == "fail":
                raise RuntimeError()
            if msg.text == "ping":
                stop.set()
            return "reply " + msg.text

        self.bot.run_bot(handle, stop=stop, on_error=lambda msg, exc: errors.append(msg.text))
        self.assertEqual(errors, ["fail"])
        reply, = self.alice.poll()
        self.assertEqual(reply.text, "reply ping")
        self.assertTrue(reply.automated)

    def test_ai(self):
        api = Flask("fake-model")
        calls = []

        @api.post("/v1/chat/completions")
        def completion():
            calls.append((request.headers["Authorization"], request.json))
            return {"choices": [{"message": {"content": "模型回复"}}]}

        url = self.enterContext(serve(api))
        ai = AIResponder(base_url=url+"/v1", model="local", api_key="demo",
                         allowed_users={"小星 #1", "bob"}, history_turns=1)
        self.alice.send_message("bot", "私聊")
        self.alice.send_message("bot", "/ai 你好")
        stop = Event()

        def answer(msg):
            stop.set()
            return ai(msg)

        self.bot.run_bot(answer, stop=stop)
        self.assertEqual(self.alice.poll()[0].text, "模型回复")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "Bearer demo")
        self.assertEqual(calls[0][1]["model"], "local")

        def ask(name, text):
            return ai(Message(1, name, 0, "text", text=text))

        self.assertIsNone(ask("eve", "/ai 未授权"))
        self.assertIsNone(ask("bob", "/airport"))
        ask("bob", "/ai 另一个用户")
        self.assertEqual(len(calls[-1][1]["messages"]), 2)
        ask("小星 #1", "/ai 继续")
        self.assertEqual([m["content"] for m in calls[-1][1]["messages"][1:]],
                         ["你好", "模型回复", "继续"])
        ask("小星 #1", "/ai reset")
        ask("小星 #1", "/ai 新问题")
        self.assertEqual(len(calls[-1][1]["messages"]), 2)
        self.assertEqual(len(calls), 4)

    def test_cli(self):
        def run(*args, text=""):
            return subprocess.run([sys.executable, "-m", "yinhe_chat", "-u", "cli", *args],
                                  env={**os.environ, "YINHE_SERVER": self.url,
                                       "YINHE_KEY_DIR": str(self.root/"cli"), "YINHE_PASSWORD": "temp"},
                                  input=text, capture_output=True, text=True, check=True, timeout=10)
        run("register")
        run("send", "bot", "命令行")
        self.assertEqual(self.bot.poll()[0].text, "命令行")
        self.bot.send_message("cli", "你好")
        result = run("chat", "bot", text="回复\n/quit\n")
        self.assertIn("bot > 你好", result.stdout)
        self.assertEqual(self.bot.poll()[0].text, "回复")
