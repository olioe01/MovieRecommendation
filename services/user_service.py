"""Felhasználói profilok, listák és műfaji preferenciák kezelése."""
from __future__ import annotations

import logging
from typing import Callable, Optional

from core.constants import Feedback, ListType
from core.media import matches
from database.connection import Database
from database.models import Movie, User
from database.repositories import (
    GenrePreferenceRepository,
    ListRepository,
    MovieRepository,
    RatingRepository,
    RecommendationLogRepository,
    UserRepository,
)

logger = logging.getLogger(__name__)


class UserServiceError(ValueError):
    pass


class UserService:
    def __init__(self, db: Database, on_change: Optional[Callable[[int], None]] = None) -> None:
        self.db = db
        self.on_change = on_change

    def _changed(self, user_id: int) -> None:
        if self.on_change:
            self.on_change(user_id)

    # --- Profilok -------------------------------------------------------------
    def create_user(self, name: str) -> User:
        name = (name or "").strip()
        if not name:
            raise UserServiceError("A profil neve nem lehet üres.")
        if len(name) > 100:
            raise UserServiceError("A profil neve legfeljebb 100 karakter lehet.")
        with self.db.session() as session:
            repo = UserRepository(session)
            if repo.get_by_name(name):
                raise UserServiceError(f"Már létezik „{name}” nevű profil.")
            user = repo.create(name)
            logger.info("Új profil: %s (#%s)", user.name, user.id)
            return user

    def list_users(self) -> list[User]:
        with self.db.session() as session:
            return UserRepository(session).all()

    def get_user(self, user_id: int) -> Optional[User]:
        with self.db.session() as session:
            return UserRepository(session).get(user_id)

    def rename_user(self, user_id: int, new_name: str) -> None:
        new_name = (new_name or "").strip()
        if not new_name:
            raise UserServiceError("A profil neve nem lehet üres.")
        with self.db.session() as session:
            repo = UserRepository(session)
            other = repo.get_by_name(new_name)
            if other and other.id != user_id:
                raise UserServiceError(f"Már létezik „{new_name}” nevű profil.")
            user = repo.get(user_id)
            if user:
                user.name = new_name

    def delete_user(self, user_id: int, password: Optional[str]) -> str:
        """Profil végleges törlése (értékelések, listák, haladás is) – csak a törlési jelszóval.
        Visszatér: a törölt profil neve."""
        from core.profile_guard import check_delete_password

        if not check_delete_password(password):
            raise UserServiceError("Hibás jelszó – a profil nem lett törölve.")
        with self.db.session() as session:
            repo = UserRepository(session)
            user = repo.get(user_id)
            if user is None:
                raise UserServiceError("A profil nem található.")
            name = user.name
            repo.delete(user_id)
        from database.sync import mark_profile_deleted

        mark_profile_deleted(self.db, name)  # a szinkron ne hozza vissza más gépek helyi adataiból
        logger.info("Profil törölve: %s (#%s)", name, user_id)
        self._changed(user_id)
        return name

    def set_onboarding_completed(self, user_id: int, value: bool = True) -> None:
        with self.db.session() as session:
            user = UserRepository(session).get(user_id)
            if user:
                user.onboarding_completed = value

    # --- Listák -------------------------------------------------------------------
    def add_to_list(self, user_id: int, movie_id: int, list_type: ListType) -> bool:
        list_type = ListType(list_type)
        with self.db.session() as session:
            if MovieRepository(session).get(movie_id) is None:
                raise UserServiceError("Ismeretlen film.")
            lists = ListRepository(session)
            added = lists.add(user_id, movie_id, list_type.value)
            logs = RecommendationLogRepository(session)
            if list_type == ListType.WATCHED:
                lists.remove(user_id, movie_id, ListType.WATCHLIST.value)
                lists.remove(user_id, movie_id, ListType.NOT_SEEN.value)
                logs.mark_feedback(user_id, movie_id, Feedback.WATCHED.value)
            elif list_type == ListType.WATCHLIST:
                lists.remove(user_id, movie_id, ListType.DISMISSED.value)
                logs.mark_feedback(user_id, movie_id, Feedback.WATCHLIST.value)
            elif list_type == ListType.INTERESTED:
                lists.remove(user_id, movie_id, ListType.DISMISSED.value)
                logs.mark_feedback(user_id, movie_id, Feedback.INTERESTED.value)
            elif list_type == ListType.DISMISSED:
                lists.remove(user_id, movie_id, ListType.INTERESTED.value)
                lists.remove(user_id, movie_id, ListType.WATCHLIST.value)
                logs.mark_feedback(user_id, movie_id, Feedback.DISMISSED.value)
            elif list_type == ListType.FAVORITE:
                lists.add(user_id, movie_id, ListType.WATCHED.value)
                lists.remove(user_id, movie_id, ListType.WATCHLIST.value)
        self._changed(user_id)
        return added

    def remove_from_list(self, user_id: int, movie_id: int, list_type: ListType) -> bool:
        with self.db.session() as session:
            removed = ListRepository(session).remove(user_id, movie_id, ListType(list_type).value)
        self._changed(user_id)
        return removed

    def toggle(self, user_id: int, movie_id: int, list_type: ListType) -> bool:
        """Ki-/bekapcsolja a listatagságot; visszatér az új állapottal."""
        if self.statuses(user_id, movie_id) & {ListType(list_type).value}:
            self.remove_from_list(user_id, movie_id, list_type)
            return False
        self.add_to_list(user_id, movie_id, list_type)
        return True

    def statuses(self, user_id: int, movie_id: int) -> set[str]:
        with self.db.session() as session:
            return ListRepository(session).statuses(user_id, movie_id)

    def list_movie_ids(self, user_id: int, list_type: ListType, media: Optional[str] = None) -> set[int]:
        """``media``: "movie" | "tv" | None (mind)."""
        with self.db.session() as session:
            ids = ListRepository(session).movie_ids(user_id, ListType(list_type).value)
        return {m for m in ids if matches(m, media)}

    def list_movies(self, user_id: int, list_type: ListType, media: Optional[str] = None) -> list[Movie]:
        with self.db.session() as session:
            return [e.movie for e in ListRepository(session).entries(user_id, ListType(list_type).value)
                    if matches(e.movie_id, media)]

    def seen_movie_ids(self, user_id: int, media: Optional[str] = None) -> set[int]:
        with self.db.session() as session:
            rated = RatingRepository(session).movie_ids(user_id)
            watched = ListRepository(session).movie_ids(user_id, ListType.WATCHED.value)
        return {m for m in rated | watched if matches(m, media)}

    def all_statuses(self, user_id: int) -> dict[int, set[str]]:
        with self.db.session() as session:
            result: dict[int, set[str]] = {}
            for entry in ListRepository(session).all_for_user(user_id):
                result.setdefault(entry.movie_id, set()).add(entry.list_type)
            for movie_id in RatingRepository(session).movie_ids(user_id):
                result.setdefault(movie_id, set()).add("rated")
            return result

    # --- Műfaji preferenciák ----------------------------------------------------------
    def genre_preferences(self, user_id: int) -> dict[int, int]:
        with self.db.session() as session:
            return GenrePreferenceRepository(session).for_user(user_id)

    def set_genre_preferences(self, user_id: int, liked: list[int], disliked: list[int]) -> None:
        overlap = set(liked) & set(disliked)
        if overlap:
            raise UserServiceError("Egy műfaj nem lehet egyszerre kedvelt és nem kedvelt.")
        with self.db.session() as session:
            GenrePreferenceRepository(session).replace(user_id, liked, disliked)
        self._changed(user_id)
