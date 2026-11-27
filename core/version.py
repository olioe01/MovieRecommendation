"""Az alkalmazás verziója (a projekt gyökerében lévő VERSION fájlból).

Kiadáskor csak a VERSION fájlt kell átírni. A közös adatbázist csak az azonos
verziójú példányok használják; a régebbiek helyben dolgoznak, amíg frissítés után
az adataik automatikusan át nem kerülnek.
"""
from __future__ import annotations

from pathlib import Path

_VERSION_FILE = Path(__file__).resolve().parent.parent / "VERSION"


def _read_version() -> str:
    try:
        return _VERSION_FILE.read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:  # pragma: no cover
        return "0.0.0"


APP_VERSION = _read_version()


def parse_version(value: str | None) -> tuple[int, ...]:
    parts = []
    for piece in (value or "0").strip().lstrip("v").split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)
