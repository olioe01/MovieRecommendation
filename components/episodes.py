"""Sorozatrészek: értékelés szerint színezett hőtérkép és a megnézett részek pipálása.

Részt értékelni nem lehet (csak a teljes sorozatot); a pipák a nézési haladást rögzítik,
és az ajánló implicit jelként használja őket.
"""
from __future__ import annotations

import streamlit as st

from components.movie_card import esc
from components.state import current_user_id, get_container
from services.series_service import episodes_up_to, is_aired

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


def _bump(series_id: int) -> None:
    """A beviteli mezők kulcsának cseréje: tömeges változás után a friss állapotot mutassák."""
    st.session_state[f"_epver_{series_id}"] = st.session_state.get(f"_epver_{series_id}", 0) + 1


def _notify(message: str, icon: str) -> None:
    """Visszahívásból nem jelenítünk meg semmit (párbeszédablakban nem támogatott): sorba tesszük,
    és a következő megjelenítéskor ``_show_messages`` mutatja meg."""
    st.session_state.setdefault("_ep_msgs", []).append((message, icon))


def _show_messages() -> None:
    for message, icon in st.session_state.pop("_ep_msgs", []):
        st.toast(message, icon=icon)


def _done(series_id: int, message: str, icon: str = "📺") -> None:
    _bump(series_id)
    _notify(message, icon)


def _set_all(series_id: int, keys: set, message: str = "Haladás mentve.") -> None:
    get_container().series.set_watched(current_user_id(), series_id, keys)
    _done(series_id, message)


def _advance(series_id: int, count_key: str | None = None, count: int = 1) -> None:
    if count_key:
        count = int(st.session_state.get(count_key) or 1)
    added = get_container().series.advance(current_user_id(), series_id, count)
    if added:
        first, last = added[0], added[-1]
        span = f"S{first[0]} E{first[1]}" + (f" – S{last[0]} E{last[1]}" if len(added) > 1 else "")
        _done(series_id, f"Megnézve: {span} ({len(added)} rész)")
    else:
        _done(series_id, "Nincs több megjelent rész.", "ℹ️")


def _finish_season(series_id: int) -> None:
    season = get_container().series.finish_season(current_user_id(), series_id)
    _done(series_id, f"A {season}. évad végéig megnézve." if season else "Nincs több megjelent rész.")


def _position(series_id: int, widget_key: str) -> None:
    text = st.session_state.get(widget_key) or ""
    if not text.strip():
        return
    try:
        s, e = get_container().series.mark_position(current_user_id(), series_id, text)
        _done(series_id, f"Haladás mentve: S{s} E{e}-ig minden megnézve.")
    except ValueError as exc:
        _notify(str(exc), "⚠️")


def _cell(series_id: int, season: int, episode: int, mode_key: str) -> None:
    c = get_container()
    user_id = current_user_id()
    if (st.session_state.get(mode_key) or "upto") == "toggle":
        now = c.series.toggle_episode(user_id, series_id, season, episode)
        _done(series_id, f"S{season} E{episode} {'megnézve' if now else 'visszavonva'}.")
        return
    episodes = c.series.episodes(series_id, fetch=False)
    watched = c.series.watched(user_id, series_id)
    target = episodes_up_to(episodes, season, episode)
    if watched == target:  # ugyanarra újra kattintva egy résszel visszalép (javításhoz)
        earlier = sorted(k for k in target if k != (season, episode))
        target = episodes_up_to(episodes, *earlier[-1]) if earlier else set()
        c.series.set_watched(user_id, series_id, target)
        _done(series_id, f"Visszavonva: S{season} E{episode}.", "↩️")
        return
    c.series.set_watched(user_id, series_id, target)
    _done(series_id, f"S{season} E{episode}-ig minden megnézve ({len(target)} rész).")


def _season_pages(seasons: dict, max_seasons: int = 8, max_cells: int = 160) -> list[list[int]]:
    """Az évadok lapokra bontása, hogy a kattintható rács hosszú sorozatnál se legyen túl nagy."""
    pages, current, cells = [], [], 0
    for season, eps in seasons.items():
        if current and (len(current) >= max_seasons or cells + len(eps) > max_cells):
            pages.append(current)
            current, cells = [], 0
        current.append(season)
        cells += len(eps)
    if current:
        pages.append(current)
    return pages


