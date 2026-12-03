"""Sorozatok: import, azonosítók, részek, nézési haladás, ajánlás típus és adatforrás szerint."""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pytest
from sqlalchemy import text

from ai.recommender import RecommendationRequest
from core.constants import ListType
from database import sync
from database.connection import Database
from database.models import utcnow
from services.tmdb_service import map_tv_genre_ids, parse_list_item
from tests.conftest import cluster_ids

SPACE, MURDER = -77, -88  # a sorozatok negatív azonosítóval kerülnek a movies táblába


@pytest.fixture
def with_series(loaded):
    loaded.importer.run_import("tv_most_voted", pages=1)
    loaded.embeddings.generate_missing()
    return loaded


def test_tv_import_stores_series_with_negative_ids(with_series):
    c = with_series
    space = c.movies.get_movie(SPACE)
    assert space is not None and space.is_tv and space.media_type == "tv" and space.tmdb_id == 77
    assert space.details_fetched and space.embedding is not None
    assert space.number_of_seasons == 2 and space.series_status == "Ended" and space.end_year == 2017
    assert space.runtime == 50 and space.imdb_id == "tt77"
    # Sci-Fi & Fantasy → a filmes Sci-Fi és Fantasy műfajra képezve, így a preferenciák közösek
    assert {g.id for g in space.genres} == {878, 14, 18}
    assert space.keyword_names == ["space"]
    assert [p.name for p in space.directors] == ["Director scifi"]  # alkotó
    murder = c.movies.get_movie(MURDER)
    assert murder.runtime == 42  # ha nincs episode_run_time, az utolsó rész hossza
    counts = c.movies.counts()
    assert counts["series"] == 2 and counts["movies"] == counts["total"] - 2


def test_movie_and_series_with_same_tmdb_id_coexist(container):
    item = {"id": 77, "title": "Film 77", "original_title": "Film 77", "release_date": "2001-01-01",
            "vote_average": 6.0, "vote_count": 10, "popularity": 1.0, "adult": False, "genre_ids": []}
    from database.repositories import MovieRepository

    with container.db.session() as session:
        repo = MovieRepository(session)
        repo.upsert_stub(parse_list_item(item))
        repo.upsert_stub(parse_list_item({"id": 77, "name": "Sorozat 77", "first_air_date": "2010-02-02",
                                          "genre_ids": [10759]}, "tv"))
    film, show = container.movies.get_movie(77), container.movies.get_movie(-77)
    assert film.title == "Film 77" and not film.is_tv
    assert show.title == "Sorozat 77" and show.is_tv and show.release_year == 2010
    assert {g for g in map_tv_genre_ids([10759, 18])} == {28, 12, 18}


def test_search_and_onboarding_filter_by_type(with_series):
    c = with_series
    assert {m.id for m in c.movies.search(media_type="tv", limit=50)} == {SPACE, MURDER}
    assert all(m.id > 0 for m in c.movies.search(media_type="movie", limit=100))
    assert {m.id for m in c.movies.search(query="Space", limit=10)} == {SPACE}
    tv_candidates = c.movies.onboarding_candidates(5, media_type="tv")
    assert tv_candidates and all(m.is_tv for m in tv_candidates)
    assert all(not m.is_tv for m in c.movies.onboarding_candidates(10, media_type="movie"))


def test_online_tv_search_imports_series(container):
    found = container.movies.search_online("murder", media="tv")
    assert [m.id for m in found] == [MURDER]
    assert found[0].details_fetched
    both = container.movies.search_online("Space", media="all")
    assert SPACE in {m.id for m in both}


def test_episodes_fetched_on_demand_and_cached(with_series, fake_tmdb):
    c = with_series
    episodes = c.series.episodes(SPACE)
    assert [(e.season_number, e.episode_number) for e in episodes] == [(1, 1), (1, 2), (1, 3), (2, 1), (2, 2)]
    assert episodes[2].vote_average == 9.2
    assert sorted(fake_tmdb.season_calls) == [(77, 1), (77, 2)]  # a 0. (különkiadás) évad kimarad
    c.series.episodes(SPACE)  # befejezett sorozat: nem kéri le újra
    assert len(fake_tmdb.season_calls) == 2
    c.series.episodes(MURDER)
    c.series.episodes(MURDER)  # futó sorozat, de friss: nem kéri le újra
    assert len(fake_tmdb.season_calls) == 4
    with c.db.session() as session:  # egy nap múlva a futó sorozat részei frissülnek
        session.execute(text("UPDATE movies SET episodes_fetched_at = :t WHERE id = :i"),
                        {"t": utcnow() - timedelta(days=2), "i": MURDER})
    c.series.episodes(MURDER)
    assert len(fake_tmdb.season_calls) == 6


