"""Sorozatrészek: értékelés szerint színezett hőtérkép és a megnézett részek pipálása.

Részt értékelni nem lehet (csak a teljes sorozatot); a pipák a nézési haladást rögzítik,
és az ajánló implicit jelként használja őket.
"""
from __future__ import annotations

import streamlit as st

from components.movie_card import esc
from components.state import current_user_id, flash, get_container
from services.series_service import is_aired

# (alsó határ, háttér, szövegszín) – a magasabb értékelés sötétebb zöld
_SCALE = [(9.0, "#1e6b3a", "#fff"), (8.0, "#2fb35f", "#0d1a10"), (7.0, "#d4c22a", "#1a1800"),
          (6.0, "#e8892b", "#1a0f00"), (0.1, "#d9443a", "#fff")]


def rating_colors(value) -> tuple[str, str]:
    if not value:
        return "#4a4a4a", "#ddd"
    for floor, bg, fg in _SCALE:
        if value >= floor:
            return bg, fg
    return _SCALE[-1][1], _SCALE[-1][2]


def heatmap_html(seasons: dict, watched: set, next_episode=None) -> str:
    """Évadok oszlopokban (S1, S2 …), részek sorokban (E1, E2 …), mint az IMDb-hőtérképek."""
    if not seasons:
        return ""
    max_ep = max(e.episode_number for eps in seasons.values() for e in eps)
    lookup = {(e.season_number, e.episode_number): e for eps in seasons.values() for e in eps}
    head = "".join(f"<th>S{n}</th>" for n in seasons)
    rows = []
    for ep in range(1, max_ep + 1):
        cells = []
        for season in seasons:
            e = lookup.get((season, ep))
            if e is None:
                cells.append("<td class='ep-none'></td>")
                continue
            key = (season, ep)
            title = esc(f"S{season} E{ep}: {e.name or ''}" + (f" ({e.air_date})" if e.air_date else ""))
            if not is_aired(e):
                cells.append(f"<td class='ep-cell ep-unaired' title='{title}'>hamarosan</td>")
                continue
            bg, fg = rating_colors(e.vote_average if (e.vote_count or 0) > 0 else None)
            label = f"{e.vote_average:.1f}" if e.vote_average and (e.vote_count or 0) > 0 else "–"
            state = "ep-seen" if key in watched else ("ep-next" if key == next_episode else "ep-unseen")
            cells.append(f"<td class='ep-cell {state}' style='background:{bg};color:{fg}' "
                         f"title='{title}'>{label}</td>")
        rows.append(f"<tr><th>E{ep}</th>{''.join(cells)}</tr>")
    return (f"<div class='ep-wrap'><table class='ep-grid'><tr><th></th>{head}</tr>{''.join(rows)}</table></div>"
            "<div class='ep-legend'>A szám a rész TMDB-közösségi értékelése. Fehér keret és ✓: megnézted · "
            "szaggatott keret: a következő rész · halvány: még nem láttad.</div>")


def _bump(series_id: int) -> None:
    """A pipáló vezérlők kulcsának cseréje: tömeges változás után a friss állapotot mutassák."""
    st.session_state[f"_epver_{series_id}"] = st.session_state.get(f"_epver_{series_id}", 0) + 1


def _save_season(series_id: int, season: int, widget_key: str) -> None:
    c = get_container()
    user_id = current_user_id()
    selected = {(season, int(n)) for n in (st.session_state.get(widget_key) or [])}
    others = {k for k in c.series.watched(user_id, series_id) if k[0] != season}
    c.series.set_watched(user_id, series_id, others | selected)


def _set_all(series_id: int, keys: set) -> None:
    get_container().series.set_watched(current_user_id(), series_id, keys)
    _bump(series_id)


def _up_to(series_id: int, key: str) -> None:
    season = st.session_state[f"{key}_season"]
    episode = st.session_state[f"{key}_episode_{season}"]
    get_container().series.mark_up_to(current_user_id(), series_id, int(season), int(episode))
    _bump(series_id)
    flash(f"Haladás mentve: S{season} E{episode}-ig megnézve.", "📺")


