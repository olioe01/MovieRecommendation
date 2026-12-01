"""Helyi-első működés: a felhőbe csak a profilok és az értékelések szinkronizálódnak."""
from __future__ import annotations

import os
import time

import pytest
from sqlalchemy import inspect, text

from config import Settings
from core.container import build_container
from database import cloud_sync, sync
from database.cloud_sync import CloudSync
from database.connection import Database
from tests.conftest import FakeEncoder, FakeTMDBClient, cluster_ids

PASSWORD = None


def _machine(tmp_path, name: str, catalog: bool = True):
    folder = tmp_path / name
    folder.mkdir()
    settings = Settings(data_dir=folder, database_url=f"sqlite:///{(folder / 'movies.db').as_posix()}",
                        embedding_model_name="fake-encoder", min_ratings_for_ml=30, random_seed=7)
    c = build_container(settings, encoder=FakeEncoder(), tmdb_client=FakeTMDBClient(), configure_logging=False)
    if catalog:
        c.importer.run_import("popular", pages=10)
        c.embeddings.generate_missing()
    return c


TEST_CLOUD_URL = os.getenv("TEST_CLOUD_URL", "")


@pytest.fixture
def cloud_url(tmp_path):
    """Alapból egy SQLite-fájl a „felhő”; ``TEST_CLOUD_URL`` megadásával valódi PostgreSQL (kiürítve)."""
    if TEST_CLOUD_URL:
        db = Database(TEST_CLOUD_URL)
        with db.engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
        db.dispose()
        return TEST_CLOUD_URL
    return f"sqlite:///{(tmp_path / 'cloud.db').as_posix()}"


def _names(c) -> set[str]:
    return {u.name for u in c.users.list_users()}


def _scores(c, name: str) -> dict[int, float]:
    user = next(u for u in c.users.list_users() if u.name == name)
    return {r.movie_id: r.score for r in c.ratings.user_ratings(user.id)}


def test_ratings_and_profiles_roundtrip_between_machines(tmp_path, cloud_url):
    a, b = _machine(tmp_path, "a"), _machine(tmp_path, "b")
    sa, sb = CloudSync(a.db, cloud_url), CloudSync(b.db, cloud_url)
    oli = a.users.create_user("Oli")
    movies = cluster_ids(a, "romance")
    a.ratings.rate(oli.id, movies[0], 9, review="Szép")
    a.ratings.rate(oli.id, movies[1], 4)
    assert sa.sync().pushed == 3              # 1 profil + 2 értékelés

    result = sb.sync()
    assert result.pulled == 3 and _names(b) == {"Oli"}
    assert _scores(b, "Oli") == {movies[0]: 9.0, movies[1]: 4.0}
    assert sb.sync().pulled == 0 and sa.sync().pushed == 0   # üresjárat: nincs mozgás

    # Módosítás és törlés visszafelé is átmegy
    b_oli = next(u for u in b.users.list_users() if u.name == "Oli")
    time.sleep(0.01)
    b.ratings.rate(b_oli.id, movies[0], 6)
    b.ratings.delete_rating(b_oli.id, movies[1])
    assert sb.sync().pushed == 2
    sa.sync()
    assert _scores(a, "Oli") == {movies[0]: 6.0}

    # A felhőben csak a kis szinkrontáblák vannak, katalógus nincs
    cloud = Database(cloud_url)
    assert set(inspect(cloud.engine).get_table_names()) == {"sync_records", "sync_meta"}
    cloud.dispose()


def test_listak_es_sorozat_haladas_helyben_maradnak(tmp_path, cloud_url):
    a, b = _machine(tmp_path, "a"), _machine(tmp_path, "b")
    sa, sb = CloudSync(a.db, cloud_url), CloudSync(b.db, cloud_url)
    oli = a.users.create_user("Oli")
    a.users.add_to_list(oli.id, cluster_ids(a, "comedy")[0], "watchlist")
    sa.sync()
    sb.sync()
    b_oli = next(u for u in b.users.list_users() if u.name == "Oli")
    assert b.users.list_movie_ids(b_oli.id, "watchlist") == set()


