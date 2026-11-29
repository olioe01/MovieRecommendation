"""Teljes adatbázis átmásolása (pl. helyi SQLite → közös, felhős PostgreSQL).

A táblák a külső kulcsok szerinti sorrendben, kötegekben másolódnak; a cél
sémáját a migrációk hozzák létre. Biztonsági okból csak üres céladatbázisba
másol (nem ír felül meglévő profilokat).
"""
from __future__ import annotations

import logging
from typing import Callable, Optional

from sqlalchemy import String, func, select, text

from database.connection import Database
from database.models import Base, Movie, User

logger = logging.getLogger(__name__)

SKIP_TABLES = {"schema_version", "app_meta", "sync_snapshot"}
AUTOINCREMENT_TABLES = ["users", "ratings", "user_movie_entries", "recommendation_logs", "import_jobs",
                        "trained_models", "movie_credits", "accounts", "auth_codes", "episodes",
                        "episode_progress"]


class TransferError(RuntimeError):
    pass


def _fit(row: dict, limits: dict[str, int]) -> dict:
    for name, length in limits.items():
        value = row.get(name)
        if isinstance(value, str) and len(value) > length:
            row[name] = value[:length]
    return row


def copy_database(source: Database, target: Database, batch_size: int = 500,
                  progress: Optional[Callable[[str, int, int], None]] = None) -> dict[str, int]:
    target.init()
    with target.session() as session:
        if (session.scalar(select(func.count(User.id))) or 0) or (session.scalar(select(func.count(Movie.id))) or 0):
            raise TransferError("A céladatbázis nem üres – a meglévő adatok védelmében nem másolok bele.")

    copied: dict[str, int] = {}
    with source.engine.connect() as src, target.engine.begin() as dst:
        for table in Base.metadata.sorted_tables:
            if table.name in SKIP_TABLES:
                continue
            # Az SQLite nem ellenőrzi a VARCHAR-hosszt, a PostgreSQL igen: a túl hosszú értékeket levágjuk.
            limits = {c.name: c.type.length for c in table.columns
                      if isinstance(c.type, String) and getattr(c.type, "length", None)}
            total = src.execute(select(func.count()).select_from(table)).scalar() or 0
            done = 0
            result = src.execution_options(stream_results=True).execute(select(table))
            while True:
                rows = result.fetchmany(batch_size)
                if not rows:
                    break
                dst.execute(table.insert(), [_fit(dict(r._mapping), limits) for r in rows])
                done += len(rows)
                if progress:
                    progress(table.name, done, total)
            copied[table.name] = done
            logger.info("Átmásolva: %s (%s sor)", table.name, done)
        if dst.dialect.name == "postgresql":
            # Az explicit azonosítókkal beszúrt sorok után a sorozatokat a maximumra állítjuk.
            for name in AUTOINCREMENT_TABLES:
                dst.execute(text(
                    f"SELECT setval(pg_get_serial_sequence('{name}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {name}), 0) + 1, false)"))
    return copied
