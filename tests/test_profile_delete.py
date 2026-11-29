"""Profiltörlés jelszóval; a törölt profilt a szinkron nem hozza vissza."""
from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import text

from core.profile_guard import check_delete_password, make_hash
from database import sync
from database.connection import Database
from services.user_service import UserServiceError
from tests.conftest import FakeEncoder

# A valódi törlési jelszó nem szerepelhet a (nyilvános) tárolóban – a tesztek saját jelszót állítanak be.
PASSWORD = "teszt-torlesi-jelszo"


@pytest.fixture(autouse=True)
def test_password(monkeypatch):
    monkeypatch.setenv("PROFILE_DELETE_PASSWORD_HASH", make_hash(PASSWORD, iterations=1000))


def test_password_check():
    assert check_delete_password(PASSWORD)
    for wrong in ("", None, "teszt-torlesi", PASSWORD.upper(), PASSWORD + "1"):
        assert not check_delete_password(wrong)


def test_default_hash_is_used_without_override(monkeypatch):
    import core.profile_guard as guard

    monkeypatch.delenv("PROFILE_DELETE_PASSWORD_HASH")
    assert guard._DEFAULT_HASH.startswith("pbkdf2_sha256$")
    assert not check_delete_password(PASSWORD)  # a beépített hash másik jelszóhoz tartozik


def test_delete_requires_password(loaded):
    user = loaded.users.create_user("Anna")
    movie = loaded.movies.search(limit=1)[0]
    loaded.ratings.rate(user.id, movie.id, 8)
    with pytest.raises(UserServiceError, match="Hibás jelszó"):
        loaded.users.delete_user(user.id, "rossz")
    with pytest.raises(UserServiceError):
        loaded.users.delete_user(user.id, None)
    assert loaded.users.get_user(user.id) is not None
    assert loaded.users.delete_user(user.id, PASSWORD) == "Anna"
    assert loaded.users.get_user(user.id) is None
    assert loaded.ratings.user_ratings(user.id) == []


def test_sync_does_not_resurrect_deleted_profile(loaded, tmp_path):
    loaded.users.create_user("Anna")
    shared = Database(f"sqlite:///{(tmp_path / 'shared.db').as_posix()}")
    sync.merge_database(loaded.db, shared)          # Anna a közösbe kerül
    shared_users = lambda: {r[0] for r in shared.engine.connect().execute(text("SELECT name FROM users"))}
    assert "Anna" in shared_users()
    anna_shared = shared.engine.connect().execute(text("SELECT id FROM users WHERE name='Anna'")).scalar()
    from services.user_service import UserService

    UserService(shared).delete_user(anna_shared, PASSWORD)  # törlés a közösben
    counts = sync.merge_database(loaded.db, shared)  # a helyi régi példány nem jön vissza
    assert counts["users"] == 0 and "Anna" not in shared_users()
    # Később, újonnan létrehozott azonos nevű profil viszont átkerülhet
    import time

    time.sleep(0.01)
    local = UserService(loaded.db)
    old = local.get_user(next(u.id for u in local.list_users() if u.name == "Anna"))
    local.delete_user(old.id, PASSWORD)
    local.create_user("Anna")
    sync.merge_database(loaded.db, shared)
    assert "Anna" in shared_users()
    shared.dispose()


def test_profiles_page_delete_with_password(settings, fake_tmdb, monkeypatch):
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    import components.state as state
    from core.container import build_container

    c = build_container(settings, encoder=FakeEncoder(), tmdb_client=fake_tmdb, configure_logging=False)
    c.importer.run_import("popular", pages=10)
    c.embeddings.generate_missing()
    me, other = c.users.create_user("Oli"), c.users.create_user("Barátnő")
    movie = c.movies.search(limit=1)[0]
    c.ratings.rate(other.id, movie.id, 9)
    monkeypatch.setattr(state, "build_container", lambda: c)
    monkeypatch.setattr("core.secrets_box.needs_unlock", lambda *a, **k: False)
    state.get_container.clear()
    try:
        at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=120)
        at.session_state["user_id"] = me.id
        at.run()
        at.switch_page("views/profiles.py")
        at.run()
        assert not at.exception
        key = f"prof_{other.id}"
        at.text_input(key=f"delpw_{key}").input("rossz")
        at.button(key=f"delbtn_{key}").click()
        at.run()
        assert c.users.get_user(other.id) is not None
        assert any("Hibás jelszó" in e.value for e in at.error)
        at.text_input(key=f"delpw_{key}").input(PASSWORD)
        at.button(key=f"delbtn_{key}").click()
        at.run()
        assert not at.exception
        assert c.users.get_user(other.id) is None
        # A saját (aktív) profil törlése után a profilválasztó másikat választ
        at.text_input(key=f"delpw_prof_{me.id}").input(PASSWORD)
        at.button(key=f"delbtn_prof_{me.id}").click()
        at.run()
        assert not at.exception and c.users.get_user(me.id) is None
    finally:
        state.get_container.clear()
        c.db.dispose()
