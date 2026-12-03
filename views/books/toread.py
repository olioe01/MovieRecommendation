"""Olvasandó lista, „Érdekel” jelölések és elutasított könyvek."""
import streamlit as st

from ai.recommender import RecommendationRequest
from components.book_card import render_book_grid
from components.state import get_container, require_user
from core.constants import BookList

c = get_container()
user = require_user()
st.title("Olvasandó könyvek")

statuses = c.books.all_statuses(user.id)
to_read = c.books.list_books(user.id, BookList.TO_READ)
interested = [b for b in c.books.list_books(user.id, BookList.INTERESTED) if b.id not in {x.id for x in to_read}]
tab_list, tab_interest, tab_dismissed = st.tabs([f"Olvasandó ({len(to_read)})", f"Érdekel ({len(interested)})",
                                                 "Nem érdekel"])


def ranked(books):
    """Becsült illeszkedés szerint (a könyves ízlésed alapján)."""
    if not books or not c.book_recs.catalog_size():
        return books, None
    recs = c.book_recs.recommend(user.id, RecommendationRequest(limit=2000, diversify=False, context="toread"))
    rank = {r.movie_id: r.score for r in recs}
    books = sorted(books, key=lambda b: -rank.get(b.id, -1))
    return books, [rank.get(b.id) for b in books]


with tab_list:
    if not to_read:
        st.info("Az olvasandó listád üres. Az ajánlásoknál az „Olvasandó” gombbal adhatsz hozzá könyvet.")
    else:
        order = st.radio("Rendezés", ["Hozzáadás ideje", "Becsült illeszkedés"], horizontal=True, key="btr_order")
        books, scores = ranked(to_read) if order == "Becsült illeszkedés" else (to_read, None)
        st.caption(f"{len(books)} könyv. Ha elkezdted, jelöld „Olvasom”-ként; ha elolvastad, értékeld – "
                   "automatikusan lekerül a listáról.")
        render_book_grid(books, key="btr", per_row=6, scores=scores, statuses=statuses)

with tab_interest:
    if not interested:
        st.info("Még nem jelöltél könyvet „Érdekel”-ként. Az Ismerkedés oldalon gyorsan megteheted.")
    else:
        books, scores = ranked(interested)
        st.caption("Ezeket érdekesnek jelölted. Az ajánló ezekből is tanul; ami nagyon tetszik, tedd az "
                   "olvasandók közé.")
        render_book_grid(books, key="bint", per_row=6, scores=scores, statuses=statuses)

with tab_dismissed:
    dismissed = c.books.list_books(user.id, BookList.DISMISSED)
    if not dismissed:
        st.info("Nincs elutasított könyv.")
    else:
        st.caption("Ezeket nem ajánljuk újra. A visszavonás után ismét ajánlhatók.")
        for book in dismissed[:200]:
            col1, col2 = st.columns([5, 1])
            col1.write(f"{book.title} – {book.author_text}")
            if col2.button("Visszavonás", key=f"bundismiss_{book.id}"):
                c.books.remove_from_list(user.id, book.id, BookList.DISMISSED)
                st.rerun()
