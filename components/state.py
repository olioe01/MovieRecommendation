"""Munkamenet-állapot és közös segédfüggvények az oldalakhoz."""
from __future__ import annotations

from typing import Optional

import streamlit as st

from core.container import ServiceContainer, build_container


@st.cache_resource(show_spinner="Az alkalmazás indul…")
def get_container() -> ServiceContainer:
    return build_container()


def check_sync() -> None:
    """Futás közben is figyeli a közös adatbázist: ha egy másik gépen újabb verzió kezdte
    használni, vagy (helyi módban) újra elérhető lett, újraépíti a kapcsolatot."""
    container = get_container()
    status = container.sync
    if not status.configured or status.mode == "outdated":
        return
    import time

    now = time.monotonic()
    if now - st.session_state.get("_sync_checked", 0.0) < 60:
        return
    st.session_state["_sync_checked"] = now
    from core.version import APP_VERSION, parse_version
    from database.sync import shared_reachable, shared_version_now

    try:
        if status.mode == "shared":
            reconnect = parse_version(shared_version_now(container.db)) > parse_version(APP_VERSION)
        else:
            reconnect = shared_reachable(container.settings.database_url)
    except Exception:  # noqa: BLE001 - átmeneti hálózati hiba: a következő ellenőrzésnél újrapróbáljuk
        reconnect = False
    if reconnect:
        st.cache_resource.clear()
        st.rerun()


def render_sync_status() -> None:
    status = get_container().sync
    if status.mode == "shared":
        st.caption(":material/cloud_done: Szinkronizálva a közös adatbázissal")
        if status.merged and any(status.merged.values()) and not st.session_state.get("_merge_shown"):
            st.session_state["_merge_shown"] = True
            n = status.merged
            st.toast(f"Helyi adatok átvive: {n.get('users', 0)} új profil, {n.get('ratings', 0)} értékelés, "
                     f"{n.get('user_movie_entries', 0)} listaelem, {n.get('movies', 0)} film.", icon="🔗")
    elif status.mode == "outdated":
        st.warning(f"Egy másik gépen újabb verzió (v{status.shared_version}) fut. Zárd be és indítsd újra a "
                   "programot: induláskor magától frissül, és az itt mentett változások átkerülnek.",
                   icon=":material/system_update:")
    elif status.mode == "offline":
        st.caption(":material/cloud_off: Nincs kapcsolat a közös adatbázissal – helyben mentünk, "
                   "a kapcsolat visszatérése után automatikusan átkerül.")


def current_user_id() -> Optional[int]:
    return st.session_state.get("user_id")


def require_user():
    container = get_container()
    user_id = current_user_id()
    user = container.users.get_user(user_id) if user_id else None
    if user is None:
        unconfigured = (not container.online and container.db.is_sqlite and not container.sync.configured
                        and container.movies.counts()["total"] == 0)
        if unconfigured:
            from components.setup_wizard import render_connection_forms

            st.markdown("## Üdv a Filmajánlóban!")
            st.write("Egy dolgot kell beállítani, utána a bal oldali sávban létrehozhatod (vagy kiválaszthatod) "
                     "a profilodat.")
            render_connection_forms()
        else:
            st.info("Válassz vagy hozz létre egy profilt a bal oldali sávban.")
        st.stop()
    return user


def require_catalog() -> None:
    """Megállítja az oldalt, ha még nincs ajánlásra kész (embeddinggel rendelkező) film."""
    container = get_container()
    if container.recommendations.catalog_size() > 0:
        return
    from components.setup_wizard import render_connection_forms, render_first_import

    counts = container.movies.counts()
    st.markdown("### Még nincsenek filmek")
    if counts["detailed"] > 0:
        st.write(f"{counts['detailed']} film adatai megvannak, már csak az ajánláshoz szükséges vektorok hiányoznak.")
        if st.button("Vektorok elkészítése", type="primary"):
            bar = st.progress(0.0, text="MI-modell betöltése…")
            container.embeddings.generate_missing(progress=lambda d, t: bar.progress(d / max(t, 1), text=f"{d}/{t}"))
            st.rerun()
    elif container.online:
        render_first_import()
    else:
        render_connection_forms()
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
