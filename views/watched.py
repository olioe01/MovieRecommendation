import pandas as pd
import streamlit as st

from components.episodes import render_series_list
from components.movie_card import render_grid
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
    st.markdown("A sorozatok haladását a **Sorozataim** oldalon rögzítheted: +1 rész, több rész egyszerre, "
                "évad végéig, vagy egy kattintás a részek rácsán.")
    st.page_link("views/series.py", label="Sorozataim megnyitása", icon=":material/live_tv:")
    render_series_list("wat")