def test_progress_up_to_and_watched_list(with_series):
    c = with_series
    user = c.users.create_user("Oli")
    c.series.episodes(SPACE)
    c.users.add_to_list(user.id, SPACE, ListType.WATCHLIST)

    c.series.mark_up_to(user.id, SPACE, 2, 1)
    assert c.series.watched(user.id, SPACE) == {(1, 1), (1, 2), (1, 3), (2, 1)}
    progress = c.series.progress(user.id, SPACE)
    assert (progress.watched, progress.aired, progress.next_episode) == (4, 5, (2, 2))
    assert not progress.finished
    assert ListType.WATCHED.value not in c.users.statuses(user.id, SPACE)

    c.series.mark_up_to(user.id, SPACE, 1, 2)  # visszaállítás: a későbbi pipák törlődnek
    assert c.series.watched(user.id, SPACE) == {(1, 1), (1, 2)}

    c.series.set_watched(user.id, SPACE, {(1, 1), (1, 2), (1, 3), (2, 1), (2, 2)})
    statuses = c.users.statuses(user.id, SPACE)
    assert ListType.WATCHED.value in statuses and ListType.WATCHLIST.value not in statuses
    assert c.series.progress(user.id, SPACE).finished


def test_unaired_episodes_do_not_block_completion(with_series):
    c = with_series
    user = c.users.create_user("Oli")
    c.series.episodes(MURDER)
    c.series.set_watched(user.id, MURDER, {(1, 1), (1, 2), (2, 1)})  # S2E2 még nem jelent meg
    progress = c.series.progress(user.id, MURDER)
    assert progress.finished and progress.aired == 3 and progress.total == 4
    assert ListType.WATCHED.value in c.users.statuses(user.id, MURDER)
    overview = c.series.user_progress(user.id)
    assert [p.series.id for p in overview] == [MURDER]


def test_episode_cannot_be_rated_only_whole_series(with_series):
    c = with_series
    user = c.users.create_user("Oli")
    rating = c.ratings.rate(user.id, SPACE, 9)  # a teljes sorozat értékelése a szokásos módon megy
    assert rating.movie_id == SPACE
    assert not hasattr(c.series, "rate_episode")


def test_recommendation_media_type_filter(with_series):
    c = with_series
    user = c.users.create_user("Oli")
    for movie_id in cluster_ids(c, "scifi")[:4]:
        c.ratings.rate(user.id, movie_id, 9)
    movies = c.recommendations.recommend(user.id, RecommendationRequest(limit=10, media_type="movie"), log=False)
    series = c.recommendations.recommend(user.id, RecommendationRequest(limit=10, media_type="tv"), log=False)
    mixed = c.recommendations.recommend(user.id, RecommendationRequest(limit=80, media_type="all",
                                                                       diversify=False), log=False)
    assert movies and all(r.movie_id > 0 for r in movies)
    assert {r.movie_id for r in series} == {SPACE, MURDER}
    assert series[0].movie_id == SPACE  # a sci-fi ízléshez a sci-fi sorozat illik jobban
    assert {SPACE, MURDER} <= {r.movie_id for r in mixed}
    # Hasonló: sorozathoz sorozatot, filmhez filmet
    assert all(r.movie_id < 0 for r in c.recommendations.similar_movies(SPACE, user.id))
    assert all(r.movie_id > 0 for r in c.recommendations.similar_movies(cluster_ids(c, "scifi")[0], user.id))


def test_profile_source_selects_training_data(with_series):
    c = with_series
    user = c.users.create_user("Oli")
    romance = cluster_ids(c, "romance")[:3]
    for movie_id in romance:
        c.ratings.rate(user.id, movie_id, 9)
    c.ratings.rate(user.id, SPACE, 10)
    assert c.recommendations.profile(user.id, "all").n_ratings == 4
    assert c.recommendations.profile(user.id, "movie").n_ratings == 3
    tv_profile = c.recommendations.profile(user.id, "tv")
    assert tv_profile.n_ratings == 1 and set(tv_profile.rated) == {SPACE}
    # Csak sorozatadatokból tanulva sem ajánl már látott filmet
    assert set(romance) <= tv_profile.seen_ids
    recs = c.recommendations.recommend(
        user.id, RecommendationRequest(limit=50, media_type="all", profile_source="tv"), log=False)
    assert not {r.movie_id for r in recs} & (set(romance) | {SPACE})


def test_watched_episodes_are_training_signal(with_series):
    c = with_series
    user = c.users.create_user("Oli")
    assert c.recommendations.profile(user.id).positive_vector is None
    c.series.episodes(SPACE)
    c.series.mark_up_to(user.id, SPACE, 1, 3)  # 3/5 rész, értékelés nélkül
    profile = c.recommendations.profile(user.id)
    assert profile.positive_vector is not None and SPACE in profile.seen_ids
    signals = c.recommendations.signals(user.id)
    assert signals.watching == {SPACE: pytest.approx(0.6)}
    # A pozitív profil a sorozat vektora felé mutat
    cat = c.recommendations.engine().catalog
    assert float(profile.positive_vector @ cat.vectors[cat.row(SPACE)]) > 0.99
    tv_recs = c.recommendations.recommend(user.id, RecommendationRequest(media_type="tv"), log=False)
    assert SPACE not in {r.movie_id for r in tv_recs}  # már nézi: nem ajánljuk


