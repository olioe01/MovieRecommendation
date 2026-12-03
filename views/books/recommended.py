import streamlit as st

from ai.recommender import RecommendationRequest
from components.book_card import render_book_recommendation
from components.state import get_container, require_books, require_user

c = get_container()
user = require_user()
require_books()

st.title("Neked ajánlott könyvek")
profile = c.book_recs.profile(user.id)
model, model_type = c.book_recs.active_model(user.id)
model_label = {"baseline": "alapmodell (embedding-hasonlóság + affinitások)", "random_forest": "Random Forest",
               "blend": "Random Forest + alapmodell"}[model_type]
st.caption(f"{profile.n_ratings} könyvértékelés, {len(profile.interested | profile.watchlist)} érdeklődés-jelölés "
           f"alapján · személyre szabottság: {profile.confidence:.0%} · modell: {model_label}")
if profile.n_ratings == 0 and not (profile.interested or profile.watchlist):
    st.warning("Még nincs könyves jelölésed, ezért az ajánlás főleg a közösségi népszerűségen alapul. Az "
               "Ismerkedés oldalon pár perc alatt megtaníthatod, mi érdekel.")

genres = c.books.genre_map()
with st.expander("Szűrők"):
    col1, col2, col3 = st.columns(3)
    genre_ids = col1.multiselect("Műfaj (legalább egy)", list(genres), format_func=genres.get, key="br_genres")
    exclude_genres = col1.multiselect("Kizárt műfajok", list(genres), format_func=genres.get, key="br_excl")
    years = col2.slider("Első megjelenés éve", 1800, 2030, (1800, 2030), key="br_years")
    min_vote = col2.slider("Minimális olvasói értékelés (10-es skála)", 0.0, 9.0, 0.0, 0.5, key="br_vote")
    max_pages = col3.slider("Legfeljebb ennyi oldal", 100, 1200, 1200, 50, key="br_pages")
    diversity = col3.slider("Változatosság", 0.0, 0.8, 0.3, 0.1, key="br_div",
                            help="Nagyobb érték: kevésbé hasonló könyvek egymás mellett (MMR)")
    count = col3.select_slider("Találatok száma", [10, 20, 30, 50], value=20, key="br_count")
    include_toread = col1.checkbox("Az olvasandó listám elemei is szerepelhetnek", value=True, key="br_toread")
    hungarian = col2.checkbox("Csak magyarul is megjelent könyvek", value=False, key="br_hu",
                              help="Az Open Library kiadási adatai szerint (nem teljes körű)")

request = RecommendationRequest(
    limit=count * (3 if hungarian else 1), genre_ids=tuple(genre_ids), exclude_genre_ids=tuple(exclude_genres),
    year_from=years[0] if years[0] > 1800 else None, year_to=years[1] if years[1] < 2030 else None,
    min_vote_average=min_vote or None, max_runtime=max_pages if max_pages < 1200 else None,
    diversity=diversity, include_watchlist=include_toread, context="personal")
key = (user.id, c.books.user_signature(user.id), c.book_recs.catalog_size(), repr(request), hungarian)
cached = st.session_state.get("_book_rec_cache")
if not cached or cached[0] != key:
    with st.spinner("Rangsorolás…"):
        recs = c.book_recs.recommend(user.id, request)
    st.session_state["_book_rec_cache"] = (key, recs)
else:
    recs = cached[1]

books = {b.id: b for b in c.books.get_books([r.movie_id for r in recs])}
if hungarian:
    recs = [r for r in recs if r.movie_id in books and books[r.movie_id].has_hungarian][:count]
if not recs:
    st.info("Nincs a szűrőknek megfelelő, még nem olvasott könyv. Lazíts a szűrőkön, vagy tölts le további "
            "könyveket a Beállításokban.")
statuses = c.books.all_statuses(user.id)
for i, rec in enumerate(recs):
    if rec.movie_id in books:
        render_book_recommendation(books[rec.movie_id], rec, key=f"brec_{i}_{rec.movie_id}",
                                   statuses=statuses.get(rec.movie_id))
