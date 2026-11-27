import json

import pytest

from core.constants import ListType
from services.rating_service import RatingError
from services.user_service import UserServiceError
from tests.conftest import cluster_ids


def test_user_profiles_are_separate(loaded):
    a = loaded.users.create_user("Első")
    b = loaded.users.create_user("Második")
    movie = cluster_ids(loaded, "comedy")[0]
    loaded.ratings.rate(a.id, movie, 9)
    assert loaded.ratings.get_rating(b.id, movie) is None
    with pytest.raises(UserServiceError):
        loaded.users.create_user("első")  # kis-/nagybetű nem számít


def test_rating_validation_and_aspects(loaded):
    user = loaded.users.create_user("Értékelő")
    movie = cluster_ids(loaded, "thriller")[0]
    with pytest.raises(RatingError):
        loaded.ratings.rate(user.id, movie, 11)
    with pytest.raises(RatingError):
        loaded.ratings.rate(user.id, movie, 8, aspects={"ismeretlen": 5})
    loaded.ratings.rate(user.id, movie, 8, aspects={"plot_twist": 10, "humor": None}, review="  Szuper!  ")
    r = loaded.ratings.get_rating(user.id, movie)
    assert r.aspects == {"plot_twist": 10} and r.review == "Szuper!"
    assert ListType.WATCHED.value in loaded.users.statuses(user.id, movie)
    profile = loaded.recommendations.profile(user.id)
    assert profile.aspect_preference["plot_twist"] > 0


def test_lists_and_watchlist_cleanup(loaded):
    user = loaded.users.create_user("Listás")
    movie = cluster_ids(loaded, "scifi")[1]
    loaded.users.add_to_list(user.id, movie, ListType.WATCHLIST)
    assert movie in loaded.users.list_movie_ids(user.id, ListType.WATCHLIST)
    loaded.ratings.rate(user.id, movie, 7)
    assert movie not in loaded.users.list_movie_ids(user.id, ListType.WATCHLIST)
    assert loaded.users.toggle(user.id, movie, ListType.FAVORITE) is True
    assert loaded.users.toggle(user.id, movie, ListType.FAVORITE) is False


def test_onboarding_candidates_are_diverse(loaded):
    movies = loaded.movies.onboarding_candidates(10)
    assert len(movies) == 10
    genres = {g.id for m in movies for g in m.genres}
    assert len(genres) >= 4


def test_export_import_roundtrip(loaded):
    src = loaded.users.create_user("Forrás")
    ids = cluster_ids(loaded, "romance")[:3]
    loaded.ratings.rate(src.id, ids[0], 9, aspects={"romance": 10}, review="Gyönyörű")
    loaded.ratings.rate(src.id, ids[1], 4)
    loaded.users.add_to_list(src.id, ids[2], ListType.WATCHLIST)
    loaded.users.set_genre_preferences(src.id, [10749], [27])

    data = loaded.exports.export_user_json(src.id)
    dst = loaded.users.create_user("Cél")
    result = loaded.exports.import_user_json(dst.id, data)
    assert result.imported == 2
    assert loaded.ratings.get_rating(dst.id, ids[0]).aspects == {"romance": 10}
    assert ids[2] in loaded.users.list_movie_ids(dst.id, ListType.WATCHLIST)
    assert loaded.users.genre_preferences(dst.id) == {10749: 1, 27: -1}

    csv_text = loaded.exports.export_ratings_csv(src.id)
    third = loaded.users.create_user("CSV")
    res = loaded.exports.import_ratings_csv(third.id, csv_text)
    assert res.imported == 2 and res.skipped == 0


def test_csv_import_by_title(loaded):
    user = loaded.users.create_user("Címes")
    res = loaded.exports.import_ratings_csv(user.id, "title,score\nHorror Film 2,3\nNemlétező film xyz,5\n")
    assert res.imported == 1 and res.skipped == 1


def test_movie_catalog_export_import(loaded, settings, tmp_path):
    from config import Settings
    from core.container import build_container
    from tests.conftest import FakeEncoder

    payload = loaded.exports.export_movies_json()
    other = build_container(Settings(data_dir=tmp_path / "o", database_url=f"sqlite:///{(tmp_path / 'o.db').as_posix()}",
                                     embedding_model_name="fake-encoder"),
                            encoder=FakeEncoder(), tmdb_client=None, configure_logging=False)
    res = other.exports.import_movies_json(payload)
    assert res.imported == len(json.loads(payload)["movies"])
    assert other.embeddings.generate_missing() == res.imported
    assert other.recommendations.catalog_size() == res.imported


def test_statistics(loaded):
    user = loaded.users.create_user("Stat")
    for i, movie in enumerate(cluster_ids(loaded, "thriller")[:6]):
        loaded.ratings.rate(user.id, movie, 6 + i % 4)
    ov = loaded.stats.overview(user.id)
    assert ov["rated"] == 6 and ov["watched"] == 6
    assert loaded.stats.rating_distribution(user.id)["Darab"].sum() == 6
    genres = loaded.stats.genre_table(user.id)
    assert "Thriller" in set(genres["Műfaj"])
    assert not loaded.stats.people_table(user.id, "director").empty
    assert not loaded.stats.timeline(user.id).empty
    drift = loaded.stats.profile_drift(user.id)
    assert not drift.empty and drift["Hasonlóság a mostani profilhoz"].iloc[-1] == pytest.approx(1.0, abs=1e-5)


def test_save_env_values_replaces_and_appends(tmp_path, monkeypatch):
    import os

    from config import save_env_values

    env = tmp_path / ".env"
    env.write_text("# megjegyzés\nTMDB_API_KEY=\nLOG_LEVEL=INFO\n", encoding="utf-8")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    save_env_values({"TMDB_API_KEY": "abc", "DATABASE_URL": "postgresql://x"}, env)
    text = env.read_text(encoding="utf-8")
    assert "TMDB_API_KEY=abc" in text and "DATABASE_URL=postgresql://x" in text
    assert "# megjegyzés" in text and "LOG_LEVEL=INFO" in text
    assert os.environ["DATABASE_URL"] == "postgresql://x"
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.delenv("TMDB_API_KEY")


def test_all_ratings_and_profile_summaries(loaded):
    a = loaded.users.create_user("Ádám")
    b = loaded.users.create_user("Bea")
    ids = cluster_ids(loaded, "comedy")[:3]
    loaded.ratings.rate(a.id, ids[0], 9, review="Nagyon vicces")
    loaded.ratings.rate(a.id, ids[1], 8)
    loaded.ratings.rate(b.id, ids[0], 3)
    loaded.users.add_to_list(a.id, ids[0], ListType.FAVORITE)
    df = loaded.stats.all_ratings()
    assert len(df) == 3 and set(df["Profil"]) == {"Ádám", "Bea"}
    assert df[(df["Profil"] == "Ádám") & (df["movie_id"] == ids[0])]["Kedvenc"].iloc[0]
    summaries = {s["name"]: s for s in loaded.stats.profile_summaries(df)}
    assert summaries["Ádám"]["rated"] == 2 and summaries["Ádám"]["favorites"] == 1
    assert summaries["Ádám"]["top_genres"][0][0] == "Vígjáték"
    assert summaries["Bea"]["mean"] == 3
