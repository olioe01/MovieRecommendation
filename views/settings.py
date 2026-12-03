import json

import pandas as pd
import streamlit as st

from ai.evaluation import MODEL_LABELS_HU
from components.state import current_user_id, flash, get_container
from services.tmdb_service import LIST_SOURCES, TMDBError
from services.user_service import UserServiceError

c = get_container()
st.title("Beállítások")

tabs = st.tabs([":material/person: Profilok", ":material/tune: Ízlés", ":material/movie: Filmadatbázis",
                ":material/hub: Embeddingek", ":material/model_training: MI-modell",
                ":material/swap_vert: Import / Export", ":material/build: Rendszer",
                ":material/menu_book: Könyvadatbázis"])
user_id = current_user_id()
user = c.users.get_user(user_id) if user_id else None

# --- Profilok -----------------------------------------------------------------------
with tabs[0]:
    from components.auth import web_mode

    users = c.users.list_users()
    if web_mode():  # a weboldalon mindenki csak a saját profilját kezelheti
        users = [u for u in users if u.id == user_id]
    st.write(f"{len(users)} profil. Minden profil saját értékeléseket, listákat és ízlésprofilt tárol.")
    for u in users:
        with st.container(border=True):
            col1, col2, col3 = st.columns([3, 2, 1])
            new_name = col1.text_input("Név", u.name, key=f"name_{u.id}", label_visibility="collapsed")
            if col2.button("Átnevezés", key=f"ren_{u.id}", disabled=new_name == u.name):
                try:
                    c.users.rename_user(u.id, new_name)
                    flash("Profil átnevezve.")
                    st.rerun()
                except UserServiceError as exc:
                    st.error(str(exc))
            with col3:
                from components.profile_delete import delete_profile_popover

                delete_profile_popover(u.id, u.name, key=f"set_{u.id}")

# --- Ízlés --------------------------------------------------------------------------
with tabs[1]:
    if not user:
        st.info("Válassz profilt.")
    else:
        genres = c.movies.genre_map()
        prefs = c.users.genre_preferences(user.id)
        with st.form("genre_prefs"):
            st.write(f"**{user.name}** kifejezett műfaji preferenciái. Kevés értékelésnél ezek erősen, később "
                     "mérsékelten befolyásolják az ajánlást (a nem kedvelt műfaj figyelmeztetést és büntetést kap).")
            liked = st.multiselect("Kedvelt műfajok", list(genres), format_func=genres.get,
                                   default=[g for g, v in prefs.items() if v > 0 and g in genres])
            disliked = st.multiselect("Nem kedvelt műfajok", list(genres), format_func=genres.get,
                                      default=[g for g, v in prefs.items() if v < 0 and g in genres])
            if st.form_submit_button("Mentés", type="primary"):
                try:
                    c.users.set_genre_preferences(user.id, liked, disliked)
                    flash("Műfaji preferenciák mentve.")
                    st.rerun()
                except UserServiceError as exc:
                    st.error(str(exc))

