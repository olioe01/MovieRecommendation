"""Munkamenet-állapot és közös segédfüggvények az oldalakhoz."""
from __future__ import annotations

from typing import Optional

import streamlit as st

from core.container import ServiceContainer, build_container


@st.cache_resource(show_spinner="Az alkalmazás indul…")
def get_container() -> ServiceContainer:
    return build_container()


def check_sync() -> None:
    """Minden oldalbetöltéskor: ha a legutóbbi próbálkozás óta eltelt fél perc, a háttérben
    lekéri a másik gép változásait (és feltölti az itteni, még fent nem lévőket)."""
    container = get_container()
    if container.cloud is not None:
        container.cloud.maybe_sync(interval=60)


def render_sync_status() -> None:
    status = get_container().sync
    if status.mode == "shared":
        st.caption(":material/cloud_done: Profilok és értékelések szinkronizálva")
        if status.merged and any(status.merged.values()) and not st.session_state.get("_merge_shown"):
            st.session_state["_merge_shown"] = True
            n = status.merged
            st.toast(f"Átvéve a régi közös adatbázisból: {n.get('ratings', 0)} profil/értékelés, "
                     f"{n.get('movies', 0)} film.", icon="🔗")
    elif status.mode == "outdated":
        st.warning(f"Egy másik gépen újabb verzió (v{status.shared_version}) fut. Zárd be és indítsd újra a "
                   "programot: induláskor magától frissül, és az itt mentett változások átkerülnek.",
                   icon=":material/system_update:")
    elif status.mode == "offline":
        st.caption(":material/cloud_off: Nincs kapcsolat a felhővel – minden helyben mentődik, "
                   "és a kapcsolat visszatérése után automatikusan átkerül.")


def current_user_id() -> Optional[int]:
    return st.session_state.get("user_id")


def require_user():
    container = get_container()
    user_id = current_user_id()
    user = container.users.get_user(user_id) if user_id else None
    if user is None:
        unconfigured = (not container.online and not container.sync.configured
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


def require_books() -> None:
    """Megállítja az oldalt, ha még nincs ajánlásra kész könyv; felajánlja a kezdőcsomag letöltését."""
    container = get_container()
    if container.book_recs.catalog_size() > 0:
        return
    counts = container.books.counts()
    st.markdown("### Még nincsenek könyvek")
    if counts["total"] > 0:
        st.write(f"{counts['total']} könyv adatai megvannak, már csak az ajánláshoz szükséges vektorok hiányoznak.")
        if st.button("Vektorok elkészítése", type="primary"):
            bar = st.progress(0.0, text="MI-modell betöltése…")
            container.books.generate_missing_embeddings(
                progress=lambda d, t: bar.progress(min(d / max(t, 1), 1.0), text=f"{d}/{t}"))
            st.rerun()
        st.stop()
    render_book_starter()
    st.stop()


def render_book_starter() -> None:
    container = get_container()
    st.write("Egy kattintással letöltöm az Open Libraryből a legismertebb könyveket minden fontosabb műfajból "
             "(klasszikusok, magyar irodalom, fantasy, krimi, sci-fi, romantikus, ismeretterjesztő …). "
             "Kb. 1500 könyv, pár perc. API-kulcs nem kell.")
    if st.button("Könyvek letöltése", type="primary", icon=":material/download:", key="book_starter"):
        bar = st.progress(0.0, text="Indítás…")

        def progress(stage: str, done: int, total: int) -> None:
            bar.progress(min(done / max(total, 1), 1.0), text=f"{stage}: {done}/{total}")

        try:
            report = container.books.import_starter_pack(progress=progress)
        except ValueError as exc:
            st.error(str(exc))
            return
        flash(f"{report.new_books} könyv letöltve. A leírások a háttérben érkeznek.", "📚")
        if report.errors:
            flash(f"{len(report.errors)} forrás nem volt elérhető – később újrapróbálhatod a Beállításokban.", "⚠️")
        st.rerun()
