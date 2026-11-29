"""Sorozatok: részek (évadonként) és a felhasználó nézési haladása.

Részt értékelni nem lehet – csak a teljes sorozatot (a szokásos értékeléssel). A megnézett
részek aránya viszont implicit pozitív jelként bekerül az ízlésprofilba.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

from core.constants import Feedback, ListType
from database.connection import Database
from database.models import Episode, Movie, utcnow
from database.repositories import (
    EpisodeProgressRepository,
    EpisodeRepository,
    ListRepository,
    MovieRepository,
    RecommendationLogRepository,
)
from services.tmdb_service import TMDBError

logger = logging.getLogger(__name__)

EpisodeKey = tuple[int, int]  # (évad, rész)


@dataclass
class SeriesProgress:
    series: Movie
    watched: int
    aired: int
    total: int
    next_episode: Optional[EpisodeKey]
    last_episode: Optional[EpisodeKey]
    last_watched_at: Optional[object] = None

    @property
    def fraction(self) -> float:
        return min(1.0, self.watched / self.aired) if self.aired else 0.0

    @property
    def finished(self) -> bool:
        return self.aired > 0 and self.watched >= self.aired


def _today() -> str:
    return utcnow().date().isoformat()


def is_aired(episode: Episode, today: Optional[str] = None) -> bool:
    return bool(episode.air_date) and episode.air_date <= (today or _today())


def episodes_up_to(episodes: Iterable[Episode], season: int, episode: int) -> set[EpisodeKey]:
    """Az adott részig (azt is beleértve) az összes rész, évad- és részsorrendben."""
    return {(e.season_number, e.episode_number) for e in episodes
            if (e.season_number, e.episode_number) <= (season, episode)}


class SeriesService:
    def __init__(self, db: Database, importer=None, on_change: Optional[Callable[[int], None]] = None) -> None:
        self.db = db
        self.importer = importer
        self.on_change = on_change

    # --- Részek -----------------------------------------------------------------------
    def episodes(self, series_id: int, fetch: bool = True) -> list[Episode]:
        """A sorozat részei évad/rész sorrendben; ha kell, letölti őket a TMDB-ről."""
        if fetch and self.importer is not None:
            try:
                self.importer.ensure_episodes(series_id)
            except TMDBError as exc:  # hálózati hiba: a meglévő (esetleg régi) adatokkal dolgozunk
                logger.warning("A sorozat részei nem tölthetők le (%s): %s", series_id, exc)
        with self.db.session() as session:
            return EpisodeRepository(session).for_series(series_id)

    @staticmethod
    def by_season(episodes: Iterable[Episode]) -> dict[int, list[Episode]]:
        seasons: dict[int, list[Episode]] = {}
        for e in episodes:
            seasons.setdefault(e.season_number, []).append(e)
        return dict(sorted(seasons.items()))

    # --- Haladás ------------------------------------------------------------------------
    def watched(self, user_id: int, series_id: int) -> set[EpisodeKey]:
        with self.db.session() as session:
            return EpisodeProgressRepository(session).watched(user_id, series_id)

    def set_watched(self, user_id: int, series_id: int, episodes: Iterable[EpisodeKey]) -> tuple[int, int]:
        """A megnézett részek halmazát a megadottra állítja (pipálás). Ha minden megjelent részt
        látott, a sorozat a „Megnézett” listára kerül."""
        episodes = {(int(s), int(e)) for s, e in episodes}
        with self.db.session() as session:
            series = MovieRepository(session).get(series_id)
            if series is None or not series.is_tv:
                raise ValueError("Ismeretlen sorozat.")
            changes = EpisodeProgressRepository(session).set_watched(user_id, series_id, episodes)
            all_episodes = EpisodeRepository(session).for_series(series_id)
            today = _today()
            aired = {(e.season_number, e.episode_number) for e in all_episodes if is_aired(e, today)}
            lists = ListRepository(session)
            if episodes:
                lists.remove(user_id, series_id, ListType.NOT_SEEN.value)
                RecommendationLogRepository(session).mark_feedback(user_id, series_id, Feedback.WATCHED.value)
            if aired and aired <= episodes:
                lists.add(user_id, series_id, ListType.WATCHED.value)
                lists.remove(user_id, series_id, ListType.WATCHLIST.value)
        if self.on_change:
            self.on_change(user_id)
        return changes

    def mark_up_to(self, user_id: int, series_id: int, season: int, episode: int,
                   keep_later: bool = False) -> tuple[int, int]:
        """„Idáig jutottam”: az adott részig minden megnézett. ``keep_later=False`` esetén a későbbi
        pipák törlődnek (a haladás pontosan eddig tart)."""
        episodes = self.episodes(series_id, fetch=False)
        wanted = episodes_up_to(episodes, season, episode)
        if keep_later:
            wanted |= self.watched(user_id, series_id)
        return self.set_watched(user_id, series_id, wanted)

    def progress(self, user_id: int, series_id: int, episodes: Optional[list[Episode]] = None) -> SeriesProgress:
        with self.db.session() as session:
            series = MovieRepository(session).get(series_id)
        episodes = episodes if episodes is not None else self.episodes(series_id, fetch=False)
        return self._progress(series, episodes, self.watched(user_id, series_id))

    @staticmethod
    def _progress(series: Movie, episodes: list[Episode], watched: set[EpisodeKey],
                  last_watched_at=None) -> SeriesProgress:
        today = _today()
        ordered = sorted(episodes, key=lambda e: (e.season_number, e.episode_number))
        aired = [e for e in ordered if is_aired(e, today)]
        keys = [(e.season_number, e.episode_number) for e in aired]
        seen = [k for k in keys if k in watched]
        last = max(watched) if watched else None
        next_episode = next((k for k in keys if k not in watched and (last is None or k > last)), None)
        if next_episode is None:
            next_episode = next((k for k in keys if k not in watched), None)
        total = len(ordered) or (series.number_of_episodes or 0)
        return SeriesProgress(series=series, watched=len(seen) if keys else len(watched),
                              aired=len(keys) or total, total=total, next_episode=next_episode,
                              last_episode=last, last_watched_at=last_watched_at)

    def user_progress(self, user_id: int) -> list[SeriesProgress]:
        """Az összes elkezdett sorozat haladása, a legutóbb nézett elöl."""
        with self.db.session() as session:
            progress_repo = EpisodeProgressRepository(session)
            by_series = progress_repo.by_series(user_id)
            last_at = progress_repo.last_watched_at(user_id)
            movies = {m.id: m for m in MovieRepository(session).get_many(list(by_series))}
            episode_repo = EpisodeRepository(session)
            items = [self._progress(movies[sid], episode_repo.for_series(sid), watched, last_at.get(sid))
                     for sid, watched in by_series.items() if sid in movies]
        return sorted(items, key=lambda p: p.last_watched_at or utcnow(), reverse=True)
