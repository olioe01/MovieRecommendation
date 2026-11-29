"""Profiltörlés jelszavas védelme.

A jelszó nem szerepel a forráskódban (a tároló nyilvános): csak a sózott PBKDF2-SHA256 hash-e.
Másik jelszó beállítása: ``python -c "from core.profile_guard import make_hash; print(make_hash('ujjelszo'))"``,
és az eredményt a PROFILE_DELETE_PASSWORD_HASH környezeti változóba (vagy ide) kell írni.
"""
from __future__ import annotations

import hashlib
import hmac
import os

_DEFAULT_HASH = "pbkdf2_sha256$300000$b47f238d2b372a295658b099b7c094ca$a93d3aa7faa4037338d870b688d711029a4df9581d4de76637fdbdc74c1c17a4"


def make_hash(password: str, iterations: int = 300_000) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def check_delete_password(password: str | None) -> bool:
    """Igaz, ha a megadott jelszóval szabad profilt törölni."""
    if not password:
        return False
    stored = (os.getenv("PROFILE_DELETE_PASSWORD_HASH") or "").strip() or _DEFAULT_HASH
    try:
        _, iterations, salt, digest = stored.split("$")
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iterations))
    except ValueError:
        return False
    return hmac.compare_digest(candidate.hex(), digest)