def test_missing_movie_arrives_as_stub(tmp_path, cloud_url):
    a, b = _machine(tmp_path, "a"), _machine(tmp_path, "b", catalog=False)
    sa, sb = CloudSync(a.db, cloud_url), CloudSync(b.db, cloud_url)
    oli = a.users.create_user("Oli")
    movie_id = cluster_ids(a, "horror")[0]
    a.ratings.rate(oli.id, movie_id, 8)
    sa.sync()
    result = sb.sync()
    assert movie_id in result.new_movies and movie_id in sb.new_movies
    stub = b.movies.get_movie(movie_id)
    assert stub is not None and stub.title == a.movies.get_movie(movie_id).title and not stub.details_fetched
    assert _scores(b, "Oli") == {movie_id: 8.0}


def test_profile_deletion_propagates(tmp_path, cloud_url, monkeypatch):
    from core import profile_guard

    monkeypatch.setattr(profile_guard, "check_delete_password", lambda _pw: True)
    a, b = _machine(tmp_path, "a"), _machine(tmp_path, "b")
    sa, sb = CloudSync(a.db, cloud_url), CloudSync(b.db, cloud_url)
    anna = a.users.create_user("Anna")
    a.ratings.rate(anna.id, cluster_ids(a, "comedy")[0], 7)
    sa.sync()
    sb.sync()
    assert "Anna" in _names(b)

    a.users.delete_user(anna.id, "x")
    sa.sync()
    sb.sync()
    assert "Anna" not in _names(b)
    sa.sync()
    assert "Anna" not in _names(a)        # a másik gép nem hozza vissza

    time.sleep(0.01)
    b.users.create_user("Anna")            # később újra létrehozott azonos nevű profil megmarad
    sb.sync()
    sa.sync()
    assert "Anna" in _names(a)


def test_conflict_newer_rating_wins(tmp_path, cloud_url):
    a, b = _machine(tmp_path, "a"), _machine(tmp_path, "b")
    sa, sb = CloudSync(a.db, cloud_url), CloudSync(b.db, cloud_url)
    oli = a.users.create_user("Oli")
    movie_id = cluster_ids(a, "romance")[0]
    a.ratings.rate(oli.id, movie_id, 5)
    sa.sync()
    sb.sync()
    b_oli = next(u for u in b.users.list_users() if u.name == "Oli")
    a.ratings.rate(oli.id, movie_id, 7)       # régebbi módosítás (A még nem szinkronizált)
    time.sleep(0.01)
    b.ratings.rate(b_oli.id, movie_id, 10)    # frissebb módosítás
    sb.sync()
    sa.sync()
    assert _scores(a, "Oli") == {movie_id: 10.0}
    sb.sync()
    assert _scores(b, "Oli") == {movie_id: 10.0}


def test_offline_changes_are_pushed_later(tmp_path, cloud_url):
    a, b = _machine(tmp_path, "a"), _machine(tmp_path, "b")
    sa = CloudSync(a.db, "postgresql://nincs:x@127.0.0.1:1/semmi")
    oli = a.users.create_user("Oli")
    a.ratings.rate(oli.id, cluster_ids(a, "comedy")[0], 8)
    assert sa.sync_quietly() is None and sa.status.mode == "offline"

    sa = CloudSync(a.db, cloud_url)           # a kapcsolat visszatért
    assert sa.sync().pushed == 2 and sa.status.mode == "shared"
    CloudSync(b.db, cloud_url).sync()
    assert "Oli" in _names(b)


def test_legacy_shared_database_migrates_once(tmp_path, cloud_url, monkeypatch):
    """Régi (≤ 1.5.x) közös adatbázis: a profilok/értékelések átkerülnek, a katalógus egyszer letöltődik."""
    old = _machine(tmp_path, "old")
    oli = old.users.create_user("Oli")
    movie_id = cluster_ids(old, "romance")[0]
    old.ratings.rate(oli.id, movie_id, 9)
    from database.transfer import copy_database

    legacy = Database(cloud_url)
    copy_database(old.db, legacy)
    sync.mark_profile_deleted(legacy, "Nellibaba")

    fresh = _machine(tmp_path, "fresh", catalog=False)
    with fresh.db.engine.begin() as conn:      # régi helyi példány a törölt profilból
        conn.execute(text("INSERT INTO users (name, onboarding_completed, preferences, created_at) "
                          "VALUES ('Nellibaba', 0, '{}', '2026-01-01 00:00:00')"))
    s = CloudSync(fresh.db, cloud_url)
    s.sync()
    assert _names(fresh) == {"Oli"}
    assert _scores(fresh, "Oli") == {movie_id: 9.0}
    assert fresh.movies.counts()["total"] == old.movies.counts()["total"]
    assert fresh.movies.get_movie(movie_id).details_fetched          # teljes adatlap, nem csonk
    assert s.status.merged["movies"] > 0
    assert sync.get_meta(legacy, sync.VERSION_KEY) == cloud_sync.APP_VERSION   # régi példányok helyi módba

    again = CloudSync(fresh.db, cloud_url)    # második indítás: nincs újabb katalógusletöltés
    again.sync()
    assert not again.status.merged.get("movies")
    legacy.dispose()


