"""Könyvek: Open Library-import, ajánlás csak a könyves jelzésekből, listák, haladás, szinkron."""
from __future__ import annotations

import pytest

from ai.recommender import RecommendationRequest
from core.book_genres import BOOK_HUNGARIAN, classify, clean_subjects
from core.constants import GENRE_FANTASY, GENRE_MYSTERY, BookList
from services.openlibrary import parse_search_doc, parse_work, work_number


@pytest.fixture
def library(container):
    report = container.books.run_import("book:popular", pages=1)
    container.books.run_import("book:science", pages=1)
    assert report.new_books > 0
    return container


def ids(c, cluster):
    return sorted(b.id for b in c.books.search(query=f"{cluster.title()} Book", limit=100))


def test_parse_open_library_documents(fake_openlibrary):
    doc = fake_openlibrary.books[5001]["doc"]
    data = parse_search_doc(doc)
    assert data["id"] == 5001 and data["title_hu"] == "Fantasy könyv 0" and data["has_hungarian"]
    assert data["authors"] == [{"id": 900, "name": "Author fantasy 0"}]
    assert data["rating_average"] == pytest.approx(6.4)
    assert work_number("/works/OL82563W") == 82563
    assert parse_work({"description": "Text.\n----------\nSource: x"})["description"] == "Text."
    assert parse_work({"description": {"value": "See [this][1]\n\n[1]: http://x"}})["description"] == "See this"


def test_genres_and_subjects_are_cleaned():
    subjects = ["Fiction", "Magic, fiction", "collectionid:nyt2020s", "Wizards", "New York Times bestseller",
                "Reading Level-Grade 9", "Hungarian fiction"]
    assert clean_subjects(subjects) == ["magic", "wizards", "hungarian fiction"]
    genres = classify(subjects)
    assert GENRE_FANTASY in genres and BOOK_HUNGARIAN in genres
    assert GENRE_MYSTERY in classify(["Detective and mystery stories"])


def test_import_is_resumable_and_deduplicated(library):
    c = library
    counts = c.books.counts()
    assert counts["total"] == 40 and counts["embedded"] == 40
    assert counts["detailed"] == 40  # tesztben a leírások szinkron töltődnek le
    book = c.books.get_book(5001)
    assert book.title == "Fantasy könyv 0" and book.original_title == "Fantasy Book 0"
    assert "magic" in book.description and GENRE_FANTASY in book.genres
    before = c.books.counts()["total"]
    c.books.run_import("book:popular", pages=1)   # a következő oldal üres → nem duplikál
    assert c.books.counts()["total"] == before
    assert {j["source"] for j in c.books.job_states()} == {"book:popular", "book:science"}


def test_book_recommendations_learn_only_from_books(library, loaded):
    c = library
    user = c.users.create_user("Olvasó")
    # Filmes értékelések: nem befolyásolhatják a könyvajánlást
    for movie in c.movies.search(query="Romance Film", limit=5):
        c.ratings.rate(user.id, movie.id, 10)
    assert c.book_recs.profile(user.id).n_ratings == 0
    for book_id in ids(c, "fantasy")[:4]:
        c.books.rate(user.id, book_id, 9)
    for book_id in ids(c, "romance")[:3]:
        c.books.rate(user.id, book_id, 2)
    profile = c.book_recs.profile(user.id)
    assert profile.n_ratings == 7
    recs = c.book_recs.recommend(user.id, RecommendationRequest(limit=6, diversify=False))
    assert recs and set(r.movie_id for r in recs[:3]) <= set(ids(c, "fantasy"))
    assert not {r.movie_id for r in recs} & set(ids(c, "fantasy")[:4])   # az olvasottakat nem ajánlja
    assert any("könyveidhez" in reason for reason in recs[0].reasons)
    # A filmes profil sem tud a könyvekről
    assert c.recommendations.profile(user.id, "movie").n_ratings == 5


def test_interest_marks_drive_cold_start(library):
    c = library
    user = c.users.create_user("Kezdő")
    for book_id in ids(c, "mystery")[:4]:
        c.books.add_to_list(user.id, book_id, BookList.INTERESTED)
    for book_id in ids(c, "science")[:3]:
        c.books.add_to_list(user.id, book_id, BookList.DISMISSED)
    recs = c.book_recs.recommend(user.id, RecommendationRequest(limit=5, diversify=False))
    mystery = set(ids(c, "mystery"))
    assert sum(r.movie_id in mystery for r in recs) >= 3
    assert not {r.movie_id for r in recs} & set(ids(c, "science")[:3])
    assert any("érdekesnek jelöltél" in reason for r in recs for reason in r.reasons)
    sections = [title for title, _ in c.book_recs.home_sections(user.id, per_row=4)]
    assert sections[0] == "Neked ajánlott könyvek" and any(t.startswith("Mert érdekel") for t in sections)


