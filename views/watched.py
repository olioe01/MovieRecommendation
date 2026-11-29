import pandas as pd
import streamlit as st

from components.episodes import render_episode_tracker
from components.movie_card import PLACEHOLDER, esc, meta_line, render_grid
from components.state import get_container, require_user
from core.constants import ASPECT_LABELS, ListType

c = get_container()
user = require_user()
st.title("Megnézett")

ratings = c.ratings.user_ratings(user.id)
watched_unrated = [m for m in c.users.list_movies(user.id, ListType.WATCHED) if m.id not in {r.movie_id for r in ratings}]
series_progress = c.series.user_progress(user.id)
in_progress = sum(1 for p in series_progress if not p.finished)

tab_rated, tab_unrated, tab_series = st.tabs([
    f"Értékelt ({len(ratings)})", f"Értékelés nélkül ({len(watched_unrated)})",
    f"Sorozatok – hol tartok ({in_progress} folyamatban)"])
with tab_rated:
    if not ratings:
        st.info("Még nem értékeltél semmit.")
    else:
        rows = [{
            "Poszter": r.movie.poster_url("w92"), "Cím": r.movie.title,
            "Típus": "Sorozat" if r.movie.is_tv else "Film", "Év": r.movie.release_year,
            "Értékelésed": r.score, "Közösségi": r.movie.vote_average,
            "Műfajok": ", ".join(r.movie.genre_names),
            "Részletes": ", ".join(f"{ASPECT_LABELS[k]}: {v}" for k, v in (r.aspects or {}).items()),
            "Vélemény": r.review or "", "Dátum": r.updated_at, "id": r.movie_id,
        } for r in sorted(ratings, key=lambda r: r.updated_at, reverse=True)]
        df = pd.DataFrame(rows)
        f_query, f_kind = st.columns([3, 1])
        query = f_query.text_input("Szűrés címre", key="watched_filter")
        kind = f_kind.segmented_control("Típus", ["Film", "Sorozat"], selection_mode="multi",
                                        default=["Film", "Sorozat"], key="watched_kind")
        if query:
            df = df[df["Cím"].str.contains(query, case=False, na=False)]
        if kind:
            df = df[df["Típus"].isin(kind)]
        event = st.dataframe(
            df.drop(columns=["id"]), hide_index=True, on_select="rerun", selection_mode="single-row",
            column_config={
                "Poszter": st.column_config.ImageColumn(width="small"),
                "Értékelésed": st.column_config.ProgressColumn(min_value=0, max_value=10, format="%.0f"),
                "Közösségi": st.column_config.NumberColumn(format="★ %.1f"),
                "Dátum": st.column_config.DatetimeColumn(format="YYYY.MM.DD HH:mm"),
            }, height=520)
        selected = event.selection.rows if event and event.selection else []
        if selected:
            movie_id = int(df.iloc[selected[0]]["id"])
            st.button("Kiválasztott értékelés szerkesztése", icon=":material/edit:", type="primary",
                      on_click=lambda: st.session_state.update(pending_dialog=("rate", movie_id)))
        else:
            st.caption("Válassz ki egy sort az értékelés szerkesztéséhez vagy törléséhez.")
        st.download_button("Értékelések letöltése (CSV)", c.exports.export_ratings_csv(user.id),
                           file_name=f"ertekelesek_{user.name}.csv", mime="text/csv")
with tab_unrated:
    if watched_unrated:
        st.caption("Ezeket megnézettnek jelölted, de még nem értékelted. Egy pontszám is sokat segít az ajánlónak.")
        render_grid(watched_unrated, key="watched_unrated", per_row=6, exclude_actions=("watched",))
    else:
        st.info("Nincs értékelés nélküli megnézett film vagy sorozat.")

with tab_series:
    st.caption("Pipáld, melyik részig jutottál – évadonként vagy részenként. Részt nem lehet értékelni, csak a "
               "teljes sorozatot; a megnézett részek aránya viszont az ajánlót is tanítja.")
    with st.expander("Új sorozat követése", icon=":material/add:", expanded=not series_progress):
        q = st.text_input("Sorozat címe", key="track_query", placeholder="pl. Trónok harca, Breaking Bad…")
        if q:
            found = c.movies.search(query=q, limit=15, media_type="tv")
            if not found and c.online and st.button("Keresés a TMDB-n", key="track_online"):
                with st.spinner("Keresés…"):
                    found = [m for m in c.movies.search_online(q, media="tv") if m.is_tv]
                    c.embeddings.generate_missing(limit=30)
            if found:
                labels = {m.id: f"{m.title} ({meta_line(m, 1)})" for m in found}
                pick = st.selectbox("Találatok", list(labels), format_func=labels.get, key="track_pick")
                if st.button("Megnyitás", icon=":material/checklist:", type="primary", key="track_open"):
                    st.session_state["track_series"] = pick
            else:
                st.info("Nincs ilyen sorozat a helyi adatbázisban." + (" Próbáld a TMDB-keresést!" if c.online else ""))

    selected = st.session_state.get("track_series")
    listed = {p.series.id for p in series_progress}
    if selected and selected not in listed:  # most kezdett (még pipa nélküli) sorozat
        movie = c.movies.get_movie(selected)
        if movie is not None:
            with st.container(border=True):
                st.subheader(movie.title)
                render_episode_tracker(selected, key=f"track_{selected}")
    for p in series_progress:
        s_movie = p.series
        with st.container(border=True):
            img, info, act = st.columns([1, 6, 2], vertical_alignment="center")
            img.markdown(f"<div class='poster-card'><img src='{esc(s_movie.poster_url('w154') or PLACEHOLDER)}'/>"
                         "</div>", unsafe_allow_html=True)
            with info:
                status = "✓ Végignézve" if p.finished else (
                    f"Következő: S{p.next_episode[0]} E{p.next_episode[1]}" if p.next_episode else "")
                st.markdown(f"**{esc(s_movie.title)}** <span style='color:#a3a3a3'>· {esc(meta_line(s_movie, 1))}"
                            f"</span><br>{status}", unsafe_allow_html=True)
                st.progress(p.fraction, text=f"{p.watched}/{p.aired} rész ({p.fraction:.0%})")
            is_open = selected == s_movie.id
            if act.button("Bezárás" if is_open else "Részek", key=f"track_{s_movie.id}",
                          icon=":material/expand_less:" if is_open else ":material/checklist:", width="stretch",
                          type="primary" if is_open else "secondary"):
                st.session_state["track_series"] = None if is_open else s_movie.id
                st.rerun()
            if is_open:
                render_episode_tracker(s_movie.id, key=f"track_{s_movie.id}")
