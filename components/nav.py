"""Oldalsáv-navigáció három lenyitható résszel: Filmek, Sorozatok, Könyvek.

A filmek és sorozatok ugyanazokat az oldalfájlokat használják (más címmel/útvonallal);
hogy épp melyik részben vagyunk, azt a ``current_media()`` adja meg az oldalaknak.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import streamlit as st

from core.media import BOOK, LABELS, MOVIE, TV


@dataclass(frozen=True)
class PageSpec:
    key: str
    path: str
    title: str
    icon: str
    media: Optional[str] = None
    default: bool = False


def _screen(media: str) -> list[PageSpec]:
    labels = LABELS[media]
    pages = [
        PageSpec(f"{media}_home", "views/home.py", f"{labels.section} főoldala", ":material/home:", media),
        PageSpec(f"{media}_recommended", "views/recommended.py", "Neked ajánlott", ":material/auto_awesome:", media),
        PageSpec(f"{media}_mood", "views/mood.py", "Hangulat szerint", ":material/theater_comedy:", media),
        PageSpec(f"{media}_group", "views/group.py", "Közös nézés", ":material/group:", media),
        PageSpec(f"{media}_search", "views/search.py", "Kereső", ":material/search:", media),
        PageSpec(f"{media}_rate", "views/rate.py", "Értékelés", ":material/star:", media),
        PageSpec(f"{media}_watched", "views/watched.py", "Megnézett", ":material/check_circle:", media),
    ]
    if media == TV:
        pages.append(PageSpec("tv_series", "views/series.py", "Sorozataim – hol tartok", ":material/live_tv:", TV))
    pages += [
        PageSpec(f"{media}_favorites", "views/favorites.py", "Kedvencek", ":material/favorite:", media),
        PageSpec(f"{media}_watchlist", "views/watchlist.py", "Megnézendő", ":material/bookmark:", media),
        PageSpec(f"{media}_stats", "views/statistics.py", "Statisztikák", ":material/bar_chart:", media),
    ]
    return pages


SECTIONS: dict[str, list[PageSpec]] = {
    MOVIE: _screen(MOVIE),
    TV: _screen(TV),
    BOOK: [
        PageSpec("book_home", "views/books/home.py", "Könyvek főoldala", ":material/home:", BOOK),
        PageSpec("book_discover", "views/books/discover.py", "Ismerkedés", ":material/explore:", BOOK),
        PageSpec("book_recommended", "views/books/recommended.py", "Neked ajánlott", ":material/auto_awesome:", BOOK),
        PageSpec("book_mood", "views/books/mood.py", "Hangulat szerint", ":material/theater_comedy:", BOOK),
        PageSpec("book_search", "views/books/search.py", "Kereső", ":material/search:", BOOK),
        PageSpec("book_rate", "views/books/rate.py", "Értékelés", ":material/star:", BOOK),
        PageSpec("book_library", "views/books/library.py", "Olvasmányaim", ":material/auto_stories:", BOOK),
        PageSpec("book_toread", "views/books/toread.py", "Olvasandó", ":material/bookmark:", BOOK),
        PageSpec("book_stats", "views/books/statistics.py", "Statisztikák", ":material/bar_chart:", BOOK),
    ],
}
COMMON_TOP = [PageSpec("home", "views/overview.py", "Főoldal", ":material/dashboard:", default=True)]
COMMON_BOTTOM = [PageSpec("profiles", "views/profiles.py", "Profilok", ":material/groups:"),
                 PageSpec("settings", "views/settings.py", "Beállítások", ":material/settings:")]
ALL_SPECS: dict[str, PageSpec] = {s.key: s for s in COMMON_TOP + COMMON_BOTTOM
                                  + [p for pages in SECTIONS.values() for p in pages]}


def build_pages() -> dict[str, "st.Page"]:
    return {key: st.Page(spec.path, title=spec.title, icon=spec.icon, default=spec.default,
                         url_path=None if spec.default else key.replace("_", "-"))
            for key, spec in ALL_SPECS.items()}


def render_sidebar_nav(pages: dict, current_key: Optional[str]) -> None:
    current_media = ALL_SPECS[current_key].media if current_key in ALL_SPECS else None
    for spec in COMMON_TOP:
        st.page_link(pages[spec.key], label=spec.title, icon=spec.icon)
    for media, specs in SECTIONS.items():
        labels = LABELS[media]
        with st.expander(labels.section, icon=labels.icon, expanded=media == current_media):
            for spec in specs:
                st.page_link(pages[spec.key], label=spec.title, icon=spec.icon)
    for spec in COMMON_BOTTOM:
        st.page_link(pages[spec.key], label=spec.title, icon=spec.icon)


def page_key(pages: dict, page) -> Optional[str]:
    for key, candidate in pages.items():
        if candidate.url_path == page.url_path:
            return key
    return None


def current_media(default: str = MOVIE) -> str:
    """A megnyitott rész: "movie" | "tv" | "book"."""
    return st.session_state.get("_media") or default


def go(key: str) -> None:
    """Átlépés egy másik oldalra (a következő futáskor)."""
    st.session_state["navigate_to"] = key


def link(key: str, label: Optional[str] = None, icon: Optional[str] = None) -> None:
    pages = st.session_state.get("_pages") or {}
    spec = ALL_SPECS[key]
    if key in pages:
        st.page_link(pages[key], label=label or spec.title, icon=icon or spec.icon)
