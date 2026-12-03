import pandas as pd
import streamlit as st

from ai.evaluation import MODEL_LABELS_HU
from components import charts, nav
from components.state import get_container, require_user

c = get_container()
user = require_user()
media = nav.current_media()
noun = "film" if media == "movie" else "sorozat"
st.title(("Filmes" if media == "movie" else "Sorozatos") + " statisztikák és ízlésprofil")
st.caption("**Megfigyelt** = közvetlenül az értékeléseidből számolt tény. "
           "**Becsült** = a modell által tanult, zsugorított (kevés adatnál óvatos) affinitás – nem tény, hanem becslés.")

ov = c.stats.overview(user.id, media=media)
m = st.columns(6)
m[0].metric("Megnézett " + ("filmek" if media == "movie" else "sorozatok"), ov["watched"])
m[1].metric("Értékelések", ov["rated"])
m[2].metric("Átlagos értékelés", f"{ov['mean']:.2f}" if ov["mean"] is not None else "–")
m[3].metric("Kedvencek", ov["favorites"])
m[4].metric("Megnézendő", ov["watchlist"])
m[5].metric("Részletes értékelés", ov["detailed"])

if ov["rated"] == 0:
    st.info(f"Még nincs {noun}értékelésed – értékelj néhányat, és itt megjelenik, mit tanult rólad a rendszer.")
    st.stop()

tab_obs, tab_est, tab_eff, tab_time = st.tabs(["Megfigyelt preferenciák", "Becsült ízlésprofil",
                                               "Ajánlások eredményessége", "Időbeli változás"])

with tab_obs:
    dist = c.stats.rating_distribution(user.id, media=media)
    st.plotly_chart(charts.bar(dist["Pontszám"], dist["Darab"], "Értékeléseid eloszlása", "Pontszám", "Filmek száma",
                               hover="%{x} pont: %{y} film<extra></extra>"), key="dist")
    genres = c.stats.genre_table(user.id, media=media)
    if not genres.empty:
        g = genres.sort_values("Értékelt filmek", ascending=False).head(12)
        st.plotly_chart(charts.bar(g["Műfaj"], g["Megfigyelt átlag"], "Műfajok – átlagos értékelésed",
                                   "", "Átlagos értékelés", horizontal=True, customdata=g["Értékelt filmek"],
                                   hover="%{y}: átlag %{x:.2f} (%{customdata} film)<extra></extra>",
                                   height=60 + 28 * len(g)), key="genres_obs")
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("Rendezők")
        st.dataframe(c.stats.people_table(user.id, "director", media=media).drop(columns=["Becsült affinitás"]),
                     hide_index=True, width="stretch")
    with col2:
        st.subheader("Színészek")
        st.dataframe(c.stats.people_table(user.id, "cast", media=media).drop(columns=["Becsült affinitás"]),
                     hide_index=True, width="stretch")
    themes = c.stats.theme_table(user.id, media=media)
    st.subheader("Visszatérő témák a kedvelt (≥7) filmjeidben")
    if themes.empty:
        st.caption("Még nincs olyan TMDB-kulcsszó, amely legalább két kedvelt filmedben szerepel.")
    else:
        st.dataframe(themes.drop(columns=["Becsült affinitás"]), hide_index=True, width="stretch")

with tab_est:
    profile = c.recommendations.profile(user.id, media) if c.recommendations.catalog_size() else None
    if profile is None:
        st.info("A becsült profilhoz embeddinggel rendelkező filmek kellenek.")
    else:
        st.write(f"Személyre szabottság mértéke: **{profile.confidence:.0%}** "
                 "(kevés adatnál az ajánlás inkább közösségi értékelésen és műfaji preferenciákon alapul).")
        genres = c.stats.genre_table(user.id, media=media).dropna(subset=["Becsült affinitás"])
        if not genres.empty:
            g = genres.sort_values("Becsült affinitás", ascending=False)
            st.plotly_chart(charts.diverging_bar(
                g["Műfaj"], g["Becsült affinitás"], "Becsült műfaji affinitás (pont az átlagodhoz képest)",
                "Affinitás", hover="%{y}: %{x:+.2f} (%{customdata} értékelt film)<extra></extra>",
                customdata=g["Értékelt filmek"], height=60 + 26 * len(g)), key="genres_est")
        col1, col2 = st.columns(2)
        with col1:
            st.subheader("Kedvenc rendezők (becslés)")
            df = c.stats.people_table(user.id, "director", media=media).dropna(subset=["Becsült affinitás"])
            st.dataframe(df.sort_values("Becsült affinitás", ascending=False).head(10), hide_index=True,
                         width="stretch")
        with col2:
            st.subheader("Kedvenc színészek (becslés)")
            df = c.stats.people_table(user.id, "cast", media=media).dropna(subset=["Becsült affinitás"])
            st.dataframe(df.sort_values("Becsült affinitás", ascending=False).head(10), hide_index=True,
                         width="stretch")
        st.subheader("Kedvelt témák (becslés)")
        themes = c.stats.theme_table(user.id, media=media)
        if not themes.empty:
            st.dataframe(themes, hide_index=True, width="stretch")
        aspects = c.stats.aspect_table(user.id, media=media)
        st.subheader("Részletes szempontok")
        if aspects.empty:
            st.caption("Még nincs részletes (szempontonkénti) értékelésed.")
        else:
            st.plotly_chart(charts.diverging_bar(
                aspects["Szempont"], aspects["Becsült fontosság (−1…+1)"], "Mennyire fontos neked (becslés)",
                "Becsült fontosság", hover="%{y}: %{x:+.2f} (%{customdata} értékelés)<extra></extra>",
                customdata=aspects["Részletes értékelések"], height=60 + 28 * len(aspects)), key="aspects")
            st.dataframe(aspects, hide_index=True, width="stretch")
        model, model_type = c.recommendations.active_model(user.id, media)
        if model is not None:
            st.subheader("A tanult modell jellemzőfontossága")
            imp = pd.Series(model.feature_importances()).sort_values(ascending=False).head(10)
            st.plotly_chart(charts.bar(imp.index, imp.values, f"{MODEL_LABELS_HU[model_type]} – jellemzőfontosság",
                                       "", "Fontosság", horizontal=True,
                                       hover="%{y}: %{x:.3f}<extra></extra>"), key="importance")

