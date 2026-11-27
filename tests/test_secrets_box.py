import pytest

from core.secrets_box import WrongPassword, needs_unlock, seal, unseal


def test_seal_roundtrip_and_wrong_password(tmp_path, monkeypatch):
    path = tmp_path / "shared.enc"
    seal({"DATABASE_URL": "postgresql://u:p@h/db", "TMDB_READ_TOKEN": "eyJx", "OTHER": "x"}, "filmeste", path)
    assert "postgresql" not in path.read_text()
    assert unseal("filmeste", path) == {"DATABASE_URL": "postgresql://u:p@h/db", "TMDB_READ_TOKEN": "eyJx"}
    with pytest.raises(WrongPassword):
        unseal("rossz", path)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert needs_unlock(path)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h/db")
    assert not needs_unlock(path)
