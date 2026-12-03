"""A program három, egymástól független része: filmek, sorozatok és könyvek.

Mindhárom saját értékelésekből tanul, saját ajánlást ad; ez a modul a feliratokat
és a közös segédfüggvényeket tartalmazza.
"""
from __future__ import annotations

from dataclasses import dataclass

MOVIE, TV, BOOK = "movie", "tv", "book"
SCREEN_MEDIA = (MOVIE, TV)
ALL_MEDIA = (MOVIE, TV, BOOK)


@dataclass(frozen=True)
class MediaLabels:
    key: str
    section: str          # menücím: „Filmek”
    noun: str             # „film”
    plural: str           # „filmek”
    accusative: str       # „filmet”
    seen_verb: str        # „Megnéztem”
    seen_list: str        # „Megnézett”
    todo_list: str        # „Megnézendő”
    icon: str


LABELS: dict[str, MediaLabels] = {
    MOVIE: MediaLabels(MOVIE, "Filmek", "film", "filmek", "filmet", "Megnéztem", "Megnézett", "Megnézendő",
                       ":material/movie:"),
    TV: MediaLabels(TV, "Sorozatok", "sorozat", "sorozatok", "sorozatot", "Végignéztem", "Megnézett",
                    "Megnézendő", ":material/live_tv:"),
    BOOK: MediaLabels(BOOK, "Könyvek", "könyv", "könyvek", "könyvet", "Elolvastam", "Elolvasott", "Olvasandó",
                      ":material/menu_book:"),
}


def media_of_id(movie_id: int) -> str:
    """A ``movies`` táblában a sorozatok azonosítója negatív."""
    return TV if int(movie_id) < 0 else MOVIE


def matches(movie_id: int, media: str | None) -> bool:
    """Igaz, ha a film/sorozat azonosítója a megadott típushoz tartozik (``None``/"all": mind)."""
    if media not in SCREEN_MEDIA:
        return True
    return media_of_id(movie_id) == media
