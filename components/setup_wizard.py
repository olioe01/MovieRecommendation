"""Első indítási varázsló: TMDB-kulcs és/vagy közös adatbázis megadása a felületen,
fájlszerkesztés nélkül."""
from __future__ import annotations

import re

import streamlit as st

from components.state import flash, get_container


def _classify_tmdb_key(value: str) -> dict[str, str]:
    value = value.strip()
    if value.startswith("eyJ"):          # v4 „API Read Access Token” (JWT)
        return {"TMDB_READ_TOKEN": value}
    if re.fullmatch(r"[0-9a-fA-F]{32}", value):
        return {"TMDB_API_KEY": value}
    raise ValueError("Ez nem TMDB-kulcsnak tűnik (32 karakteres API Key vagy „eyJ…” kezdetű Read Access Token).")


def _test_tmdb(values: dict[str, str]) -> None:
    from services.tmdb_service import TMDBClient

    TMDBClient(api_key=values.get("TMDB_API_KEY", ""), read_token=values.get("TMDB_READ_TOKEN", "")).genres()


def _test_database(url: str) -> dict[str, int]:
    """Csak a kapcsolatot ellenőrzi (a felhőbe a program csak a kis szinkrontáblát hozza létre)."""
    from sqlalchemy import inspect, text

    from database.connection import Database

    db = Database(url)
    try:
        with db.engine.connect() as conn:
            users = 0
            if inspect(conn).has_table("sync_records"):
                users = conn.execute(text("SELECT COUNT(*) FROM sync_records "
                                          "WHERE entity = 'user' AND NOT deleted")).scalar() or 0
            elif inspect(conn).has_table("users"):
                users = conn.execute(text("SELECT COUNT(*) FROM users")).scalar() or 0
        return {"users": users}
    finally:
        db.dispose()


def _apply(values: dict[str, str]) -> None:
    from config import save_env_values

    save_env_values(values)
    st.cache_resource.clear()      # a szolgáltatások az új beállításokkal épülnek újra


def render_connection_forms(expanded: bool = True) -> None:
    from components.auth import web_mode

    if web_mode():  # a weboldal kapcsolatait csak az üzemeltető állítja (titkos környezeti változók)
        st.info("A filmadatbázis kapcsolatait a weboldal üzemeltetője állítja be.")
        return
    c = get_container()
    st.markdown("#### Honnan jöjjenek a filmek?")
    col_a, col_b = st.columns(2)
    with col_a.container(border=True):
        st.markdown("**A) Közös adatbázis** – ha kaptál címet valakitől. A profilok és az értékelések "
                    "szinkronizálódnak (amit itt értékelsz, az nála is megjelenik); a filmek minden gépen helyben "
                    "vannak, a felhőbe csak ez a pár adat kerül.")
        with st.form("wizard_db", border=False):
            url = st.text_input("Közös adatbázis címe", type="password",
                                placeholder="postgresql://…neon.tech/neondb?sslmode=require")
            if st.form_submit_button("Csatlakozás", type="primary"):
                url = url.strip()
                if not url.startswith(("postgresql://", "postgres://")):
                    st.error("A cím „postgresql://” kezdetű legyen.")
                else:
                    with st.spinner("Kapcsolódás…"):
                        try:
                            info = _test_database(url)
                        except Exception as exc:  # noqa: BLE001 - a felhasználónak érthető hibaüzenet kell
                            st.error(f"Nem sikerült kapcsolódni: {type(exc).__name__}. Ellenőrizd a címet.")
                        else:
                            _apply({"DATABASE_URL": url})
                            flash(f"Csatlakozva a közös adatbázishoz: {info['users']} profil. "
                                  "Ugyanezt a címet add meg a másik gépen is.", "🔗")
                            st.rerun()
    with col_b.container(border=True):
        st.markdown("**B) Saját filmadatbázis** – ingyenes TMDB-kulccsal "
                    "([kulcs igénylése](https://www.themoviedb.org/settings/api)), utána egy gombnyomással "
                    "letöltöd az ismert filmeket.")
        with st.form("wizard_tmdb", border=False):
            key = st.text_input("TMDB API Key vagy Read Access Token", type="password")
            if st.form_submit_button("Mentés", type="primary"):
                try:
                    values = _classify_tmdb_key(key)
                    with st.spinner("Kulcs ellenőrzése…"):
                        _test_tmdb(values)
                except Exception as exc:  # noqa: BLE001
                    st.error(f"A kulcs nem működik: {exc}")
                else:
                    _apply(values)
                    flash("TMDB-kulcs elmentve.", "🔑")
                    st.rerun()
    if c.online:
        st.caption("✓ TMDB-kulcs beállítva.")
    if c.cloud is not None:
        st.caption("✓ Közös adatbázis használatban (profilok és értékelések).")


def render_first_import() -> None:
    c = get_container()
    st.markdown("#### Filmek letöltése")
    st.write("Kb. 500 ismert, sok szavazatot kapott film letöltése a TMDB-ről és az ajánláshoz szükséges "
             "vektorok elkészítése. Első alkalommal pár percig tart (a ~90 MB-os MI-modell is letöltődik).")
    if st.button("500 ismert film letöltése", icon=":material/download:", type="primary"):
        bar = st.progress(0.0, text="Letöltés a TMDB-ről…")
        report = c.importer.run_import(
            "most_voted", 25,
            progress=lambda stage, d, t: bar.progress(min(d / max(t, 1), 1.0), text=f"{stage}: {d}/{t}"))
        bar.progress(0.0, text="MI-modell betöltése…")
        c.embeddings.generate_missing(
            progress=lambda d, t: bar.progress(d / max(t, 1), text=f"Ajánláshoz szükséges vektorok: {d}/{t}"))
        flash(f"{report.new_movies} film letöltve – kezdheted az értékelést!", "🎬")
        st.rerun()
