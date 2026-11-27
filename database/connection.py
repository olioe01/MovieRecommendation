"""Adatbázis-kapcsolat és munkamenet-kezelés."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from database.migrations import run_migrations

logger = logging.getLogger(__name__)


def _sqlite_pragmas(dbapi_connection, _record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()


def normalize_url(url: str) -> str:
    """A felhőszolgáltatók (Neon, Supabase …) ``postgres://`` / ``postgresql://`` címét
    a psycopg 3 meghajtóra irányítja."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def safe_url(url: str) -> str:
    """Naplózáshoz: a jelszó nélküli cím."""
    from sqlalchemy.engine import make_url

    try:
        return make_url(url).render_as_string(hide_password=True)
    except Exception:  # pragma: no cover
        return "<adatbázis>"


class Database:
    """Az SQLAlchemy engine és a session factory burkolója (SQLite vagy PostgreSQL)."""

    def __init__(self, url: str, echo: bool = False) -> None:
        url = normalize_url(url)
        self.url = url
        kwargs: dict = {"echo": echo, "future": True}
        if not url.startswith("sqlite"):
            # Távoli adatbázis: megszakadt kapcsolatok automatikus újranyitása.
            kwargs.update(pool_pre_ping=True, pool_recycle=300, pool_size=5, max_overflow=5)
            if url.startswith("postgresql+psycopg"):
                # Internet nélkül ne várjon percekig: gyorsan helyi módra váltunk.
                kwargs["connect_args"] = {"connect_timeout": 10}
        if url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
            if url in ("sqlite://", "sqlite:///:memory:"):
                kwargs["poolclass"] = StaticPool
        self.engine: Engine = create_engine(url, **kwargs)
        if url.startswith("sqlite"):
            event.listen(self.engine, "connect", _sqlite_pragmas)
        self._session_factory = sessionmaker(bind=self.engine, expire_on_commit=False)

    def init(self) -> int:
        """Lefuttatja a még nem alkalmazott migrációkat; visszaadja a sémaverziót."""
        version = run_migrations(self.engine)
        logger.info("Adatbázis kész (%s), sémaverzió: %s", safe_url(self.url), version)
        return version

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Tranzakciós munkamenet: siker esetén commit, hiba esetén rollback."""
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    @property
    def is_sqlite(self) -> bool:
        return self.url.startswith("sqlite")

    @property
    def display_url(self) -> str:
        return safe_url(self.url)

    def dispose(self) -> None:
        self.engine.dispose()
