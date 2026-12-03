import streamlit as st

from ai.books import BOOK_MOODS
from ai.recommender import RecommendationRequest
from components.book_card import render_book_recommendation
from components.state import get_container, require_books, require_user

c = get_container()
user = require_user()
require_books()

st.title("Könyv hangulat szerint")
st.caption("Állítsd be, milyen könyvre vágysz most. A csúszkák a tulajdonságok fontosságát jelentik (0 = nem számít). "
           "A rendszer a helyi embeddingmodellel és az Open Library műfaj-/témaadataival értelmezi a hangulatot, "
           "majd összeveti a könyves ízléseddel.")

with st.form("book_mood_form"):
    cols = st.columns(4)
    weights = {}
    for i, mood in enumerate(BOOK_MOODS):
        weights[mood.key] = cols[i % 4].slider(mood.label, 0, 10, 0, key=f"bmood_{mood.key}") / 10
    query = st.text_area("Szabadszöveges kérés (opcionális)", height=80,
                         placeholder="pl. Rövid, elgondolkodtató sci-fi regényt szeretnék, ami nem túl sötét.")
    col1, col2, col3 = st.columns(3)
    context_weight = col1.slider("Aktuális igény ↔ tanult ízlés", 0.0, 1.0, 0.6, 0.05,
                                 help="1 = csak a mostani hangulat számít, 0 = csak a megtanult ízlésed")
    max_pages = col2.slider("Legfeljebb ennyi oldal", 100, 1200, 1200, 50)
    years = col3.slider("Első megjelenés", 1800, 2030, (1800, 2030))
    count = col3.select_slider("Találatok", [5, 10, 20, 30], value=10)
    submitted = st.form_submit_button("Ajánlás a hangulatomhoz", icon=":material/theater_comedy:", type="primary",
                                      width="stretch")

if submitted:
    active = {k: v for k, v in weights.items() if v > 0}
    if not active and not query.strip():
        st.warning("Állíts be legalább egy hangulatot, vagy írj szöveges kérést.")
    else:
        request = RecommendationRequest(
            limit=count, mood_weights=active, query=query.strip() or None, context_weight=context_weight,
            max_runtime=max_pages if max_pages < 1200 else None,
            year_from=years[0] if years[0] > 1800 else None, year_to=years[1] if years[1] < 2030 else None,
            context="mood")
        with st.spinner("Hangulat értelmezése és rangsorolás…"):
            recs = c.book_recs.recommend(user.id, request)
            intent = c.book_recs.interpret_query(query) if query.strip() else None
        st.session_state["_book_mood"] = (user.id, recs, intent)

stored = st.session_state.get("_book_mood")
if stored and stored[0] == user.id:
    _, recs, intent = stored
    if intent is not None:
        with st.container(border=True):
            st.markdown("**Így értelmeztem a kérésed:**")
            for line in intent.describe_hu():
                st.markdown("- " + line.replace("perc", "perc (könyvnél: rövidebb/hosszabb könyv)"))
    if not recs:
        st.info("Nincs a feltételeknek megfelelő találat.")
    books = {b.id: b for b in c.books.get_books([r.movie_id for r in recs])}
    for i, rec in enumerate(recs):
        if rec.movie_id in books:
            render_book_recommendation(books[rec.movie_id], rec, key=f"bmood_{i}_{rec.movie_id}")
    st.caption("A „becslés” jelölésű címkék a leírás szemantikai hasonlóságán alapulnak; a kék keretesek mögött "
               "műfaj vagy Open Library-téma áll.")
