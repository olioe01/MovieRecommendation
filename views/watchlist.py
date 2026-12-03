import streamlit as st

from components import nav
from components.movie_card import render_grid
from components.state import get_container, require_user
from core.constants import ListType

c = get_container()
user = require_user()
media = nav.current_media()
noun = "film" if media == "movie" else "sorozat"
st.title("Megnézendő " + ("filmek" if media == "movie" else "sorozatok"))
movies = c.users.list_movies(user.id, ListType.WATCHLIST, media)
if not movies:
    st.info(f"A megnézendő listád üres. Az ajánlásoknál a „🔖 Megnézendő” gombbal adhatsz hozzá {noun}ot."
            if media == "tv" else "A megnézendő listád üres. Az ajánlásoknál a „🔖 Megnézendő” gombbal adhatsz "
            "hozzá filmet.")
else:
    order = st.radio("Rendezés", ["Hozzáadás ideje", "Becsült illeszkedés"], horizontal=True, key=f"wl_order_{media}")
    scores = None
    if order == "Becsült illeszkedés" and c.recommendations.catalog_size():
        from ai.recommender import RecommendationRequest

        recs = c.recommendations.recommend(user.id, RecommendationRequest(
            limit=500, diversify=False, media_type=media, profile_source=media), log=False)
        rank = {r.movie_id: r.score for r in recs}
        movies = sorted(movies, key=lambda m: -rank.get(m.id, -1))
        scores = [rank.get(m.id) for m in movies]
    st.caption(f"{len(movies)} {noun}. Ha megnézted, jelöld „Megnéztem”-ként vagy értékeld – automatikusan lekerül a listáról.")
    render_grid(movies, key=f"watchlist_{media}", per_row=6, scores=scores, statuses=c.users.all_statuses(user.id))

dismissed = c.users.list_movies(user.id, ListType.DISMISSED, media)
if dismissed:
    with st.expander(f"Elutasított ajánlások ({len(dismissed)})"):
        st.caption("Ezeket nem ajánljuk újra. A visszavonás után ismét ajánlhatók.")
        for movie in dismissed[:100]:
            col1, col2 = st.columns([5, 1])
            col1.write(f"{movie.title} ({movie.release_year or '?'})")
            if col2.button("Visszavonás", key=f"undismiss_{movie.id}"):
                c.users.remove_from_list(user.id, movie.id, ListType.DISMISSED)
                st.rerun()
