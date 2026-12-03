import streamlit as st

from components import nav
from components.movie_card import render_grid, render_recommendation
from components.person_picker import person_picker
from components.state import current_user_id, get_container, require_user
from services.tmdb_service import TMDBError

c = get_container()
user = require_user()

media = nav.current_media()
noun = "film" if media == "movie" else "sorozat"
st.title(f"{'Film' if media == 'movie' else 'Sorozat'}kereső")

similar_to = st.session_state.get("similar_to")
if similar_to and (similar_to < 0) != (media == "tv"):
    similar_to = None  # a másik rész „hasonlók” kérése: itt nem jelenítjük meg
if similar_to:
    seed = c.movies.get_movie(similar_to)
    if seed is not None:
        head, close = st.columns([5, 1])
        head.subheader(f"Hasonló {'sorozatok' if seed.is_tv else 'filmek'}: {seed.title}")
        if close.button("Bezárás", width="stretch"):
            st.session_state.pop("similar_to", None)
            st.rerun()
        if c.recommendations.catalog_size() == 0 or seed.embedding is None:
            st.warning(f"Ehhez a {'sorozathoz' if seed.is_tv else 'filmhez'} még nincs embedding – generáld le a Beállításokban.")
        else:
            recs = c.recommendations.similar_movies(similar_to, user.id, limit=10)
            movies = {m.id: m for m in c.movies.get_movies([r.movie_id for r in recs])}
            st.caption(f"Rangsor: 75% szemantikai hasonlóság a kiválasztott {'sorozathoz' if seed.is_tv else 'filmhez'} + 25% a tanult ízlésed.")
            for i, rec in enumerate(recs):
                if rec.movie_id in movies:
                    render_recommendation(movies[rec.movie_id], rec, key=f"sim_{i}_{rec.movie_id}")
        st.divider()

genres = c.movies.genre_map()
with st.container(border=True):
    person = person_picker("Színész, rendező vagy alkotó munkái (opcionális)")
    if person:
        st.caption(f"Csak azok a {noun}ok, amelyekben {person[1]} szerepel, vagy amelyeket rendezett / "
                   "alkotott. A többi szűrő is érvényes.")
kind = media
with st.form(f"search_form_{media}", border=False):
    col1, col2 = st.columns([3, 1])
    query = col1.text_input("Cím (magyar vagy eredeti)",
                            placeholder="pl. Eredet, Inception…" if media == "movie" else "pl. Trónok harca, Friends…")
    order = col2.selectbox("Rendezés", ["popularity", "vote_average", "vote_count", "year", "title"],
                           format_func={"popularity": "Népszerűség", "vote_average": "Közösségi értékelés",
                                        "vote_count": "Szavazatok száma", "year": "Év (újabb elöl)",
                                        "title": "Cím"}.get)
    f1, f2, f3 = st.columns(3)
    genre_ids = f1.multiselect("Műfaj", list(genres), format_func=genres.get)
    years = f2.slider("Év", 1920, 2030, (1920, 2030))
    min_vote = f3.slider("Min. közösségi értékelés", 0.0, 9.0, 0.0, 0.5)
    b1, b2 = st.columns([1, 1])
    local = b1.form_submit_button("Keresés a helyi adatbázisban", icon=":material/search:", type="primary", width="stretch")
    online = b2.form_submit_button("Keresés a TMDB-n is", icon=":material/public:", disabled=not c.online, width="stretch",
                                   help=None if c.online else "Ehhez TMDB API-kulcs szükséges")

if online and query.strip():
    with st.spinner("Keresés a TMDB-n, a találatok mentése…"):
        try:
            found = c.movies.search_online(query, media=kind)
            st.success(f"{len(found)} találat a TMDB-n – elmentve a helyi adatbázisba. "
                       "Az új filmek embeddingjét a Beállításokban (vagy automatikusan értékeléskor) generáld le.")
            c.embeddings.generate_missing(limit=50)
        except TMDBError as exc:
            st.error(f"TMDB-hiba: {exc}")

results = c.movies.search(query=query, genre_ids=genre_ids, year_from=years[0] if years[0] > 1920 else None,
                          year_to=years[1] if years[1] < 2030 else None, min_vote=min_vote or None,
                          order=order, limit=60, person_ids=(person[0],) if person else (),
                          media_type=kind)
st.caption(f"{len(results)} találat (legfeljebb 60)")
if results:
    render_grid(results, key="search", per_row=6, statuses=c.users.all_statuses(current_user_id()))
elif query or person:
    st.info("Nincs találat a helyi adatbázisban." + (" Próbáld a TMDB-keresést!" if c.online else ""))
