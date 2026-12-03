"""Filmes kártyák, vízszintes sorok, részletes ajánláskártya és gyorsműveletek."""
from __future__ import annotations

import html
import re
from typing import Optional, Sequence

import streamlit as st

from components.state import current_user_id, flash, get_container
from core.constants import ListType

PLACEHOLDER = ("data:image/svg+xml;utf8,"
               "<svg xmlns='http://www.w3.org/2000/svg' width='342' height='513'>"
               "<rect width='100%25' height='100%25' fill='%23262626'/>"
               "<text x='50%25' y='50%25' fill='%23777' font-size='28' text-anchor='middle' "
               "font-family='sans-serif'>Nincs poszter</text></svg>")

STATUS_ICONS = {"favorite": "❤️", "rated": "⭐", "watched": "✓", "watchlist": "🔖", "interested": "👍",
                "dismissed": "🚫"}


def esc(text) -> str:
    return html.escape(str(text)) if text is not None else ""


def short_overview(text: Optional[str], max_chars: int = 260) -> str:
    """Spoilermentes rövidítés: a TMDB-összefoglaló első mondatai, mondathatáron vágva."""
    if not text:
        return "Ehhez a filmhez nem érhető el leírás."
    if len(text) <= max_chars:
        return text
    sentences = re.split(r"(?<=[.!?])\s+", text)
    out = ""
    for sentence in sentences:
        if len(out) + len(sentence) > max_chars:
            break
        out = f"{out} {sentence}".strip()
    return out or text[:max_chars].rsplit(" ", 1)[0] + "…"


def runtime_text(minutes: Optional[int]) -> str:
    if not minutes:
        return ""
    return f"{minutes // 60} ó {minutes % 60} p" if minutes >= 60 else f"{minutes} p"


def year_text(movie) -> str:
    if not movie.release_year:
        return ""
    if not getattr(movie, "is_tv", False):
        return str(movie.release_year)
    ended = (movie.series_status or "") in ("Ended", "Canceled")
    end = movie.end_year if ended else None
    if end and end != movie.release_year:
        return f"{movie.release_year}–{end}"
    return str(movie.release_year) if ended else f"{movie.release_year}–"


def meta_line(movie, genres: int = 2) -> str:
    if getattr(movie, "is_tv", False):
        seasons = f"{movie.number_of_seasons} évad" if movie.number_of_seasons else None
        episode = f"{runtime_text(movie.runtime)}/rész" if movie.runtime else None
        bits = ["Sorozat", year_text(movie) or None, seasons, " · ".join(movie.genre_names[:genres]) or None,
                episode if genres > 2 else None]
    else:
        bits = [year_text(movie) or None, " · ".join(movie.genre_names[:genres]) or None,
                runtime_text(movie.runtime) or None]
    return " · ".join(b for b in bits if b)


# --- Műveletek ----------------------------------------------------------------
def _act(action: str, movie_id: int, title: str) -> None:
    c = get_container()
    user_id = current_user_id()
    if not user_id:
        return
    try:
        if action == "watched":
            c.users.add_to_list(user_id, movie_id, ListType.WATCHED)
            flash(f"Megnézettnek jelölve: {title}. Értékeld, hogy pontosabb legyen az ajánlás!", "✓")
        elif action == "rate":
            st.session_state["pending_dialog"] = ("rate", movie_id)
        elif action == "details":
            st.session_state["pending_dialog"] = ("details", movie_id)
        elif action == "episodes":
            st.session_state["pending_dialog"] = ("episodes", movie_id)
        elif action == "interested":
            c.users.add_to_list(user_id, movie_id, ListType.INTERESTED)
            flash(f"Rögzítve, hogy érdekel: {title}", "👍")
        elif action == "dismissed":
            c.users.add_to_list(user_id, movie_id, ListType.DISMISSED)
            flash(f"Nem ajánljuk újra: {title}. (Ez enyhe jelzés, nem rossz értékelés.)", "🚫")
        elif action == "watchlist":
            added = c.users.toggle(user_id, movie_id, ListType.WATCHLIST)
            flash(f"{'Hozzáadva a megnézendőkhöz' if added else 'Eltávolítva a megnézendők közül'}: {title}", "🔖")
        elif action == "favorite":
            added = c.users.toggle(user_id, movie_id, ListType.FAVORITE)
            flash(f"{'Kedvencekhez adva' if added else 'Kivéve a kedvencek közül'}: {title}", "❤️")
        elif action == "similar":
            st.session_state["similar_to"] = movie_id
            st.session_state["navigate_to"] = "tv_search" if movie_id < 0 else "movie_search"
        elif action == "undismiss":
            c.users.remove_from_list(user_id, movie_id, ListType.DISMISSED)
            flash(f"Visszavonva: {title}", "↩️")
    except ValueError as exc:
        flash(str(exc), "⚠️")


