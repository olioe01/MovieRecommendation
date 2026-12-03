"""Közös főoldal: a három rész (filmek, sorozatok, könyvek) legjobb ajánlásai egy helyen.
Mindhárom sor csak a saját típusa értékeléseiből tanul."""
import streamlit as st

from ai.recommender import RecommendationRequest
from components import nav
from components.book_card import render_book_row
from components.movie_card import esc, render_row
from components.state import get_container, require_user, user_cache_signature
from core.constants import BookList
from core.media import BOOK, LABELS, MOVIE, TV

c = get_container()
user = require_user()

st.markdown(f"<div class='hero'><h1>Szia, {esc(user.name)}!</h1>"
            "<p>Filmek, sorozatok és könyvek – mindhárom a saját értékeléseidből tanul, egymástól függetlenül. "
            "A bal oldali menüben nyisd le a részt, ami most érdekel.</p></div>", unsafe_allow_html=True)

movie_ov, tv_ov = c.stats.overview(user.id, MOVIE), c.stats.overview(user.id, TV)
book_ov = c.books.overview(user.id)
cols = st.columns(3)
for col, media, line in (
        (cols[0], MOVIE, f"{movie_ov['rated']} értékelt · {movie_ov['watchlist']} megnézendő"),
        (cols[1], TV, f"{tv_ov['rated']} értékelt · {tv_ov['watchlist']} megnézendő"),
        (cols[2], BOOK, f"{book_ov['rated']} értékelt · {book_ov['reading']} olvasás alatt · "
                        f"{book_ov['to_read']} olvasandó")):
    with col.container(border=True):
        st.markdown(f"**{LABELS[media].section}**")
        st.caption(line)
        nav.link(f"{media}_home", f"{LABELS[media].section} főoldala")


@st.cache_data(show_spinner=False, max_entries=20)
def _screen_recs(user_id: int, media: str, signature) -> list[tuple[int, float]]:
    recs = get_container().recommendations.recommend(
        user_id, RecommendationRequest(limit=12, context="home", media_type=media, profile_source=media), log=False)
    return [(r.movie_id, r.score) for r in recs]


signature = user_cache_signature(user.id)
statuses = c.users.all_statuses(user.id)
if c.recommendations.catalog_size():
    for media, title in ((MOVIE, "Filmek neked"), (TV, "Sorozatok neked")):
        ranked = _screen_recs(user.id, media, (signature, media))
        movies = c.movies.get_movies([m for m, _ in ranked])
        scores = dict(ranked)
        render_row(title, movies, key=f"ov_{media}", scores=[scores.get(m.id) for m in movies], statuses=statuses)
    continuing = [p.series for p in c.series.user_progress(user.id) if not p.finished][:15]
    render_row("Folytasd a sorozataidat", continuing, key="ov_continue", statuses=statuses)
else:
    st.info("Még nincsenek filmek és sorozatok: a Beállítások → Filmadatbázis résznél tölthetsz le.")

if c.book_recs.catalog_size():
    book_sig = (c.books.user_signature(user.id), c.book_recs.catalog_size())
    cache = st.session_state.get("_ov_books")
    if not cache or cache[0] != (user.id, book_sig):
        recs = c.book_recs.recommend(user.id, RecommendationRequest(limit=12, context="home"))
        cache = ((user.id, book_sig), [(r.movie_id, r.score) for r in recs])
        st.session_state["_ov_books"] = cache
    books = c.books.get_books([b for b, _ in cache[1]])
    scores = dict(cache[1])
    book_statuses = c.books.all_statuses(user.id)
    render_book_row("Könyvek neked", books, key="ov_books", scores=[scores.get(b.id) for b in books],
                    statuses=book_statuses)
    reading = c.books.list_books(user.id, BookList.READING)
    render_book_row("Most olvasod", reading, key="ov_reading", statuses=book_statuses)
else:
    with st.container(border=True):
        st.markdown("**Könyvek** – még üres a könyvtár. A Könyvek főoldalán egy kattintással letöltheted a "
                    "legismertebb könyveket (API-kulcs nem kell).")
        nav.link("book_home", "Könyvek főoldala")
