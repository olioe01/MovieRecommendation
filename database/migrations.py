"""Egyszerű, verziózott adatbázis-migrációk.

Minden migráció egy sorszámmal ellátott függvény. A ``schema_version`` tábla
tárolja, melyik migráció futott már le, így az alkalmazás indításakor csak az
új lépések hajtódnak végre. Új séma-változtatásnál a listát kell bővíteni egy
újabb verzióval (pl. ``_add_column_if_missing`` segítségével).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection, Engine

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Migration:
    version: int
    description: str
    apply: Callable[[Connection], None]


def _add_column_if_missing(conn: Connection, table: str, column: str, ddl: str) -> None:
    columns = {c["name"] for c in inspect(conn).get_columns(table)}
    if column not in columns:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))


def _m001_initial(conn: Connection) -> None:
    from database.models import Base

    Base.metadata.create_all(conn)


def _m002_indexes(conn: Connection) -> None:
    statements = [
        "CREATE INDEX IF NOT EXISTS ix_movies_popularity ON movies (popularity)",
        "CREATE INDEX IF NOT EXISTS ix_movies_vote_count ON movies (vote_count)",
        "CREATE INDEX IF NOT EXISTS ix_movies_title ON movies (title)",
        "CREATE INDEX IF NOT EXISTS ix_movie_genres_genre ON movie_genres (genre_id)",
        "CREATE INDEX IF NOT EXISTS ix_movie_keywords_kw ON movie_keywords (keyword_id)",
    ]
    for statement in statements:
        conn.execute(text(statement))


def _m003_rating_source(conn: Connection) -> None:
    # Példa egy későbbi sémabővítésre: régebbi adatbázisokban hiányozhat.
    _add_column_if_missing(conn, "ratings", "source", "VARCHAR(20) DEFAULT 'manual'")
    _add_column_if_missing(conn, "recommendation_logs", "model_type", "VARCHAR(30) DEFAULT 'baseline'")


def _m004_model_blob(conn: Connection) -> None:
    # A betanított modell az adatbázisba kerül, így közös (felhős) adatbázisnál minden gépen elérhető.
    blob_type = "BYTEA" if conn.dialect.name == "postgresql" else "BLOB"
    _add_column_if_missing(conn, "trained_models", "model_blob", blob_type)


def _m005_app_meta(conn: Connection) -> None:
    # A közös adatbázis itt tárolja, melyik programverzió használja (szinkron csak azonos verzióval).
    conn.execute(text(
        "CREATE TABLE IF NOT EXISTS app_meta ("
        "key VARCHAR(100) PRIMARY KEY, value TEXT, updated_at TIMESTAMP)"
    ))


def _m006_accounts(conn: Connection) -> None:
    from database.models import Account, AuthCode, AuthSession

    for model in (Account, AuthCode, AuthSession):
        model.__table__.create(conn, checkfirst=True)


def _m007_series(conn: Connection) -> None:
    # Sorozatok a movies táblában (negatív azonosítóval), részek és nézési haladás.
    from database.models import Episode, EpisodeProgress

    _add_column_if_missing(conn, "movies", "media_type", "VARCHAR(10) DEFAULT 'movie'")
    conn.execute(text("UPDATE movies SET media_type = 'movie' WHERE media_type IS NULL"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_movies_media_type ON movies (media_type)"))
    _add_column_if_missing(conn, "movies", "number_of_seasons", "INTEGER")
    _add_column_if_missing(conn, "movies", "number_of_episodes", "INTEGER")
    _add_column_if_missing(conn, "movies", "series_status", "VARCHAR(30)")
    _add_column_if_missing(conn, "movies", "last_air_date", "VARCHAR(10)")
    _add_column_if_missing(conn, "movies", "episodes_fetched_at", "TIMESTAMP")
    for model in (Episode, EpisodeProgress):
        model.__table__.create(conn, checkfirst=True)


def _m008_sync_snapshot(conn: Connection) -> None:
    # Helyi-első működés: a felhőbe csak a felhasználói adatok kerülnek, ez a lenyomatuk.
    from database.models import SyncSnapshot

    SyncSnapshot.__table__.create(conn, checkfirst=True)


def _m009_books_and_media(conn: Connection) -> None:
    # Könyvek külön táblákban; a betanított modell típusonként (film / sorozat / könyv).
    from database.models import Book, BookEntry, BookGenrePreference, BookRating, TrainedModel

    if inspect(conn).has_table("trained_models"):
        _add_column_if_missing(conn, "trained_models", "media", "VARCHAR(10) DEFAULT 'movie'")
        conn.execute(text("UPDATE trained_models SET media = 'movie' WHERE media IS NULL"))
    else:
        TrainedModel.__table__.create(conn, checkfirst=True)
    for model in (Book, BookRating, BookEntry, BookGenrePreference):
        model.__table__.create(conn, checkfirst=True)
    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_books_title ON books (title)"))


MIGRATIONS: list[Migration] = [
    Migration(1, "Kezdeti séma", _m001_initial),
    Migration(2, "Teljesítmény-indexek", _m002_indexes),
    Migration(3, "Értékelés forrása, ajánlási modell típusa", _m003_rating_source),
    Migration(4, "Betanított modell tárolása az adatbázisban", _m004_model_blob),
    Migration(5, "Programverzió és szinkronállapot tárolása", _m005_app_meta),
    Migration(6, "Webes fiókok, belépési kódok, munkamenetek", _m006_accounts),
    Migration(7, "Sorozatok, részek és nézési haladás", _m007_series),
    Migration(8, "Felhős szinkron lenyomata (helyi-első működés)", _m008_sync_snapshot),
    Migration(9, "Könyvek; betanított modell típusonként", _m009_books_and_media),
]


def current_version(conn: Connection) -> int:
    if not inspect(conn).has_table("schema_version"):
        return 0
    value = conn.execute(text("SELECT MAX(version) FROM schema_version")).scalar()
    return int(value or 0)


def run_migrations(engine: Engine) -> int:
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS schema_version ("
            "version INTEGER PRIMARY KEY, description VARCHAR(255), applied_at TIMESTAMP)"
        ))
        version = current_version(conn)
        for migration in MIGRATIONS:
            if migration.version <= version:
                continue
            logger.info("Migráció futtatása: v%s – %s", migration.version, migration.description)
            migration.apply(conn)
            conn.execute(
                text("INSERT INTO schema_version (version, description, applied_at) "
                     "VALUES (:v, :d, CURRENT_TIMESTAMP)"),
                {"v": migration.version, "d": migration.description},
            )
            version = migration.version
    return version
