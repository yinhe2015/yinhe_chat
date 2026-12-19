import json
import logging
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Literal
from urllib.parse import quote

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import _crypto as crypto
from .errors import APIError, ChatError, KeyConflict, NetworkError

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Message:
    id: int
    sender: str
    created_at: int
    type: Literal["text", "file", "error"]
    text: str = field(default="", repr=False)
    automated: bool = False
    filename: str = ""
    file_id: int | None = None
    _key: bytes = field(default=b"", repr=False)
    _iv: str = field(default="", repr=False)
    error: str = ""


class Client:
    """Synchronous Yinhe LAN client. Use a separate instance per account."""

    def __init__(self, server: str, *, key_dir: str | Path | None = None, timeout: float = 30):
        url = httpx.URL(server)
        if url.scheme not in ("http", "https") or not url.host or url.userinfo or url.query or url.fragment:
            raise ValueError("请提供服务器地址，例如 http://127.0.0.1:5001")
        self.server = str(url).rstrip("/")
        self.key_dir = Path(key_dir).expanduser() if key_dir else Path.home() / ".yinhe-chat" / "keys"
        self._http = httpx.Client(base_url=self.server + "/api/", timeout=timeout, trust_env=False)
        self.username: str | None = None
        self._private: ec.EllipticCurvePrivateKey | None = None

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.RequestError as exc:
            raise NetworkError("聊天服务器连接失败或超时") from exc
        if not response.is_success:
            try:
                detail = response.json()["error"]
            except (KeyError, TypeError, ValueError):
                detail = f"HTTP {response.status_code}"
            raise APIError(response.status_code, detail)
        return response

    def register(self, username: str, password: str) -> int:
        """Register only. Login publishes the first public key."""
        return self._request("POST", "register", json={
            "username": username, "password": password
        }).json()["user_id"]

    def _public(self, username: str) -> ec.EllipticCurvePublicKey:
        if not username or username in (".", "..") or "/" in username:
            raise ValueError("用户名无效")
        response = self._request("GET", "keys/" + quote(username, safe=""))
        try:
            return crypto.parse_jwk(response.json()["public_key"])
        except (TypeError, KeyError, ValueError, RecursionError) as exc:
            raise ChatError("无法读取用户公钥") from exc

    def login(self, username: str, password: str) -> int:
        if self.username is not None:
            raise ChatError("请先登出当前账号")
        data = self._request("POST", "login", json={
            "username": username, "password": password
        }).json()
        self._http.headers["Authorization"] = "Bearer " + data["token"]
        try:
            try:
                remote = self._public(username)
            except APIError as exc:
                if exc.status_code != 404:
                    raise
                remote = None
            path = crypto.key_path(self.key_dir, self.server, username)
            key = crypto.private_key(path, create=remote is None)
            if remote is None:
                self._request("POST", "keys", json={"public_key": crypto.public_jwk(key)})
            elif key.public_key().public_numbers() != remote.public_numbers():
                raise KeyConflict("本地私钥与服务器公钥不匹配，请恢复原密钥或使用独立账号")
        except BaseException:
            with suppress(ChatError):
                self.logout()
            raise
        self.username, self._private = username, key
        return data["user_id"]

    def logout(self) -> None:
        if "Authorization" not in self._http.headers:
            return
        try:
            self._request("POST", "logout")
        finally:
            del self._http.headers["Authorization"]
            self.username = self._private = None

    def close(self) -> None:
        """Best-effort token revocation. Use logout() to check for revocation errors."""
        try:
            self.logout()
        except ChatError:
            log.warning("无法确认服务端令牌已撤销")
        finally:
            self._http.close()

    def users(self) -> list[str]:
        return self._request("GET", "users").json()["users"]

    def _shared_key(self, peer: str) -> bytes:
        if self._private is None:
            raise ChatError("请先登录")
        if peer == self.username:
            raise ValueError("请选择其他用户")
        return self._private.exchange(ec.ECDH(), self._public(peer))

    def _send(self, receiver: str, content: dict, key: bytes) -> int:
        raw = json.dumps(content, ensure_ascii=False).encode()
        encrypted, iv = crypto.encrypt(key, raw)
        return self._request("POST", "messages", json={
            "receiver": receiver, "ciphertext": crypto.encode(encrypted), "iv": iv
        }).json()["message_id"]

    def send_message(self, receiver: str, text: str, *, automated: bool = False) -> int:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("消息不能为空")
        return self._send(receiver, {"type": "text", "text": text, "automated": automated},
                          self._shared_key(receiver))

    def send_file(self, receiver: str, path: str | Path) -> int:
        """Return the ID of the encrypted message carrying the file key."""
        path = Path(path)
        if path.stat().st_size >= 20 * 1024**2:
            raise ValueError("上传请求不能超过 20 MiB")
        shared = self._shared_key(receiver)
        key = AESGCM.generate_key(bit_length=256)
        encrypted, iv = crypto.encrypt(key, path.read_bytes())
        data = self._request("POST", "files", data={"receiver": receiver, "filename": path.name},
                             files={"file": ("encrypted.bin", encrypted)}).json()
        return self._send(receiver, {
            "type": "file", "file_id": data["file_id"], "key": crypto.encode(key),
            "iv": iv, "filename": path.name
        }, shared)

    def download_file(self, message: Message) -> bytes:
        """Return verified plaintext. Never write to a sender-controlled path."""
        if message.type != "file" or type(message.file_id) is not int:
            raise ValueError("需要文件消息")
        raw = self._request("GET", f"files/{message.file_id}").content
        try:
            return crypto.decrypt(message._key, raw, message._iv)
        except (InvalidTag, ValueError) as exc:
            raise ChatError("文件完整性校验失败") from exc

    @staticmethod
    def _open(row: dict, key: bytes) -> Message:
        raw = crypto.decrypt(key, crypto.decode(row["ciphertext"]), row["iv"])
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise ValueError
        meta = (row["id"], row["sender"], row["created_at"])
        if body.get("type") == "text" and isinstance(body.get("text"), str):
            return Message(*meta, "text", text=body["text"], automated=body.get("automated") is True)
        if (body.get("type") == "file" and type(body.get("file_id")) is int
                and body["file_id"] > 0 and isinstance(body.get("filename"), str)):
            crypto.decode(body["iv"], 12)
            return Message(*meta, "file", filename=body["filename"], file_id=body["file_id"],
                           _key=crypto.decode(body["key"], 32), _iv=body["iv"])
        raise ValueError

    def poll(self) -> list[Message]:
        """Claim one batch. A malformed message must not discard the rest of it."""
        rows = self._request("GET", "messages/pending").json()["messages"]
        batch = {}
        result = []
        for row in rows:
            sender = row["sender"]
            try:
                if sender not in batch:
                    batch[sender] = self._shared_key(sender)
                msg = self._open(row, batch[sender])
            except (ChatError, ValueError, KeyError, TypeError, InvalidTag, RecursionError) as exc:
                msg = Message(row["id"], sender, row["created_at"], "error",
                              error=str(exc) if isinstance(exc, ChatError) else "解密或消息格式校验失败")
            result.append(msg)
        return result

    def listen(self, interval: float = 3, *, stop: Event | None = None) -> Iterator[Message]:
        """Poll until stopped. Back off on connection errors, rate limits and 5xx."""
        if interval <= 0:
            raise ValueError("轮询间隔必须大于零")
        stop = stop or Event()
        delay = interval
        while not stop.is_set():
            try:
                messages = self.poll()
            except (APIError, NetworkError) as exc:
                if isinstance(exc, APIError) and exc.status_code < 500 and exc.status_code != 429:
                    raise
                delay = max(interval, min(delay * 2, 60))
                log.warning("拉取失败，%g 秒后重试", delay)
            else:
                delay = interval
                yield from messages
            stop.wait(delay)

    def run_bot(self, handler: Callable[[Message], str | None], *, interval: float = 3,
                stop: Event | None = None, on_error: Callable[[Message, Exception], None] | None = None) -> None:
        """Reply to human text messages. Return None from handler to skip a reply."""
        for msg in self.listen(interval, stop=stop):
            try:
                if msg.type == "error":
                    raise ChatError(msg.error)
                if msg.type != "text" or msg.automated:
                    continue
                reply = handler(msg)
                if reply is not None:
                    self.send_message(msg.sender, reply, automated=True)
            except Exception as exc:
                if on_error:
                    on_error(msg, exc)
                else:
                    log.warning("消息 %d 处理失败 (%s)", msg.id, type(exc).__name__)
