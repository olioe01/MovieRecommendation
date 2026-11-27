"""Webes bejelentkezés: regisztráció, kétlépcsős belépés e-mailes kóddal, zárolás, jelszócsere."""
from __future__ import annotations

import re
from datetime import timedelta

import pytest
from sqlalchemy import update

from database.models import AuthCode
from services.auth_service import AuthError, AuthService, hash_password, verify_password


class Outbox:
    def __init__(self):
        self.mails = []

    def __call__(self, to, subject, text, html=None):
        self.mails.append((to, subject, text))

    def last_code(self) -> str:
        return re.search(r"\b(\d{6})\b", self.mails[-1][2]).group(1)


def _allow_resend(container):
    with container.db.session() as s:
        s.execute(update(AuthCode).values(created_at=AuthCode.created_at - timedelta(minutes=1)))


@pytest.fixture
def auth(container):
    outbox = Outbox()
    service = AuthService(container.db, sender=outbox, claims="Régi:owner@example.com")
    service.outbox = outbox
    return service


def test_password_hash_roundtrip():
    stored = hash_password("titkos-jelszo")
    assert "titkos" not in stored
    assert verify_password("titkos-jelszo", stored)
    assert not verify_password("rossz", stored)


def test_register_and_login_with_email_code(auth):
    auth.start_registration("Anna", "anna@example.com", "jelszo123")
    assert auth.outbox.mails[-1][0] == "anna@example.com"
    account, token = auth.complete_registration("anna@example.com", auth.outbox.last_code())
    assert account.username == "anna"
    assert auth.session_account(token) == account

    _allow_resend(auth)
    with pytest.raises(AuthError):
        auth.start_login("anna", "rossz-jelszo")
    email = auth.start_login("ANNA@example.com", "jelszo123")   # e-maillel is, kisbetűsítve
    with pytest.raises(AuthError, match="Hibás kód"):
        auth.complete_login(email, "000000" if auth.outbox.last_code() != "000000" else "111111")
    account2, token2 = auth.complete_login(email, auth.outbox.last_code())
    assert account2.id == account.id and token2 != token

    auth.logout(token2)
    assert auth.session_account(token2) is None


def test_code_is_single_use_and_limited(auth):
    auth.start_registration("Bela", "bela@example.com", "jelszo123")
    code = auth.outbox.last_code()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        with pytest.raises(AuthError):
            auth.complete_registration("bela@example.com", wrong)
    with pytest.raises(AuthError):   # 5 hibás próbálkozás után a jó kód sem működik
        auth.complete_registration("bela@example.com", code)


def test_duplicate_names_and_resend_throttle(auth):
    auth.start_registration("Cili", "cili@example.com", "jelszo123")
    sent = len(auth.outbox.mails)
    auth.start_registration("Cili", "cili@example.com", "jelszo123")   # újra: a friss kód marad, nincs új levél
    assert len(auth.outbox.mails) == sent
    with pytest.raises(AuthError, match="fél percet"):
        auth.resend_code("cili@example.com", "register")
    auth.complete_registration("cili@example.com", auth.outbox.last_code())
    with pytest.raises(AuthError, match="foglalt"):
        auth.start_registration("cili", "masik@example.com", "jelszo123")
    with pytest.raises(AuthError, match="már van fiók"):
        auth.start_registration("Cili2", "cili@example.com", "jelszo123")


def test_claim_existing_profile_by_email(auth, container):
    old = container.users.create_user("Régi")
    with pytest.raises(AuthError, match="foglalt"):   # más e-maillel nem lehet elvenni a nevet
        auth.start_registration("Régi", "idegen@example.com", "jelszo123")
    auth.start_registration("regi", "owner@example.com", "jelszo123")
    account, _ = auth.complete_registration("owner@example.com", auth.outbox.last_code())
    assert account.user_id == old.id


def test_lockout_after_failures(auth):
    auth.start_registration("Dani", "dani@example.com", "jelszo123")
    auth.complete_registration("dani@example.com", auth.outbox.last_code())
    for _ in range(10):
        with pytest.raises(AuthError):
            auth.start_login("dani", "rossz")
    with pytest.raises(AuthError, match="perc múlva"):
        auth.start_login("dani", "jelszo123")


def test_password_reset_logs_out_everywhere(auth):
    auth.start_registration("Eva", "eva@example.com", "jelszo123")
    _, token = auth.complete_registration("eva@example.com", auth.outbox.last_code())
    _allow_resend(auth)
    assert auth.start_reset("eva") == "eva@example.com"
    assert auth.start_reset("nincs-ilyen") is None
    auth.complete_reset("eva@example.com", auth.outbox.last_code(), "ujjelszo456")
    assert auth.session_account(token) is None
    _allow_resend(auth)
    assert auth.start_login("eva", "ujjelszo456") == "eva@example.com"


def test_login_again_within_cooldown_reuses_code(auth):
    auth.start_registration("Dani", "dani@example.com", "jelszo123")
    auth.complete_registration("dani@example.com", auth.outbox.last_code())
    _allow_resend(auth)
    auth.start_login("dani", "jelszo123")
    code = auth.outbox.last_code()
    sent = len(auth.outbox.mails)
    email = auth.start_login("dani", "jelszo123")   # pl. oldalfrissítés után: nem hiba, a kód beírható
    assert len(auth.outbox.mails) == sent
    account, _ = auth.complete_login(email, code)
    assert account.username == "dani"


def test_failed_email_does_not_block_retry(container):
    calls = []

    def flaky(to, subject, text, html=None):
        calls.append(text)
        if len(calls) == 1:
            raise RuntimeError("smtp down")

    service = AuthService(container.db, sender=flaky, claims="")
    with pytest.raises(RuntimeError):
        service.start_registration("Eva", "eva@example.com", "jelszo123")
    service.start_registration("Eva", "eva@example.com", "jelszo123")
    assert len(calls) == 2


def test_password_only_login(auth):
    auth.start_registration("Feri", "feri@example.com", "jelszo123")
    account, _ = auth.complete_registration("feri@example.com", auth.outbox.last_code())
    sent = len(auth.outbox.mails)
    with pytest.raises(AuthError, match="Hibás"):
        auth.login("feri", "rossz-jelszo")
    account2, token = auth.login("FERI@example.com", "jelszo123")
    assert account2.id == account.id and auth.session_account(token) == account
    assert len(auth.outbox.mails) == sent   # nem megy ki kód
