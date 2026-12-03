"""Filmértékelések rögzítése és lekérdezése."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable, Optional

import pandas as pd

from core.constants import ASPECT_KEYS, MAX_SCORE, MIN_SCORE, Feedback, ListType
from core.media import matches
from database.connection import Database
from database.models import Rating
from database.repositories import ListRepository, MovieRepository, RatingRepository, RecommendationLogRepository

logger = logging.getLogger(__name__)


class RatingError(ValueError):
    pass


def validate_score(value, name: str = "Értékelés") -> float:
    try:
        score = float(value)
    except (TypeError, ValueError):
        raise RatingError(f"{name}: számot várok {MIN_SCORE}–{MAX_SCORE} között.") from None
    if not MIN_SCORE <= score <= MAX_SCORE:
        raise RatingError(f"{name}: az értéknek {MIN_SCORE} és {MAX_SCORE} között kell lennie.")
    return score


class RatingService:
    def __init__(self, db: Database, on_change: Optional[Callable[[int], None]] = None) -> None:
        self.db = db
        self.on_change = on_change

    def rate(self, user_id: int, movie_id: int, score: float, aspects: Optional[dict] = None,
             review: Optional[str] = None, source: str = "manual",
             created_at: Optional[datetime] = None) -> Rating:
        score = validate_score(score)
        clean_aspects = {}
        for key, value in (aspects or {}).items():
            if value is None or value == "":
                continue
            if key not in ASPECT_KEYS:
                raise RatingError(f"Ismeretlen értékelési szempont: {key}")
            clean_aspects[key] = int(round(validate_score(value, key)))
        review = (review or "").strip()[:2000] or None
        with self.db.session() as session:
            if MovieRepository(session).get(movie_id) is None:
                raise RatingError("A film nem található az adatbázisban.")
            rating = RatingRepository(session).upsert(user_id, movie_id, score, clean_aspects, review,
                                                       source=source, created_at=created_at)
            lists = ListRepository(session)
            lists.add(user_id, movie_id, ListType.WATCHED.value)
            lists.remove(user_id, movie_id, ListType.WATCHLIST.value)
            lists.remove(user_id, movie_id, ListType.NOT_SEEN.value)
            RecommendationLogRepository(session).mark_feedback(user_id, movie_id, Feedback.RATED.value)
        logger.info("Értékelés: user=%s movie=%s score=%s", user_id, movie_id, score)
        # Az ízlésprofil automatikus frissítése
        if self.on_change:
            self.on_change(user_id)
        return rating

    def delete_rating(self, user_id: int, movie_id: int) -> bool:
        with self.db.session() as session:
            deleted = RatingRepository(session).delete(user_id, movie_id)
        if deleted and self.on_change:
            self.on_change(user_id)
        return deleted

    def get_rating(self, user_id: int, movie_id: int) -> Optional[Rating]:
        with self.db.session() as session:
            return RatingRepository(session).get(user_id, movie_id)

    def user_ratings(self, user_id: int, media: Optional[str] = None) -> list[Rating]:
        """``media``: "movie" | "tv" | None (mind)."""
        with self.db.session() as session:
            return [r for r in RatingRepository(session).for_user(user_id) if matches(r.movie_id, media)]

    def ratings_dataframe(self, user_id: int) -> pd.DataFrame:
        rows = []
        for r in self.user_ratings(user_id):
            m = r.movie
            rows.append({
                "movie_id": m.id, "title": m.title, "year": m.release_year, "score": r.score,
                "genres": ", ".join(m.genre_names), "directors": ", ".join(p.name for p in m.directors),
                "vote_average": m.vote_average, "review": r.review or "", "created_at": r.created_at,
                **{f"aspect_{k}": r.aspects.get(k) for k in ASPECT_KEYS},
            })
        return pd.DataFrame(rows)
