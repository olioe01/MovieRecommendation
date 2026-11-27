"""Webes bejelentkezés: felhasználónév/e-mail + jelszó, kétlépcsős azonosítás e-mailben küldött kóddal.

* Jelszó: scrypt hash (sóval), soha nem tárolódik olvashatóan.
* Második lépés (csak ha ``LOGIN_EMAIL_CODE=1``): 6 jegyű, 10 percig érvényes, legfeljebb 5
  próbálkozásos kód e-mailben. Alapból a belépés csak jelszóval történik; a regisztráció és az
  elfelejtett jelszó továbbra is e-mailes kóddal megy.
* Munkamenet: véletlen token (sütiben), az adatbázisban csak a SHA-256 hash-e.
* Védelem: 10 hibás jelszó után 15 perc zárolás; kódküldés legfeljebb 30 mp-enként.
* Meglévő profil átvétele: a ``PROFILE_CLAIMS`` („profilnév:email,…”) megadott e-mail-címmel
  regisztrálva a fiók a meglévő profilt (értékelésekkel együtt) kapja meg.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable, Optional

from sqlalchemy import func, select

from database.connection import Database
from database.models import Account, AuthCode, AuthSession, User, utcnow

logger = logging.getLogger(__name__)

CODE_TTL = timedelta(minutes=10)


def two_factor_enabled() -> bool:
    """Belépéskor e-mailes kód is kell-e (``LOGIN_EMAIL_CODE=1``). Alapból kikapcsolva."""
    return os.getenv("LOGIN_EMAIL_CODE", "").strip().lower() in ("1", "true", "yes", "on")


CODE_MAX_ATTEMPTS = 5
CODE_RESEND_SECONDS = 30
CODES_PER_HOUR = 10
SESSION_TTL = timedelta(days=30)
LOCK_AFTER_FAILURES = 10
LOCK_DURATION = timedelta(minutes=15)
_USERNAME_RE = re.compile(r"^[\w.\-]{3,30}$", re.UNICODE)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AuthError(ValueError):
    pass


@dataclass(frozen=True)
class AccountInfo:
    id: int
    username: str
    email: str
    user_id: int


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    n, r, p = 2 ** 14, 8, 1
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return "scrypt${}${}${}${}${}".format(n, r, p, base64.b64encode(salt).decode(), base64.b64encode(digest).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, digest = stored.split("$")
        candidate = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt),
                                   n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(candidate, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


def _code_hash(email: str, purpose: str, code: str) -> str:
    return hashlib.sha256(f"{email}|{purpose}|{code}".encode("utf-8")).hexdigest()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def mask_email(email: str) -> str:
    name, _, domain = email.partition("@")
    return (name[:2] + "•" * max(len(name) - 2, 1)) + "@" + domain


def _parse_claims(raw: str) -> dict[str, str]:
    """„profil:email,profil2:email” → {email: profilnév}"""
    claims = {}
    for item in (raw or "").split(","):
        if ":" in item:
            profile, email = item.rsplit(":", 1)
            if profile.strip() and email.strip():
                claims[email.strip().lower()] = profile.strip()
    return claims


class AuthService:
    def __init__(self, db: Database, sender: Optional[Callable[..., None]] = None,
                 claims: Optional[str] = None) -> None:
        self.db = db
        if sender is None:
            from services.email_service import send_email as sender
        self.sender = sender
        self.claims = _parse_claims(claims if claims is not None else os.getenv("PROFILE_CLAIMS", ""))

    # --- Segédek ---------------------------------------------------------------------
    @staticmethod
    def _info(account: Account) -> AccountInfo:
        return AccountInfo(account.id, account.username, account.email, account.user_id)

    def _find_account(self, session, identifier: str) -> Optional[Account]:
        ident = (identifier or "").strip().lower()
        if not ident:
            return None
        column = Account.email if "@" in ident else Account.username
        return session.scalar(select(Account).where(column == ident))

    def _send_code(self, email: str, purpose: str, payload: Optional[dict] = None, reuse: bool = False) -> None:
        """Kódot küld. ``reuse``: ha az előző kód még friss és érvényes, nem küld újat, hanem azt
        használja tovább (így pl. oldalfrissítés után is vissza lehet jutni a kódbeíráshoz)."""
        now = utcnow()
        with self.db.session() as session:
            last = session.scalar(select(AuthCode).where(AuthCode.email == email, AuthCode.purpose == purpose)
                                  .order_by(AuthCode.created_at.desc()).limit(1))
            if last and (now - last.created_at).total_seconds() < CODE_RESEND_SECONDS:
                if reuse and not last.used and last.expires_at > now and last.attempts < CODE_MAX_ATTEMPTS:
                    if payload is not None:
                        last.payload = payload
                    return
                raise AuthError("Várj fél percet, mielőtt új kódot kérsz.")
            recent = session.scalar(select(func.count(AuthCode.id)).where(
                AuthCode.email == email, AuthCode.created_at > now - timedelta(hours=1))) or 0
            if recent >= CODES_PER_HOUR:
                raise AuthError("Túl sok kódkérés. Próbáld újra egy óra múlva.")
            for old in session.scalars(select(AuthCode).where(AuthCode.email == email, AuthCode.purpose == purpose,
                                                              AuthCode.used.is_(False))):
                old.used = True
            code = f"{secrets.randbelow(10 ** 6):06d}"
            record = AuthCode(email=email, purpose=purpose, code_hash=_code_hash(email, purpose, code),
                              payload=payload or {}, expires_at=now + CODE_TTL, created_at=now)
            session.add(record)
            session.flush()
            record_id = record.id
        titles = {"login": "Belépési kód", "register": "Regisztráció megerősítése", "reset": "Jelszó visszaállítása"}
        text = (f"A kódod: {code}\n\nA kód 10 percig érvényes. Ha nem te kérted, hagyd figyelmen kívül ezt "
                f"a levelet.\n\nFilmajánló")
        html = (f"<div style='font-family:sans-serif'><p>A kódod:</p>"
                f"<p style='font-size:28px;font-weight:700;letter-spacing:6px'>{code}</p>"
                f"<p>A kód 10 percig érvényes. Ha nem te kérted, hagyd figyelmen kívül ezt a levelet.</p>"
                f"<p style='color:#888'>Filmajánló</p></div>")
        try:
            self.sender(email, f"Filmajánló – {titles.get(purpose, 'Kód')}: {code}", text, html)
        except Exception:
            # el nem küldött kód ne blokkolja az újrapróbálást („várj fél percet”)
            with self.db.session() as session:
                failed = session.get(AuthCode, record_id)
                if failed is not None:
                    session.delete(failed)
            raise

    def _consume_code(self, email: str, purpose: str, code: str) -> dict:
        code = re.sub(r"\D", "", code or "")
        error: Optional[str] = None
        payload: dict = {}
        with self.db.session() as session:   # a hibaszámláló változása is mentődjön: a hibát a commit után dobjuk
            record = session.scalar(select(AuthCode).where(
                AuthCode.email == email, AuthCode.purpose == purpose, AuthCode.used.is_(False))
                .order_by(AuthCode.created_at.desc()).limit(1))
            if record is None or record.expires_at < utcnow():
                error = "A kód lejárt. Kérj újat."
            elif record.attempts >= CODE_MAX_ATTEMPTS:
                record.used = True
                error = "Túl sok hibás próbálkozás. Kérj új kódot."
            elif not hmac.compare_digest(record.code_hash, _code_hash(email, purpose, code)):
                record.attempts += 1
                left = CODE_MAX_ATTEMPTS - record.attempts
                if not left:
                    record.used = True
                error = f"Hibás kód. Még {left} próbálkozásod van." if left else \
                    "Túl sok hibás próbálkozás. Kérj új kódot."
            else:
                record.used = True
                payload = dict(record.payload or {})
        if error:
            raise AuthError(error)
        return payload

    def _new_session(self, account_id: int) -> str:
        token = secrets.token_urlsafe(32)
        with self.db.session() as session:
            session.add(AuthSession(token_hash=_token_hash(token), account_id=account_id,
                                    expires_at=utcnow() + SESSION_TTL))
            account = session.get(Account, account_id)
            account.last_login_at = utcnow()
        return token

    def resend_code(self, email: str, purpose: str) -> None:
        """Új kód küldése ugyanarra a lépésre (a regisztrációs adatokat az előző kódból veszi át)."""
        email = (email or "").strip().lower()
        with self.db.session() as session:
            last = session.scalar(select(AuthCode).where(AuthCode.email == email, AuthCode.purpose == purpose)
                                  .order_by(AuthCode.created_at.desc()).limit(1))
            payload = dict(last.payload or {}) if last else None
        if payload is None:
            raise AuthError("Kezdd újra a folyamatot.")
        self._send_code(email, purpose, payload)

    # --- Regisztráció ----------------------------------------------------------------
    def start_registration(self, username: str, email: str, password: str) -> None:
        username = (username or "").strip()
        email = (email or "").strip().lower()
        if not _USERNAME_RE.match(username):
            raise AuthError("A felhasználónév 3–30 karakter lehet (betű, szám, pont, kötőjel, aláhúzás).")
        if not _EMAIL_RE.match(email):
            raise AuthError("Érvénytelen e-mail-cím.")
        if len(password or "") < 8:
            raise AuthError("A jelszó legalább 8 karakter legyen.")
        with self.db.session() as session:
            if session.scalar(select(Account.id).where(Account.username == username.lower())):
                raise AuthError("Ez a felhasználónév már foglalt.")
            if session.scalar(select(Account.id).where(Account.email == email)):
                raise AuthError("Ezzel az e-mail-címmel már van fiók. Jelentkezz be, vagy kérj új jelszót.")
            if email not in self.claims and session.scalar(
                    select(User.id).where(func.lower(User.name) == username.lower())):
                raise AuthError("Ez a név már foglalt. Válassz másikat.")
        self._send_code(email, "register", {"username": username, "password_hash": hash_password(password)},
                        reuse=True)

    def complete_registration(self, email: str, code: str) -> tuple[AccountInfo, str]:
        email = (email or "").strip().lower()
        payload = self._consume_code(email, "register", code)
        username = payload["username"]
        with self.db.session() as session:
            if session.scalar(select(Account.id).where(
                    (Account.username == username.lower()) | (Account.email == email))):
                raise AuthError("Közben valaki már regisztrált ezzel a névvel vagy e-mail-címmel.")
            user = None
            claimed = self.claims.get(email)
            if claimed:
                candidate = session.scalar(select(User).where(func.lower(User.name) == claimed.lower()))
                if candidate and not session.scalar(select(Account.id).where(Account.user_id == candidate.id)):
                    user = candidate
            if user is None:
                if session.scalar(select(User.id).where(func.lower(User.name) == username.lower())):
                    raise AuthError("Ez a név már foglalt. Válassz másikat.")
                user = User(name=username, preferences={})
                session.add(user)
                session.flush()
            account = Account(username=username.lower(), email=email, password_hash=payload["password_hash"],
                              user_id=user.id, failed_logins=0)
            session.add(account)
            session.flush()
            info = self._info(account)
        return info, self._new_session(info.id)

    # --- Belépés ---------------------------------------------------------------------
    def _check_password(self, identifier: str, password: str) -> str:
        """Ellenőrzi a jelszót (zárolással). Visszaadja a fiók e-mail-címét."""
        with self.db.session() as session:
            account = self._find_account(session, identifier)
            if account is None:
                verify_password(password or "", hash_password("x"))   # azonos válaszidő
                raise AuthError("Hibás felhasználónév/e-mail vagy jelszó.")
            now = utcnow()
            if account.locked_until and account.locked_until > now:
                minutes = int((account.locked_until - now).total_seconds() // 60) + 1
                raise AuthError(f"Túl sok hibás próbálkozás. Próbáld újra {minutes} perc múlva.")
            ok = verify_password(password or "", account.password_hash)
            if ok:
                account.failed_logins = 0
                account.locked_until = None
            else:
                account.failed_logins = (account.failed_logins or 0) + 1
                if account.failed_logins >= LOCK_AFTER_FAILURES:
                    account.failed_logins = 0
                    account.locked_until = now + LOCK_DURATION
            email = account.email
        if not ok:
            raise AuthError("Hibás felhasználónév/e-mail vagy jelszó.")
        return email

    def login(self, identifier: str, password: str) -> tuple[AccountInfo, str]:
        """Egylépcsős belépés: csak jelszó (ha a kétlépcsős azonosítás ki van kapcsolva)."""
        email = self._check_password(identifier, password)
        with self.db.session() as session:
            account = session.scalar(select(Account).where(Account.email == email))
            info = self._info(account)
        return info, self._new_session(info.id)

    def start_login(self, identifier: str, password: str) -> str:
        """Ellenőrzi a jelszót, és elküldi a kódot. Visszaadja a fiók e-mail-címét."""
        email = self._check_password(identifier, password)
        self._send_code(email, "login", reuse=True)
        return email

    def complete_login(self, email: str, code: str) -> tuple[AccountInfo, str]:
        email = (email or "").strip().lower()
        self._consume_code(email, "login", code)
        with self.db.session() as session:
            account = session.scalar(select(Account).where(Account.email == email))
            if account is None:
                raise AuthError("A fiók nem található.")
            info = self._info(account)
        return info, self._new_session(info.id)

    # --- Elfelejtett jelszó ----------------------------------------------------------
    def start_reset(self, identifier: str) -> Optional[str]:
        with self.db.session() as session:
            account = self._find_account(session, identifier)
            email = account.email if account else None
        if email:
            self._send_code(email, "reset", reuse=True)
        return email

    def complete_reset(self, email: str, code: str, new_password: str) -> None:
        email = (email or "").strip().lower()
        if len(new_password or "") < 8:
            raise AuthError("A jelszó legalább 8 karakter legyen.")
        self._consume_code(email, "reset", code)
        with self.db.session() as session:
            account = session.scalar(select(Account).where(Account.email == email))
            if account is None:
                raise AuthError("A fiók nem található.")
            account.password_hash = hash_password(new_password)
            account.failed_logins = 0
            account.locked_until = None
            for old in session.scalars(select(AuthSession).where(AuthSession.account_id == account.id)):
                session.delete(old)   # jelszócsere után minden eszközről kijelentkeztet

    # --- Munkamenet ------------------------------------------------------------------
    def session_account(self, token: Optional[str]) -> Optional[AccountInfo]:
        if not isinstance(token, str) or not token:
            return None
        with self.db.session() as session:
            record = session.get(AuthSession, _token_hash(token))
            if record is None or record.expires_at < utcnow():
                return None
            account = session.get(Account, record.account_id)
            return self._info(account) if account else None

    def logout(self, token: Optional[str]) -> None:
        if not isinstance(token, str) or not token:
            return
        with self.db.session() as session:
            record = session.get(AuthSession, _token_hash(token))
            if record:
                session.delete(record)
