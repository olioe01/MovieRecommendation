import streamlit as st

from components.movie_card import render_grid
from components.state import get_container, require_user
from core.constants import ListType

c = get_container()
user = require_user()
st.title("Megnézendő filmek")
movies = c.users.list_movies(user.id, ListType.WATCHLIST)
if not movies:
    st.info("A megnézendő listád üres. Az ajánlásoknál a „🔖 Megnézendő” gombbal adhatsz hozzá filmet.")
else:
    order = st.radio("Rendezés", ["Hozzáadás ideje", "Becsült illeszkedés"], horizontal=True)
    scores = None
    if order == "Becsült illeszkedés" and c.recommendations.catalog_size():
        from ai.recommender import RecommendationRequest

        recs = c.recommendations.recommend(user.id, RecommendationRequest(limit=500, diversify=False), log=False)
        rank = {r.movie_id: r.score for r in recs}
        movies = sorted(movies, key=lambda m: -rank.get(m.id, -1))
        scores = [rank.get(m.id) for m in movies]
    st.caption(f"{len(movies)} film. Ha megnézted, jelöld „Megnéztem”-ként vagy értékeld – automatikusan lekerül a listáról.")
    render_grid(movies, key="watchlist", per_row=6, scores=scores, statuses=c.users.all_statuses(user.id))

dismissed = c.users.list_movies(user.id, ListType.DISMISSED)
if dismissed:
    with st.expander(f"Elutasított ajánlások ({len(dismissed)})"):
        st.caption("Ezeket nem ajánljuk újra. A visszavonás után ismét ajánlhatók.")
        for movie in dismissed[:100]:
            col1, col2 = st.columns([5, 1])
            col1.write(f"{movie.title} ({movie.release_year or '?'})")
            if col2.button("Visszavonás", key=f"undismiss_{movie.id}"):
                c.users.remove_from_list(user.id, movie.id, ListType.DISMISSED)
                st.rerun()