def test_legacy_lists_and_progress_are_imported_once(tmp_path, cloud_url):
    """Az 1.6.0 kihagyta a listákat/haladást: a régi közösből egyszer, adatvesztés nélkül átjönnek."""
    old = _machine(tmp_path, "old")
    oli = old.users.create_user("Oli")
    gone = old.users.create_user("Torolt")
    ids = cluster_ids(old, "comedy")
    old.users.add_to_list(oli.id, ids[0], "watchlist")
    old.users.add_to_list(oli.id, ids[1], "not_seen")
    old.users.add_to_list(gone.id, ids[2], "watchlist")
    old.ratings.rate(oli.id, ids[3], 7)
    with old.db.engine.begin() as conn:
        conn.execute(text("INSERT INTO episode_progress (user_id, series_id, season_number, episode_number, "
                          "watched_at) VALUES (:u, :s, 1, 2, '2026-11-28 10:00:00')"), {"u": oli.id, "s": ids[3]})
    from database.transfer import copy_database

    legacy = Database(cloud_url)
    copy_database(old.db, legacy)
    sync.mark_profile_deleted(legacy, "Torolt")
    with legacy.engine.begin() as conn:
        conn.execute(text("DELETE FROM users WHERE name = 'Torolt'"))

    fresh = _machine(tmp_path, "fresh", catalog=False)
    s = CloudSync(fresh.db, cloud_url)
    s.sync()
    f_oli = next(u for u in fresh.users.list_users() if u.name == "Oli")
    assert fresh.users.list_movie_ids(f_oli.id, "watchlist") == {ids[0]}
    assert fresh.users.list_movie_ids(f_oli.id, "not_seen") == {ids[1]}
    with fresh.db.engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM episode_progress")).scalar() == 1
    assert _names(fresh) == {"Oli"}
    assert fresh.users.list_movie_ids(f_oli.id, "watched") == {ids[3]}     # értékeléskor jött létre
    assert s.status.merged.get("user_movie_entries") == 3

    fresh.users.remove_from_list(f_oli.id, ids[0], "watchlist")
    again = CloudSync(fresh.db, cloud_url)    # második indítás: a helyben törölt tétel nem jön vissza
    again.sync()
    assert not again.status.merged.get("user_movie_entries")
    assert fresh.users.list_movie_ids(f_oli.id, "watchlist") == set()
    legacy.dispose()


def test_idle_sync_skips_write_transaction(tmp_path, cloud_url, monkeypatch):
    a = _machine(tmp_path, "a", catalog=False)
    a.users.create_user("Oli")
    s = CloudSync(a.db, cloud_url)
    s.sync()
    began = []
    real_begin = type(s.cloud.engine).begin
    monkeypatch.setattr(type(s.cloud.engine), "begin", lambda self: began.append(1) or real_begin(self))
    assert s.sync().pulled == 0
    assert began == []


def test_open_database_without_cloud(tmp_path):
    settings = Settings(data_dir=tmp_path)
    db, cloud, status = cloud_sync.open_database(settings)
    assert cloud is None and status.mode == "local" and db.url.endswith("movies.db")
    db.dispose()


def test_container_requests_sync_after_rating(tmp_path, cloud_url, monkeypatch):
    calls = []
    monkeypatch.setattr(CloudSync, "request", lambda self, delay=1.5: calls.append(delay))
    folder = tmp_path / "c"
    folder.mkdir()
    settings = Settings(data_dir=folder, database_url="postgresql://nincs:x@127.0.0.1:1/semmi",
                        embedding_model_name="fake-encoder")
    c = build_container(settings, encoder=FakeEncoder(), tmdb_client=FakeTMDBClient(), configure_logging=False)
    assert c.cloud is not None and c.sync.mode == "offline" and c.db.url.endswith("movies.db")
    c.importer.run_import("popular", pages=1)
    user = c.users.create_user("Oli")
    c.ratings.rate(user.id, c.movies.search(limit=1)[0].id, 8)
    assert calls
