from database.repositories import MovieRepository
from services.tmdb_service import parse_details


def test_parse_details_prefers_hungarian_and_keeps_english(fake_tmdb):
    raw = next(iter(fake_tmdb.movies.values()))
    parsed = parse_details(raw)
    assert parsed["overview"].startswith("Magyar")
    assert parsed["overview_en"].startswith("A ")
    assert any(c["role"] == "director" for c in parsed["credits"])
    assert parsed["keywords"]


def test_full_import_and_no_duplicate_api_calls(container, fake_tmdb):
    report = container.importer.run_import("popular", pages=10)
    total = len(fake_tmdb.movies)
    assert report.new_movies == total
    assert report.details_fetched == total
    counts = container.movies.counts()
    assert counts["total"] == total and counts["detailed"] == total

    detail_calls = len(fake_tmdb.detail_calls)
    # Második futás: semmi új, egyetlen részletes lekérés sem történik.
    container.importer.reset_job("popular")
    report2 = container.importer.run_import("popular", pages=10)
    assert report2.new_movies == 0
    assert len(fake_tmdb.detail_calls) == detail_calls
    assert container.movies.counts()["total"] == total


def test_import_resumes_after_interruption(container, fake_tmdb):
    fake_tmdb.fail_pages = {2}
    container.importer.run_import("popular", pages=5)
    jobs = {j["source"]: j for j in container.importer.job_states()}
    assert jobs["popular"]["status"] == "error"
    assert jobs["popular"]["next_page"] == 2
    fake_tmdb.fail_pages = set()
    container.importer.run_import("popular", pages=5)
    assert ("popular", 1) in fake_tmdb.list_calls
    assert fake_tmdb.list_calls.count(("popular", 1)) == 1  # az 1. oldalt nem kéri újra
    assert container.movies.counts()["total"] == len(fake_tmdb.movies)


def test_stop_flag_interrupts_and_resume_continues(container, fake_tmdb):
    calls = {"n": 0}

    def stop():
        calls["n"] += 1
        return calls["n"] > 1   # egy oldal után megállunk

    container.importer.import_list("popular", pages=5, should_stop=stop)
    jobs = {j["source"]: j for j in container.importer.job_states()}
    assert jobs["popular"]["next_page"] == 2 and jobs["popular"]["status"] == "paused"


def test_changed_text_invalidates_embedding(loaded, fake_tmdb):
    movie_id = next(iter(fake_tmdb.movies))
    fake_tmdb.movies[movie_id]["translations"]["translations"][0]["data"]["overview"] = "Teljesen új leírás"
    loaded.importer.fetch_details([movie_id])
    with loaded.db.session() as session:
        assert MovieRepository(session).get(movie_id).embedding is None
    assert loaded.embeddings.generate_missing() == 1


def test_search_online_imports_missing(container, fake_tmdb):
    movies = container.movies.search_online("Comedy Film 1")
    assert movies and all(m.details_fetched for m in movies[:1])
