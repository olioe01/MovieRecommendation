"""Olvasmányaim: most olvasott (haladással), elolvasott (értékelésekkel), kedvenc és félbehagyott könyvek."""
import pandas as pd
import streamlit as st

from components.book_card import cover, render_book_grid
from components.movie_card import esc
from components.state import flash, get_container, require_user
from core.constants import ALL_ASPECT_LABELS, BookList

c = get_container()
user = require_user()
st.title("Olvasmányaim")

ratings = c.books.user_ratings(user.id)
rated_ids = {r.book_id for r in ratings}
reading = c.books.list_entries(user.id, BookList.READING)
read_unrated = [b for b in c.books.list_books(user.id, BookList.READ) if b.id not in rated_ids]
favorites = c.books.list_books(user.id, BookList.FAVORITE)
dnf = c.books.list_books(user.id, BookList.DNF)
statuses = c.books.all_statuses(user.id)

tabs = st.tabs([f"Most olvasom ({len(reading)})", f"Értékelt ({len(ratings)})",
                f"Elolvasott, értékelés nélkül ({len(read_unrated)})", f"Kedvencek ({len(favorites)})",
                f"Félbehagyott ({len(dnf)})"])

with tabs[0]:
    if not reading:
        st.info("Most nem olvasol semmit. Egy könyv „Műveletek” menüjében az „Olvasom” gombbal veheted fel.")
    for entry in reading:
        book = entry.book
        with st.container(border=True):
            left, mid, right = st.columns([1, 5, 2], vertical_alignment="center")
            left.markdown(f"<div class='poster-card'><img src='{esc(cover(book, 'S'))}'/></div>",
                          unsafe_allow_html=True)
            with mid:
                st.markdown(f"**{book.title}** · {book.author_text}")
                page = entry.current_page or 0
                if book.pages:
                    st.progress(min(page / book.pages, 1.0), text=f"{page}/{book.pages} oldal ({page / book.pages:.0%})")
                else:
                    st.caption(f"{page}. oldal" if page else "Még nincs megadva, hol tartasz.")
                new_page = st.number_input("Hol tartasz? (oldal)", 0, max(book.pages or 5000, page), page, 10,
                                           key=f"rp_{book.id}")
            with right:
                if st.button("Mentés", key=f"rps_{book.id}", width="stretch", disabled=new_page == page):
                    c.books.set_page(user.id, book.id, int(new_page))
                    flash(f"{book.title}: {new_page}. oldal", "📖")
                    st.rerun()
                if st.button("Befejeztem", key=f"rpf_{book.id}", icon=":material/check:", width="stretch"):
                    c.books.add_to_list(user.id, book.id, BookList.READ)
                    st.session_state["pending_dialog"] = ("book_rate", book.id)
                    st.rerun()
                if st.button("Félbehagytam", key=f"rpd_{book.id}", icon=":material/pause_circle:", width="stretch"):
                    c.books.add_to_list(user.id, book.id, BookList.DNF)
                    st.rerun()

with tabs[1]:
    if not ratings:
        st.info("Még nem értékeltél könyvet.")
    else:
        df = pd.DataFrame([{
            "Borító": r.book.cover_url("S"), "Cím": r.book.title, "Szerző": r.book.author_text,
            "Év": r.book.first_publish_year, "Értékelésed": r.score, "Olvasói": r.book.rating_average,
            "Műfajok": ", ".join(r.book.genre_names),
            "Részletes": ", ".join(f"{ALL_ASPECT_LABELS.get(k, k)}: {v}" for k, v in (r.aspects or {}).items()),
            "Vélemény": r.review or "", "Dátum": r.updated_at, "id": r.book_id,
        } for r in sorted(ratings, key=lambda r: r.updated_at, reverse=True)])
        query = st.text_input("Szűrés címre vagy szerzőre", key="blib_filter")
        if query:
            df = df[df["Cím"].str.contains(query, case=False, na=False)
                    | df["Szerző"].str.contains(query, case=False, na=False)]
        event = st.dataframe(df.drop(columns=["id"]), hide_index=True, on_select="rerun", selection_mode="single-row",
                             key="blib_table", height=480, column_config={
                                 "Borító": st.column_config.ImageColumn(width="small"),
                                 "Értékelésed": st.column_config.ProgressColumn(min_value=0, max_value=10,
                                                                                format="%.0f"),
                                 "Olvasói": st.column_config.NumberColumn(format="★ %.1f"),
                                 "Dátum": st.column_config.DatetimeColumn(format="YYYY.MM.DD HH:mm")})
        selected = event.selection.rows if event and event.selection else []
        if selected:
            book_id = int(df.iloc[selected[0]]["id"])
            st.button("Kiválasztott értékelés szerkesztése", icon=":material/edit:", type="primary",
                      on_click=lambda: st.session_state.update(pending_dialog=("book_rate", book_id)))
        else:
            st.caption("Válassz ki egy sort az értékelés szerkesztéséhez vagy törléséhez.")
        st.download_button("Könyvértékelések letöltése (CSV)", df.drop(columns=["Borító"]).to_csv(index=False),
                           file_name=f"konyvertekelesek_{user.name}.csv", mime="text/csv")

with tabs[2]:
    if read_unrated:
        st.caption("Ezeket elolvasottnak jelölted, de még nem értékelted. Egy pontszám is sokat segít az ajánlónak.")
        render_book_grid(read_unrated, key="blib_unrated", per_row=6, statuses=statuses, exclude_actions=("read",))
    else:
        st.info("Nincs értékelés nélküli elolvasott könyv.")

with tabs[3]:
    if favorites:
        st.caption("A kedvencek extra súllyal kerülnek a könyves ízlésprofilba.")
        render_book_grid(favorites, key="blib_fav", per_row=6, statuses=statuses)
    else:
        st.info("Még nincs kedvenc könyved. Értékeléskor vagy a „Műveletek” menüben jelölheted meg.")

with tabs[4]:
    if dnf:
        st.caption("A félbehagyott könyvek enyhe negatív jelként számítanak (hasonlókat ritkábban ajánlunk).")
        render_book_grid(dnf, key="blib_dnf", per_row=6, statuses=statuses)
    else:
        st.info("Nincs félbehagyott könyv.")
