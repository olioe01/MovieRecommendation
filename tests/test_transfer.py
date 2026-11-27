from database.connection import Database, normalize_url
from database.transfer import TransferError, copy_database
from tests.conftest import cluster_ids


def test_normalize_url_for_cloud_providers():
    assert normalize_url("postgres://u:p@h/db").startswith("postgresql+psycopg://")
    assert normalize_url("postgresql://u:p@h/db?sslmode=require") == "postgresql+psycopg://u:p@h/db?sslmode=require"
    assert normalize_url("sqlite:///x.db") == "sqlite:///x.db"


def test_copy_database_preserves_everything(loaded, tmp_path):
    user = loaded.users.create_user("Másolt")
    movie = cluster_ids(loaded, "romance")[0]
    loaded.ratings.rate(user.id, movie, 9, aspects={"romance": 10}, review="Szép")
    target = Database(f"sqlite:///{(tmp_path / 'target.db').as_posix()}")
    copied = copy_database(loaded.db, target)
    assert copied["movies"] == loaded.movies.counts()["total"]
    assert copied["ratings"] == 1
    with target.engine.connect() as conn:
        from sqlalchemy import text
        assert conn.execute(text("SELECT score FROM ratings")).scalar() == 9
        assert conn.execute(text("SELECT COUNT(*) FROM movies WHERE embedding IS NOT NULL")).scalar() == copied["movies"]
    # Nem ír felül nem üres céladatbázist
    try:
        copy_database(loaded.db, target)
        raise AssertionError("TransferError várt")
    except TransferError:
        pass


def test_trained_model_is_stored_in_database(loaded):
    from tests.test_evaluation import _rate_many

    user = loaded.users.create_user("Modell")
    _rate_many(loaded, user.id)
    report = loaded.recommendations.train_user_model(user.id)
    if report.accepted:
        record = loaded.recommendations.model_history(user.id)[0]
        import os
        os.remove(record.path)                       # a helyi fájl nélkül is működnie kell
        loaded.recommendations._models.clear()
        model, model_type = loaded.recommendations.active_model(user.id)
        assert model is not None and model_type == report.best_model


def test_copy_truncates_overlong_strings(loaded, tmp_path):
    import pytest
    from sqlalchemy import text

    if not loaded.db.is_sqlite:
        pytest.skip("Túl hosszú érték csak SQLite-forrásban fordulhat elő")

    with loaded.db.engine.begin() as conn:   # régi, levágás előtti adat szimulálása
        conn.execute(text("UPDATE movie_credits SET character = :c WHERE role = 'cast'"), {"c": "x" * 300})
    target = Database(f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    copy_database(loaded.db, target)
    with target.engine.connect() as conn:
        assert conn.execute(text("SELECT MAX(LENGTH(character)) FROM movie_credits")).scalar() == 255
