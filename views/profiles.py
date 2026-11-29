import pandas as pd
import streamlit as st

from components.movie_card import esc
from components.auth import web_mode
from components.profile_delete import delete_profile_popover
from components.state import current_user_id, get_container

c = get_container()
st.title("Profilok")
st.caption("Az összes profil és értékeléseik. Közös adatbázisnál a többi gépen végzett értékelések is "
           "itt jelennek meg (legfeljebb fél perc késéssel, vagy azonnal a Frissítés gombbal).")


@st.cache_data(ttl=30, show_spinner="Értékelések betöltése…")
def load_ratings(_marker: int = 0) -> pd.DataFrame:
    return get_container().stats.all_ratings()


head_left, head_right = st.columns([5, 1])
if head_right.button("Frissítés", icon=":material/refresh:", width="stretch"):
    load_ratings.clear()
ratings = load_ratings()
summaries = c.stats.profile_summaries(ratings)

if not summaries:
    st.info("Még nincs profil. Hozz létre egyet a bal oldali sávban.")
    st.stop()


def switch_to(user_id: int) -> None:
    st.session_state["_select_user"] = user_id


# --- Profilkártyák ----------------------------------------------------------------
active = current_user_id()
per_row = 3
for start in range(0, len(summaries), per_row):
    cols = st.columns(per_row)
    for col, s in zip(cols, summaries[start:start + per_row]):
        with col.container(border=True):
            badge = " <span class='chip chip-verified'>aktív</span>" if s["id"] == active else ""
            st.markdown(f"<div class='detail-title'>{esc(s['name'])}{badge}</div>", unsafe_allow_html=True)
            mean = f"{s['mean']:.1f}" if s["mean"] is not None else "–"
            st.markdown(f"<div class='detail-meta'>{s['rated']} értékelés · átlag {mean} · "
                        f"{s['favorites']} kedvenc · {s['watchlist']} megnézendő · {s['reviews']} vélemény</div>",
                        unsafe_allow_html=True)
            if s["top_genres"]:
                st.markdown("Kedvelt műfajok: " + ", ".join(
                    f"**{esc(g)}** ({m:.1f}, {n} film)" for g, m, n in s["top_genres"]))
            if s["best"]:
                st.markdown("Legjobbra értékelt: " + ", ".join(f"{esc(t)} ({sc:g})" for t, sc in s["best"][:3]))
            if s["last_activity"] is not None:
                st.caption(f"Utolsó értékelés: {s['last_activity']:%Y.%m.%d %H:%M}")
            if s["id"] != active:
                st.button("Átváltás erre a profilra", key=f"switch_{s['id']}", on_click=switch_to,
                          args=(s["id"],), icon=":material/swap_horiz:", width="stretch")
            if not web_mode():  # a weboldalon a profilok a fiókokhoz tartoznak
                delete_profile_popover(s["id"], s["name"], key=f"prof_{s['id']}")

if ratings.empty:
    st.info("Még senki nem értékelt filmet.")
    st.stop()

# --- Szűrők -----------------------------------------------------------------------
st.markdown("### Kinek mi tetszett?")
FILTER_KEYS = ["pf_query", "pf_profiles", "pf_genres", "pf_scores", "pf_fav", "pf_review", "pf_sort"]


def reset_filters() -> None:
    for key in FILTER_KEYS:
        st.session_state.pop(key, None)


names = sorted(ratings["Profil"].unique())
genre_names = sorted({g.strip() for gs in ratings["Műfajok"] for g in gs.split(",") if g.strip()})
with st.container(border=True):
    f1, f2, f3 = st.columns([2, 2, 2])
    query = f1.text_input("Keresés (film, eredeti cím, rendező, vélemény)", key="pf_query",
                          placeholder="pl. Nolan, Eredet, „gyönyörű”…")
    chosen_profiles = f2.multiselect("Profilok (üresen: mind)", names, key="pf_profiles")
    chosen_genres = f3.multiselect("Műfajok (üresen: mind)", genre_names, key="pf_genres")
    g1, g2, g3, g4, g5 = st.columns([2, 1, 1, 2, 1])
    score_range = g1.slider("Pontszám", 1, 10, (1, 10), key="pf_scores")
    only_fav = g2.checkbox("Csak kedvencek", key="pf_fav")
    only_review = g3.checkbox("Csak véleménnyel", key="pf_review")
    sort = g4.selectbox("Rendezés", ["Legújabb", "Legjobb pontszám", "Legrosszabb pontszám", "Film címe", "Profil"],
                        key="pf_sort")
    g5.button("Szűrők törlése", on_click=reset_filters, width="stretch")

df = ratings
if query.strip():
    q = query.strip()
    mask = pd.Series(False, index=df.index)
    for column in ("Film", "Eredeti cím", "Rendező", "Vélemény"):
        mask |= df[column].str.contains(q, case=False, na=False, regex=False)
    df = df[mask]
