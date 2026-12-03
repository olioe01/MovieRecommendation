import pandas as pd
import streamlit as st

from components import nav
from components.episodes import render_series_list
from components.movie_card import render_grid
from components.state import get_container, require_user
from core.constants import ASPECT_LABELS, ListType

c = get_container()
user = require_user()
media = nav.current_media()
noun = "film" if media == "movie" else "sorozat"
st.title("Megnézett " + ("filmek" if media == "movie" else "sorozatok"))

ratings = c.ratings.user_ratings(user.id, media)
rated_ids = {r.movie_id for r in ratings}
watched_unrated = [m for m in c.users.list_movies(user.id, ListType.WATCHED, media) if m.id not in rated_ids]
tab_names = [f"Értékelt ({len(ratings)})", f"Értékelés nélkül ({len(watched_unrated)})"]
if media == "tv":
    series_progress = c.series.user_progress(user.id)
    in_progress = sum(1 for p in series_progress if not p.finished)
    tab_names.append(f"Hol tartok ({in_progress} folyamatban)")
tabs = st.tabs(tab_names)

with tabs[0]:
    if not ratings:
        st.info(f"Még nem értékeltél {noun}ot." if media == "tv" else "Még nem értékeltél filmet.")
    else:
        rows = [{
            "Poszter": r.movie.poster_url("w92"), "Cím": r.movie.title, "Év": r.movie.release_year,
            "Értékelésed": r.score, "Közösségi": r.movie.vote_average,
            "Műfajok": ", ".join(r.movie.genre_names),
            "Részletes": ", ".join(f"{ASPECT_LABELS[k]}: {v}" for k, v in (r.aspects or {}).items()
                                   if k in ASPECT_LABELS),
            "Vélemény": r.review or "", "Dátum": r.updated_at, "id": r.movie_id,
        } for r in sorted(ratings, key=lambda r: r.updated_at, reverse=True)]
        df = pd.DataFrame(rows)
        query = st.text_input("Szűrés címre", key=f"watched_filter_{media}")
        if query:
            df = df[df["Cím"].str.contains(query, case=False, na=False)]
        event = st.dataframe(
            df.drop(columns=["id"]), hide_index=True, on_select="rerun", selection_mode="single-row",
            key=f"watched_table_{media}",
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
with tabs[1]:
    if watched_unrated:
        st.caption("Ezeket megnézettnek jelölted, de még nem értékelted. Egy pontszám is sokat segít az ajánlónak.")
        render_grid(watched_unrated, key=f"watched_unrated_{media}", per_row=6, exclude_actions=("watched",))
    else:
        st.info(f"Nincs értékelés nélküli megnézett {noun}.")

if media == "tv":
    with tabs[2]:
        st.markdown("A sorozatok haladását a **Sorozataim** oldalon rögzítheted: +1 rész, több rész egyszerre, "
                    "évad végéig, vagy egy kattintás a részek rácsán.")
        nav.link("tv_series", "Sorozataim megnyitása")
        render_series_list("wat")
