from sqlalchemy import text

from database.connection import Database
from database.migrations import MIGRATIONS, run_migrations
from database.repositories import MovieRepository


def test_migrations_are_idempotent(tmp_path):
    db = Database(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    assert db.init() == MIGRATIONS[-1].version
    assert run_migrations(db.engine) == MIGRATIONS[-1].version
    with db.engine.connect() as conn:
        versions = conn.execute(text("SELECT COUNT(*) FROM schema_version")).scalar()
    assert versions == len(MIGRATIONS)


def test_upsert_stub_does_not_duplicate(container):
    item = {"id": 1, "title": "Teszt", "genre_ids": [], "vote_count": 10, "popularity": 1.0}
    with container.db.session() as session:
        repo = MovieRepository(session)
        _, created1 = repo.upsert_stub(item)
        _, created2 = repo.upsert_stub({**item, "vote_count": 20})
    assert created1 and not created2
    with container.db.session() as session:
        assert MovieRepository(session).counts()["total"] == 1
        assert MovieRepository(session).get(1).vote_count == 20
