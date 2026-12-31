import json
import logging
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Event
from typing import Literal
from urllib.parse import quote

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import _crypto as crypto
from .errors import APIError, ChatError, NetworkError

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Message:
    id: int
    sender: str
    created_at: int
    type: Literal["text", "file", "error"]
    text: str = field(default="", repr=False)
    filename: str = ""
    file_id: int | None = None
    _key: bytes = field(default=b"", repr=False)
    _iv: str = field(default="", repr=False)
    error: str = ""
    peer: str = ""
    outgoing: bool = False
    space: Literal["assistant", "shared"] | None = None


class Client:
    """Synchronous Yinhe Chat client. Use a separate instance per account."""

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
            if response.status_code == 401:
                self._clear_session()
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

    def login(self, username: str, password: str) -> int:
        if self.username is not None:
            raise ChatError("请先登出当前账号")
        data = self._request("POST", "login", json={
            "username": username, "password": password
        }).json()
        self._http.headers["Authorization"] = "Bearer " + data["token"]
        try:
            # Legacy servers and pre-upgrade accounts used the original username.
            slot = data.get("legacy_username", username) or f"\0uid:{data['user_id']}"
            path = crypto.key_path(self.key_dir, self.server, slot)
            key = crypto.private_key(path, create=True)
            self._request("POST", "devices", json={"public_key": crypto.public_jwk(key)})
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
            self._clear_session()

    def _clear_session(self) -> None:
        self._http.headers.pop("Authorization", None)
        self.username = self._private = None

    def rename(self, new_username: str, current_password: str) -> None:
        """Change the login name and invalidate sessions on other devices."""
        data = self._request("POST", "account/rename", json={
            "new_username": new_username, "current_password": current_password
        }).json()
        self.username = data["username"]

    def change_password(self, current_password: str, new_password: str) -> None:
        """Change credentials without ending the current session."""
        self._request("POST", "account/password", json={
            "current_password": current_password, "new_password": new_password
        })

    def delete_account(self, current_password: str, *, confirm: bool = False) -> None:
        """Permanently delete the account and associated server data."""
        if confirm is not True:
            raise ValueError("永久注销账号需要明确指定 confirm=True")
        self._request("POST", "account/delete", json={
            "current_password": current_password, "confirm": True
        })
        self._clear_session()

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

    def _shared_keys(self, peer: str) -> dict[int, bytes]:
        if self._private is None:
            raise ChatError("请先登录")
        if peer == self.username:
            raise ValueError("请选择其他用户")
        if not peer or peer in (".", "..") or "/" in peer:
            raise ValueError("用户名无效")
        data = self._request("GET", "devices/" + quote(peer, safe="")).json()
        try:
            return {d["id"]: self._private.exchange(ec.ECDH(), crypto.parse_jwk(d["public_key"]))
                    for d in data["devices"] + data.get("sync_devices", [])}
        except (TypeError, KeyError, ValueError, RecursionError) as exc:
            raise ChatError("无法读取用户公钥") from exc

    def _send(self, receiver: str, content: dict, keys: dict[int, bytes]) -> int:
        raw = json.dumps(content, ensure_ascii=False).encode()
        for attempt in range(2):
            copies = []
            for device, key in keys.items():
                encrypted, iv = crypto.encrypt(key, raw)
                copies.append({"device_id": device, "ciphertext": crypto.encode(encrypted), "iv": iv})
            try:
                return self._request("POST", "messages", json={
                    "receiver": receiver, "copies": copies, "sync": True
                }).json()["message_id"]
            except APIError as exc:
                if attempt or exc.status_code != 409:
                    raise
                keys = self._shared_keys(receiver)

    def send_message(self, receiver: str, text: str) -> int:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("消息不能为空")
        return self._send(receiver, {"type": "text", "text": text},
                          self._shared_keys(receiver))

    def send_file(self, receiver: str, path: str | Path) -> int:
        """Return the ID of the encrypted message carrying the file key."""
        shared = self._shared_keys(receiver)
        return self._send(receiver, self._upload(path, {"receiver": receiver}), shared)

    def _upload(self, path: str | Path, destination: dict) -> dict:
        path = Path(path)
        if path.stat().st_size >= 20 * 1024**2:
            raise ValueError("上传请求不能超过 20 MiB")
        key = AESGCM.generate_key(bit_length=256)
        encrypted, iv = crypto.encrypt(key, path.read_bytes())
        data = self._request("POST", "files", data={**destination, "filename": path.name},
                             files={"file": ("encrypted.bin", encrypted)}).json()
        return {
            "type": "file", "file_id": data["file_id"], "key": crypto.encode(key),
            "iv": iv, "filename": path.name
        }

    def _space(self, space: str, **params) -> dict:
        if space not in ("assistant", "shared"):
            raise ValueError("会话应为 assistant 或 shared")
        return self._request("GET", f"spaces/{space}", params=params).json()

    def _post_space(self, space: str, key: bytes, content: dict) -> int:
        raw = json.dumps(content, ensure_ascii=False).encode()
        encrypted, iv = crypto.encrypt(key, raw)
        return self._request("POST", f"spaces/{space}", json={
            "ciphertext": crypto.encode(encrypted), "iv": iv
        }).json()["message_id"]

    def send_space_message(self, space: str, text: str) -> int:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("消息不能为空")
        key = crypto.decode(self._space(space, key_only=1)["key"], 32)
        return self._post_space(space, key, {"type": "text", "text": text})

    def send_space_file(self, space: str, path: str | Path) -> int:
        key = crypto.decode(self._space(space, key_only=1)["key"], 32)
        return self._post_space(space, key, self._upload(path, {"space": space}))

    def space_history(self, space: str, *, after: int = 0) -> list[Message]:
        """Read a private assistant or shared history without consuming it."""
        result = []
        while True:
            page = self._space(space, after=after)
            key = crypto.decode(page["key"], 32)
            for row in page["messages"]:
                msg = self._open_or_error(row, key)
                result.append(replace(msg, space=space, outgoing=msg.sender == self.username))
                after = msg.id
            if not page["more"]:
                return result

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
            return Message(*meta, "text", text=body["text"])
        if (body.get("type") == "file" and type(body.get("file_id")) is int
                and body["file_id"] > 0 and isinstance(body.get("filename"), str)):
            crypto.decode(body["iv"], 12)
            return Message(*meta, "file", filename=body["filename"], file_id=body["file_id"],
                           _key=crypto.decode(body["key"], 32), _iv=body["iv"])
        raise ValueError

    @classmethod
    def _open_or_error(cls, row: dict, key: bytes) -> Message:
        try:
            return cls._open(row, key)
        except (ChatError, ValueError, KeyError, TypeError, InvalidTag, RecursionError) as exc:
            return Message(row["id"], row["sender"], row["created_at"], "error",
                           error=str(exc) if isinstance(exc, ChatError) else "解密或消息格式校验失败")

    def poll(self, *, include_sent: bool = False) -> list[Message]:
        """Claim one batch. A malformed message must not discard the rest of it."""
        rows = self._request("GET", "messages/pending",
                             params={"include_sent": int(include_sent)}).json()["messages"]
        batch = {}
        result = []
        for row in rows:
            sender = row["sender"]
            try:
                public = row["sender_key"]
                if public not in batch:
                    if self._private is None or not public:
                        raise ChatError("缺少解密密钥")
                    batch[public] = self._private.exchange(ec.ECDH(), crypto.parse_jwk(public))
                msg = self._open_or_error(row, batch[public])
            except (ChatError, ValueError, KeyError, TypeError, InvalidTag, RecursionError) as exc:
                msg = Message(row["id"], sender, row["created_at"], "error",
                              error=str(exc) if isinstance(exc, ChatError) else "解密或消息格式校验失败")
            result.append(replace(msg, peer=row.get("peer") or sender,
                                  outgoing=row.get("peer_id") is not None))
        return result

    def listen(self, interval: float = 3, *, stop: Event | None = None,
               include_sent: bool = False) -> Iterator[Message]:
        """Poll until stopped. Back off on connection errors, rate limits and 5xx."""
        if interval <= 0:
            raise ValueError("轮询间隔必须大于零")
        stop = stop or Event()
        delay = interval
        while not stop.is_set():
            try:
                messages = self.poll(include_sent=include_sent)
            except (APIError, NetworkError) as exc:
                if isinstance(exc, APIError) and exc.status_code < 500 and exc.status_code != 429:
                    raise
                delay = max(interval, min(delay * 2, 60))
                log.warning("拉取失败，%g 秒后重试", delay)
            else:
                delay = interval
                yield from messages
            stop.wait(delay)
