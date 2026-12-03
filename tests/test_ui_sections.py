"""Felületi füsteszt: a három rész (Filmek, Sorozatok, Könyvek) minden oldala hiba nélkül lefut."""
from __future__ import annotations

from pathlib import Path

import pytest

from core.constants import BookList
from tests.conftest import FakeEncoder

APP = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.fixture
def ui(settings, fake_tmdb, fake_openlibrary, monkeypatch):
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    import components.state as state
    from core.container import build_container

    container = build_container(settings, encoder=FakeEncoder(), tmdb_client=fake_tmdb, configure_logging=False,
                                openlibrary_client=fake_openlibrary)
    container.books.background_details = False
    container.importer.run_import("popular", pages=10)
    container.importer.run_import("tv_most_voted", pages=1)
    container.embeddings.generate_missing()
    container.books.run_import("book:popular", pages=1)
    container.books.run_import("book:science", pages=1)
    user = container.users.create_user("Oli")
    for movie in container.movies.search(query="Scifi Film", limit=4):
        container.ratings.rate(user.id, movie.id, 9)
    container.ratings.rate(user.id, -77, 8)
    container.books.rate(user.id, 5001, 9, aspects={"style": 8})
    container.books.add_to_list(user.id, 5012, BookList.INTERESTED)
    container.books.start_reading(user.id, 5002, 40)
    monkeypatch.setattr(state, "build_container", lambda: container)
    monkeypatch.setattr("core.secrets_box.needs_unlock", lambda *a, **k: False)
    state.get_container.clear()
    at = AppTest.from_file(APP, default_timeout=180)
    at.session_state["user_id"] = user.id
    yield at, container, user
    state.get_container.clear()
    container.db.dispose()


def _ok(at):
    assert not at.exception, [e.value for e in at.exception]
    return at


def _visit(at, key):
    at.session_state["navigate_to"] = key
    _ok(at.run())
    return at


def test_every_page_renders(ui):
    from components.nav import ALL_SPECS

    at, c, user = ui
    _ok(at.run())
    titles = [m.value for m in at.markdown]
    assert any("Szia, Oli" in t for t in titles)
    for key in ALL_SPECS:
        _visit(at, key)
        assert at.session_state["_media"] == ALL_SPECS[key].media, key


def test_sections_use_own_data(ui):
    at, c, user = ui
    _visit(at, "tv_recommended")
    captions = " ".join(x.value for x in at.caption)
    assert "1 sorozatértékelés alapján" in captions
    _visit(at, "movie_recommended")
    assert "4 filmértékelés alapján" in " ".join(x.value for x in at.caption)
    _visit(at, "book_recommended")
    assert "1 könyvértékelés" in " ".join(x.value for x in at.caption)


def test_book_discover_saves_marks(ui):
    at, c, user = ui
    _visit(at, "book_discover")
    sliders = [s for s in at.select_slider if s.key and s.key.startswith("bd_") and s.key[3:].isdigit()]
    assert sliders
    sliders[0].set_value("Érdekel")
    sliders[1].set_value("Nem érdekel")
    sliders[2].set_value("8/10")
    submit = next(b for b in at.button if "Mentés és tovább" in str(b.label))
    submit.click()
    _ok(at.run())
    first, second, third = (int(s.key[3:]) for s in sliders[:3])
    assert first in c.books.list_ids(user.id, BookList.INTERESTED)
    assert second in c.books.list_ids(user.id, BookList.DISMISSED)
    assert c.books.get_rating(user.id, third).score == 8


def test_book_dialogs_open(ui):
    at, c, user = ui
    _ok(at.run())
    for kind in ("book_details", "book_rate", "book_progress"):
        at.session_state["pending_dialog"] = (kind, 5002)
        _ok(at.run())
