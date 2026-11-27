import streamlit as st

from components.movie_card import render_grid
from components.state import get_container, require_user
from core.constants import ListType

c = get_container()
user = require_user()
st.title("Kedvencek")
movies = c.users.list_movies(user.id, ListType.FAVORITE)
if not movies:
    st.info("Még nincs kedvenced. Értékeléskor vagy a filmkártya „Műveletek” menüjében jelölheted meg.")
else:
    st.caption(f"{len(movies)} kedvenc film. A kedvencek extra súllyal kerülnek a pozitív ízlésprofilba.")
    render_grid(movies, key="favorites", per_row=6, statuses=c.users.all_statuses(user.id))
