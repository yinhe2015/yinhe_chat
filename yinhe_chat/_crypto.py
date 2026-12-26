"""Wire format shared with static/crypto.js."""
import base64
import hashlib
import json
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .errors import KeyConflict


def encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def decode(value: str, length: int | None = None) -> bytes:
    data = base64.b64decode(value, validate=True)
    if length is not None and len(data) != length:
        raise ValueError("加密字段长度错误")
    return data


def key_path(directory: Path, server: str, username: str) -> Path:
    name = hashlib.sha256(f"{server}\0{username}".encode()).hexdigest()
    return directory / f"{name}.pem"


def private_key(path: Path, *, create: bool) -> ec.EllipticCurvePrivateKey:
    if create and not path.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        key = ec.generate_private_key(ec.SECP256R1())
        raw = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
        # Exclusive creation prevents two processes from overwriting one another.
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
            return key
    try:
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    except (ValueError, TypeError, FileNotFoundError) as exc:
        raise KeyConflict(f"缺少可用私钥，请恢复 {path} 或使用独立账号") from exc
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise KeyConflict(f"私钥不是 P-256 格式，请检查 {path}")
    return key


def public_jwk(key: ec.EllipticCurvePrivateKey | ec.EllipticCurvePublicKey) -> str:
    def coordinate(n: int) -> str:
        return base64.urlsafe_b64encode(n.to_bytes(32, "big")).decode().rstrip("=")

    if isinstance(key, ec.EllipticCurvePrivateKey):
        key = key.public_key()
    point = key.public_numbers()
    return json.dumps({"kty": "EC", "crv": "P-256", "x": coordinate(point.x),
                       "y": coordinate(point.y)})


def parse_jwk(raw: str) -> ec.EllipticCurvePublicKey:
    def coordinate(s: str) -> int:
        data = base64.b64decode(s + "=", altchars=b"-_", validate=True)
        if len(data) != 32:
            raise ValueError("公钥坐标长度错误")
        return int.from_bytes(data, "big")

    jwk = json.loads(raw)
    if not isinstance(jwk, dict) or jwk.get("kty") != "EC" or jwk.get("crv") != "P-256":
        raise ValueError("需要 P-256 公钥")
    return ec.EllipticCurvePublicNumbers(
        coordinate(jwk["x"]), coordinate(jwk["y"]), ec.SECP256R1()
    ).public_key()


def encrypt(key: bytes, data: bytes) -> tuple[bytes, str]:
    iv = os.urandom(12)
    return AESGCM(key).encrypt(iv, data, None), encode(iv)


def decrypt(key: bytes, data: bytes, iv: str) -> bytes:
    return AESGCM(key).decrypt(decode(iv, 12), data, None)
