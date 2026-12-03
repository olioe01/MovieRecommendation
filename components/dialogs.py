"""Értékelő űrlap, értékelő és részletező párbeszédablakok."""
from __future__ import annotations

import streamlit as st

from components.movie_card import PLACEHOLDER, action_buttons, chips, esc, meta_line, short_overview
from components.state import current_user_id, flash, get_container
from core.constants import ASPECTS, ListType

NO_VALUE = "–"


def rating_form(movie_id: int, key: str, on_saved=None) -> None:
    """Összesített (kötelező) és részletes (opcionális) értékelés + rövid vélemény."""
    c = get_container()
    user_id = current_user_id()
    movie = c.movies.get_movie(movie_id)
    if movie is None or user_id is None:
        st.error("A film vagy a profil nem található.")
        return
    existing = c.ratings.get_rating(user_id, movie_id)
    statuses = c.users.statuses(user_id, movie_id)
    if movie.is_tv:
        st.caption("A teljes sorozatot értékeled – részenként nem lehet. Hogy hol tartasz, azt a "
                   "**Részek** alatt pipálhatod.")
    with st.form(f"rating_form_{key}", border=False):
        score = st.slider("A sorozat összesített értékelése" if movie.is_tv else "Összesített értékelés", 1, 10, value=int(round(existing.score)) if existing else 7,
                          help="1 = egyáltalán nem tetszett, 10 = kiemelkedő")
        aspects_old = existing.aspects if existing else {}
        aspects: dict[str, int | None] = {}
        with st.expander("Részletes értékelés (opcionális)", expanded=bool(aspects_old)):
            st.caption("Csak azokat a szempontokat állítsd be, amelyek számítanak. A „–” azt jelenti: nem értékelem.")
            cols = st.columns(3)
            options = [NO_VALUE] + list(range(1, 11))
            for i, (aspect_key, label) in enumerate(ASPECTS):
                value = cols[i % 3].select_slider(label, options=options, value=aspects_old.get(aspect_key, NO_VALUE),
                                                  key=f"asp_{key}_{aspect_key}")
                aspects[aspect_key] = None if value == NO_VALUE else int(value)
        review = st.text_area("Rövid vélemény (opcionális)", value=(existing.review or "") if existing else "",
                              max_chars=2000, height=90)
        favorite = st.checkbox("Kedvenc", value=ListType.FAVORITE.value in statuses)
        submitted = st.form_submit_button("Mentés", type="primary", width="stretch")
    if submitted:
        try:
            c.ratings.rate(user_id, movie_id, score, aspects, review)
            if favorite and ListType.FAVORITE.value not in statuses:
                c.users.add_to_list(user_id, movie_id, ListType.FAVORITE)
            elif not favorite and ListType.FAVORITE.value in statuses:
                c.users.remove_from_list(user_id, movie_id, ListType.FAVORITE)
            flash(f"Értékelés mentve: {movie.title} – {score}/10. Az ízlésprofilod frissült.", "⭐")
            if on_saved:
                on_saved()
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))
    if existing and st.button("Értékelés törlése", key=f"del_{key}"):
        c.ratings.delete_rating(user_id, movie_id)
        flash(f"Értékelés törölve: {movie.title}", "🗑️")
        st.rerun()


@st.dialog("Értékelés", width="large")
def rating_dialog(movie_id: int) -> None:
    movie = get_container().movies.get_movie(movie_id)
    left, right = st.columns([1, 3])
    left.markdown(f"<div class='poster-card'><img src='{esc(movie.poster_url('w185') or PLACEHOLDER)}'/></div>",
                  unsafe_allow_html=True)
    right.markdown(f"<div class='detail-title'>{esc(movie.title)}</div>"
                   f"<div class='detail-meta'>{esc(meta_line(movie, 3))}</div>", unsafe_allow_html=True)
    rating_form(movie_id, key=f"dlg_{movie_id}")