# --- Filmadatbázis (TMDB import) ----------------------------------------------------
with tabs[2]:
    counts = c.movies.counts()
    k = st.columns(4)
    k[0].metric("Filmek", counts["total"])
    k[1].metric("Részletes adattal", counts["detailed"])
    k[2].metric("Embeddinggel", counts["embedded"])
    k[3].metric("Műfajok", counts["genres"])
    with st.expander("Kapcsolatok: közös adatbázis és TMDB-kulcs", expanded=not c.online,
                     icon=":material/link:"):
        from components.setup_wizard import render_connection_forms

        render_connection_forms()
    if not c.online:
        st.info("TMDB-kulcs nélkül új filmeket nem lehet letölteni (a már letöltött filmek így is használhatók).")
    else:
        st.markdown("A lista oldalanként 20 filmet vagy sorozatot tartalmaz (a „Sorozatok: …” források "
                    "sorozatokat töltenek le). Az import **folytatható**: a következő futás onnan "
                    "indul, ahol az előző abbahagyta. Meglévő filmek nem duplikálódnak, a részletes adatokat "
                    "csak a hiányzó filmekhez kérjük le.")
        with st.form("import_form"):
            col1, col2 = st.columns(2)
            source = col1.selectbox("Forrás", list(LIST_SOURCES), format_func=lambda s: LIST_SOURCES[s]["label"])
            pages = col2.number_input("Oldalak száma ebben a futásban", 1, 500, 25,
                                      help="25 oldal ≈ 500 film/sorozat. A TMDB legfeljebb 500 oldalt ad forrásonként. "
                                           "A sorozatok részeit nem itt, hanem első megnyitáskor töltjük le.")
            embed_after = st.checkbox("Import után embeddingek generálása", value=True)
            run = st.form_submit_button("Import indítása / folytatása", type="primary")
        if run:
            progress = st.progress(0.0, text="Indítás…")

            def on_progress(stage: str, done: int, total: int) -> None:
                progress.progress(min(done / max(total, 1), 1.0), text=f"{stage}: {done}/{total}")

            try:
                report = c.importer.run_import(source, int(pages), progress=on_progress)
                st.success(f"Kész: {report.pages_fetched} oldal, {report.new_movies} új elem, "
                           f"{report.details_fetched} részletes adatlap. API-hívások összesen: {report.api_requests}.")
                if report.errors:
                    with st.expander(f"{len(report.errors)} hiba"):
                        st.write(report.errors[:50])
                if embed_after:
                    total = c.embeddings.pending_count()
                    bar = st.progress(0.0, text="Embeddingek…")
                    c.embeddings.generate_missing(progress=lambda d, t: bar.progress(d / max(t, 1),
                                                                                    text=f"Embeddingek: {d}/{t}"))
                    st.success(f"{total} embedding elkészült.")
            except TMDBError as exc:
                st.error(f"TMDB-hiba: {exc}")
        col1, col2 = st.columns(2)
        with col1:
            st.markdown("**Hiányzó részletek pótlása**")
            if st.button("Hiányzó adatlapok letöltése"):
                with st.spinner("Letöltés…"):
                    report = c.importer.fetch_missing_details()
                st.success(f"{report.details_fetched} adatlap letöltve, {len(report.failed)} sikertelen.")
        with col2:
            st.markdown("**Meglévő adatbázis frissítése**")
            days = st.number_input("Ennél régebbi adatlapok (nap)", 1, 365, 30)
            limit = st.number_input("Legfeljebb ennyi film", 10, 20000, 500, 50)
            if st.button("Frissítés"):
                with st.spinner("Frissítés…"):
                    report = c.importer.refresh_stale(int(days), int(limit))
                st.success(f"{report.details_fetched} film frissítve. A megváltozott szövegű filmek embeddingje "
                           "újragenerálásra vár.")
        jobs = c.importer.job_states()
        if jobs:
            st.markdown("**Importfeladatok állapota**")
            df = pd.DataFrame(jobs)[["label", "status", "next_page", "total_pages", "imported_count", "updated_at"]]
            df.columns = ["Forrás", "Állapot", "Következő oldal", "Összes oldal", "Új filmek", "Frissítve"]
            st.dataframe(df, hide_index=True, width="stretch")
            reset = st.selectbox("Feladat visszaállítása az 1. oldalra", [j["source"] for j in jobs],
                                 format_func=lambda s: LIST_SOURCES.get(s, {}).get("label", s))
            if st.button("Visszaállítás"):
                c.importer.reset_job(reset)
                st.rerun()

