"""Automatikus szinkron: helyi adatok összefésülése a közös adatbázissal, verzióellenőrzés."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import text

from core.version import parse_version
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
