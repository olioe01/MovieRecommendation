import streamlit as st

from components.episodes import render_series_list
from components.movie_card import meta_line
from components.state import get_container, require_user

c = get_container()
user = require_user()

st.title("Sorozataim")
st.caption("Rögzítsd gyorsan, hol tartasz: **+1 rész**, **több rész egyszerre**, **évad végéig**, vagy a részek "
           "rácsán egy kattintás arra a részre, ahol tartasz. Részt nem lehet értékelni, csak a teljes sorozatot; "
           "a megnézett részek az ajánlót is tanítják.")


def _start(series_id: int, key: str) -> None:
    text = st.session_state.get(key) or ""
    try:
        if text.strip():
            s, e = c.series.mark_position(user.id, series_id, text)
            st.toast(f"Felvéve: S{s} E{e}-ig megnézve.", icon="📺")
        else:
            st.session_state["pending_dialog"] = ("episodes", series_id)
    except ValueError as exc:
        st.toast(str(exc), icon="⚠️")


with st.container(border=True):
    st.markdown("**Sorozat felvétele**")
    q_col, b_col = st.columns([4, 1], vertical_alignment="bottom")
    query = q_col.text_input("Sorozat címe", key="mys_query", placeholder="pl. Trónok harca, Breaking Bad, Friends…")
    online = b_col.button("Keresés a TMDB-n", key="mys_online", width="stretch", disabled=not c.online or not query)
    if query:
        found = c.movies.search(query=query, limit=12, media_type="tv")
        if online or (not found and c.online):
            with st.spinner("Keresés a TMDB-n…"):
                found = [m for m in c.movies.search_online(query, media="tv") if m.is_tv] or found
                c.embeddings.generate_missing(limit=30)
        if found:
            labels = {m.id: f"{m.title} ({meta_line(m, 1)})" for m in found}
            pick = st.selectbox("Találatok", list(labels), format_func=labels.get, key="mys_pick")
            p_col, go_col = st.columns([3, 2], vertical_alignment="bottom")
            pos_key = f"mys_pos_{pick}"
            p_col.text_input("Hol tartasz? (üresen hagyva a részek rácsa nyílik meg)", key=pos_key,
                             placeholder="pl. S2E4, 2x4 vagy 2 4")
            go_col.button("Felvétel", key="mys_add", type="primary", icon=":material/add:", width="stretch",
                          on_click=_start, args=(pick, pos_key))
        else:
            st.info("Nincs ilyen sorozat." + (" Próbáld a TMDB-keresést!" if c.online else ""))

render_series_list("mys")