def test_lists_progress_and_rating_states(library):
    c = library
    user = c.users.create_user("Lista")
    book = c.books.get_book(ids(c, "fantasy")[0])
    c.books.add_to_list(user.id, book.id, BookList.TO_READ)
    c.books.start_reading(user.id, book.id)
    assert c.books.statuses(user.id, book.id) == {"reading"}
    c.books.set_page(user.id, book.id, book.pages // 2)
    assert c.books.reading_progress(user.id)[book.id] == pytest.approx(0.5, abs=0.01)
    assert book.id in c.book_recs.profile(user.id).seen_ids   # olvasás alatt: nem ajánljuk
    c.books.rate(user.id, book.id, 8, aspects={"style": 9, "story": 7}, review="Jó")
    assert c.books.statuses(user.id, book.id) == {"read", "rated"}
    assert c.book_recs.profile(user.id).aspect_preference["style"] > 0
    with pytest.raises(ValueError):
        c.books.rate(user.id, book.id, 11)
    with pytest.raises(ValueError):
        c.books.rate(user.id, book.id, 5, aspects={"nincs_ilyen": 3})
    other = ids(c, "fantasy")[1]
    c.books.add_to_list(user.id, other, BookList.DNF)
    assert other in c.book_recs.profile(user.id).dismissed


def test_onboarding_prefers_known_and_hungarian(library):
    c = library
    picks = c.books.onboarding_candidates(6)
    assert len(picks) == 6 and len({b.id for b in picks}) == 6
    assert sum(b.has_hungarian for b in picks) >= 4
    fantasy_only = c.books.onboarding_candidates(5, genre_ids=[GENRE_FANTASY])
    assert all(GENRE_FANTASY in b.genres for b in fantasy_only)


def test_online_search_imports_books(container, fake_openlibrary):
    c = container
    found = c.books.search_online("Mystery Book 3")
    assert [b.id for b in found] == [5014]
    assert c.books.get_book(5014).embedding is not None
    assert c.books.search(query="Author mystery")   # szerzőre is keres


def test_mood_and_query_on_books(library):
    c = library
    user = c.users.create_user("Hangulat")
    recs = c.book_recs.recommend(user.id, RecommendationRequest(
        limit=5, query="rövid fantasy varázslat", context_weight=0.9))
    books = {b.id: b for b in c.books.get_books([r.movie_id for r in recs])}
    assert recs and all((books[r.movie_id].pages or 0) <= 250 for r in recs)   # „rövid” = oldalszám
    assert GENRE_FANTASY in books[recs[0].movie_id].genres


def test_book_model_is_separate(library, settings):
    c = library
    user = c.users.create_user("Modell")
    report = c.book_recs.train_user_model(user.id)
    assert not report.metrics  # kevés értékelés: nem tanít
    assert c.book_recs.active_model(user.id) == (None, "baseline")
    assert c.recommendations.active_model(user.id, "movie") == (None, "baseline")


def test_book_ratings_sync_between_machines(tmp_path):
    from config import Settings
    from core.container import build_container
    from database.cloud_sync import CloudSync
    from tests.conftest import FakeEncoder, FakeOpenLibrary, FakeTMDBClient

    def machine(name):
        folder = tmp_path / name
        folder.mkdir()
        settings = Settings(data_dir=folder, database_url=f"sqlite:///{(folder / 'movies.db').as_posix()}",
                            embedding_model_name="fake-encoder", min_ratings_for_ml=30, random_seed=7)
        c = build_container(settings, encoder=FakeEncoder(), tmdb_client=FakeTMDBClient(), configure_logging=False,
                            openlibrary_client=FakeOpenLibrary())
        c.books.background_details = False
        return c

    cloud = f"sqlite:///{(tmp_path / 'cloud.db').as_posix()}"
    a, b = machine("a"), machine("b")
    a.books.run_import("book:popular", pages=1)
    sa, sb = CloudSync(a.db, cloud), CloudSync(b.db, cloud)
    user = a.users.create_user("Oli")
    a.books.rate(user.id, 5001, 9, review="Varázslatos")
    assert sa.sync().pushed == 2                     # profil + könyvértékelés
    result = sb.sync()
    assert result.pulled == 2 and result.new_books == {5001}
    stub = b.books.get_book(5001)
    assert stub.title == "Fantasy könyv 0" and stub.author_text == "Author fantasy 0"
    oli_b = b.users.list_users()[0]
    assert [(r.book_id, r.score, r.review) for r in b.books.user_ratings(oli_b.id)] == [(5001, 9.0, "Varázslatos")]
    # törlés is átmegy
    b.books.delete_rating(oli_b.id, 5001)
    assert sb.sync().pushed == 1
    sa.sync()
    assert a.books.user_ratings(user.id) == []