def _grid(series_id: int, key: str, seasons: dict, watched: set, next_episode) -> None:
    """Kattintható évad×rész rács: a cella színe a rész TMDB-értékelése, a ✓ a megnézett rész."""
    mode_key = f"{key}_mode"
    head_l, head_r = st.columns([3, 2], vertical_alignment="center")
    head_l.markdown("**Kattints arra a részre, ahol tartasz** – a korábbiak mind megnézettnek számítanak. "
                    "Ugyanarra újra kattintva egyet visszalép.")
    head_r.segmented_control("Kattintásra", ["upto", "toggle"], default="upto", key=mode_key,
                             format_func={"upto": "Idáig láttam", "toggle": "Csak ezt (ki/be)"}.get,
                             label_visibility="collapsed")
    pages = _season_pages(seasons)
    page = pages[0]
    if len(pages) > 1:
        labels = {i: f"S{p[0]}–S{p[-1]}" if len(p) > 1 else f"S{p[0]}" for i, p in enumerate(pages)}
        current = next((i for i, p in enumerate(pages) if next_episode and next_episode[0] in p), 0)
        chosen = st.segmented_control("Évadok", list(labels), format_func=labels.get, default=current,
                                      key=f"{key}_page", label_visibility="collapsed")
        page = pages[chosen if chosen is not None else current]

    css = [f".st-key-{key}_grid button {{ min-height: 30px; padding: 0 2px; font-weight: 700; "
           "font-size: .8rem; border-radius: 5px; }",
           f".st-key-{key}_grid [data-testid='stVerticalBlock'] {{ gap: .3rem; }}"]
    with st.container(key=f"{key}_grid"):
        cols = st.columns(len(page))
        for col, season in zip(cols, page):
            eps = seasons[season]
            seen = sum(1 for e in eps if (season, e.episode_number) in watched)
            col.markdown(f"<div style='text-align:center;font-weight:700'>S{season}</div>"
                         f"<div style='text-align:center;color:#a3a3a3;font-size:.7rem'>{seen}/{len(eps)}</div>",
                         unsafe_allow_html=True)
            for e in eps:
                k = (season, e.episode_number)
                bkey = f"{key}_c_{season}_{e.episode_number}"
                aired = is_aired(e)
                rated = e.vote_average and (e.vote_count or 0) > 0
                label = f"{e.episode_number}" + (f" · {e.vote_average:.1f}" if rated and aired else "")
                if k in watched:
                    label = "✓ " + label
                bg, fg = rating_colors(e.vote_average if rated else None) if aired else ("#262626", "#777")
                state = ("border: 2px solid #fff;" if k in watched else
                         "border: 2px dashed #E50914; opacity: .9;" if k == next_episode else
                         "border: 2px solid transparent; opacity: .45;")
                css.append(f".st-key-{bkey} button {{ background: {bg}; color: {fg}; {state} }}")
                col.button(label, key=bkey, width="stretch", disabled=not aired,
                           help=f"S{season} E{e.episode_number}: {e.name or ''}" + (f" ({e.air_date})" if e.air_date
                                                                                  else "") + ("" if aired else
                                                                                              " – még nem jelent meg"),
                           on_click=_cell, args=(series_id, season, e.episode_number, mode_key))
    st.markdown(f"<style>{''.join(css)}</style>", unsafe_allow_html=True)
    st.caption("A szám a rész sorszáma és TMDB-közösségi értékelése (sötétzöld = kiemelkedő). "
               "✓ fehér kerettel: megnézted · piros szaggatott keret: következő rész · halvány: még nem láttad.")


def render_quick_actions(series_id: int, key: str, progress, compact: bool = False) -> None:
    """Gyors rögzítés: +1 rész, +N rész, évad végéig, „hol tartasz?” szövegesen."""
    version = st.session_state.get(f"_epver_{series_id}", 0)
    nxt = progress.next_episode
    if compact:
        c1, c2, c3 = st.columns(3)
    else:
        c1, c2, c3, c4 = st.columns([1.3, 1.3, 1, 1.6], vertical_alignment="bottom")
    c1.button(f"+1 rész (S{nxt[0]} E{nxt[1]})" if nxt else "+1 rész", key=f"{key}_plus1", type="primary",
              icon=":material/add:", width="stretch", disabled=nxt is None, on_click=_advance,
              args=(series_id, None, 1))
    with c2.popover("Több rész…", icon=":material/playlist_add:", width="stretch", disabled=nxt is None):
        count_key = f"{key}_count_v{version}"
        st.number_input("Hány részt néztél meg most?", 1, 200, 3, key=count_key)
        st.button("Rögzítés", key=f"{key}_plusn", type="primary", width="stretch", on_click=_advance,
                  args=(series_id, count_key))
        st.button("Az évad végéig", key=f"{key}_season_end_p", width="stretch", on_click=_finish_season,
                  args=(series_id,))
    c3.button("Évad végéig", key=f"{key}_season_end", icon=":material/fast_forward:", width="stretch",
              disabled=nxt is None, on_click=_finish_season, args=(series_id,))
    if not compact:
        pos_key = f"{key}_pos_v{version}"
        c4.text_input("Hol tartasz? (Enter)", key=pos_key, placeholder="pl. S3E5, 3x5 vagy 3 5",
                      on_change=_position, args=(series_id, pos_key))


