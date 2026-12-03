import streamlit as st

from components import nav
from components.book_card import book_meta, book_rating_form, cover
from components.movie_card import esc
from components.state import get_container, require_user
from services.openlibrary import OpenLibraryError

c = get_container()
user = require_user()

st.title("Könyvértékelés")
st.caption("Keresd meg az olvasott könyvet, és értékeld. Ha sok könyvet szeretnél gyorsan jelölni, használd az "
           "Ismerkedés oldalt.")
nav.link("book_discover", "Ismerkedés – gyors jelölés")

query = st.text_input("Cím vagy szerző", placeholder="Kezdd el gépelni a könyv címét vagy a szerzőt…", key="brate_q")
if query:
    results = c.books.search(query=query, limit=20)
    if not results and st.button("Keresés az Open Libraryben", icon=":material/public:"):
        with st.spinner("Keresés…"):
            try:
                results = c.books.search_online(query)
            except (OpenLibraryError, ValueError) as exc:
                st.error(f"Az Open Library most nem érhető el: {exc}")
    if results:
        labels = {b.id: f"{b.title} – {b.author_text} ({b.first_publish_year or '?'})"
                  + (f" – {b.original_title}" if b.original_title and b.original_title != b.title else "")
                  for b in results}
        book_id = st.selectbox("Találatok", list(labels), format_func=labels.get, key="brate_pick")
        book = next(b for b in results if b.id == book_id)
        left, right = st.columns([1, 3])
        left.markdown(f"<div class='poster-card'><img src='{esc(cover(book))}'/></div>", unsafe_allow_html=True)
        with right:
            st.markdown(f"<div class='detail-title'>{esc(book.title)}</div>"
                        f"<div class='detail-meta'>{esc(book_meta(book, 4))}</div>", unsafe_allow_html=True)
            book_rating_form(book.id, key=f"page_{book.id}")
    else:
        st.info("Nincs találat a helyi könyvtárban.")
