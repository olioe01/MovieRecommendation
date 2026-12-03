import streamlit as st

from components import nav
from components.dialogs import rating_form
from components.movie_card import PLACEHOLDER, esc, meta_line
from components.state import flash, get_container, require_user
from core.constants import ListType

c = get_container()
user = require_user()

media = nav.current_media()
noun = "film" if media == "movie" else "sorozat"
st.title(f"{'Film' if media == 'movie' else 'Sorozat'}értékelés")
tab_quick, tab_single = st.tabs([":material/bolt: Gyors értékelés", ":material/search: Keresés és értékelés"])

NOT_SEEN, SEEN = "Nem láttam", "Láttam"
OPTIONS = [NOT_SEEN, SEEN] + [str(i) for i in range(1, 11)]


with tab_quick:
    profile_ratings = len(c.ratings.user_ratings(user.id, media))
    st.markdown(f"Értékelj gyorsan ismert, különböző műfajú {'filmeket' if media == 'movie' else 'sorozatokat'}. "
                "Amit nem láttál, hagyd **„Nem láttam”** állásban – ezek később ajánlhatók maradnak. "
                + ("Sorozatnál mindig a **teljes sorozatot** értékeled. " if media == "tv" else "")
                + f"Az ajánló itt csak a {noun}értékeléseidből tanul; már néhány értékelésből is készül kezdeti "
                "ajánlás.")
    st.progress(min(profile_ratings / 30, 1.0), text=f"{profile_ratings} értékelés (10–30 ajánlott a jó kezdéshez)")

    genres = c.movies.genre_map()
    prefs = c.users.genre_preferences(user.id)
    with st.expander("1. lépés – Kedvelt és nem kedvelt műfajok (opcionális, filmekre és sorozatokra közös)", expanded=not prefs and profile_ratings == 0):
        with st.form(f"genre_prefs_quick_{media}", border=False):
            liked = st.multiselect("Kedvelt műfajok", list(genres), format_func=genres.get,
                                   default=[g for g, v in prefs.items() if v > 0 and g in genres])
            disliked = st.multiselect("Nem kedvelt műfajok", list(genres), format_func=genres.get,
                                      default=[g for g, v in prefs.items() if v < 0 and g in genres])
            if st.form_submit_button("Műfajok mentése"):
                try:
                    c.users.set_genre_preferences(user.id, liked, disliked)
                    flash("Műfaji preferenciák mentve.")
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))

    batch_size = st.select_slider("Ennyi ebben a körben", [10, 15, 20, 30], value=15, key=f"batch_{media}")
    seen_or_skipped = (c.users.seen_movie_ids(user.id, media)
                       | c.users.list_movie_ids(user.id, ListType.NOT_SEEN, media))
    batch_key = ("_onboarding_batch", user.id, batch_size, media)
    if st.session_state.get("_onboarding_key") != batch_key or st.button("Másikat kérek", icon=":material/shuffle:"):
        exclude = list(seen_or_skipped)
        candidates = c.movies.onboarding_candidates(batch_size, exclude=exclude, media_type=media)
        st.session_state["_onboarding_ids"] = [m.id for m in candidates]
        st.session_state["_onboarding_key"] = batch_key
    movies = [m for m in c.movies.get_movies(st.session_state.get("_onboarding_ids", []))
              if m.id not in seen_or_skipped]

    if not movies:
        st.info(f"Nincs több értékelhető ismert {noun}. Tölts le továbbiakat a TMDB-ről, vagy használd a keresőt.")
        source = "tv_most_voted" if media == "tv" else "most_voted"
        if c.online and st.button(f"További 500 ismert {'sorozat' if media == 'tv' else 'film'} letöltése",
                                  icon=":material/download:", type="primary"):
            bar = st.progress(0.0, text="Letöltés a TMDB-ről…")
            report = c.importer.run_import(
                source, 25, progress=lambda stage, d, t: bar.progress(min(d / max(t, 1), 1.0),
                                                                            text=f"{stage}: {d}/{t}"))
            c.embeddings.generate_missing(progress=lambda d, t: bar.progress(d / max(t, 1),
                                                                            text=f"Embeddingek: {d}/{t}"))
            st.session_state.pop("_onboarding_key", None)
            flash(f"{report.new_movies} új {'sorozat' if media == 'tv' else 'film'} letöltve.", "🎬")
            st.rerun()
    else:
        with st.form(f"onboarding_form_{media}"):
            per_row = 5
            choices: dict[int, str] = {}
            for start in range(0, len(movies), per_row):
                cols = st.columns(per_row)
                for col, movie in zip(cols, movies[start:start + per_row]):
                    with col:
                        st.markdown(f"<div class='poster-card'><img src='{esc(movie.poster_url('w342') or PLACEHOLDER)}'/>"
                                    f"</div><div class='card-title'>{esc(movie.title)}</div>"
                                    f"<div class='card-meta'>{esc(meta_line(movie, 1))}</div>", unsafe_allow_html=True)
                        choices[movie.id] = st.select_slider("Értékelés", OPTIONS, value=NOT_SEEN,
                                                             key=f"ob_{movie.id}", label_visibility="collapsed")
            if st.form_submit_button("Mentés és tovább", type="primary", width="stretch"):
                rated = skipped = watched = 0
                for movie_id, choice in choices.items():
                    if choice == NOT_SEEN:
                        c.users.add_to_list(user.id, movie_id, ListType.NOT_SEEN)
                        skipped += 1
                    elif choice == SEEN:
                        c.users.add_to_list(user.id, movie_id, ListType.WATCHED)
                        watched += 1
                    else:
                        c.ratings.rate(user.id, movie_id, int(choice), source="onboarding")
                        rated += 1
                total = len(c.ratings.user_ratings(user.id, media))
                if total >= 10:
                    c.users.set_onboarding_completed(user.id)
                st.session_state.pop("_onboarding_key", None)
                flash(f"{rated} értékelés, {watched} megnézett, {skipped} nem látott rögzítve. "
                      f"Összesen {total} {noun}értékelésed van.", "⭐")
                st.rerun()

