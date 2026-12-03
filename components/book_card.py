"""Könyves kártyák, sorok, ajánláskártya, gyorsműveletek és párbeszédablakok."""
from __future__ import annotations

from typing import Optional, Sequence

import streamlit as st

from components.movie_card import chips, esc, short_overview
from components.state import current_user_id, flash, get_container
from core.constants import BOOK_ASPECTS, BookList

COVER_PLACEHOLDER = ("data:image/svg+xml;utf8,"
                     "<svg xmlns='http://www.w3.org/2000/svg' width='342' height='513'>"
                     "<rect width='100%25' height='100%25' fill='%23262626'/>"
                     "<text x='50%25' y='50%25' fill='%23777' font-size='28' text-anchor='middle' "
                     "font-family='sans-serif'>Nincs borító</text></svg>")
STATUS_ICONS = {"favorite": "❤️", "rated": "⭐", "read": "✓", "reading": "📖", "to_read": "🔖",
                "interested": "👍", "dismissed": "🚫", "dnf": "⏸"}
NO_VALUE = "–"


def cover(book, size: str = "M") -> str:
    return book.cover_url(size) or COVER_PLACEHOLDER


def book_meta(book, genres: int = 1) -> str:
    bits = [book.author_text, str(book.first_publish_year) if book.first_publish_year else None,
            " · ".join(book.genre_names[:genres]) or None, f"{book.pages} oldal" if book.pages and genres > 1 else None]
    return " · ".join(b for b in bits if b)


# --- Műveletek ----------------------------------------------------------------
def _act(action: str, book_id: int, title: str) -> None:
    c = get_container()
    user_id = current_user_id()
    if not user_id:
        return
    try:
        if action == "rate":
            st.session_state["pending_dialog"] = ("book_rate", book_id)
        elif action == "details":
            st.session_state["pending_dialog"] = ("book_details", book_id)
        elif action == "progress":
            st.session_state["pending_dialog"] = ("book_progress", book_id)
        elif action == "read":
            c.books.add_to_list(user_id, book_id, BookList.READ)
            flash(f"Elolvasottnak jelölve: {title}. Értékeld, hogy pontosabb legyen az ajánlás!", "✓")
            st.session_state["pending_dialog"] = ("book_rate", book_id)
        elif action == "reading":
            c.books.start_reading(user_id, book_id)
            flash(f"Olvasás alatt: {title}. Az oldalszámot az Olvasmányaim oldalon frissítheted.", "📖")
        elif action == "interested":
            c.books.add_to_list(user_id, book_id, BookList.INTERESTED)
            flash(f"Rögzítve, hogy érdekel: {title}", "👍")
        elif action == "dismissed":
            c.books.add_to_list(user_id, book_id, BookList.DISMISSED)
            flash(f"Nem ajánljuk újra: {title}. (Enyhe jelzés, nem rossz értékelés.)", "🚫")
        elif action == "dnf":
            c.books.add_to_list(user_id, book_id, BookList.DNF)
            flash(f"Félbehagyottnak jelölve: {title}", "⏸")
        elif action == "to_read":
            added = c.books.toggle(user_id, book_id, BookList.TO_READ)
            flash(f"{'Hozzáadva az olvasandókhoz' if added else 'Kivéve az olvasandók közül'}: {title}", "🔖")
        elif action == "favorite":
            added = c.books.toggle(user_id, book_id, BookList.FAVORITE)
            flash(f"{'Kedvencekhez adva' if added else 'Kivéve a kedvencek közül'}: {title}", "❤️")
        elif action == "similar":
            st.session_state["similar_book"] = book_id
            st.session_state["navigate_to"] = "book_search"
        elif action == "undismiss":
            c.books.remove_from_list(user_id, book_id, BookList.DISMISSED)
            flash(f"Visszavonva: {title}", "↩️")
    except ValueError as exc:
        flash(str(exc), "⚠️")


ACTIONS = [
    ("interested", "Érdekel", ":material/thumb_up:"), ("to_read", "Olvasandó", ":material/bookmark_add:"),
    ("reading", "Olvasom", ":material/auto_stories:"), ("read", "Elolvastam", ":material/check:"),
    ("rate", "Értékelem", ":material/star:"), ("dismissed", "Nem érdekel", ":material/block:"),
    ("similar", "Hasonlók", ":material/search:"), ("favorite", "Kedvenc", ":material/favorite:"),
    ("dnf", "Félbehagytam", ":material/pause_circle:"), ("details", "Részletek", ":material/info:"),
]


