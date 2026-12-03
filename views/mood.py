import streamlit as st

from ai.facets import MOODS
from ai.recommender import RecommendationRequest
from components import nav
from components.movie_card import render_recommendation
from components.state import get_container, require_catalog, require_user

c = get_container()
user = require_user()
require_catalog()

media = nav.current_media()
labels = {"movie": ("film", "filmre"), "tv": ("sorozat", "sorozatra")}[media]
st.title(f"{'Film' if media == 'movie' else 'Sorozat'} hangulat szerint")
st.caption(f"Állítsd be, milyen {labels[1]} vágysz most. A csúszkák a tulajdonságok fontosságát jelentik (0 = nem számít). "
           "A hangulatot a rendszer a helyi embeddingmodellel és a TMDB műfaj-/kulcsszóadataival értelmezi, "
           "majd összeveti a megtanult ízléseddel.")

with st.form("mood_form"):
    cols = st.columns(4)
    weights = {}
    for i, mood in enumerate(MOODS):
        weights[mood.key] = cols[i % 4].slider(mood.label, 0, 10, 0, key=f"mood_{mood.key}") / 10
    query = st.text_area("Szabadszöveges kérés (opcionális)", height=80,
                         placeholder="Olyan romantikus thrillert szeretnék, amelynek összetett története van, kissé "
                                     "elvont, és a végén nagy fordulat történik.")
    col1, col2, col3 = st.columns(3)
    context_weight = col1.slider("Aktuális igény ↔ tanult ízlés", 0.0, 1.0, 0.6, 0.05,
                                 help="1 = csak a mostani hangulat számít, 0 = csak a megtanult ízlésed")
    max_runtime = col2.slider("Max. játékidő (perc)" if media == "movie" else "Max. játékidő (perc / rész)",
                              20 if media == "tv" else 60, 240, 240, 10)
    min_vote = col2.slider("Min. közösségi értékelés", 0.0, 9.0, 0.0, 0.5)
    years = col3.slider("Év", 1920, 2030, (1920, 2030))
    count = col3.select_slider("Találatok", [5, 10, 20, 30], value=10)
    submitted = st.form_submit_button("Ajánlás a hangulatomhoz", icon=":material/theater_comedy:", type="primary", width="stretch")

if submitted:
    active = {k: v for k, v in weights.items() if v > 0}
    if not active and not query.strip():
        st.warning("Állíts be legalább egy hangulatot, vagy írj szöveges kérést.")
    else:
        request = RecommendationRequest(
            limit=count, mood_weights=active, query=query.strip() or None, context_weight=context_weight,
            max_runtime=max_runtime if max_runtime < 240 else None, min_vote_average=min_vote or None,
            year_from=years[0] if years[0] > 1920 else None, year_to=years[1] if years[1] < 2030 else None,
            context="mood", media_type=media, profile_source=media)
        with st.spinner("Hangulat értelmezése és rangsorolás…"):
            recs = c.recommendations.recommend(user.id, request)
            intent = c.recommendations.interpret_query(query) if query.strip() else None
        st.session_state[f"_mood_results_{media}"] = (user.id, recs, intent)

stored = st.session_state.get(f"_mood_results_{media}")
if stored and stored[0] == user.id:
    _, recs, intent = stored
    if intent is not None:
        with st.container(border=True):
            st.markdown("**Így értelmeztem a kérésed (helyi szótár + embedding):**")
            for line in intent.describe_hu():
                st.markdown(f"- {line}")
            st.caption("A szöveg a helyi all-MiniLM-L6-v2 modellel kerül vektorrá alakításra; a felismert magyar "
                       "kifejezéseket angol kulcsszavakkal egészítjük ki, mert a modell angol nyelvű.")
    seen = c.users.seen_movie_ids(user.id)
    recs = [r for r in recs if r.movie_id not in seen]
    if not recs:
        st.info("Nincs a feltételeknek megfelelő találat.")
    movies = {m.id: m for m in c.movies.get_movies([r.movie_id for r in recs])}
    for i, rec in enumerate(recs):
        if rec.movie_id in movies:
            render_recommendation(movies[rec.movie_id], rec, key=f"mood_{i}_{rec.movie_id}")
    st.caption("A „becslés” jelölésű címkék a leírás szemantikai hasonlóságán alapulnak, nem ellenőrzött tények; "
               "a kék keretes címkéket TMDB-műfaj vagy -kulcsszó támasztja alá.")
