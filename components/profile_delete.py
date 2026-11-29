"""Profil törlése – csak a törlési jelszóval."""
from __future__ import annotations

import streamlit as st

from components.state import current_user_id, flash, get_container
from services.user_service import UserServiceError


def _delete(user_id: int, password_key: str) -> None:
    c = get_container()
    try:
        name = c.users.delete_user(user_id, st.session_state.get(password_key))
    except UserServiceError as exc:
        st.session_state[f"{password_key}_error"] = str(exc)
        return
    st.session_state.pop(password_key, None)
    if current_user_id() == user_id:  # a törölt profil volt kiválasztva: a profilválasztó újra választ
        st.session_state.pop("user_id", None)
    st.session_state.pop("_select_user", None)
    flash(f"„{name}” profil törölve.", "🗑️")


def delete_profile_popover(user_id: int, name: str, key: str) -> None:
    with st.popover("Profil törlése", icon=":material/delete:", width="stretch"):
        st.markdown(f"**„{name}” végleges törlése**")
        st.caption("Minden értékelése, listája, sorozat-haladása és ajánlási előzménye is törlődik. "
                   "Nem vonható vissza. A törléshez jelszó kell.")
        password_key = f"delpw_{key}"
        st.text_input("Jelszó", type="password", key=password_key)
        error = st.session_state.pop(f"{password_key}_error", None)
        if error:
            st.error(error)
        st.button("Végleges törlés", key=f"delbtn_{key}", type="primary", icon=":material/delete_forever:",
                  width="stretch", on_click=_delete, args=(user_id, password_key))