def book_actions(book, key: str, compact: bool = False, exclude: Sequence[str] = ()) -> None:
    actions = [a for a in ACTIONS if a[0] not in exclude]
    if compact:
        for action, label, icon in actions:
            st.button(label, key=f"{key}_{action}", icon=icon, on_click=_act, args=(action, book.id, book.title),
                      width="stretch")
        return
    cols = st.columns(5)
    for i, (action, label, icon) in enumerate(actions):
        cols[i % 5].button(label, key=f"{key}_{action}", icon=icon, on_click=_act,
                           args=(action, book.id, book.title), width="stretch")


# --- Kártyák ------------------------------------------------------------------
def book_card_html(book, score: Optional[float] = None, statuses: set[str] | None = None) -> str:
    badge = (f"<div class='score-badge' title='Személyre szabott ajánlási pontszám (nem valószínűség)'>{score:.0f}"
             "</div>") if score is not None else ""
    status = ""
    if statuses:
        icons = "".join(STATUS_ICONS[s] for s in ("favorite", "rated", "reading", "to_read", "interested")
                        if s in statuses)
        if icons:
            status = f"<div class='status-badge'>{icons}</div>"
    hu = "<div class='kind-badge'>MAGYARUL IS</div>" if book.has_hungarian else ""
    vote = f" · ★ {book.rating_average:.1f}" if book.rating_average else ""
    return (f"<div class='poster-card'><img src='{esc(cover(book))}' alt='{esc(book.title)}' loading='lazy'/>"
            f"{badge}{status}{hu}</div>"
            f"<div class='card-title' title='{esc(book.title)}'>{esc(book.title)}</div>"
            f"<div class='card-meta'>{esc(book_meta(book))}{vote}</div>")


def render_book_card(book, key: str, score: Optional[float] = None, statuses: set[str] | None = None,
                     exclude_actions: Sequence[str] = ()) -> None:
    st.markdown(book_card_html(book, score, statuses), unsafe_allow_html=True)
    with st.popover("Műveletek", icon=":material/more_horiz:", width="stretch"):
        book_actions(book, key, compact=True, exclude=exclude_actions)


def render_book_row(title: str, books: Sequence, key: str, scores: Optional[Sequence] = None,
                    statuses: Optional[dict[int, set[str]]] = None) -> None:
    if not books:
        return
    st.markdown(f"<div class='row-title'>{esc(title)}</div>", unsafe_allow_html=True)
    with st.container(key=f"hrow_{key}"):
        cols = st.columns(len(books), wrap=False)
        for i, (col, book) in enumerate(zip(cols, books)):
            with col:
                render_book_card(book, f"{key}_{i}_{book.id}", scores[i] if scores else None,
                                 (statuses or {}).get(book.id))


def render_book_grid(books: Sequence, key: str, per_row: int = 6, scores: Optional[Sequence] = None,
                     statuses: Optional[dict[int, set[str]]] = None, exclude_actions: Sequence[str] = ()) -> None:
    for start in range(0, len(books), per_row):
        cols = st.columns(per_row)
        for j, book in enumerate(books[start:start + per_row]):
            with cols[j]:
                render_book_card(book, f"{key}_{start + j}_{book.id}", scores[start + j] if scores else None,
                                 (statuses or {}).get(book.id), exclude_actions)


def description_html(book, max_chars: int = 320) -> str:
    text = book.description or book.first_sentence
    if not text:
        return "<p class='score-note'>Ehhez a könyvhöz még nincs leírás (a háttérben töltődik).</p>"
    return f"<p style='margin-top:.6rem'>{esc(short_overview(text, max_chars))}</p>"


