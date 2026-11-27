"""A közös beállítások (adatbázis-cím, TMDB-kulcs) jelszóval titkosítva a repóban.

A ``shared_config.enc`` nyilvánosan feltölthető: jelszó nélkül nem olvasható.
Első indításkor a program egyszer kéri a jelszót, kibontja a beállításokat, és a
gép saját ``.env`` fájljába menti – utána többé nem kérdez.

Titkosítás: scrypt kulcsszármaztatás + Fernet (AES-128-CBC + HMAC-SHA256).
Új fájl készítése:  python cli.py seal-config
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path

SEALED_FILE = Path(__file__).resolve().parent.parent / "shared_config.enc"
SHARED_KEYS = ("DATABASE_URL", "TMDB_READ_TOKEN", "TMDB_API_KEY")
_SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}


class WrongPassword(ValueError):
    pass


def _key(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    raw = hashlib.scrypt(password.strip().encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32,
                         maxmem=128 * 1024 * 1024)
    return base64.urlsafe_b64encode(raw)


def seal(values: dict[str, str], password: str, path: Path = SEALED_FILE) -> None:
    from cryptography.fernet import Fernet

    salt = os.urandom(16)
    token = Fernet(_key(password, salt, **_SCRYPT)).encrypt(json.dumps(values).encode("utf-8"))
    path.write_text(json.dumps({"format": "filmajanlo-sealed-v1", "kdf": "scrypt", **_SCRYPT,
                                "salt": base64.b64encode(salt).decode(), "data": token.decode()}, indent=2)
                    + "\n", encoding="utf-8")


def unseal(password: str, path: Path = SEALED_FILE) -> dict[str, str]:
    from cryptography.fernet import Fernet, InvalidToken

    box = json.loads(path.read_text(encoding="utf-8"))
    key = _key(password, base64.b64decode(box["salt"]), box["n"], box["r"], box["p"])
    try:
        data = Fernet(key).decrypt(box["data"].encode())
    except InvalidToken as exc:
        raise WrongPassword("Hibás jelszó.") from exc
    return {k: v for k, v in json.loads(data).items() if k in SHARED_KEYS and v}


def needs_unlock(path: Path = SEALED_FILE) -> bool:
    """Igaz, ha van titkosított közös beállítás, de ezen a gépen még nincs kibontva."""
    import config  # noqa: F401 - betölti a gép .env fájlját, mielőtt a DATABASE_URL-t vizsgáljuk

    return path.exists() and not (os.getenv("DATABASE_URL") or "").strip()
