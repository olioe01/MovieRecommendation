import streamlit as st

from ai.recommender import RecommendationRequest
from components.movie_card import render_recommendation
from components.person_picker import person_picker
from components.state import get_container, require_catalog, require_user, user_cache_signature

c = get_container()
user = require_user()
require_catalog()

st.title("Neked ajánlott")
profile = c.recommendations.profile(user.id)
model, model_type = c.recommendations.active_model(user.id)
model_label = {"baseline": "alapmodell (embedding-hasonlóság + affinitások)", "random_forest": "Random Forest",
               "blend": "Random Forest + alapmodell"}[model_type]
st.caption(f"{profile.n_ratings} értékelés alapján · személyre szabottság: {profile.confidence:.0%} · "
           f"modell: {model_label}")

genres = c.movies.genre_map()
with st.expander("Szűrők", expanded=bool(st.session_state.get("rec_person_q"))):
    person = person_picker("Színész vagy rendező (csak az ő filmjei, a te ízlésed szerint rangsorolva)",
                           key="rec_person_q")
    col1, col2, col3 = st.columns(3)
    genre_ids = col1.multiselect("Műfaj (legalább egy)", list(genres), format_func=genres.get)
    exclude_genres = col1.multiselect("Kizárt műfajok", list(genres), format_func=genres.get)
    years = col2.slider("Megjelenés éve", 1920, 2030, (1920, 2030))
    min_vote = col2.slider("Minimális közösségi értékelés", 0.0, 9.0, 0.0, 0.5)
    max_runtime = col3.slider("Maximális játékidő (perc)", 60, 240, 240, 10)
    diversity = col3.slider("Változatosság", 0.0, 0.8, 0.2, 0.1,
                            help="Nagyobb érték: kevésbé hasonló filmek egymás mellett (MMR)")
    count = col3.select_slider("Találatok száma", [10, 20, 30, 50], value=20)
    include_watchlist = col1.checkbox("Megnézendő filmek is szerepelhetnek", value=True)

request = RecommendationRequest(
    limit=count, genre_ids=tuple(genre_ids), exclude_genre_ids=tuple(exclude_genres),
    person_ids=(person[0],) if person else (),
    year_from=years[0] if years[0] > 1920 else None, year_to=years[1] if years[1] < 2030 else None,
    min_vote_average=min_vote or None, max_runtime=max_runtime if max_runtime < 240 else None,
    diversity=diversity, include_watchlist=include_watchlist, context="personal")

key = (user.id, user_cache_signature(user.id), repr(request))
cached = st.session_state.get("_rec_cache")
if not cached or cached[0] != key:
    with st.spinner("Rangsorolás…"):
        recs = c.recommendations.recommend(user.id, request)
    st.session_state["_rec_cache"] = (key, recs)
else:
    recs = cached[1]

if not recs:
    st.info("Nincs a szűrőknek megfelelő, még nem látott film.")
movies = {m.id: m for m in c.movies.get_movies([r.movie_id for r in recs])}
statuses = c.users.all_statuses(user.id)
for i, rec in enumerate(recs):
    if rec.movie_id in movies:
        render_recommendation(movies[rec.movie_id], rec, key=f"rec_{i}_{rec.movie_id}",
                              statuses=statuses.get(rec.movie_id))