def render_book_recommendation(book, rec, key: str, statuses: set[str] | None = None) -> None:
    with st.container(border=True):
        left, right = st.columns([1, 4], gap="medium")
        left.markdown(f"<div class='poster-card'><img src='{esc(cover(book))}' alt='{esc(book.title)}'/></div>",
                      unsafe_allow_html=True)
        with right:
            original = (f" <span class='detail-meta'>({esc(book.original_title)})</span>"
                        if book.original_title and book.original_title != book.title else "")
            st.markdown(f"<div class='detail-title'>{esc(book.title)}{original}</div>"
                        f"<div class='detail-meta'>{esc(book_meta(book, 4))}</div>", unsafe_allow_html=True)
            c1, c2, c3 = st.columns(3)
            if rec is not None and getattr(rec, "score", None) is not None:
                c1.markdown(f"<div class='score-big'>{rec.score:.0f}<span style='font-size:.9rem'>/100</span></div>"
                            "<div class='score-note'>Ajánlási pontszám – relatív rangsor, nem valószínűség</div>",
                            unsafe_allow_html=True)
            if rec is not None and rec.predicted_rating is not None:
                c2.markdown(f"<div class='score-big'>{rec.predicted_rating:.1f}<span style='font-size:.9rem'>/10"
                            "</span></div><div class='score-note'>Becsült értékelésed (modellbecslés)</div>",
                            unsafe_allow_html=True)
            if book.rating_average:
                c3.markdown(f"<div class='score-big'>★ {book.rating_average:.1f}</div>"
                            f"<div class='score-note'>Open Library-olvasók ({book.rating_count or 0} értékelés, "
                            f"{book.readers or 0} olvasónapló)</div>", unsafe_allow_html=True)
            st.markdown(description_html(book), unsafe_allow_html=True)
            if rec is not None:
                tags = chips(rec.verified_tags, "chip chip-verified") + chips(
                    [f"{t} (becslés)" for t in rec.estimated_tags], "chip chip-estimated")
                if tags:
                    st.markdown(tags, unsafe_allow_html=True)
                reasons = "".join(f"<div class='reason'>• {esc(r)}</div>" for r in rec.reasons)
                warnings = "".join(f"<div class='warning-line'>⚠ {esc(w)}</div>" for w in rec.warnings)
                st.markdown(f"<div style='margin:.4rem 0'><b>Miért ajánljuk?</b>{reasons}{warnings}</div>",
                            unsafe_allow_html=True)
            if statuses:
                st.caption("Állapot: " + " ".join(STATUS_ICONS.get(s, "") for s in statuses))
            book_actions(book, key)


# --- Párbeszédablakok -------------------------------------------------------------
def book_rating_form(book_id: int, key: str) -> None:
    c = get_container()
    user_id = current_user_id()
    book = c.books.get_book(book_id)
    if book is None or user_id is None:
        st.error("A könyv vagy a profil nem található.")
        return
    existing = c.books.get_rating(user_id, book_id)
    statuses = c.books.statuses(user_id, book_id)
    with st.form(f"book_rating_{key}", border=False):
        score = st.slider("Összesített értékelés", 1, 10, value=int(round(existing.score)) if existing else 7,
                          help="1 = egyáltalán nem tetszett, 10 = kiemelkedő")
        old = existing.aspects if existing else {}
        aspects: dict[str, Optional[int]] = {}
        with st.expander("Részletes értékelés (opcionális)", expanded=bool(old)):
            st.caption("Csak azokat a szempontokat állítsd be, amelyek számítanak. A „–” azt jelenti: nem értékelem.")
            cols = st.columns(3)
            options = [NO_VALUE] + list(range(1, 11))
            for i, (aspect, label) in enumerate(BOOK_ASPECTS):
                value = cols[i % 3].select_slider(label, options=options, value=old.get(aspect, NO_VALUE),
                                                  key=f"basp_{key}_{aspect}")
                aspects[aspect] = None if value == NO_VALUE else int(value)
        review = st.text_area("Rövid vélemény (opcionális)", value=(existing.review or "") if existing else "",
                              max_chars=2000, height=90)
        favorite = st.checkbox("Kedvenc", value=BookList.FAVORITE.value in statuses)
        submitted = st.form_submit_button("Mentés", type="primary", width="stretch")
    if submitted:
        try:
            c.books.rate(user_id, book_id, score, aspects, review)
            if favorite and BookList.FAVORITE.value not in statuses:
                c.books.add_to_list(user_id, book_id, BookList.FAVORITE)
            elif not favorite and BookList.FAVORITE.value in statuses:
                c.books.remove_from_list(user_id, book_id, BookList.FAVORITE)
            flash(f"Értékelés mentve: {book.title} – {score}/10. A könyves ízlésprofilod frissült.", "⭐")
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))
    if existing and st.button("Értékelés törlése", key=f"bdel_{key}"):
        c.books.delete_rating(user_id, book_id)
        flash(f"Értékelés törölve: {book.title}", "🗑️")
        st.rerun()