with tab_eff:
    eff = c.stats.recommendation_effectiveness(user.id, media=media)
    if not eff.get("shown"):
        st.info("Még nem kaptál naplózott ajánlást.")
    else:
        e = st.columns(4)
        e[0].metric("Ajánlott filmek", eff["shown"])
        e[1].metric("Visszajelzést kapott", eff["answered"])
        e[2].metric("Pozitív visszajelzés aránya", f"{eff['positive_rate']:.0%}" if eff["positive_rate"] is not None else "–")
        e[3].metric("Becslés átlagos hibája (MAE)", f"{eff['prediction_mae']:.2f}" if eff["prediction_mae"] is not None else "–",
                    help="Az ajánláskor becsült és a később megadott értékelésed átlagos eltérése")
        labels = {"interested": "Érdekel", "dismissed": "Nem érdekel", "watchlist": "Megnézendő",
                  "watched": "Megnézte", "rated": "Értékelte", "nincs": "Nincs visszajelzés"}
        fb = pd.Series(eff["feedback"]).rename(index=labels).sort_values(ascending=False)
        st.plotly_chart(charts.bar(fb.index, fb.values, "Visszajelzések az ajánlásokra", "", "Darab",
                                   hover="%{x}: %{y}<extra></extra>"), key="feedback")
        if eff["mean_rating_recommended"] is not None:
            st.write(f"Az ajánlás után értékelt filmek átlaga: **{eff['mean_rating_recommended']:.2f}**"
                     + (f" · egyéb értékeléseid átlaga: **{eff['mean_rating_other']:.2f}**"
                        if eff["mean_rating_other"] is not None else ""))
            st.dataframe(eff["rated_after_recommendation"], hide_index=True, width="stretch")

with tab_time:
    tl = c.stats.timeline(user.id, media=media)
    if len(tl) >= 2:
        st.plotly_chart(charts.lines(tl["Értékelés sorszáma"], {"Mozgóátlag (10)": tl["Mozgóátlag (10)"],
                                                               "Kumulált átlag": tl["Kumulált átlag"]},
                                     "Értékeléseid alakulása", "Értékelés sorszáma", "Pontszám",
                                     y_range=[1, 10]), key="timeline")
    drift = c.stats.profile_drift(user.id, media=media) if c.recommendations.catalog_size() else pd.DataFrame()
    if drift.empty:
        st.caption("Az ízlésprofil változásához legalább 3, ajánlásra kész filmre adott értékelés kell.")
    else:
        st.plotly_chart(charts.lines(drift["Értékelések száma"],
                                     {"Hasonlóság a mostani profilhoz": drift["Hasonlóság a mostani profilhoz"]},
                                     "Pozitív ízlésvektor stabilizálódása (koszinusz-hasonlóság)",
                                     "Értékelések száma", "Hasonlóság", y_range=[0, 1.02]), key="drift")
        genre_cols = [col for col in drift.columns if col not in
                      ("Értékelések száma", "Hasonlóság a mostani profilhoz", "Időpont")]
        if genre_cols:
            st.plotly_chart(charts.lines(drift["Értékelések száma"], {g: drift[g] for g in genre_cols},
                                         "Fő műfaji affinitások változása (becslés)", "Értékelések száma",
                                         "Affinitás"), key="drift_genres")
