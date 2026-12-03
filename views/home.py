"""A Filmek, illetve a Sorozatok rész főoldala (csak az adott típus adataiból)."""
import streamlit as st

from components import nav
from components.movie_card import esc, render_row
from components.state import get_container, require_catalog, require_user, user_cache_signature
from core.constants import ListType
from core.media import LABELS, TV

c = get_container()
user = require_user()
require_catalog()
media = nav.current_media()
labels = LABELS[media]

profile = c.recommendations.profile(user.id, media)
overview = c.stats.overview(user.id, media)
mean = f"{overview['mean']:.1f}" if overview["mean"] is not None else "–"
st.markdown(f"<div class='hero'><h1>{labels.section}</h1>"
            f"<p>{overview['rated']} értékelt {labels.noun} · átlagod {mean} · "
            f"{overview['watchlist']} megnézendő · csak a {labels.noun}értékeléseidből tanul</p></div>",
            unsafe_allow_html=True)

if profile.n_ratings < 10:
    with st.container(border=True):
        st.markdown(f"**Kezdjük a gyors betanítással!** Értékelj 10–30 ismert {labels.accusative} (vagy jelöld, "
                    f"ha nem láttad), és a rendszer megtanulja a {labels.noun}ízlésed alapjait.")
        nav.link(f"{media}_rate", "Gyors betanítás indítása")

signature = user_cache_signature(user.id)
cache_key = f"_home_cache_{media}"
cache = st.session_state.get(cache_key)
if not cache or cache[0] != (user.id, signature) or st.button("Ajánlások frissítése", icon=":material/refresh:"):
    with st.spinner("Ajánlások összeállítása…"):
        sections = c.recommendations.home_sections(user.id, media=media)
    st.session_state[cache_key] = ((user.id, signature), sections)
else:
    sections = cache[1]

statuses = c.users.all_statuses(user.id)
for index, (title, recs) in enumerate(sections):
    movies = c.movies.get_movies([r.movie_id for r in recs])
    score_by_id = {r.movie_id: r.score for r in recs}
    render_row(title, movies, key=f"home{media}{index}", scores=[score_by_id.get(m.id) for m in movies],
               statuses=statuses)

if media == TV:
    continuing = [p.series for p in c.series.user_progress(user.id) if not p.finished][:15]
    render_row("Folytasd a sorozataidat", continuing, key="home_continue", statuses=statuses)

watchlist = c.users.list_movies(user.id, ListType.WATCHLIST, media)[:15]
render_row("Megnézendő listád", watchlist, key=f"home_watchlist_{media}", statuses=statuses)

if not sections:
    st.info(f"Még nincs elég ajánlható {labels.noun}. Tölts le többet a Beállítások → Filmadatbázis résznél.")
st.caption("A posztereken látható szám a személyre szabott ajánlási pontszám (0–100): relatív rangsorolási érték, "
           "nem valószínűség. A ★ a TMDB közösségi értékelése.")
