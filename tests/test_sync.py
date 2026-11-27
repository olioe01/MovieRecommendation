"""Automatikus szinkron: helyi adatok összefésülése a közös adatbázissal, verzióellenőrzés."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import text

from config import Settings
from core.version import APP_VERSION, parse_version
from database import sync
from database.connection import Database
from database.models import utcnow
from tests.conftest import cluster_ids


def _scalar(db: Database, sql: str, **params):
    with db.engine.connect() as conn:
        return conn.execute(text(sql), params).scalar()


def test_parse_version_orders_numerically():
    assert parse_version("1.10.0") > parse_version("1.9.3")
    assert parse_version("v2.0") > parse_version("1.99.99")
    assert parse_version(None) < parse_version("0.0.1")


def test_merge_adds_profiles_ratings_and_movies(loaded, tmp_path):
    user = loaded.users.create_user("Oli")
    romance = cluster_ids(loaded, "romance")
    loaded.ratings.rate(user.id, romance[0], 9, review="Szép")
    loaded.ratings.rate(user.id, romance[1], 3)

    target = Database(f"sqlite:///{(tmp_path / 'shared.db').as_posix()}")
    target.init()
    with target.engine.begin() as conn:  # a közösben már van egy másik profil, más azonosítóval
        conn.execute(text("INSERT INTO users (name, onboarding_completed, preferences, created_at) "
                          "VALUES ('Barátnő', 0, '{}', CURRENT_TIMESTAMP)"))

    counts = sync.merge_database(loaded.db, target)
    assert counts["users"] == 1 and counts["ratings"] == 2
    assert counts["movies"] == loaded.movies.counts()["total"]
    oli_id = _scalar(target, "SELECT id FROM users WHERE name = 'Oli'")
    assert _scalar(target, "SELECT score FROM ratings WHERE user_id = :u AND movie_id = :m",
                   u=oli_id, m=romance[0]) == 9
    assert _scalar(target, "SELECT COUNT(*) FROM users") == 2

    # Ismételt futtatás nem duplikál
    again = sync.merge_database(loaded.db, target)
    assert again["users"] == 0 and again["ratings"] == 0 and again["movies"] == 0
    assert _scalar(target, "SELECT COUNT(*) FROM ratings") == 2


def test_merge_newer_rating_wins_and_since_filters(loaded, tmp_path):
    user = loaded.users.create_user("Oli")
    movie = cluster_ids(loaded, "thriller")[0]
    loaded.ratings.rate(user.id, movie, 5)
    target = Database(f"sqlite:///{(tmp_path / 'shared.db').as_posix()}")
    sync.merge_database(loaded.db, target)

    # A közösben később módosítják → a régebbi helyi érték nem írja felül
    with target.engine.begin() as conn:
        conn.execute(text("UPDATE ratings SET score = 8, updated_at = :t"), {"t": utcnow() + timedelta(hours=1)})
    sync.merge_database(loaded.db, target)
    assert _scalar(target, "SELECT score FROM ratings") == 8

    # Helyben újabb módosítás → átkerül
    marker = utcnow() + timedelta(hours=1, seconds=1)
    with loaded.db.engine.begin() as conn:
        conn.execute(text("UPDATE ratings SET score = 10, updated_at = :t"), {"t": marker + timedelta(minutes=1)})
    sync.merge_database(loaded.db, target, since=marker)
    assert _scalar(target, "SELECT score FROM ratings") == 10


def _shared_settings(tmp_path, monkeypatch) -> Settings:
    """A „közös” adatbázist egy második SQLite-fájl szimulálja."""
    shared_url = f"sqlite:///{(tmp_path / 'shared.db').as_posix()}"
    local_url = sync.local_database_url(Settings(data_dir=tmp_path))
    monkeypatch.setattr(Database, "is_sqlite", property(lambda self: self.url == local_url))
    return Settings(data_dir=tmp_path, database_url=shared_url)


def test_open_database_merges_local_data_once(loaded, tmp_path, monkeypatch):
    settings = _shared_settings(tmp_path, monkeypatch)
    local = Database(sync.local_database_url(settings))
    from database.transfer import copy_database
    user = loaded.users.create_user("Oli")
    loaded.ratings.rate(user.id, cluster_ids(loaded, "comedy")[0], 7)
    copy_database(loaded.db, local)
    local.dispose()

    db, status = sync.open_database(settings)
    assert status.mode == "shared" and status.merged["users"] == 1 and status.merged["ratings"] == 1
    assert sync.get_meta(db, sync.VERSION_KEY) == APP_VERSION
    db.dispose()

    db, status = sync.open_database(settings)   # második indítás: nincs új helyi adat
    assert status.mode == "shared" and not any(status.merged.values())
    db.dispose()


def test_older_version_falls_back_to_local(tmp_path, monkeypatch):
    settings = _shared_settings(tmp_path, monkeypatch)
    shared = Database(settings.database_url)
    shared.init()
    sync.set_meta(shared, sync.VERSION_KEY, "999.0.0")
    shared.dispose()

    db, status = sync.open_database(settings)
    assert status.mode == "outdated" and status.shared_version == "999.0.0"
    assert db.url == sync.local_database_url(settings)
    db.dispose()


def test_env_settings_from_database(container, monkeypatch):
    monkeypatch.delenv("PROFILE_CLAIMS", raising=False)
    monkeypatch.setenv("MAIL_FROM", "mar@beallitva.hu")
    sync.set_meta(container.db, "env:PROFILE_CLAIMS", "tohai:a@b.hu")
    sync.set_meta(container.db, "env:MAIL_FROM", "felulirna@b.hu")
    sync.set_meta(container.db, "env:DATABASE_URL", "postgresql://tilos")   # nem engedélyezett kulcs
    applied = sync.apply_env_from_db(container.db)
    import os
    assert applied == ["PROFILE_CLAIMS"] and os.environ["PROFILE_CLAIMS"] == "tohai:a@b.hu"
    assert os.environ["MAIL_FROM"] == "mar@beallitva.hu"
    monkeypatch.delenv("PROFILE_CLAIMS")