if chosen_profiles:
    df = df[df["Profil"].isin(chosen_profiles)]
if chosen_genres:
    wanted = set(chosen_genres)
    df = df[df["Műfajok"].apply(lambda s: bool(wanted & {g.strip() for g in s.split(",")}))]
df = df[(df["Pontszám"] >= score_range[0]) & (df["Pontszám"] <= score_range[1])]
if only_fav:
    df = df[df["Kedvenc"]]
if only_review:
    df = df[df["Vélemény"] != ""]
sort_spec = {"Legújabb": (["Dátum"], [False]), "Legjobb pontszám": (["Pontszám", "Dátum"], [False, False]),
             "Legrosszabb pontszám": (["Pontszám", "Dátum"], [True, False]), "Film címe": (["Film"], [True]),
             "Profil": (["Profil", "Pontszám"], [True, False])}[sort]
df = df.sort_values(sort_spec[0], ascending=sort_spec[1])

tab_list, tab_movies = st.tabs([f":material/list: Értékelések ({len(df)})",
                                ":material/table_chart: Filmenként – ki hogyan értékelte"])

with tab_list:
    if df.empty:
        st.info("Nincs a szűrőknek megfelelő értékelés.")
    else:
        shown = df[["Poszter", "Profil", "Film", "Év", "Pontszám", "Kedvenc", "Vélemény", "Részletes", "Műfajok",
                    "Rendező", "Dátum", "movie_id"]].reset_index(drop=True)
        event = st.dataframe(
            shown.drop(columns=["movie_id"]), hide_index=True, on_select="rerun", selection_mode="single-row",
            key="pf_table", height=min(560, 40 + 36 * len(shown)),
            column_config={
                "Poszter": st.column_config.ImageColumn(width="small"),
                "Pontszám": st.column_config.ProgressColumn(min_value=0, max_value=10, format="%.0f"),
                "Kedvenc": st.column_config.CheckboxColumn(width="small"),
                "Év": st.column_config.NumberColumn(format="%d"),
                "Dátum": st.column_config.DatetimeColumn(format="YYYY.MM.DD"),
            })
        rows = event.selection.rows if event and event.selection else []
        if rows:
            movie_id = int(shown.iloc[rows[0]]["movie_id"])
            st.button("A kiválasztott film részletei", icon=":material/info:", type="primary",
                      on_click=lambda: st.session_state.update(pending_dialog=("details", movie_id)))
        st.download_button("Szűrt lista letöltése (CSV)",
                           df.drop(columns=["genre_ids", "user_id", "movie_id", "Poszter"]).to_csv(index=False),
                           file_name="ertekelesek_szurt.csv", mime="text/csv")

with tab_movies:
    if df.empty:
        st.info("Nincs a szűrőknek megfelelő értékelés.")
    else:
        n_profiles = df["Profil"].nunique()
        min_raters = (st.slider("Legalább ennyi profil értékelte", 1, n_profiles, 1, key="pf_min_raters")
                      if n_profiles >= 2 else 1)
        pivot = df.pivot_table(index=["Film", "Év"], columns="Profil", values="Pontszám", aggfunc="first")
        profile_cols = list(pivot.columns)
        pivot["Átlag"] = pivot[profile_cols].mean(axis=1)
        pivot["Értékelők"] = pivot[profile_cols].notna().sum(axis=1)
        pivot["Eltérés"] = pivot[profile_cols].max(axis=1) - pivot[profile_cols].min(axis=1)
        pivot = pivot[pivot["Értékelők"] >= min_raters].sort_values(["Átlag", "Értékelők"], ascending=False)
        pivot = pivot.reset_index()
        if len(profile_cols) >= 2:
            shared = pivot[(pivot["Értékelők"] == len(profile_cols)) & (pivot[profile_cols].min(axis=1) >= 8)]
            if not shared.empty:
                st.success("Mindenkinek tetszett (mindenki legalább 8-ra értékelte): "
                           + ", ".join(shared["Film"].head(8)))
            split = pivot[(pivot["Értékelők"] >= 2) & (pivot["Eltérés"] >= 4)]
            if not split.empty:
                st.warning("Megosztó filmek (legalább 4 pont eltérés): " + ", ".join(split["Film"].head(8)))
        st.dataframe(
            pivot, hide_index=True, height=min(560, 40 + 36 * len(pivot)),
            column_config={
                **{p: st.column_config.NumberColumn(format="%.0f") for p in profile_cols},
                "Év": st.column_config.NumberColumn(format="%d"),
                "Átlag": st.column_config.NumberColumn(format="%.1f"),
                "Eltérés": st.column_config.NumberColumn(format="%.0f",
                                                         help="A legmagasabb és legalacsonyabb pontszám különbsége"),
            })
        st.caption("Az üres cella azt jelenti, hogy az adott profil nem értékelte a filmet.")
