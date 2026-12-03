"""Ismerkedés: gyors jelölés ismert könyvekre (érdekel / nem érdekel / olvastam + pontszám).

Annak is működik, aki eddig keveset olvasott: az „Érdekel” és a „Nem érdekel” is tanítja az ajánlót."""
import streamlit as st

from components.book_card import book_meta, cover
from components.movie_card import esc
from components.state import flash, get_container, require_books, require_user
from core.constants import BookList

c = get_container()
user = require_user()
require_books()

st.title("Ismerkedés a könyvekkel")
st.markdown("Jelöld gyorsan, mi **érdekelne** és mi nem – nem kell hozzá, hogy olvastad volna. Ha olvastad, "
            "add meg a pontszámot is. Minden jelölés tanítja a könyvajánlót (a filmes értékeléseid nem számítanak "
            "bele).")
ov = c.books.overview(user.id)
marked = ov["rated"] + ov["interested"] + ov["to_read"] + ov["dismissed"]
st.progress(min(marked / 30, 1.0), text=f"{marked} jelölés (10–30 ajánlott a jó kezdéshez)")

genres = c.books.genre_map()
prefs = c.books.genre_preferences(user.id)
with st.expander("Kedvelt és nem kedvelt műfajok (opcionális, de sokat segít)", expanded=not prefs and marked == 0,
                 icon=":material/tune:"):
    with st.form("book_genre_prefs", border=False):
        liked = st.multiselect("Ezek érdekelnek", list(genres), format_func=genres.get,
                               default=[g for g, v in prefs.items() if v > 0 and g in genres])
        disliked = st.multiselect("Ezek nem érdekelnek", list(genres), format_func=genres.get,
                                  default=[g for g, v in prefs.items() if v < 0 and g in genres])
        if st.form_submit_button("Műfajok mentése"):
            try:
                c.books.set_genre_preferences(user.id, liked, disliked)
                flash("Könyves műfajok mentve.")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))

NOT_READ, INTERESTED, NOT_INTERESTED, TO_READ, READ = ("Kihagyom", "Érdekel", "Nem érdekel", "Olvasandó",
                                                       "Olvastam")
OPTIONS = [NOT_READ, INTERESTED, NOT_INTERESTED, TO_READ, READ] + [f"{i}/10" for i in range(1, 11)]

col_size, col_genre = st.columns([1, 2])
batch_size = col_size.select_slider("Ennyi ebben a körben", [10, 15, 20, 30], value=15, key="bd_batch")
focus = col_genre.multiselect("Csak ezekből a műfajokból (üresen: mindenből)", list(genres), format_func=genres.get,
                              key="bd_focus")
seen = c.books.seen_ids(user.id)
skip = (seen | c.books.list_ids(user.id, BookList.NOT_READ) | c.books.list_ids(user.id, BookList.INTERESTED)
        | c.books.list_ids(user.id, BookList.DISMISSED) | c.books.list_ids(user.id, BookList.TO_READ))
batch_key = (user.id, batch_size, tuple(focus))
if st.session_state.get("_bd_key") != batch_key or st.button("Másikat kérek", icon=":material/shuffle:"):
    candidates = c.books.onboarding_candidates(batch_size, exclude=skip, genre_ids=focus)
    st.session_state["_bd_ids"] = [b.id for b in candidates]
    st.session_state["_bd_key"] = batch_key
books = [b for b in c.books.get_books(st.session_state.get("_bd_ids", [])) if b.id not in skip]

if not books:
    st.info("Nincs több ismert könyv ebben a válogatásban. Tölts le továbbiakat a Beállítások → Könyvadatbázis "
            "résznél, vagy keress rá kedvenceidre a Kereső oldalon.")
else:
    with st.form("book_discover_form"):
        per_row = 5
        choices: dict[int, str] = {}
        for start in range(0, len(books), per_row):
            cols = st.columns(per_row)
            for col, book in zip(cols, books[start:start + per_row]):
                with col:
                    st.markdown(f"<div class='poster-card'><img src='{esc(cover(book))}'/></div>"
                                f"<div class='card-title' title='{esc(book.title)}'>{esc(book.title)}</div>"
                                f"<div class='card-meta'>{esc(book_meta(book))}</div>", unsafe_allow_html=True)
                    choices[book.id] = st.select_slider("Jelölés", OPTIONS, value=NOT_READ, key=f"bd_{book.id}",
                                                        label_visibility="collapsed")
        st.caption("A csúszkán: Kihagyom → Érdekel → Nem érdekel → Olvasandó → Olvastam → 1–10 pont (ha olvastad).")
        if st.form_submit_button("Mentés és tovább", type="primary", width="stretch"):
            counts = {"rated": 0, "interested": 0, "dismissed": 0, "to_read": 0, "read": 0, "skipped": 0}
            for book_id, choice in choices.items():
                if choice == NOT_READ:
                    c.books.add_to_list(user.id, book_id, BookList.NOT_READ)
                    counts["skipped"] += 1
                elif choice == INTERESTED:
                    c.books.add_to_list(user.id, book_id, BookList.INTERESTED)
                    counts["interested"] += 1
                elif choice == NOT_INTERESTED:
                    c.books.add_to_list(user.id, book_id, BookList.DISMISSED)
                    counts["dismissed"] += 1
                elif choice == TO_READ:
                    c.books.add_to_list(user.id, book_id, BookList.TO_READ)
                    counts["to_read"] += 1
                elif choice == READ:
                    c.books.add_to_list(user.id, book_id, BookList.READ)
                    counts["read"] += 1
                else:
                    c.books.rate(user.id, book_id, int(choice.split("/")[0]), source="onboarding")
                    counts["rated"] += 1
            st.session_state.pop("_bd_key", None)
            flash(f"{counts['interested']} érdekel, {counts['to_read']} olvasandó, {counts['dismissed']} nem érdekel, "
                  f"{counts['rated']} értékelés, {counts['read']} olvasott rögzítve.", "📚")
            st.rerun()
