"""Könyvek főoldala: a könyves értékelésekből és érdeklődésből tanuló ajánlássorok."""
import streamlit as st

from components import nav
from components.book_card import render_book_row
from components.state import get_container, require_books, require_user
from core.constants import BookList

c = get_container()
user = require_user()
require_books()

ov = c.books.overview(user.id)
mean = f"{ov['mean']:.1f}" if ov["mean"] is not None else "–"
st.markdown(f"<div class='hero'><h1>Könyvek</h1>"
            f"<p>{ov['rated']} értékelt · átlagod {mean} · {ov['reading']} olvasás alatt · {ov['to_read']} olvasandó · "
            f"{ov['interested']} érdekel · csak a könyves jelzéseidből tanul</p></div>", unsafe_allow_html=True)

signals = ov["rated"] + ov["interested"] + ov["to_read"] + ov["favorites"]
if signals < 15:
    with st.container(border=True):
        st.markdown("**Ismerkedjünk!** Nem baj, ha eddig keveset olvastál: az **Ismerkedés** oldalon egyenként "
                    "jelöld, melyik könyv **érdekel** és melyik nem (és értékeld, amit már olvastál). Már 10–20 "
                    "jelölésből személyre szabott ajánlás lesz – így fedezhetsz fel sok új könyvet.")
        nav.link("book_discover", "Ismerkedés indítása")

profile_sig = (user.id, c.books.user_signature(user.id), c.book_recs.catalog_size())
cache = st.session_state.get("_book_home")
if not cache or cache[0] != profile_sig or st.button("Ajánlások frissítése", icon=":material/refresh:"):
    with st.spinner("Ajánlások összeállítása…"):
        sections = c.book_recs.home_sections(user.id)
    st.session_state["_book_home"] = (profile_sig, sections)
else:
    sections = cache[1]

statuses = c.books.all_statuses(user.id)
reading = c.books.list_books(user.id, BookList.READING)
render_book_row("Most olvasod", reading, key="bh_reading", statuses=statuses)
for index, (title, recs) in enumerate(sections):
    books = c.books.get_books([r.movie_id for r in recs])
    scores = {r.movie_id: r.score for r in recs}
    render_book_row(title, books, key=f"bh{index}", scores=[scores.get(b.id) for b in books], statuses=statuses)
render_book_row("Olvasandó listád", c.books.list_books(user.id, BookList.TO_READ)[:15], key="bh_toread",
                statuses=statuses)
st.caption("A borítókon látható szám a személyre szabott ajánlási pontszám (0–100), nem valószínűség. "
           "A ★ az Open Library olvasóinak értékelése 10-es skálán.")
