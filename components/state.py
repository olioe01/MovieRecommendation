"""Munkamenet-állapot és közös segédfüggvények az oldalakhoz."""
from __future__ import annotations

from typing import Optional

import streamlit as st

from core.container import ServiceContainer, build_container


@st.cache_resource(show_spinner="Az alkalmazás indul…")
def get_container() -> ServiceContainer:
    return build_container()


def current_user_id() -> Optional[int]:
    return st.session_state.get("user_id")


def require_user():
    container = get_container()
    user_id = current_user_id()
    user = container.users.get_user(user_id) if user_id else None
    if user is None:
        st.info("Válassz vagy hozz létre egy profilt a bal oldali sávban.")
        st.stop()
    return user


def require_catalog() -> None:
    """Megállítja az oldalt, ha még nincs ajánlásra kész (embeddinggel rendelkező) film."""
    container = get_container()
    if container.recommendations.catalog_size() > 0:
        return
    counts = container.movies.counts()
    st.warning("Még nincs ajánlásra kész film az adatbázisban.")
    if counts["detailed"] > 0:
        st.write(f"{counts['detailed']} film adatai megvannak, de az embeddingek még nem készültek el.")
    elif not container.online:
        st.write("Állítsd be a `TMDB_API_KEY` (vagy `TMDB_READ_TOKEN`) környezeti változót a `.env` fájlban, "
                 "majd indítsd újra az alkalmazást – vagy importálj egy korábban exportált katalógust.")
    st.page_link("pages/settings.py", label="Beállítások → Filmadatbázis", icon=":material/settings:")
    st.stop()


def flash(message: str, icon: str = "✅") -> None:
    st.session_state.setdefault("_flash", []).append((message, icon))


def show_flashes() -> None:
    for message, icon in st.session_state.pop("_flash", []):
        st.toast(message, icon=icon)


def state_key(*parts) -> str:
    return "_".join(str(p) for p in parts)


def user_cache_signature(user_id: int) -> tuple:
    """Változik, ha a felhasználó értékel/listát módosít, vagy bővül a katalógus."""
    c = get_container()
    return (c.recommendations.user_signature(user_id), c.recommendations.catalog_size())
