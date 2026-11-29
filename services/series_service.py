"""Sorozatok: részek (évadonként) és a felhasználó nézési haladása.

Részt értékelni nem lehet – csak a teljes sorozatot (a szokásos értékeléssel). A megnézett
részek aránya viszont implicit pozitív jelként bekerül az ízlésprofilba.
"""
from __future__ import annotations

import logging
import re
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
    next_name: Optional[str] = None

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


_POSITION = re.compile(r"^\s*(?:s(?:eason)?|évad)?\s*(\d{1,3})\s*(?:[ex×x/.:,;\-]|\s|rész|ep(?:isode)?)+\s*(\d{1,4})\s*$",
                       re.IGNORECASE)


def parse_position(text: str) -> Optional[EpisodeKey]:
    """„S3E5”, „s03e05”, „3x5”, „3 5”, „3/5”, „3. évad 5. rész” → (3, 5); értelmezhetetlen: None."""
    if not text:
        return None
    cleaned = re.sub(r"\.\s*(évad|rész)", r" \1", text.strip().lower())
    cleaned = cleaned.replace("évad", " ").replace("rész", " ")
    match = _POSITION.match(cleaned)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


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

    def advance(self, user_id: int, series_id: int, count: int = 1) -> list[EpisodeKey]:
        """„Megnéztem még N részt”: a legutóbb látott után következő ``count`` megjelent részt
        jelöli megnézettnek. Visszatér: az újonnan jelölt részek."""
        episodes = self.episodes(series_id)
        watched = self.watched(user_id, series_id)
        last = max(watched) if watched else (0, 0)
        today = _today()
        upcoming = [(e.season_number, e.episode_number) for e in episodes
                    if is_aired(e, today) and (e.season_number, e.episode_number) > last
                    and (e.season_number, e.episode_number) not in watched][:max(0, int(count))]
        if upcoming:
            self.set_watched(user_id, series_id, watched | set(upcoming))
        return upcoming

    def finish_season(self, user_id: int, series_id: int) -> Optional[int]:
        """Az aktuális (a következő részt tartalmazó) évad végéig minden megjelent rész megnézett.
        Visszatér: az évad száma, vagy None, ha nincs mit jelölni."""
        episodes = self.episodes(series_id)
        watched = self.watched(user_id, series_id)
        progress = self._progress(None, episodes, watched)
        if progress.next_episode is None:
            return None
        season = progress.next_episode[0]
        today = _today()
        through = {(e.season_number, e.episode_number) for e in episodes
                   if is_aired(e, today) and e.season_number <= season}
        self.set_watched(user_id, series_id, watched | through)
        return season

    def mark_position(self, user_id: int, series_id: int, text: str) -> EpisodeKey:
        """Szöveges „hol tartok” (pl. „S3E5”): eddig minden megnézett, utána semmi."""
        position = parse_position(text)
        if position is None:
            raise ValueError("Nem értem – írd így: S3E5, 3x5 vagy 3 5.")
        episodes = self.episodes(series_id)
        keys = {(e.season_number, e.episode_number) for e in episodes}
        if keys and position not in keys:
            seasons = sorted({s for s, _ in keys})
            if position[0] not in seasons:
                raise ValueError(f"Nincs {position[0]}. évad (évadok: {seasons[0]}–{seasons[-1]}).")
            last = max(e for s, e in keys if s == position[0])
            raise ValueError(f"A {position[0]}. évadban {last} rész van.")
        self.mark_up_to(user_id, series_id, *position)
        return position

    def toggle_episode(self, user_id: int, series_id: int, season: int, episode: int) -> bool:
        """Egy rész ki-/bepipálása. Visszatér: megnézett-e most."""
        watched = self.watched(user_id, series_id)
        key = (int(season), int(episode))
        now_watched = key not in watched
        self.set_watched(user_id, series_id, (watched | {key}) if now_watched else (watched - {key}))
        return now_watched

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
        total = len(ordered) or ((series.number_of_episodes or 0) if series is not None else 0)
        next_name = next((e.name for e in aired if (e.season_number, e.episode_number) == next_episode), None)
        return SeriesProgress(series=series, watched=len(seen) if keys else len(watched),
                              aired=len(keys) or total, total=total, next_episode=next_episode,
                              last_episode=last, last_watched_at=last_watched_at, next_name=next_name)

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
