"""Felületi teszt (Streamlit AppTest): a Sorozataim oldal gyors rögzítése és a kattintható rács."""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import FakeEncoder

APP = str(Path(__file__).resolve().parents[1] / "app.py")
SPACE = -77


@pytest.fixture
def ui(settings, fake_tmdb, monkeypatch):
    pytest.importorskip("streamlit.testing.v1")
    from streamlit.testing.v1 import AppTest

    import components.state as state
    from core.container import build_container

    container = build_container(settings, encoder=FakeEncoder(), tmdb_client=fake_tmdb, configure_logging=False)
    container.importer.run_import("popular", pages=10)
    container.importer.run_import("tv_most_voted", pages=1)
    container.embeddings.generate_missing()
    user = container.users.create_user("Oli")
    monkeypatch.setattr(state, "build_container", lambda: container)
    monkeypatch.setattr("core.secrets_box.needs_unlock", lambda *a, **k: False)
    state.get_container.clear()
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["user_id"] = user.id
    yield at, container, user
    state.get_container.clear()
    container.db.dispose()


def _ok(at):
    assert not at.exception, [e.value for e in at.exception]
    return at


def test_series_page_quick_recording(ui):
    at, c, user = ui
    _ok(at.run())
    at.switch_page("views/series.py")
    _ok(at.run())
    # Felvétel szöveges pozícióval
    at.text_input(key="mys_query").input("Space")
    _ok(at.run())
    at.text_input(key=f"mys_pos_{SPACE}").input("S1E2")
    at.button(key="mys_add").click()
    _ok(at.run())
    assert c.series.watched(user.id, SPACE) == {(1, 1), (1, 2)}
    # +1 rész közvetlenül a listából
    at.button(key=f"mys_{SPACE}_plus1").click()
    _ok(at.run())
    assert (1, 3) in c.series.watched(user.id, SPACE)
    # Évad végéig → a 2. évad
    at.button(key=f"mys_{SPACE}_season_end").click()
    _ok(at.run())
    assert c.series.progress(user.id, SPACE).finished


def test_tracker_grid_click_marks_up_to(ui):
    """A böngészőben a párbeszédablak nyitva marad (fragment-újrafutás); az AppTest mindig a teljes
    oldalt futtatja, ezért minden lépés előtt újra megnyitjuk."""
    at, c, user = ui
    key = f"epdlg_{SPACE}"

    def step(action):
        at.session_state["pending_dialog"] = ("episodes", SPACE)
        _ok(at.run())
        action()
        _ok(at.run())

    _ok(at.run())
    step(lambda: at.button(key=f"{key}_c_2_1").click())             # „idáig láttam”
    assert c.series.watched(user.id, SPACE) == {(1, 1), (1, 2), (1, 3), (2, 1)}
    step(lambda: at.button(key=f"{key}_c_2_1").click())             # ugyanarra újra: egyet visszalép
    assert c.series.watched(user.id, SPACE) == {(1, 1), (1, 2), (1, 3)}
    at.session_state[f"{key}_mode"] = "toggle"
    step(lambda: at.button(key=f"{key}_c_1_2").click())             # csak ezt ki
    assert c.series.watched(user.id, SPACE) == {(1, 1), (1, 3)}
    step(lambda: at.text_input(key=f"{key}_pos_v3").input("2x2"))   # szöveges pozíció (3 művelet után v3)
    assert len(c.series.watched(user.id, SPACE)) == 5
    step(lambda: at.button(key=f"{key}_clear").click())
    assert c.series.watched(user.id, SPACE) == set()


def test_stale_process_after_update_shows_restart_instead_of_error(ui, monkeypatch):
    """Ha a futó folyamat régebbi verziójú, mint a lemezen lévő fájlok, nem dob hibát (pl. KeyError),
    hanem újraindítást kér. (A tesztkörnyezetben nincs Filmajanlo.cmd, így nem indít újra semmit.)"""
    at, _, _ = ui
    import core.version

    monkeypatch.setattr(core.version, "APP_VERSION", "0.0.1")
    _ok(at.run())
    assert at.title[0].value == "A Filmajánló frissült"
    assert "0.0.1" in at.info[0].value
