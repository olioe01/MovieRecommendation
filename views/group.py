import streamlit as st

from ai.facets import MOODS
from ai.recommender import RecommendationRequest
from components import nav
from components.movie_card import esc, render_recommendation
from components.state import current_user_id, get_container, require_catalog

c = get_container()
require_catalog()

media = nav.current_media()
noun = "film" if media == "movie" else "sorozat"
st.title(f"Közös {noun}nézés")
plural = "sorozatokat" if media == "tv" else "filmeket"
st.caption(f"Olyan {plural} keresünk, amelyek várhatóan mindenkinek tetszenek. Az algoritmus nem csak az átlagot "
           f"nézi: bünteti azokat a {plural}, amelyek valakinek várhatóan nem tetszenének. Mindenkinél csak a "
           f"{noun}értékelései számítanak.")

users = c.users.list_users()
if len(users) < 2:
    st.info("A közös ajánláshoz legalább két profil kell. Hozz létre újat a bal oldali sávban.")
    st.stop()

names = {u.id: u.name for u in users}
default = [current_user_id()] if current_user_id() in names else []
selected = st.multiselect("Résztvevők", list(names), default=default, format_func=names.get)

if len(selected) >= 2:
    st.markdown("**Kinek az ízlése számítson jobban ma este?**")
    cols = st.columns(min(len(selected), 4))
    weights = [cols[i % len(cols)].slider(names[uid], 0.1, 3.0, 1.0, 0.1, key=f"w_{uid}")
               for i, uid in enumerate(selected)]
    col1, col2 = st.columns(2)
    strictness = col1.slider("Kompromisszum szigorúsága", 0.0, 1.0, 0.6, 0.05,
                             help="0 = csak a súlyozott átlag; 1 = erős büntetés, ha valakinek nem tetszene. "
                                  "0,5 felett vétó: kiesik, ami valakinél 4,5 alatti várható értékelést kap.")
    exclude_seen = col2.checkbox("Csak olyat, amit egyik résztvevő sem látott", value=True)
    mood_keys = col2.multiselect("Közös hangulat (opcionális)", [m.key for m in MOODS],
                                 format_func={m.key: m.label for m in MOODS}.get)
    query = st.text_input("Közös kérés szövegesen (opcionális)", placeholder="pl. könnyed vígjáték, nem túl hosszú")
    count = st.select_slider("Találatok", [5, 10, 20], value=10)

    if st.button("Közös ajánlás", icon=":material/group:", type="primary", width="stretch"):
        request = RecommendationRequest(limit=count, mood_weights={k: 1.0 for k in mood_keys},
                                        query=query.strip() or None, context_weight=0.5, context="group",
                                        media_type=media, profile_source=media)
        with st.spinner("Közös rangsor számítása…"):
            results = c.recommendations.group_recommend(selected, weights, request, strictness=strictness,
                                                        exclude_seen_by_any=exclude_seen)
        st.session_state[f"_group_results_{media}"] = (tuple(selected), results)

    stored = st.session_state.get(f"_group_results_{media}")
    if stored and stored[0] == tuple(selected):
        results = stored[1]
        if not results:
            st.info(f"Nincs olyan {noun}, ami a feltételeknek megfelelne. Lazíts a szigorúságon vagy a szűrőkön.")
        movies = {m.id: m for m in c.movies.get_movies([r.movie_id for r in results])}
        for i, rec in enumerate(results):
            movie = movies.get(rec.movie_id)
            if not movie:
                continue
            member_html = "".join(
                f"<div class='member-line'><b>{esc(f.name)}</b>: várható értékelés {f.predicted_rating:.1f}/10 "
                f"· saját rangsorában {f.personal_score:.0f}/100"
                + (" · <i>kevés adat</i>" if f.low_data else "")
                + (f"<br><span class='score-note'>{esc(f.top_reason)}</span>" if f.top_reason else "") + "</div>"
                for f in rec.members)
            render_recommendation(movie, rec, key=f"grp_{i}_{rec.movie_id}",
                                  extra_html=f"<div style='margin:.3rem 0 .6rem 0'>{member_html}</div>")
        st.caption("A közös pontszám (0–100) relatív rangsorolási érték; a várható értékelések modellbecslések.")
else:
    st.info("Válassz legalább két résztvevőt.")
