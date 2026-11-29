import streamlit as st

from components.movie_card import esc, render_row
from components.state import get_container, require_catalog, require_user, user_cache_signature
from core.constants import ListType

c = get_container()
user = require_user()
require_catalog()

profile = c.recommendations.profile(user.id)
overview = c.stats.overview(user.id)
mean = f"{overview['mean']:.1f}" if overview["mean"] is not None else "–"
st.markdown(f"<div class='hero'><h1>Szia, {esc(user.name)}!</h1>"
            f"<p>{overview['rated']} értékelt film · átlagod {mean} · "
            f"{overview['watchlist']} megnézendő · {c.recommendations.catalog_size()} ajánlható film</p></div>",
            unsafe_allow_html=True)

if profile.n_ratings < 10 and not user.onboarding_completed:
    with st.container(border=True):
        st.markdown("**Kezdjük a gyors betanítással!** Értékelj 10–30 ismert filmet (vagy jelöld, ha nem láttad), "
                    "és a rendszer azonnal megtanulja az ízlésed alapjait.")
        st.page_link("views/rate.py", label="Gyors betanítás indítása", icon=":material/star:")

signature = user_cache_signature(user.id)
cache = st.session_state.get("_home_cache")
if not cache or cache[0] != (user.id, signature) or st.button("Ajánlások frissítése", icon=":material/refresh:"):
    with st.spinner("Ajánlások összeállítása…"):
        sections = c.recommendations.home_sections(user.id)
    st.session_state["_home_cache"] = ((user.id, signature), sections)
else:
    sections = cache[1]

statuses = c.users.all_statuses(user.id)
for index, (title, recs) in enumerate(sections):
    movies = c.movies.get_movies([r.movie_id for r in recs])
    score_by_id = {r.movie_id: r.score for r in recs}
    render_row(title, movies, key=f"home{index}", scores=[score_by_id.get(m.id) for m in movies], statuses=statuses)

continuing = [p.series for p in c.series.user_progress(user.id) if not p.finished][:15]
render_row("Folytasd a sorozataidat", continuing, key="home_continue", statuses=statuses)

watchlist = c.users.list_movies(user.id, ListType.WATCHLIST)[:15]
render_row("Megnézendő listád", watchlist, key="home_watchlist", statuses=statuses)

if not sections:
    st.info("Még nincs elég ajánlható film. Importálj több filmet a Beállításokban.")
st.caption("A posztereken látható szám a személyre szabott ajánlási pontszám (0–100): relatív rangsorolási érték, "
           "nem valószínűség. A ★ a TMDB közösségi értékelése.")
