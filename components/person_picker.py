"""Színész / rendező kiválasztása névkereséssel."""
from __future__ import annotations

from typing import Optional

import streamlit as st

from components.state import get_container

PERSON_QUERY_KEY = "person_q"


def open_person_search(name: str, media: str = "movie") -> None:
    """A film- vagy sorozatkeresőt nyitja meg az adott színész/rendező munkáival (bárhonnan hívható)."""
    st.session_state["_pending_person_q"] = name   # a mező következő kirajzolásakor kerül bele
    st.session_state.pop("similar_to", None)
    st.session_state["navigate_to"] = "tv_search" if media == "tv" else "movie_search"


def person_picker(label: str = "Színész vagy rendező", key: str = PERSON_QUERY_KEY) -> Optional[tuple[int, str]]:
    """Szövegmező + találatlista. Visszatér: (person_id, név) vagy None."""
    if key == PERSON_QUERY_KEY and "_pending_person_q" in st.session_state:
        st.session_state[key] = st.session_state.pop("_pending_person_q")
    query = st.text_input(label, key=key, placeholder="pl. Leonardo DiCaprio, Christopher Nolan…")
    if not query or len(query.strip()) < 2:
        return None
    matches = get_container().movies.search_people(query.strip(), limit=25)
    if not matches:
        st.caption("Nincs ilyen nevű színész vagy rendező az adatbázisban.")
        return None
    wanted = query.strip().lower()
    matches.sort(key=lambda m: (m["name"].lower() != wanted, -m["movies"]))  # pontos egyezés előre
    labels = {m["id"]: f"{m['name']} – {m['movies']} film" + (" (rendező)" if m["directed"] else "")
              for m in matches}
    person_id = st.selectbox("Találatok", list(labels), format_func=labels.get, key=f"{key}_choice")
    name = next(m["name"] for m in matches if m["id"] == person_id)
    return person_id, name
