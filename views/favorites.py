import streamlit as st

from components import nav
from components.movie_card import render_grid
from components.state import get_container, require_user
from core.constants import ListType

c = get_container()
user = require_user()
media = nav.current_media()
noun = "film" if media == "movie" else "sorozat"
st.title("Kedvenc " + ("filmek" if media == "movie" else "sorozatok"))
movies = c.users.list_movies(user.id, ListType.FAVORITE, media)
if not movies:
    st.info(f"Még nincs kedvenc {'filmed' if media == 'movie' else 'sorozatod'}. Értékeléskor vagy a kártya „Műveletek” menüjében jelölheted meg.")
else:
    st.caption(f"{len(movies)} kedvenc {noun}. A kedvencek extra súllyal kerülnek a pozitív ízlésprofilba.")
    render_grid(movies, key=f"favorites_{media}", per_row=6, statuses=c.users.all_statuses(user.id))
