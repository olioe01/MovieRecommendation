"""MI-alapú filmajánló – Streamlit belépési pont.

Indítás:  streamlit run app.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

st.set_page_config(page_title="Filmajánló", page_icon="🎬", layout="wide", initial_sidebar_state="expanded")


def _restart_if_updated() -> None:
    """Ha futás közben frissültek a program fájljai, a memóriában lévő régi modulok nem illenek az új
    oldalakhoz (pl. KeyError). Ilyenkor nem dobunk hibát, hanem újraindítjuk a programot."""
    from core.version import APP_VERSION  # a futó folyamat betöltéskori verziója

    try:
        on_disk = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return
    if not on_disk or on_disk == APP_VERSION:
        return
    launcher = ROOT / "Filmajanlo.cmd"
    st.title("A Filmajánló frissült")
    if os.name == "nt" and launcher.exists():
        import subprocess

        st.info(f"Új verzió: v{APP_VERSION} → v{on_disk}. A program újraindul, és pár másodperc múlva új lapon "
                "megnyílik. Ezt a lapot bezárhatod.")
        if not st.session_state.get("_restarting"):
            st.session_state["_restarting"] = True
            command = ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
                       f"Start-Sleep -Seconds 3; Start-Process -FilePath '{launcher}' -WorkingDirectory '{ROOT}'"]
            # CREATE_NO_WINDOW (nem DETACHED_PROCESS: konzol nélkül a PowerShell el sem indul)
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            try:  # a régi folyamat kilépése után indítja az újat (felszabadul a port); a job-ból kiléptetve,
                # hogy a régi folyamattal együtt ne álljon le
                subprocess.Popen(command, creationflags=flags | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0))
            except OSError:  # a job nem engedi a kiléptetést
                subprocess.Popen(command, creationflags=flags)
            import threading

            threading.Timer(1.0, lambda: os._exit(0)).start()
    else:
        st.info(f"Új verzió: v{APP_VERSION} → v{on_disk}. Zárd be a programot, és indítsd újra.")
    st.stop()


import os  # noqa: E402

_restart_if_updated()

try:  # felhős tárhely (Streamlit Cloud): a Secrets értékei környezeti változóként is elérhetők legyenek
    for _key, _value in st.secrets.items():
        if isinstance(_value, (str, int, float)) and not os.getenv(_key):
            os.environ[_key] = str(_value)
except Exception:  # noqa: BLE001 - nincs secrets.toml (helyi futás)
    pass

from components import auth as web_auth  # noqa: E402

if web_auth.web_mode() and not web_auth.web_enabled():  # a weboldal ki van kapcsolva: csak helyben fut
    from components.styles import inject_css as _web_css

    _web_css()
    _, _center, _ = st.columns([1, 2, 1])
    with _center:
        st.markdown("<div class='app-logo'>FILMAJÁNLÓ</div>"
                    "<div class='app-sub'>Személyre szabott MI-filmajánló</div>", unsafe_allow_html=True)
        st.info("A Filmajánló már nem weboldalként, hanem a saját gépeden fut. Telepítsd, és az asztali "
                "**Filmajánló** ikonnal indítsd. A profilok és az értékelések a közös adatbázisban vannak, "
                "minden gépen ugyanazok.")
        st.markdown("Windows (PowerShell):")
        st.code("irm https://raw.githubusercontent.com/olioe01/MovieRecommendation/main/install.ps1 | iex",
                language="powershell")
    st.stop()

from core.secrets_box import needs_unlock  # noqa: E402

if needs_unlock():  # első indítás: egyszeri jelszó a közös beállításokhoz
    from components.styles import inject_css as _css
    from components.unlock import render_unlock

    _css()
    render_unlock()
    st.stop()

from components.dialogs import render_pending_dialog  # noqa: E402
from components.state import check_sync, get_container, render_sync_status, show_flashes  # noqa: E402
from core.version import APP_VERSION  # noqa: E402
from components.styles import inject_css  # noqa: E402
from services.user_service import UserServiceError  # noqa: E402

inject_css()
container = get_container()
check_sync()
st.markdown(f"<div class='app-version'>v{APP_VERSION}</div>", unsafe_allow_html=True)

account = None
if web_auth.web_mode():  # weboldal: bejelentkezés kötelező (jelszó + e-mailes kód)
    account = web_auth.current_account(container)
    if account is None:
        web_auth.render_login(container)
        st.stop()
    st.session_state["user_id"] = account.user_id
    web_auth.write_pending_cookie()

PAGES = {
    "home": st.Page("views/home.py", title="Főoldal", icon=":material/home:", default=True),
    "recommended": st.Page("views/recommended.py", title="Neked ajánlott", icon=":material/auto_awesome:"),
    "search": st.Page("views/search.py", title="Kereső", icon=":material/search:"),
    "rate": st.Page("views/rate.py", title="Értékelés", icon=":material/star:"),
    "watched": st.Page("views/watched.py", title="Megnézett", icon=":material/movie:"),
    "series": st.Page("views/series.py", title="Sorozataim", icon=":material/live_tv:"),
    "favorites": st.Page("views/favorites.py", title="Kedvencek", icon=":material/favorite:"),
    "watchlist": st.Page("views/watchlist.py", title="Megnézendő", icon=":material/bookmark:"),
    "mood": st.Page("views/mood.py", title="Hangulatalapú ajánlás", icon=":material/theater_comedy:"),
    "group": st.Page("views/group.py", title="Közös nézés", icon=":material/group:"),
    "profiles": st.Page("views/profiles.py", title="Profilok", icon=":material/groups:"),
    "statistics": st.Page("views/statistics.py", title="Statisztikák", icon=":material/bar_chart:"),
    "settings": st.Page("views/settings.py", title="Beállítások", icon=":material/settings:"),
}

# --- Oldalsáv: profilválasztó -------------------------------------------------------
with st.sidebar:
    st.markdown("<div class='app-logo'>FILMAJÁNLÓ</div>"
                "<div class='app-sub'>Személyre szabott MI-ajánló</div>", unsafe_allow_html=True)
    users = [] if account else container.users.list_users()
    if account:
        st.markdown(f"**{account.username}**")
        st.caption(account.email)
        if st.button("Kijelentkezés", icon=":material/logout:"):
            web_auth.logout(container)
    if "_select_user" in st.session_state:  # widget előtti beállítás (új/törölt profil után)
        st.session_state["user_id"] = st.session_state.pop("_select_user")
    if users:
        ids = [u.id for u in users]
        if st.session_state.get("user_id") not in ids:
            st.session_state["user_id"] = ids[0]
        names = {u.id: u.name for u in users}
        st.selectbox("Profil", ids, format_func=lambda i: names[i], key="user_id")
    if not account:  # a weboldalon a profil a regisztrációval jön létre
        with st.expander("Új profil", icon=":material/person_add:", expanded=not users):
            with st.form("new_profile", clear_on_submit=True, border=False):
                new_name = st.text_input("Név", max_chars=100)
                if st.form_submit_button("Létrehozás", type="primary"):
                    try:
                        user = container.users.create_user(new_name)
                        st.session_state["_select_user"] = user.id
                        st.rerun()
                    except UserServiceError as exc:
                        st.error(str(exc))
    counts = container.movies.counts()
    st.caption(f"{counts['movies']} film · {counts['series']} sorozat · {counts['embedded']} ajánlásra kész"
               + ("" if container.online else " · offline (nincs TMDB-kulcs)"))
    render_sync_status()

navigation = st.navigation(list(PAGES.values()))

target = st.session_state.pop("navigate_to", None)
if target in PAGES and PAGES[target].url_path != navigation.url_path:
    st.switch_page(PAGES[target])

show_flashes()
render_pending_dialog()  # modális ablak – az oldal tartalma előtt kell meghívni
navigation.run()