ACTIONS = [
    ("watched", "Megnéztem", ":material/check:"), ("rate", "Értékelem", ":material/star:"),
    ("episodes", "Részek", ":material/checklist:"),
    ("interested", "Érdekel", ":material/thumb_up:"), ("dismissed", "Nem érdekel", ":material/block:"),
    ("watchlist", "Megnézendő", ":material/bookmark_add:"), ("similar", "Hasonló filmek", ":material/search:"),
    ("favorite", "Kedvenc", ":material/favorite:"), ("details", "Részletek", ":material/info:"),
]


def action_buttons(movie, key: str, compact: bool = False, exclude: Sequence[str] = ()) -> None:
    tv = getattr(movie, "is_tv", False)
    actions = [a for a in ACTIONS if a[0] not in exclude and (tv or a[0] != "episodes")]
    if tv:  # sorozatnál a „Megnéztem” a teljes sorozatot jelenti; részenként a „Részek” alatt
        actions = [(a, "Végignéztem" if a == "watched" else ("Hasonlók" if a == "similar" else label), icon)
                   for a, label, icon in actions]
    if compact:
        for action, label, icon in actions:
            st.button(label, key=f"{key}_{action}", icon=icon, on_click=_act,
                      args=(action, movie.id, movie.title), width="stretch")
        return
    cols = st.columns(4)
    for i, (action, label, icon) in enumerate(actions):
        cols[i % 4].button(label, key=f"{key}_{action}", icon=icon, on_click=_act,
                           args=(action, movie.id, movie.title), width="stretch")


# --- Kártyák ------------------------------------------------------------------
def poster_card_html(movie, score: Optional[float] = None, statuses: set[str] | None = None) -> str:
    url = movie.poster_url("w342") or PLACEHOLDER
    badge = f"<div class='score-badge' title='Személyre szabott ajánlási pontszám (nem valószínűség)'>{score:.0f}</div>" \
        if score is not None else ""
    status = ""
    if statuses:
        icons = "".join(STATUS_ICONS[s] for s in ("favorite", "rated", "watchlist", "interested") if s in statuses)
        if icons:
            status = f"<div class='status-badge'>{icons}</div>"
    vote = f" · ★ {movie.vote_average:.1f}" if movie.vote_average else ""
    kind = "<div class='kind-badge'>SOROZAT</div>" if getattr(movie, "is_tv", False) else ""
    return (f"<div class='poster-card'><img src='{esc(url)}' alt='{esc(movie.title)}' loading='lazy'/>{badge}{status}{kind}</div>"
            f"<div class='card-title' title='{esc(movie.title)}'>{esc(movie.title)}</div>"
            f"<div class='card-meta'>{esc(meta_line(movie, 1))}{vote}</div>")


def render_card(movie, key: str, score: Optional[float] = None, statuses: set[str] | None = None,
                exclude_actions: Sequence[str] = ()) -> None:
    st.markdown(poster_card_html(movie, score, statuses), unsafe_allow_html=True)
    with st.popover("Műveletek", icon=":material/more_horiz:", width="stretch"):
        action_buttons(movie, key, compact=True, exclude=exclude_actions)


def render_row(title: str, movies: Sequence, key: str, scores: Optional[Sequence[Optional[float]]] = None,
               statuses: Optional[dict[int, set[str]]] = None) -> None:
    if not movies:
        return
    st.markdown(f"<div class='row-title'>{esc(title)}</div>", unsafe_allow_html=True)
    with st.container(key=f"hrow_{key}"):
        cols = st.columns(len(movies), wrap=False)
        for i, (col, movie) in enumerate(zip(cols, movies)):
            with col:
                render_card(movie, f"{key}_{i}_{movie.id}", scores[i] if scores else None,
                            (statuses or {}).get(movie.id))