# --- Embeddingek ----------------------------------------------------------------------
with tabs[3]:
    pending = c.embeddings.pending_count()
    st.write(f"Modell: **{c.settings.embedding_model_name}** (helyi, CPU). Embedding nélküli filmek: **{pending}**.")
    st.caption("A filmek angol címe, műfajai, TMDB-kulcsszavai és leírása kerül vektorrá alakításra. Az "
               "embeddingek egyszer készülnek el és az adatbázisban tárolódnak; csak akkor számolódnak újra, "
               "ha a film szövege megváltozik vagy másik modellre váltasz.")
    if st.button("Hiányzó embeddingek generálása", type="primary", disabled=pending == 0):
        bar = st.progress(0.0, text="Modell betöltése…")
        done = c.embeddings.generate_missing(progress=lambda d, t: bar.progress(d / max(t, 1), text=f"{d}/{t}"))
        st.success(f"{done} embedding elkészült.")

# --- MI-modell ------------------------------------------------------------------------
with tabs[4]:
    if not user:
        st.info("Válassz profilt.")
    else:
        ML_MEDIA = {"movie": "Filmek", "tv": "Sorozatok", "book": "Könyvek"}
        ml_media = st.segmented_control("Melyik rész modellje?", list(ML_MEDIA), format_func=ML_MEDIA.get,
                                        default="movie", key="ml_media") or "movie"
        if ml_media == "book":
            service = c.book_recs
            n = len(c.books.user_ratings(user.id))

            def train():
                return service.train_user_model(user.id)

            def active():
                return service.active_model(user.id)

            def deactivate():
                service.deactivate_model(user.id)

            def history():
                return service.model_history(user.id)
        else:
            service = c.recommendations
            n = len(c.ratings.user_ratings(user.id, ml_media))

            def train():
                return service.train_user_model(user.id, ml_media)

            def active():
                return service.active_model(user.id, ml_media)

            def deactivate():
                service.deactivate_model(user.id, ml_media)

            def history():
                return service.model_history(user.id, ml_media)
        need = c.settings.min_ratings_for_ml
        st.markdown(f"Mindhárom résznek (filmek, sorozatok, könyvek) **saját modellje** van, és csak a saját "
                    f"értékeléseiből tanul. Az **alapmodell** (embedding-kNN + műfaj-/személy-/kulcsszó-affinitás) "
                    f"mindig működik. Legalább **{need}** értékelés után betanítható egy **Random Forest Regressor**, "
                    f"amely a várható értékelésedet becsli. Ez csak akkor aktiválódik, ha rögzített véletlenmaggal "
                    f"({c.settings.random_seed}) végzett 5-szörös keresztvalidációban legalább "
                    f"{c.settings.ml_improvement_threshold:.0%}-kal kisebb RMSE-t ér el az alapmodellnél.")
        st.write(f"{user.name} értékelései ebben a részben: **{n}**")
        col1, col2 = st.columns(2)
        if col1.button("Kiértékelés és tanítás", type="primary", disabled=n < need):
            with st.spinner("Keresztvalidáció és tanítás…"):
                report = train()
            st.session_state["_last_eval"] = (ml_media, report)
        model, model_type = active()
        if model is not None and col2.button("Visszaállás az alapmodellre"):
            deactivate()
            st.rerun()
        st.write(f"Aktív modell: **{MODEL_LABELS_HU.get(model_type, model_type)}**")
        stored = st.session_state.get("_last_eval")
        if stored and stored[0] == ml_media and stored[1].user_id == user.id:
            report = stored[1]
            (st.success if report.accepted else st.info)(report.message)
            if report.metrics:
                df = pd.DataFrame(report.metrics).T.rename(index=MODEL_LABELS_HU)
                df.columns = ["RMSE", "MAE", "Spearman-ρ"]
                st.dataframe(df.style.format("{:.3f}"), width="stretch")
        past = history()
        if past:
            st.markdown("**Korábbi tanítások**")
            st.dataframe(pd.DataFrame([{
                "Időpont": h.trained_at, "Eredmény": MODEL_LABELS_HU.get(h.model_type, h.model_type),
                "Aktív": h.is_active, "Értékelések": h.n_ratings,
                "RMSE (alap)": h.metrics.get("metrics", {}).get("baseline", {}).get("rmse"),
                "RMSE (RF)": h.metrics.get("metrics", {}).get("random_forest", {}).get("rmse"),
            } for h in past]), hide_index=True, width="stretch")