def render_episode_tracker(series_id: int, key: str, show_rate_button: bool = True) -> None:
    c = get_container()
    user_id = current_user_id()
    series = c.movies.get_movie(series_id)
    if series is None or not series.is_tv or user_id is None:
        st.error("A sorozat nem található.")
        return
    with st.spinner("Részek betöltése…"):
        episodes = c.series.episodes(series_id)
    if not episodes:
        st.info("Ehhez a sorozathoz még nincsenek részadatok" +
                (" (nincs kapcsolat a TMDB-vel)." if not c.online else " a TMDB-n."))
        return
    seasons = c.series.by_season(episodes)
    watched = c.series.watched(user_id, series_id)
    progress = c.series.progress(user_id, series_id, episodes)

    m1, m2, m3 = st.columns(3)
    m1.metric("Megnézett részek", f"{progress.watched} / {progress.aired}",
              help="A már megjelent részekhez képest" +
                   (f"; összesen {progress.total} rész ismert" if progress.total != progress.aired else ""))
    nxt = progress.next_episode
    next_name = next((e.name for e in episodes if (e.season_number, e.episode_number) == nxt), None) if nxt else None
    m2.metric("Következő rész", f"S{nxt[0]} E{nxt[1]}" if nxt else ("Kész ✓" if progress.finished else "–"),
              help=next_name)
    rating = c.ratings.get_rating(user_id, series_id)
    m3.metric("A sorozat értékelésed", f"{rating.score:g}/10" if rating else "–",
              help="Csak a teljes sorozatot lehet értékelni, a részeket nem.")
    st.progress(progress.fraction, text=f"{progress.fraction:.0%}")

    b1, b2, b3 = st.columns(3)
    if nxt:
        b1.button(f"S{nxt[0]} E{nxt[1]} megnézve", key=f"{key}_next", icon=":material/check:", type="primary",
                  width="stretch", on_click=_set_all, args=(series_id, watched | {nxt}))
    aired_keys = {(e.season_number, e.episode_number) for e in episodes if is_aired(e)}
    b2.button("Mind megnézve", key=f"{key}_all", icon=":material/done_all:", width="stretch",
              on_click=_set_all, args=(series_id, watched | aired_keys), disabled=aired_keys <= watched)
    b3.button("Haladás törlése", key=f"{key}_clear", icon=":material/restart_alt:", width="stretch",
              on_click=_set_all, args=(series_id, set()), disabled=not watched)

    with st.container(border=True):
        st.caption("Idáig jutottam – az ennél korábbi részek mind megnézettnek számítanak, a későbbiek nem.")
        s_col, e_col, go = st.columns([1, 1, 1], vertical_alignment="bottom")
        default_season = (nxt or progress.last_episode or (min(seasons), 1))[0]
        season = s_col.selectbox("Évad", list(seasons), index=list(seasons).index(default_season)
                                 if default_season in seasons else 0, format_func=lambda s: f"{s}. évad",
                                 key=f"{key}_season")
        numbers = [e.episode_number for e in seasons[season]]
        last_in_season = max((e for s, e in watched if s == season), default=None)
        e_col.selectbox("Rész", numbers, index=numbers.index(last_in_season) if last_in_season in numbers else 0,
                        format_func=lambda n: f"{n}. rész", key=f"{key}_episode_{season}")
        go.button("Mentés", key=f"{key}_upto", icon=":material/save:", width="stretch",
                  on_click=_up_to, args=(series_id, key))

    st.markdown(heatmap_html(seasons, watched, nxt), unsafe_allow_html=True)

    st.markdown("**Részek pipálása** – kattints a látott részekre (azonnal mentődik).")
    version = st.session_state.get(f"_epver_{series_id}", 0)
    with st.container(height=min(420, 70 + 62 * len(seasons)), border=False):
        for season, eps in seasons.items():
            widget_key = f"{key}_pills_{season}_v{version}"
            label_col, pills_col, all_col = st.columns([1, 8, 2], vertical_alignment="center")
            seen = sum(1 for e in eps if (season, e.episode_number) in watched)
            label_col.markdown(f"**S{season}**<br><span style='color:#a3a3a3;font-size:.72rem'>{seen}/{len(eps)}"
                               "</span>", unsafe_allow_html=True)
            pills_col.pills(f"{season}. évad", [e.episode_number for e in eps], selection_mode="multi",
                            default=[e.episode_number for e in eps if (season, e.episode_number) in watched],
                            format_func=lambda n: f"{n}", key=widget_key, label_visibility="collapsed",
                            on_change=_save_season, args=(series_id, season, widget_key))
            season_keys = {(season, e.episode_number) for e in eps if is_aired(e)}
            full = bool(season_keys) and season_keys <= watched
            all_col.button("Évad törlése" if full else "Teljes évad", key=f"{key}_season_{season}_v{version}",
                           width="stretch",
                           on_click=_set_all, args=(series_id, (watched - {k for k in watched if k[0] == season})
                                                    if full else (watched | season_keys)))

    if show_rate_button and st.button("A teljes sorozat értékelése" if not rating else "Sorozat-értékelés szerkesztése",
                                      key=f"{key}_rate", icon=":material/star:"):
        st.session_state["pending_dialog"] = ("rate", series_id)
        st.rerun()  # párbeszédablakból is a teljes oldalt futtatja újra: bezárja ezt, megnyitja az értékelőt