def render_grid(movies: Sequence, key: str, per_row: int = 6, scores: Optional[Sequence] = None,
                statuses: Optional[dict[int, set[str]]] = None, exclude_actions: Sequence[str] = ()) -> None:
    for start in range(0, len(movies), per_row):
        cols = st.columns(per_row)
        for j, movie in enumerate(movies[start:start + per_row]):
            with cols[j]:
                render_card(movie, f"{key}_{start + j}_{movie.id}", scores[start + j] if scores else None,
                            (statuses or {}).get(movie.id), exclude_actions)


def chips(items: Sequence[str], css: str = "chip") -> str:
    return "".join(f"<span class='{css}'>{esc(i)}</span>" for i in items if i)


def render_recommendation(movie, rec, key: str, extra_html: str = "", statuses: set[str] | None = None) -> None:
    """Részletes ajánláskártya: poszter, adatok, pontszám, indoklás, hasonló kedvelt filmek, műveletek."""
    with st.container(border=True):
        left, right = st.columns([1, 4], gap="medium")
        with left:
            st.markdown(f"<div class='poster-card'><img src='{esc(movie.poster_url('w342') or PLACEHOLDER)}' "
                        f"alt='{esc(movie.title)}'/></div>", unsafe_allow_html=True)
        with right:
            original = f" <span class='detail-meta'>({esc(movie.original_title)})</span>" \
                if movie.original_title and movie.original_title != movie.title else ""
            st.markdown(f"<div class='detail-title'>{esc(movie.title)}{original}</div>"
                        f"<div class='detail-meta'>{esc(meta_line(movie, 4))}</div>", unsafe_allow_html=True)
            c1, c2, c3 = st.columns(3)
            score = getattr(rec, "score", None) if rec is not None else None
            if score is None and rec is not None:
                score = getattr(rec, "group_score", None)
            if score is not None:
                c1.markdown(f"<div class='score-big'>{score:.0f}<span style='font-size:.9rem'>/100</span></div>"
                            "<div class='score-note'>Ajánlási pontszám – relatív rangsor, nem valószínűség</div>",
                            unsafe_allow_html=True)
            predicted = getattr(rec, "predicted_rating", None) if rec is not None else None
            if predicted is not None:
                c2.markdown(f"<div class='score-big'>{predicted:.1f}<span style='font-size:.9rem'>/10</span></div>"
                            "<div class='score-note'>Becsült értékelésed (modellbecslés)</div>",
                            unsafe_allow_html=True)
            if movie.vote_average:
                c3.markdown(f"<div class='score-big'>★ {movie.vote_average:.1f}</div>"
                            f"<div class='score-note'>Közösségi értékelés (TMDB, {movie.vote_count or 0:,} szavazat)"
                            "</div>".replace(",", " "), unsafe_allow_html=True)
            st.markdown(f"<p style='margin-top:.6rem'>{esc(short_overview(movie.overview))}</p>",
                        unsafe_allow_html=True)
            if rec is not None:
                tags = chips(rec.verified_tags, "chip chip-verified") + chips(
                    [f"{t} (becslés)" for t in rec.estimated_tags], "chip chip-estimated")
                if tags:
                    st.markdown(tags, unsafe_allow_html=True)
                reasons = "".join(f"<div class='reason'>• {esc(r)}</div>" for r in rec.reasons)
                warnings = "".join(f"<div class='warning-line'>⚠ {esc(w)}</div>" for w in rec.warnings)
                st.markdown(f"<div style='margin:.4rem 0'><b>Miért ajánljuk?</b>{reasons}{warnings}</div>",
                            unsafe_allow_html=True)
                similar = getattr(rec, "similar_liked", None)
                if similar:
                    st.caption(("Hasonló, korábban kedvelt sorozataid: " if getattr(movie, "is_tv", False)
                                else "Hasonló, korábban kedvelt filmjeid: ") + ", ".join(
                        f"{s['title']} ({s['user_score']:g}/10, hasonlóság {s['similarity']:.2f})" for s in similar))
            if extra_html:
                st.markdown(extra_html, unsafe_allow_html=True)
            if statuses:
                st.caption("Állapot: " + " ".join(STATUS_ICONS.get(s, "") for s in statuses))
            action_buttons(movie, key)