@st.dialog("Részletek", width="large")
def details_dialog(movie_id: int) -> None:
    c = get_container()
    movie = c.movies.get_movie(movie_id, fetch_if_missing=c.online)
    if movie is None:
        st.error("A film nem található.")
        return
    left, right = st.columns([1, 2])
    left.markdown(f"<div class='poster-card'><img src='{esc(movie.poster_url('w500') or PLACEHOLDER)}'/></div>",
                  unsafe_allow_html=True)
    with right:
        st.markdown(f"<div class='detail-title'>{esc(movie.title)}</div>"
                    f"<div class='detail-meta'>{esc(movie.original_title or '')} · {esc(meta_line(movie, 5))}</div>",
                    unsafe_allow_html=True)
        st.markdown(chips(movie.genre_names), unsafe_allow_html=True)
        if movie.tagline:
            st.markdown(f"*{esc(movie.tagline)}*")
        st.write(short_overview(movie.overview, 600))
        if movie.vote_average:
            st.write(f"**Közösségi értékelés (TMDB):** ★ {movie.vote_average:.1f} ({movie.vote_count or 0} szavazat)")
        if movie.is_tv:
            bits = [f"{movie.number_of_seasons} évad" if movie.number_of_seasons else None,
                    f"{movie.number_of_episodes} rész" if movie.number_of_episodes else None,
                    {"Returning Series": "még fut", "Ended": "befejeződött", "Canceled": "elkaszálták",
                     "In Production": "gyártás alatt", "Planned": "tervezett"}.get(movie.series_status or "",
                                                                                movie.series_status)]
            st.write("**Sorozat:** " + " · ".join(b for b in bits if b))
        if movie.directors:
            st.write(("**Alkotó:** " if movie.is_tv else "**Rendező:** ") + ", ".join(p.name for p in movie.directors))
        if movie.cast:
            st.write("**Szereplők:** " + ", ".join(p.name for p in movie.cast[:8]))
        people = (movie.directors + movie.cast)[:7]
        if people:
            st.caption("Munkáik a " + ("Sorozatkeresőben:" if movie.is_tv else "Filmkeresőben:"))
            cols = st.columns(4)
            for i, person in enumerate(people):
                if cols[i % 4].button(person.name, key=f"person_{movie_id}_{person.id}", width="stretch"):
                    from components.person_picker import open_person_search

                    open_person_search(person.name, "tv" if movie.is_tv else "movie")
                    st.rerun()
        if movie.keywords:
            st.caption("TMDB-kulcsszavak: " + ", ".join(movie.keyword_names[:15]))
        if movie.original_language:
            st.caption(f"Eredeti nyelv: {movie.original_language} · TMDB-azonosító: "
                       f"{'tv/' if movie.is_tv else ''}{movie.tmdb_id}")
        user_id = current_user_id()
        if user_id:
            rating = c.ratings.get_rating(user_id, movie_id)
            if rating:
                st.success(f"A te értékelésed: {rating.score:g}/10" + (f" – „{rating.review}”" if rating.review else ""))
    if current_user_id():
        action_buttons(movie, key=f"det_{movie_id}", exclude=("details",))


@st.dialog("Részek és haladás", width="large")
def episodes_dialog(series_id: int) -> None:
    from components.episodes import render_episode_tracker

    movie = get_container().movies.get_movie(series_id)
    if movie is not None:
        st.markdown(f"<div class='detail-title'>{esc(movie.title)}</div>"
                    f"<div class='detail-meta'>{esc(meta_line(movie, 3))}</div>", unsafe_allow_html=True)
    render_episode_tracker(series_id, key=f"epdlg_{series_id}")


def render_pending_dialog() -> None:
    pending = st.session_state.pop("pending_dialog", None)
    if not pending:
        return
    kind, movie_id = pending
    if kind.startswith("book_"):
        from components.book_card import render_book_dialog

        render_book_dialog(kind, movie_id)
        return
    if kind == "rate":
        rating_dialog(movie_id)
    elif kind == "details":
        details_dialog(movie_id)
    elif kind == "episodes":
        episodes_dialog(movie_id)
