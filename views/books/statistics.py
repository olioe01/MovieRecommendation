"""Könyves statisztikák: megfigyelt preferenciák (értékelésekből) és a tanult könyves ízlésprofil."""
from collections import Counter, defaultdict

import numpy as np
import pandas as pd
import streamlit as st

from components import charts
from core.book_genres import BOOK_GENRE_NAMES
from core.constants import ALL_ASPECT_LABELS
from components.state import get_container, require_user

c = get_container()
user = require_user()
st.title("Könyves statisztikák és ízlésprofil")
st.caption("**Megfigyelt** = közvetlenül az értékeléseidből számolt tény. **Becsült** = a könyves ízlésprofilból "
           "tanult, kevés adatnál óvatos affinitás. A filmes és sorozatos adatok nem számítanak bele.")

ov = c.books.overview(user.id)
m = st.columns(6)
m[0].metric("Elolvasott", ov["read"])
m[1].metric("Értékelések", ov["rated"])
m[2].metric("Átlagos értékelés", f"{ov['mean']:.2f}" if ov["mean"] is not None else "–")
m[3].metric("Most olvasod", ov["reading"])
m[4].metric("Olvasandó", ov["to_read"])
m[5].metric("Érdekel", ov["interested"])

ratings = c.books.user_ratings(user.id)
profile = c.book_recs.profile(user.id) if c.book_recs.catalog_size() else None

if profile is not None and (profile.interested or profile.watchlist or profile.explicit_genres):
    st.subheader("Mi érdekel (az érdeklődés-jelöléseid alapján)")
    counts = Counter(g for b in c.books.get_books(sorted(profile.interested | profile.watchlist))
                     for g in (b.genres or []))
    if counts:
        top = counts.most_common(10)
        st.plotly_chart(charts.bar([BOOK_GENRE_NAMES.get(g, "?") for g, _ in top], [n for _, n in top],
                                   "Műfajok az érdekesnek jelölt és olvasandó könyveid között", "", "Könyvek",
                                   horizontal=True, hover="%{y}: %{x} könyv<extra></extra>",
                                   height=60 + 28 * len(top)), key="book_interest")

if not ratings:
    st.info("Még nincs könyvértékelésed – amint értékelsz néhány olvasott könyvet, itt megjelenik, mit tanult rólad "
            "a rendszer.")
    st.stop()

dist = Counter(int(round(r.score)) for r in ratings)
st.plotly_chart(charts.bar(list(range(1, 11)), [dist.get(i, 0) for i in range(1, 11)], "Értékeléseid eloszlása",
                           "Pontszám", "Könyvek száma", hover="%{x} pont: %{y} könyv<extra></extra>"), key="bdist")

genre_scores: dict[int, list[float]] = defaultdict(list)
author_scores: dict[int, list[float]] = defaultdict(list)
author_names: dict[int, str] = {}
for r in ratings:
    for g in r.book.genres or []:
        genre_scores[g].append(r.score)
    for a in (r.book.authors or [])[:3]:
        if a.get("id"):
            author_scores[int(a["id"])].append(r.score)
            author_names[int(a["id"])] = a.get("name", "?")

col1, col2 = st.columns(2)
with col1:
    st.subheader("Műfajok")
    rows = [{"Műfaj": BOOK_GENRE_NAMES.get(g, "?"), "Értékelt könyvek": len(s),
             "Megfigyelt átlag": round(float(np.mean(s)), 2),
             "Becsült affinitás": round(profile.genre_affinity[g], 2) if profile and g in profile.genre_affinity
             else None} for g, s in genre_scores.items()]
    st.dataframe(pd.DataFrame(rows).sort_values("Értékelt könyvek", ascending=False) if rows else pd.DataFrame(),
                 hide_index=True, width="stretch")
with col2:
    st.subheader("Szerzők")
    rows = [{"Szerző": author_names[a], "Értékelt könyvek": len(s), "Megfigyelt átlag": round(float(np.mean(s)), 2),
             "Becsült affinitás": round(profile.director_affinity[a], 2) if profile and a in profile.director_affinity
             else None} for a, s in author_scores.items()]
    st.dataframe(pd.DataFrame(rows).sort_values(["Értékelt könyvek", "Megfigyelt átlag"], ascending=False).head(20)
                 if rows else pd.DataFrame(), hide_index=True, width="stretch")

if profile is not None:
    st.write(f"Személyre szabottság mértéke: **{profile.confidence:.0%}** (kevés adatnál az ajánlás inkább a "
             "népszerűségen, az érdeklődés-jelöléseken és a kedvelt műfajokon alapul).")
    if profile.aspect_preference:
        st.subheader("Részletes szempontok (becslés)")
        aspects = pd.DataFrame([{"Szempont": ALL_ASPECT_LABELS.get(k, k), "Becsült fontosság (−1…+1)": round(v, 2),
                                 "Részletes értékelések": profile.aspect_stats.get(k, (0,))[0]}
                                for k, v in profile.aspect_preference.items()])
        st.dataframe(aspects.sort_values("Becsült fontosság (−1…+1)", ascending=False), hide_index=True,
                     width="stretch")