with tab_single:
    query = st.text_input("Cím", placeholder=f"Kezdd el gépelni a {noun} címét…", key=f"rate_query_{media}")
    if query:
        results = c.movies.search(query=query, limit=20, media_type=media)
        if not results and c.online and st.button("Keresés a TMDB-n"):
            with st.spinner("Keresés…"):
                results = [m for m in c.movies.search_online(query, media=media) if m.is_tv == (media == "tv")]
                c.embeddings.generate_missing(limit=30)
        if results:
            labels = {m.id: f"{m.title} ({m.release_year or '?'})" + (" – sorozat" if m.is_tv else "") +
                      (f" – {m.original_title}" if m.original_title and m.original_title != m.title else "")
                      for m in results}
            movie_id = st.selectbox("Találatok", list(labels), format_func=labels.get, key=f"rate_pick_{media}")
            movie = next(m for m in results if m.id == movie_id)
            left, right = st.columns([1, 3])
            left.markdown(f"<div class='poster-card'><img src='{esc(movie.poster_url('w342') or PLACEHOLDER)}'/></div>",
                          unsafe_allow_html=True)
            with right:
                st.markdown(f"<div class='detail-title'>{esc(movie.title)}</div>"
                            f"<div class='detail-meta'>{esc(meta_line(movie, 4))}</div>", unsafe_allow_html=True)
                rating_form(movie.id, key=f"page_{movie.id}")
                if movie.is_tv and st.button("Hol tartok? (részek pipálása)", icon=":material/checklist:",
                                             key=f"rate_eps_{movie.id}"):
                    st.session_state["pending_dialog"] = ("episodes", movie.id)
                    st.rerun()
        else:
            st.info("Nincs találat a helyi adatbázisban.")