# --- Import / Export ------------------------------------------------------------------
with tabs[5]:
    if user:
        st.subheader(f"{user.name} adatai")
        col1, col2 = st.columns(2)
        col1.download_button("Teljes profil exportálása (JSON)", c.exports.export_user_json(user.id),
                             file_name=f"profil_{user.name}.json", mime="application/json")
        col2.download_button("Értékelések exportálása (CSV)", c.exports.export_ratings_csv(user.id),
                             file_name=f"ertekelesek_{user.name}.csv", mime="text/csv")
        uploaded = st.file_uploader("Importálás ebbe a profilba (JSON-profil vagy CSV: tmdb_id/title, score, …)",
                                    type=["json", "csv"], key="user_import")
        if uploaded is not None and st.button("Importálás"):
            content = uploaded.getvalue().decode("utf-8-sig")
            try:
                with st.spinner("Importálás…"):
                    result = (c.exports.import_user_json(user.id, content) if uploaded.name.endswith(".json")
                              else c.exports.import_ratings_csv(user.id, content))
                    c.embeddings.generate_missing()
                st.success(f"{result.imported} értékelés importálva, {result.skipped} kihagyva, "
                           f"{result.fetched_from_tmdb} film letöltve a TMDB-ről.")
                if result.problems:
                    with st.expander("Problémák"):
                        st.write(result.problems[:100])
            except (ValueError, json.JSONDecodeError) as exc:
                st.error(f"Hibás fájl: {exc}")
    st.subheader("Filmkatalógus")
    st.caption("A katalógus-JSON tartalmazza a részletes filmadatokat (embedding nélkül), így egy másik gépen "
               "API-kulcs nélkül is betölthető.")
    if st.button("Katalógusexport előkészítése"):
        st.session_state["_catalog_json"] = c.exports.export_movies_json()
        st.session_state["_catalog_csv"] = c.exports.export_movies_csv()
    if "_catalog_json" in st.session_state:
        col1, col2 = st.columns(2)
        col1.download_button("Katalógus (JSON)", st.session_state["_catalog_json"], file_name="katalogus.json",
                             mime="application/json")
        col2.download_button("Katalógus (CSV)", st.session_state["_catalog_csv"], file_name="katalogus.csv",
                             mime="text/csv")
    catalog_file = st.file_uploader("Katalógus importálása (JSON)", type=["json"], key="catalog_import")
    if catalog_file is not None and st.button("Katalógus importálása"):
        try:
            with st.spinner("Importálás és embeddingek generálása…"):
                result = c.exports.import_movies_json(catalog_file.getvalue().decode("utf-8"))
                c.embeddings.generate_missing()
            st.success(f"{result.imported} film importálva.")
        except (ValueError, json.JSONDecodeError) as exc:
            st.error(f"Hibás fájl: {exc}")

# --- Rendszer ------------------------------------------------------------------------
with tabs[6]:
    s = c.settings
    from core.version import APP_VERSION

    st.json({
        "Programverzió": APP_VERSION,
        "Szinkron állapota": {"local": "csak helyi", "shared": "szinkronizálva", "outdated":
                              f"helyi (a felhős adatokat v{c.sync.shared_version} használja)",
                              "offline": "helyi (nincs kapcsolat)"}[c.sync.mode],
        "Helyi adatbázis (filmek, listák, haladás)": c.db.display_url,
        "Felhő (csak profilok és értékelések)": c.cloud.cloud.display_url if c.cloud else "nincs",
        "Utolsó szinkron": str(c.sync.last_sync or "–"), "Adatkönyvtár": str(s.data_dir), "TMDB elérhető": c.online,
        "TMDB nyelv": s.tmdb_language, "TMDB kérés/mp": s.tmdb_requests_per_second,
        "Párhuzamos letöltések": s.tmdb_max_workers, "Embeddingmodell": s.embedding_model_name,
        "Min. értékelés ML-hez": s.min_ratings_for_ml, "Véletlenmag": s.random_seed,
        "Naplófájl": str(s.logs_dir / "app.log"),
    })
    if st.button("Gyorsítótárak ürítése"):
        st.cache_resource.clear()
        st.rerun()

