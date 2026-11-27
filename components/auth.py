"""Webes mód: bejelentkezés / regisztráció / elfelejtett jelszó, e-mailes kóddal (kétlépcsős).

Csak akkor aktív, ha az ``AUTH_REQUIRED`` környezeti változó be van kapcsolva (a weboldalon).
A helyi, telepített program ugyanúgy működik, mint eddig.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

import streamlit as st
import streamlit.components.v1 as components

from services.auth_service import SESSION_TTL, AccountInfo, AuthError, mask_email, two_factor_enabled

COOKIE = "fj_session"


def web_mode() -> bool:
    """Bejelentkezés kötelező: ha be van kapcsolva, vagy a program felhős tárhelyen fut
    (Streamlit Community Cloud: /mount/src) – ott soha nem lehet nyitott."""
    if Path("/mount/src").is_dir():
        return True
    return os.getenv("AUTH_REQUIRED", "").strip().lower() in ("1", "true", "yes", "on")


def web_enabled() -> bool:
    """A weboldalas változat alapból ki van kapcsolva (a program helyben fut); ``WEB_ENABLED=1`` kapcsolja be."""
    return os.getenv("WEB_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")


def _cookie_script(value: str, max_age: int) -> None:
    js_value = json.dumps(f"{COOKIE}={value}; max-age={max_age}; path=/")
    components.html(
        "<script>(function(){var w=window.parent;var secure=w.location.protocol==='https:';"
        f"w.document.cookie={js_value}+(secure?'; SameSite=None; Secure':'; SameSite=Lax');}})();</script>",
        height=0)


def _cookie_token() -> Optional[str]:
    try:
        value = st.context.cookies.get(COOKIE)
    except Exception:  # noqa: BLE001 - régebbi Streamlit
        return None
    return value if isinstance(value, str) and value else None


def current_account(container) -> Optional[AccountInfo]:
    token = st.session_state.get("auth_token") or _cookie_token()
    account = container.auth.session_account(token) if token else None
    if account:
        st.session_state["auth_token"] = token
    else:
        st.session_state.pop("auth_token", None)
    return account


def _logged_in(account: AccountInfo, token: str, remember: bool) -> None:
    st.session_state["auth_token"] = token
    st.session_state["user_id"] = account.user_id
    st.session_state["_cookie_pending"] = (token, int(SESSION_TTL.total_seconds()) if remember else 0)
    for key in ("auth_step", "auth_email"):
        st.session_state.pop(key, None)
    st.rerun()


def write_pending_cookie() -> None:
    pending = st.session_state.pop("_cookie_pending", None)
    if pending:
        token, max_age = pending
        # max-age nélkül a süti a böngésző bezárásáig él
        if max_age:
            _cookie_script(token, max_age)
        else:
            js_value = json.dumps(f"{COOKIE}={token}; path=/")
            components.html("<script>(function(){var w=window.parent;var s=w.location.protocol==='https:';"
                            f"w.document.cookie={js_value}+(s?'; SameSite=None; Secure':'; SameSite=Lax');}})();"
                            "</script>", height=0)


def logout(container) -> None:
    container.auth.logout(st.session_state.get("auth_token") or _cookie_token())
    for key in ("auth_token", "user_id", "auth_step", "auth_email"):
        st.session_state.pop(key, None)
    st.session_state["_cookie_clear"] = True
    st.rerun()


def _code_step(container, purpose: str) -> None:
    email = st.session_state.get("auth_email", "")
    labels = {"login": "Belépés", "register": "Regisztráció", "reset": "Jelszó visszaállítása"}
    st.markdown(f"#### {labels[purpose]} – kód")
    st.write(f"Elküldtünk egy 6 jegyű kódot ide: **{mask_email(email)}**. Nézd meg a spam mappát is.")
    with st.form(f"code_{purpose}", border=False):
        code = st.text_input("Kód", max_chars=8, placeholder="123456")
        new_password = None
        if purpose == "reset":
            new_password = st.text_input("Új jelszó (min. 8 karakter)", type="password")
        remember = st.checkbox("Maradjak bejelentkezve ezen az eszközön (30 nap)", value=True)
        submitted = st.form_submit_button("Megerősítés", type="primary")
    if submitted:
        try:
            if purpose == "login":
                account, token = container.auth.complete_login(email, code)
            elif purpose == "register":
                account, token = container.auth.complete_registration(email, code)
            else:
                container.auth.complete_reset(email, code, new_password or "")
                st.session_state["auth_step"] = None
                st.session_state["_auth_notice"] = "Új jelszó beállítva. Jelentkezz be."
                st.rerun()
        except AuthError as exc:
            st.error(str(exc))
        else:
            _logged_in(account, token, remember)
    col1, col2 = st.columns(2)
    if col1.button("Új kód küldése", key=f"resend_{purpose}"):
        try:
            container.auth.resend_code(email, purpose)
            st.success("Új kódot küldtünk.")
        except AuthError as exc:
            st.error(str(exc))
        except Exception:  # noqa: BLE001
            st.error("Az e-mailt nem sikerült elküldeni. Próbáld újra később.")
    if col2.button("Vissza", key=f"back_{purpose}"):
        st.session_state["auth_step"] = None
        st.rerun()


def render_login(container) -> None:
    if st.session_state.pop("_cookie_clear", False):
        _cookie_script("", 0)
    _, center, _ = st.columns([1, 2, 1])
    with center:
        st.markdown("<div class='app-logo'>FILMAJÁNLÓ</div>"
                    "<div class='app-sub'>Személyre szabott MI-filmajánló</div>", unsafe_allow_html=True)
        notice = st.session_state.pop("_auth_notice", None)
        if notice:
            st.success(notice)
        step = st.session_state.get("auth_step")
        if step:
            _code_step(container, step)
            return
        tab_login, tab_register, tab_reset = st.tabs(["Bejelentkezés", "Regisztráció", "Elfelejtett jelszó"])
        with tab_login:
            with st.form("login", border=False):
                ident = st.text_input("Felhasználónév vagy e-mail")
                password = st.text_input("Jelszó", type="password")
                if two_factor_enabled():
                    if st.form_submit_button("Tovább", type="primary"):
                        _start(lambda: container.auth.start_login(ident, password), "login")
                else:
                    remember = st.checkbox("Maradjak bejelentkezve ezen az eszközön (30 nap)", value=True)
                    if st.form_submit_button("Bejelentkezés", type="primary"):
                        try:
                            account, token = container.auth.login(ident, password)
                        except AuthError as exc:
                            st.error(str(exc))
                        else:
                            _logged_in(account, token, remember)
        with tab_register:
            with st.form("register", border=False):
                username = st.text_input("Felhasználónév (ez lesz a profilod neve)")
                email = st.text_input("E-mail-cím")
                pw1 = st.text_input("Jelszó (min. 8 karakter)", type="password")
                pw2 = st.text_input("Jelszó újra", type="password")
                if st.form_submit_button("Regisztráció", type="primary"):
                    if pw1 != pw2:
                        st.error("A két jelszó nem egyezik.")
                    else:
                        def go():
                            container.auth.start_registration(username, email, pw1)
                            return email.strip().lower()
                        _start(go, "register")
        with tab_reset:
            with st.form("reset", border=False):
                ident = st.text_input("Felhasználónév vagy e-mail", key="reset_ident")
                if st.form_submit_button("Kód küldése", type="primary"):
                    try:
                        email = container.auth.start_reset(ident)
                    except AuthError as exc:
                        st.error(str(exc))
                    except Exception:  # noqa: BLE001
                        st.error("Az e-mailt nem sikerült elküldeni. Próbáld újra később.")
                    else:
                        if email:
                            st.session_state["auth_email"] = email
                            st.session_state["auth_step"] = "reset"
                            st.rerun()
                        st.info("Ha van ilyen fiók, elküldtük a kódot a hozzá tartozó e-mail-címre.")


def _start(action, purpose: str) -> None:
    try:
        email = action()
    except AuthError as exc:
        st.error(str(exc))
        return
    except Exception:  # noqa: BLE001 - e-mail-küldési hiba
        st.error("Az e-mailt nem sikerült elküldeni. Próbáld újra később.")
        return
    st.session_state["auth_email"] = email
    st.session_state["auth_step"] = purpose
    st.rerun()