def render_episode_tracker(series_id: int, key: str, show_rate_button: bool = True) -> None:
    c = get_container()
    user_id = current_user_id()
    series = c.movies.get_movie(series_id)
    if series is None or not series.is_tv or user_id is None:
        st.error("A sorozat nem található.")
        return
    _show_messages()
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
    m2.metric("Következő rész", f"S{nxt[0]} E{nxt[1]}" if nxt else ("Kész ✓" if progress.finished else "–"),
              help=progress.next_name)
    rating = c.ratings.get_rating(user_id, series_id)
    m3.metric("A sorozat értékelésed", f"{rating.score:g}/10" if rating else "–",
              help="Csak a teljes sorozatot lehet értékelni, a részeket nem.")
    st.progress(progress.fraction, text=f"{progress.fraction:.0%}" +
                (f" · következő: S{nxt[0]} E{nxt[1]} – {progress.next_name}" if nxt and progress.next_name else ""))

    render_quick_actions(series_id, key, progress)
    _grid(series_id, key, seasons, watched, nxt)

    aired_keys = {(e.season_number, e.episode_number) for e in episodes if is_aired(e)}
    b1, b2, b3 = st.columns(3)
    b1.button("Mind megnézve", key=f"{key}_all", icon=":material/done_all:", width="stretch",
              on_click=_set_all, args=(series_id, watched | aired_keys, "Minden megjelent rész megnézve."),
              disabled=aired_keys <= watched)
    b2.button("Haladás törlése", key=f"{key}_clear", icon=":material/restart_alt:", width="stretch",
              on_click=_set_all, args=(series_id, set(), "Haladás törölve."), disabled=not watched)
    if show_rate_button and b3.button("A teljes sorozat értékelése" if not rating else "Sorozat-értékelés szerkesztése",
                                      key=f"{key}_rate", icon=":material/star:", width="stretch"):
        st.session_state["pending_dialog"] = ("rate", series_id)
        st.rerun()  # párbeszédablakból is a teljes oldalt futtatja újra: bezárja ezt, megnyitja az értékelőt


def render_series_list(key: str = "mys") -> None:
    """Az elkezdett sorozatok gyors rögzítéssel (meg sem kell nyitni a részeket)."""
    c = get_container()
    user_id = current_user_id()
    _show_messages()
    items = c.series.user_progress(user_id)
    active = [p for p in items if not p.finished]
    finished = [p for p in items if p.finished]
    if not items:
        st.info("Még nincs elkezdett sorozatod. Fent keress rá egyre, és jelöld, hol tartasz.")
    for p in active:
        _series_row(p, key)
    if finished:
        with st.expander(f"Végignézett / naprakész sorozatok ({len(finished)})", icon=":material/done_all:"):
            for p in finished:
                _series_row(p, key)


def _series_row(p, key: str) -> None:
    from components.movie_card import PLACEHOLDER, meta_line

    s_movie = p.series
    with st.container(border=True):
        img, info, act = st.columns([1, 5, 4], vertical_alignment="center")
        img.markdown(f"<div class='poster-card'><img src='{esc(s_movie.poster_url('w154') or PLACEHOLDER)}'/>"
                     "</div>", unsafe_allow_html=True)
        with info:
            nxt = p.next_episode
            status = "✓ Naprakész – minden megjelent részt láttál" if p.finished else (
                f"Következő: <b>S{nxt[0]} E{nxt[1]}</b>" + (f" – {esc(p.next_name)}" if p.next_name else "")
                if nxt else "")
            st.markdown(f"**{esc(s_movie.title)}** <span style='color:#a3a3a3'>· {esc(meta_line(s_movie, 1))}"
                        f"</span><br>{status}", unsafe_allow_html=True)
            st.progress(p.fraction, text=f"{p.watched}/{p.aired} rész ({p.fraction:.0%})")
        with act:
            row_key = f"{key}_{s_movie.id}"
            if not p.finished:
                render_quick_actions(s_movie.id, row_key, p, compact=True)
            st.button("Részek és haladás", key=f"{row_key}_open", icon=":material/grid_view:", width="stretch",
                      on_click=lambda sid=s_movie.id: st.session_state.update(pending_dialog=("episodes", sid)))
