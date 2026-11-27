"""Első indítás: a közös beállítások feloldása egy egyszerű jelszóval."""
from __future__ import annotations

import streamlit as st


def render_unlock() -> None:
    from config import save_env_values
    from core.secrets_box import WrongPassword, unseal

    st.markdown("<div class='app-logo'>FILMAJÁNLÓ</div>", unsafe_allow_html=True)
    st.markdown("### Add meg a program jelszavát")
    st.write("Csak egyszer kell: utána ez a gép megjegyzi, és automatikusan a közös adatbázist használja "
             "(ugyanazok a profilok és értékelések minden gépen).")
    with st.form("unlock", border=False):
        password = st.text_input("Jelszó", type="password")
        if st.form_submit_button("Belépés", type="primary"):
            try:
                with st.spinner("Ellenőrzés…"):
                    values = unseal(password)
            except WrongPassword:
                st.error("Hibás jelszó.")
            else:
                save_env_values(values)
                st.cache_resource.clear()
                st.rerun()