# --- Könyvadatbázis (Open Library) -----------------------------------------------------
with tabs[7]:
    from components.state import render_book_starter
    from services.book_service import BOOK_SOURCES, BookError

    book_counts = c.books.counts()
    k = st.columns(4)
    k[0].metric("Könyvek", book_counts["total"])
    k[1].metric("Leírással", book_counts["detailed"])
    k[2].metric("Ajánlásra kész", book_counts["embedded"])
    k[3].metric("Magyarul is megjelent", book_counts["hungarian"])
    st.caption("A könyvadatok az Open Libraryből (openlibrary.org) jönnek – ingyenes, API-kulcs nem kell. A könyvek "
               "teljesen külön vannak a filmektől: saját értékelések, listák és ajánló. A leírások többnyire "
               "angolul érhetők el; a magyar címet ott mutatjuk, ahol az Open Library ismeri a magyar kiadást.")
    if book_counts["total"] == 0:
        render_book_starter()
    else:
        with st.form("book_import_form"):
            col1, col2 = st.columns(2)
            source = col1.selectbox("Forrás", list(BOOK_SOURCES), format_func=lambda key: BOOK_SOURCES[key][0])
            pages = col2.number_input("Oldalak (100 könyv/oldal)", 1, 50, 2,
                                      help="Az import folytatható: a következő futás onnan indul, ahol az előző "
                                           "abbahagyta. A meglévő könyvek nem duplikálódnak.")
            run_books = st.form_submit_button("Import indítása / folytatása", type="primary")
        if run_books:
            bar = st.progress(0.0, text="Indítás…")
            try:
                report = c.books.run_import(source, int(pages), progress=lambda stage, d, t: bar.progress(
                    min(d / max(t, 1), 1.0), text=f"{stage}: {d}/{t}"))
                st.success(f"Kész: {report.pages} oldal, {report.new_books} új könyv, {report.embedded} vektor. "
                           "A leírások a háttérben töltődnek le.")
                for error in report.errors:
                    st.warning(error)
            except BookError as exc:
                st.error(str(exc))
        col1, col2 = st.columns(2)
        with col1:
            missing = book_counts["total"] - book_counts["detailed"]
            st.markdown(f"**Hiányzó leírások:** {missing}")
            if st.button("Leírások letöltése most", disabled=missing == 0):
                bar = st.progress(0.0, text="Letöltés…")
                done = c.books.fetch_missing_details(progress=lambda d, t: bar.progress(min(d / max(t, 1), 1.0),
                                                                                         text=f"{d}/{t}"))
                st.success(f"{done} adatlap letöltve.")
        with col2:
            pending_books = c.books.pending_embeddings()
            st.markdown(f"**Vektorra váró könyvek:** {pending_books}")
            if st.button("Könyvvektorok elkészítése", disabled=pending_books == 0):
                bar = st.progress(0.0, text="Modell betöltése…")
                done = c.books.generate_missing_embeddings(progress=lambda d, t: bar.progress(
                    min(d / max(t, 1), 1.0), text=f"{d}/{t}"))
                st.success(f"{done} könyvvektor elkészült.")
        jobs = c.books.job_states()
        if jobs:
            st.markdown("**Könyvimport állapota**")
            df = pd.DataFrame(jobs)[["label", "status", "next_page", "total_pages", "imported_count", "updated_at"]]
            df.columns = ["Forrás", "Állapot", "Következő oldal", "Összes oldal", "Új könyvek", "Frissítve"]
            st.dataframe(df, hide_index=True, width="stretch")
