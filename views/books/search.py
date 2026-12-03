import streamlit as st

from components.book_card import render_book_grid, render_book_recommendation
from components.state import get_container, require_user
from services.openlibrary import OpenLibraryError

c = get_container()
user = require_user()

st.title("Könyvkereső")

similar = st.session_state.get("similar_book")
if similar:
    seed = c.books.get_book(similar)
    if seed is not None:
        head, close = st.columns([5, 1])
        head.subheader(f"Hasonló könyvek: {seed.title}")
        if close.button("Bezárás", width="stretch"):
            st.session_state.pop("similar_book", None)
            st.rerun()
        if seed.embedding is None:
            c.books.generate_missing_embeddings()
        recs = c.book_recs.similar(similar, user.id, limit=10)
        books = {b.id: b for b in c.books.get_books([r.movie_id for r in recs])}
        st.caption("Rangsor: 75% szemantikai hasonlóság a kiválasztott könyvhöz + 25% a könyves ízlésed.")
        for i, rec in enumerate(recs):
            if rec.movie_id in books:
                render_book_recommendation(books[rec.movie_id], rec, key=f"bsim_{i}_{rec.movie_id}")
        st.divider()

genres = c.books.genre_map()
with st.form("book_search_form", border=False):
    col1, col2 = st.columns([3, 1])
    query = col1.text_input("Cím vagy szerző", placeholder="pl. Dűne, Tolkien, Szabó Magda, Az ajtó…")
    order = col2.selectbox("Rendezés", ["readers", "rating", "year", "title"],
                           format_func={"readers": "Népszerűség", "rating": "Olvasói értékelés",
                                        "year": "Év (újabb elöl)", "title": "Cím"}.get)
    f1, f2, f3 = st.columns(3)
    genre_ids = f1.multiselect("Műfaj", list(genres), format_func=genres.get)
    years = f2.slider("Első megjelenés", 1800, 2030, (1800, 2030))
    hungarian = f3.checkbox("Csak magyarul is megjelent")
    b1, b2 = st.columns(2)
    local = b1.form_submit_button("Keresés a könyvtárban", icon=":material/search:", type="primary", width="stretch")
    online = b2.form_submit_button("Keresés az Open Libraryben is", icon=":material/public:", width="stretch",
                                   help="A találatok bekerülnek a helyi könyvtárba (kulcs nem kell).")

if online and query.strip():
    with st.spinner("Keresés az Open Libraryben…"):
        try:
            found = c.books.search_online(query)
            st.success(f"{len(found)} találat az Open Libraryben – elmentve a könyvtárba.")
        except (OpenLibraryError, ValueError) as exc:
            st.error(f"Az Open Library most nem érhető el: {exc}")

results = c.books.search(query=query, genre_ids=genre_ids, year_from=years[0] if years[0] > 1800 else None,
                         year_to=years[1] if years[1] < 2030 else None, hungarian_only=hungarian, order=order, limit=60)
st.caption(f"{len(results)} találat (legfeljebb 60)")
if results:
    render_book_grid(results, key="bsearch", per_row=6, statuses=c.books.all_statuses(user.id))
elif query:
    st.info("Nincs találat a helyi könyvtárban. Próbáld az Open Library-keresést! (Magyar címre ott ritkábban "
            "van találat – az eredeti cím vagy a szerző neve biztosabb.)")