def _header(book, size: str = "M") -> None:
    left, right = st.columns([1, 3])
    left.markdown(f"<div class='poster-card'><img src='{esc(cover(book, size))}'/></div>", unsafe_allow_html=True)
    right.markdown(f"<div class='detail-title'>{esc(book.title)}</div>"
                   f"<div class='detail-meta'>{esc(book_meta(book, 3))}</div>", unsafe_allow_html=True)


@st.dialog("Könyv értékelése", width="large")
def book_rating_dialog(book_id: int) -> None:
    book = get_container().books.get_book(book_id)
    if book is not None:
        _header(book, "S")
        book_rating_form(book_id, key=f"dlg_{book_id}")


@st.dialog("Olvasási haladás")
def book_progress_dialog(book_id: int) -> None:
    c = get_container()
    user_id = current_user_id()
    book = c.books.get_book(book_id)
    if book is None or user_id is None:
        return
    _header(book, "S")
    pages = {e.book_id: e.current_page for e in c.books.list_entries(user_id, BookList.READING)}
    current = pages.get(book_id) or 0
    page = st.number_input("Hányadik oldalnál tartasz?", 0, max(book.pages or 5000, current), current, 10)
    if book.pages:
        st.progress(min(page / book.pages, 1.0), text=f"{page}/{book.pages} oldal ({page / book.pages:.0%})")
    col1, col2, col3 = st.columns(3)
    if col1.button("Mentés", type="primary", width="stretch"):
        c.books.set_page(user_id, book_id, int(page))
        flash(f"Haladás mentve: {book.title} – {page}. oldal", "📖")
        st.rerun()
    if col2.button("Befejeztem", icon=":material/check:", width="stretch"):
        c.books.add_to_list(user_id, book_id, BookList.READ)
        st.session_state["pending_dialog"] = ("book_rate", book_id)
        st.rerun()
    if col3.button("Félbehagytam", icon=":material/pause_circle:", width="stretch"):
        c.books.add_to_list(user_id, book_id, BookList.DNF)
        flash(f"Félbehagyva: {book.title}", "⏸")
        st.rerun()


@st.dialog("Könyv részletei", width="large")
def book_details_dialog(book_id: int) -> None:
    c = get_container()
    book = c.books.get_book(book_id, fetch_details=True)
    if book is None:
        st.error("A könyv nem található.")
        return
    left, right = st.columns([1, 2])
    left.markdown(f"<div class='poster-card'><img src='{esc(cover(book, 'L'))}'/></div>", unsafe_allow_html=True)
    with right:
        st.markdown(f"<div class='detail-title'>{esc(book.title)}</div>"
                    f"<div class='detail-meta'>{esc(book.original_title or '')} · {esc(book_meta(book, 5))}</div>",
                    unsafe_allow_html=True)
        st.markdown(chips(book.genre_names), unsafe_allow_html=True)
        text = book.description or book.first_sentence
        if text:
            st.write(short_overview(text, 900))
            st.caption("A leírás az Open Libraryből származik (többnyire angolul).")
        bits = []
        if book.title_hu and book.title_hu != book.original_title:
            bits.append(f"**Magyar cím:** {book.title_hu}")
        if book.has_hungarian:
            bits.append("**Magyarul is megjelent** (az Open Library adatai szerint)")
        if book.pages:
            bits.append(f"**Terjedelem:** kb. {book.pages} oldal")
        if book.rating_average:
            bits.append(f"**Olvasói értékelés:** ★ {book.rating_average:.1f}/10 ({book.rating_count or 0} értékelés)")
        if book.readers:
            bits.append(f"**Olvasónaplókban:** {book.readers} olvasó")
        for bit in bits:
            st.markdown(bit)
        if book.subjects:
            st.caption("Témák: " + ", ".join(book.subjects[:15]))
        st.markdown(f"[Megnyitás az Open Libraryben]({book.openlibrary_url})")
        user_id = current_user_id()
        if user_id:
            rating = c.books.get_rating(user_id, book_id)
            if rating:
                st.success(f"A te értékelésed: {rating.score:g}/10" + (f" – „{rating.review}”" if rating.review else ""))
    if current_user_id():
        book_actions(book, key=f"bdet_{book_id}", exclude=("details",))


def render_book_dialog(kind: str, book_id: int) -> bool:
    if kind == "book_rate":
        book_rating_dialog(book_id)
    elif kind == "book_details":
        book_details_dialog(book_id)
    elif kind == "book_progress":
        book_progress_dialog(book_id)
    else:
        return False
    return True