def test_quality_is_computed_per_media_type(with_series):
    cat = with_series.recommendations.engine().catalog
    tv_rows = np.flatnonzero(cat.is_tv)
    assert len(tv_rows) == 2
    # Mindkét csoport saját skálán z-normalizált: a sorozatok nem büntetődnek a kevés szavazatért
    assert abs(float(cat.quality_z[tv_rows].mean())) < 1e-6
    assert abs(float(cat.quality_z[~cat.is_tv].mean())) < 1e-6


def test_merge_carries_episodes_and_progress(with_series, tmp_path):
    c = with_series
    user = c.users.create_user("Oli")
    c.series.episodes(SPACE)
    c.series.mark_up_to(user.id, SPACE, 1, 2)
    target = Database(f"sqlite:///{(tmp_path / 'shared.db').as_posix()}")
    counts = sync.merge_database(c.db, target)
    assert counts["episodes"] == 5 and counts["episode_progress"] == 2
    with target.engine.connect() as conn:
        assert conn.execute(text("SELECT media_type FROM movies WHERE id = :i"), {"i": SPACE}).scalar() == "tv"
    again = sync.merge_database(c.db, target)
    assert again["episodes"] == 0 and again["episode_progress"] == 0


def test_migration_adds_series_columns_to_old_database(tmp_path):
    """Egy v6-os (sorozatok előtti) adatbázis frissítése: a régi filmek "movie" típusúak lesznek."""
    url = f"sqlite:///{(tmp_path / 'old.db').as_posix()}"
    db = Database(url)
    with db.engine.begin() as conn:
        conn.execute(text("CREATE TABLE schema_version (version INTEGER PRIMARY KEY, description VARCHAR(255), "
                          "applied_at TIMESTAMP)"))
        conn.execute(text("CREATE TABLE movies (id INTEGER PRIMARY KEY, title VARCHAR(500))"))
        conn.execute(text("INSERT INTO movies (id, title) VALUES (1, 'Régi film')"))
        conn.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, name VARCHAR(100))"))
        for v in range(1, 7):
            conn.execute(text("INSERT INTO schema_version VALUES (:v, 'x', CURRENT_TIMESTAMP)"), {"v": v})
    from database.migrations import run_migrations

    from database.migrations import MIGRATIONS

    assert run_migrations(db.engine) == MIGRATIONS[-1].version
    with db.engine.connect() as conn:
        assert conn.execute(text("SELECT media_type FROM movies WHERE id = 1")).scalar() == "movie"
        conn.execute(text("SELECT season_number FROM episodes")).all()
        conn.execute(text("SELECT season_number FROM episode_progress")).all()
    db.dispose()


@pytest.mark.parametrize("text,expected", [
    ("S3E5", (3, 5)), ("s03e05", (3, 5)), ("3x5", (3, 5)), ("3 5", (3, 5)), ("3/5", (3, 5)),
    ("3. évad 5. rész", (3, 5)), ("S10 E12", (10, 12)), ("5", None), ("abc", None), ("", None)])
def test_parse_position(text, expected):
    from services.series_service import parse_position

    assert parse_position(text) == expected


def test_quick_progress_actions(with_series):
    c = with_series
    user = c.users.create_user("Oli")
    assert c.series.advance(user.id, SPACE) == [(1, 1)]               # +1 rész (a részek maguktól letöltődnek)
    assert c.series.advance(user.id, SPACE, 3) == [(1, 2), (1, 3), (2, 1)]  # +3, évadhatáron át
    assert c.series.advance(user.id, SPACE, 10) == [(2, 2)]           # csak ami még megjelent
    assert c.series.advance(user.id, SPACE) == []
    assert c.series.progress(user.id, SPACE).finished

    c.series.mark_position(user.id, SPACE, "s1e2")
    assert c.series.watched(user.id, SPACE) == {(1, 1), (1, 2)}
    assert c.series.finish_season(user.id, SPACE) == 1
    assert c.series.watched(user.id, SPACE) == {(1, 1), (1, 2), (1, 3)}
    assert c.series.finish_season(user.id, SPACE) == 2
    assert c.series.finish_season(user.id, SPACE) is None

    assert c.series.toggle_episode(user.id, SPACE, 2, 1) is False
    assert (2, 1) not in c.series.watched(user.id, SPACE)
    assert c.series.toggle_episode(user.id, SPACE, 2, 1) is True

    with pytest.raises(ValueError, match="évad"):
        c.series.mark_position(user.id, SPACE, "S9E1")
    with pytest.raises(ValueError, match="3 rész"):
        c.series.mark_position(user.id, SPACE, "1x7")
    with pytest.raises(ValueError):
        c.series.mark_position(user.id, SPACE, "valami")


def test_advance_skips_unaired_and_respects_gaps(with_series):
    c = with_series
    user = c.users.create_user("Oli")
    c.series.episodes(MURDER)
    c.series.set_watched(user.id, MURDER, {(1, 2)})
    # a legutóbb látott (S1E2) után folytatja; a jövőbeli S2E2 kimarad
    assert c.series.advance(user.id, MURDER, 5) == [(2, 1)]
