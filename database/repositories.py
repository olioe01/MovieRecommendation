"""Repository réteg: minden közvetlen adatbázis-művelet itt történik.

A repositoryk egy már megnyitott ``Session``-t kapnak; a tranzakciók
határait a service réteg (``Database.session()``) kezeli.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable, Optional, Sequence

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.orm import Session

from database.models import (
    Episode,
    EpisodeProgress,
    Genre,
    GenrePreference,
    ImportJob,
    Keyword,
    Movie,
    MovieCredit,
    Person,
    Rating,
    RecommendationLog,
    TrainedModel,
    User,
    UserMovieEntry,
    movie_genres,
    movie_keywords,
    utcnow,
)

STUB_FIELDS = (
    "media_type", "title", "original_title", "release_date", "release_year", "overview",
    "vote_average", "vote_count", "popularity", "poster_path", "backdrop_path",
    "original_language", "adult",
)
DETAIL_FIELDS = STUB_FIELDS + ("title_en", "overview_en", "tagline", "runtime", "imdb_id",
                               "number_of_seasons", "number_of_episodes", "series_status", "last_air_date")


def _media_filter(stmt, media_type: Optional[str]):
    """``media_type``: "movie" | "tv" | None/"all" (mindkettő)."""
    if media_type in ("movie", "tv"):
        return stmt.where(Movie.media_type == media_type)
    return stmt


class GenreRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def upsert(self, genre_id: int, name_hu: str | None = None, name_en: str | None = None) -> Genre:
        genre = self.session.get(Genre, genre_id)
        if genre is None:
            genre = Genre(id=genre_id)
            self.session.add(genre)
        if name_hu:
            genre.name_hu = name_hu
        if name_en:
            genre.name_en = name_en
        return genre

    def all(self) -> list[Genre]:
        return list(self.session.scalars(select(Genre).order_by(Genre.name_hu)))

    def count(self) -> int:
        return self.session.scalar(select(func.count(Genre.id))) or 0

    def by_ids(self, ids: Iterable[int]) -> list[Genre]:
        ids = list(ids)
        if not ids:
            return []
        return list(self.session.scalars(select(Genre).where(Genre.id.in_(ids))))


class MovieRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # --- Olvasás ----------------------------------------------------------
    def get(self, movie_id: int) -> Optional[Movie]:
        return self.session.get(Movie, movie_id)

    def get_many(self, movie_ids: Sequence[int]) -> list[Movie]:
        """A megadott sorrendben adja vissza a filmeket (a hiányzókat kihagyja)."""
        if not movie_ids:
            return []
        found = {m.id: m for m in self.session.scalars(select(Movie).where(Movie.id.in_(list(movie_ids))))}
        return [found[i] for i in movie_ids if i in found]

    def existing_ids(self, movie_ids: Iterable[int]) -> set[int]:
        ids = list(movie_ids)
        if not ids:
            return set()
        return set(self.session.scalars(select(Movie.id).where(Movie.id.in_(ids))))

    def detailed_ids(self, movie_ids: Iterable[int]) -> set[int]:
        ids = list(movie_ids)
        if not ids:
            return set()
        return set(self.session.scalars(
            select(Movie.id).where(Movie.id.in_(ids), Movie.details_fetched.is_(True))
        ))

    def ids_missing_details(self, limit: Optional[int] = None) -> list[int]:
        stmt = (select(Movie.id).where(Movie.details_fetched.is_(False))
                .order_by(Movie.popularity.desc().nullslast()))
        if limit:
            stmt = stmt.limit(limit)
        return list(self.session.scalars(stmt))

    def ids_stale(self, older_than: datetime, limit: Optional[int] = None) -> list[int]:
        stmt = (select(Movie.id)
                .where(Movie.details_fetched.is_(True), Movie.details_fetched_at < older_than)
                .order_by(Movie.details_fetched_at))
        if limit:
            stmt = stmt.limit(limit)
        return list(self.session.scalars(stmt))

    def search(
        self,
        query: str = "",
        genre_ids: Sequence[int] = (),
        year_from: Optional[int] = None,
        year_to: Optional[int] = None,
        min_vote: Optional[float] = None,
        max_runtime: Optional[int] = None,
        order: str = "popularity",
        limit: int = 50,
        offset: int = 0,
        person_ids: Sequence[int] = (),
        media_type: Optional[str] = None,
    ) -> list[Movie]:
        stmt = _media_filter(select(Movie), media_type)
        if person_ids:
            stmt = stmt.where(Movie.id.in_(
                select(MovieCredit.movie_id).where(MovieCredit.person_id.in_(list(person_ids)))))
        if query:
            like = f"%{query.strip()}%"
            stmt = stmt.where(or_(Movie.title.ilike(like), Movie.original_title.ilike(like),
                                  Movie.title_en.ilike(like)))
        if genre_ids:
            stmt = stmt.where(Movie.id.in_(
                select(movie_genres.c.movie_id).where(movie_genres.c.genre_id.in_(list(genre_ids)))
            ))
        if year_from:
            stmt = stmt.where(Movie.release_year >= year_from)
        if year_to:
            stmt = stmt.where(Movie.release_year <= year_to)
        if min_vote:
            stmt = stmt.where(Movie.vote_average >= min_vote)
        if max_runtime:
            stmt = stmt.where(or_(Movie.runtime.is_(None), Movie.runtime <= max_runtime))
        order_map = {
            "popularity": Movie.popularity.desc().nullslast(),
            "vote_average": Movie.vote_average.desc().nullslast(),
            "vote_count": Movie.vote_count.desc().nullslast(),
            "year": Movie.release_year.desc().nullslast(),
            "title": Movie.title.asc(),
        }
        stmt = stmt.order_by(order_map.get(order, order_map["popularity"])).limit(limit).offset(offset)
        return list(self.session.scalars(stmt))

    def top_known_by_genre(self, genre_id: int, limit: int, exclude: Iterable[int] = (),
                           min_votes: int = 500, media_type: Optional[str] = None) -> list[Movie]:
        exclude = list(exclude)
        stmt = (select(Movie)
                .join(movie_genres, movie_genres.c.movie_id == Movie.id)
                .where(movie_genres.c.genre_id == genre_id, Movie.vote_count >= min_votes))
        stmt = _media_filter(stmt, media_type)
        if exclude:
            stmt = stmt.where(Movie.id.notin_(exclude))
        stmt = stmt.order_by(Movie.vote_count.desc()).limit(limit)
        return list(self.session.scalars(stmt))

    def needing_embedding(self, model_name: str, limit: int) -> list[Movie]:
        stmt = (select(Movie)
                .where(Movie.details_fetched.is_(True),
                       or_(Movie.embedding.is_(None), Movie.embedding_model != model_name))
                .order_by(Movie.popularity.desc().nullslast())
                .limit(limit))
        return list(self.session.scalars(stmt))

    def count_needing_embedding(self, model_name: str) -> int:
        return self.session.scalar(
            select(func.count(Movie.id)).where(
                Movie.details_fetched.is_(True),
                or_(Movie.embedding.is_(None), Movie.embedding_model != model_name))
        ) or 0

    def embedding_signature(self, model_name: str) -> tuple[int, str]:
        row = self.session.execute(
            select(func.count(Movie.id), func.max(Movie.embedding_updated_at))
            .where(Movie.embedding.isnot(None), Movie.embedding_model == model_name)
        ).one()
        return int(row[0] or 0), str(row[1])

    def counts(self) -> dict[str, int]:
        total = self.session.scalar(select(func.count(Movie.id))) or 0
        detailed = self.session.scalar(select(func.count(Movie.id)).where(Movie.details_fetched.is_(True))) or 0
        embedded = self.session.scalar(select(func.count(Movie.id)).where(Movie.embedding.isnot(None))) or 0
        series = self.session.scalar(select(func.count(Movie.id)).where(Movie.media_type == "tv")) or 0
        return {"total": total, "detailed": detailed, "embedded": embedded, "series": series,
                "movies": total - series}

    # --- Írás -----------------------------------------------------------------
    def upsert_stub(self, data: dict) -> tuple[Movie, bool]:
        """Listából érkező alapadatok mentése. Visszatér: (film, új-e)."""
        movie = self.session.get(Movie, data["id"])
        created = movie is None
        if created:
            movie = Movie(id=data["id"], title=data.get("title") or data.get("original_title") or "?",
                          media_type=data.get("media_type") or ("tv" if data["id"] < 0 else "movie"))
            self.session.add(movie)
        for field in STUB_FIELDS:
            value = data.get(field)
            # A részletes adatokat nem írjuk felül üres listaadattal.
            if value is not None and (created or not movie.details_fetched or field in
                                      ("vote_average", "vote_count", "popularity")):
                setattr(movie, field, value)
        if created and data.get("genre_ids"):
            movie.genres = GenreRepository(self.session).by_ids(data["genre_ids"])
        return movie, created

    def preload(self, movie_ids=(), keyword_ids=(), person_ids=(), genre_ids=()) -> list:
        """Kötegelt előbetöltés a session identity mapjébe: utána a ``session.get`` nem fordul
        az adatbázishoz (távoli adatbázisnál ez nagyságrendekkel gyorsabb import).
        A visszaadott listát a hívónak meg kell tartania (az identity map gyenge referenciát tart)."""
        loaded: list = []
        for model, ids in ((Movie, movie_ids), (Keyword, keyword_ids), (Person, person_ids), (Genre, genre_ids)):
            ids = list(set(ids))
            for start in range(0, len(ids), 1000):
                loaded.extend(self.session.scalars(select(model).where(model.id.in_(ids[start:start + 1000]))))
        return loaded

    def save_details(self, data: dict) -> Movie:
        movie = self.session.get(Movie, data["id"])
        if movie is None:
            movie = Movie(id=data["id"], title=data.get("title") or "?",
                          media_type=data.get("media_type") or ("tv" if data["id"] < 0 else "movie"))
            self.session.add(movie)
        for field in DETAIL_FIELDS:
            if field in data:
                setattr(movie, field, data[field])
        genre_repo = GenreRepository(self.session)
        for genre_id, name in data.get("genres", []):
            genre_repo.upsert(genre_id, name_hu=name)
        self.session.flush()
        movie.genres = genre_repo.by_ids([g for g, _ in data.get("genres", [])])

        keywords = []
        for kw_id, kw_name in data.get("keywords", []):
            kw = self.session.get(Keyword, kw_id)
            if kw is None:
                kw = Keyword(id=kw_id, name=kw_name)
                self.session.add(kw)
            keywords.append(kw)
        movie.keywords = keywords

        movie.credits.clear()
        self.session.flush()
        seen: set[tuple[int, str]] = set()
        for credit in data.get("credits", []):
            key = (credit["person_id"], credit["role"])
            if key in seen:
                continue
            seen.add(key)
            person = self.session.get(Person, credit["person_id"])
            if person is None:
                person = Person(id=credit["person_id"], name=credit["name"],
                                profile_path=credit.get("profile_path"))
                self.session.add(person)
            movie.credits.append(MovieCredit(person=person, role=credit["role"],
                                             character=credit.get("character"),
                                             order=credit.get("order", 0)))
        movie.details_fetched = True
        movie.details_fetched_at = utcnow()
        return movie

    def set_embedding(self, movie_id: int, vector: bytes, model_name: str, text_hash: str) -> None:
        self.session.execute(
            update(Movie).where(Movie.id == movie_id).values(
                embedding=vector, embedding_model=model_name,
                embedding_hash=text_hash, embedding_updated_at=utcnow())
        )

    def clear_embedding(self, movie_id: int) -> None:
        self.session.execute(update(Movie).where(Movie.id == movie_id).values(
            embedding=None, embedding_hash=None))


class PersonRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def search(self, query: str, limit: int = 20) -> list[dict]:
        """Színészek és rendezők név szerint; a több filmmel szereplők előbb."""
        query = (query or "").strip()
        if len(query) < 2:
            return []
        n_movies = func.count(func.distinct(MovieCredit.movie_id))
        directed = func.sum(case((MovieCredit.role == "director", 1), else_=0))
        rows = self.session.execute(
            select(Person.id, Person.name, n_movies, directed)
            .join(MovieCredit, MovieCredit.person_id == Person.id)
            .where(Person.name.ilike(f"%{query}%"))
            .group_by(Person.id, Person.name)
            .order_by(n_movies.desc(), Person.name)
            .limit(limit))
        return [{"id": pid, "name": name, "movies": int(n), "directed": int(d or 0)} for pid, name, n, d in rows]

    def names(self, person_ids: Iterable[int]) -> dict[int, str]:
        ids = list(person_ids)
        if not ids:
            return {}
        return dict(self.session.execute(select(Person.id, Person.name).where(Person.id.in_(ids))).all())


class UserRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(self, name: str) -> User:
        user = User(name=name, preferences={})
        self.session.add(user)
        self.session.flush()
        return user

    def get(self, user_id: int) -> Optional[User]:
        return self.session.get(User, user_id)

    def get_by_name(self, name: str) -> Optional[User]:
        return self.session.scalar(select(User).where(func.lower(User.name) == name.lower()))

    def all(self) -> list[User]:
        return list(self.session.scalars(select(User).order_by(User.name)))

    def delete(self, user_id: int) -> None:
        user = self.get(user_id)
        if user:
            self.session.delete(user)


class RatingRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: int, movie_id: int) -> Optional[Rating]:
        return self.session.scalar(select(Rating).where(Rating.user_id == user_id, Rating.movie_id == movie_id))

    def upsert(self, user_id: int, movie_id: int, score: float, aspects: dict | None,
               review: str | None, source: str = "manual",
               created_at: datetime | None = None) -> Rating:
        rating = self.get(user_id, movie_id)
        if rating is None:
            rating = Rating(user_id=user_id, movie_id=movie_id, source=source,
                            created_at=created_at or utcnow())
            self.session.add(rating)
        rating.score = float(score)
        rating.aspects = dict(aspects or {})
        rating.review = review or None
        rating.updated_at = utcnow()
        self.session.flush()
        return rating

    def delete(self, user_id: int, movie_id: int) -> bool:
        result = self.session.execute(delete(Rating).where(Rating.user_id == user_id, Rating.movie_id == movie_id))
        return bool(result.rowcount)

    def for_user(self, user_id: int) -> list[Rating]:
        return list(self.session.scalars(
            select(Rating).where(Rating.user_id == user_id).order_by(Rating.created_at)))

    def movie_ids(self, user_id: int) -> set[int]:
        return set(self.session.scalars(select(Rating.movie_id).where(Rating.user_id == user_id)))

    def all_with_user_names(self) -> list[tuple[Rating, str]]:
        """Minden profil minden értékelése a profil nevével (egyetlen lekérdezés)."""
        rows = self.session.execute(select(Rating, User.name).join(User, User.id == Rating.user_id)
                                    .order_by(Rating.updated_at.desc()))
        return [(rating, name) for rating, name in rows]

    def signature(self, user_id: int) -> tuple[int, str]:
        row = self.session.execute(
            select(func.count(Rating.id), func.max(Rating.updated_at)).where(Rating.user_id == user_id)
        ).one()
        return int(row[0] or 0), str(row[1])


class ListRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, user_id: int, movie_id: int, list_type: str) -> bool:
        if self.has(user_id, movie_id, list_type):
            return False
        self.session.add(UserMovieEntry(user_id=user_id, movie_id=movie_id, list_type=list_type))
        self.session.flush()
        return True

    def remove(self, user_id: int, movie_id: int, list_type: str) -> bool:
        result = self.session.execute(delete(UserMovieEntry).where(
            UserMovieEntry.user_id == user_id, UserMovieEntry.movie_id == movie_id,
            UserMovieEntry.list_type == list_type))
        return bool(result.rowcount)

    def has(self, user_id: int, movie_id: int, list_type: str) -> bool:
        return self.session.scalar(select(UserMovieEntry.id).where(
            UserMovieEntry.user_id == user_id, UserMovieEntry.movie_id == movie_id,
            UserMovieEntry.list_type == list_type)) is not None

    def movie_ids(self, user_id: int, list_type: str) -> set[int]:
        return set(self.session.scalars(select(UserMovieEntry.movie_id).where(
            UserMovieEntry.user_id == user_id, UserMovieEntry.list_type == list_type)))

    def entries(self, user_id: int, list_type: str) -> list[UserMovieEntry]:
        return list(self.session.scalars(
            select(UserMovieEntry)
            .where(UserMovieEntry.user_id == user_id, UserMovieEntry.list_type == list_type)
            .order_by(UserMovieEntry.created_at.desc())))

    def pairs_of_type(self, list_type: str) -> set[tuple[int, int]]:
        """(user_id, movie_id) párok az összes profilra."""
        return {(u, m) for u, m in self.session.execute(
            select(UserMovieEntry.user_id, UserMovieEntry.movie_id).where(UserMovieEntry.list_type == list_type))}

    def counts_by_user(self) -> dict[tuple[int, str], int]:
        rows = self.session.execute(select(UserMovieEntry.user_id, UserMovieEntry.list_type, func.count())
                                    .group_by(UserMovieEntry.user_id, UserMovieEntry.list_type))
        return {(u, t): n for u, t, n in rows}

    def all_for_user(self, user_id: int) -> list[UserMovieEntry]:
        return list(self.session.scalars(select(UserMovieEntry).where(UserMovieEntry.user_id == user_id)))

    def statuses(self, user_id: int, movie_id: int) -> set[str]:
        return set(self.session.scalars(select(UserMovieEntry.list_type).where(
            UserMovieEntry.user_id == user_id, UserMovieEntry.movie_id == movie_id)))

    def signature(self, user_id: int) -> tuple[int, str]:
        row = self.session.execute(
            select(func.count(UserMovieEntry.id), func.max(UserMovieEntry.created_at))
            .where(UserMovieEntry.user_id == user_id)).one()
        return int(row[0] or 0), str(row[1])


class GenrePreferenceRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def set(self, user_id: int, genre_id: int, preference: int) -> None:
        pref = self.session.get(GenrePreference, (user_id, genre_id))
        if preference == 0:
            if pref:
                self.session.delete(pref)
            return
        if pref is None:
            self.session.add(GenrePreference(user_id=user_id, genre_id=genre_id, preference=preference))
        else:
            pref.preference = preference

    def for_user(self, user_id: int) -> dict[int, int]:
        rows = self.session.scalars(select(GenrePreference).where(GenrePreference.user_id == user_id))
        return {r.genre_id: r.preference for r in rows}

    def replace(self, user_id: int, liked: Iterable[int], disliked: Iterable[int]) -> None:
        self.session.execute(delete(GenrePreference).where(GenrePreference.user_id == user_id))
        disliked = set(disliked)
        for g in set(liked) - disliked:
            self.session.add(GenrePreference(user_id=user_id, genre_id=g, preference=1))
        for g in disliked:
            self.session.add(GenrePreference(user_id=user_id, genre_id=g, preference=-1))


class RecommendationLogRepository:
    DEDUP_WINDOW = timedelta(hours=6)

    def __init__(self, session: Session) -> None:
        self.session = session

    def log(self, user_id: int, items: Sequence[dict], context: str, model_type: str = "baseline") -> int:
        """Ajánlások naplózása; ugyanazt a filmet a deduplikációs ablakon belül nem naplózza újra."""
        if not items:
            return 0
        since = utcnow() - self.DEDUP_WINDOW
        recent = set(self.session.scalars(select(RecommendationLog.movie_id).where(
            RecommendationLog.user_id == user_id, RecommendationLog.created_at >= since,
            RecommendationLog.movie_id.in_([i["movie_id"] for i in items]))))
        added = 0
        for item in items:
            if item["movie_id"] in recent:
                continue
            self.session.add(RecommendationLog(
                user_id=user_id, movie_id=item["movie_id"], context=context,
                score=float(item["score"]), rank=int(item["rank"]),
                predicted_rating=item.get("predicted_rating"),
                reasons=list(item.get("reasons", []))[:6], model_type=model_type))
            added += 1
        return added

    def mark_feedback(self, user_id: int, movie_id: int, feedback: str) -> int:
        result = self.session.execute(
            update(RecommendationLog)
            .where(RecommendationLog.user_id == user_id, RecommendationLog.movie_id == movie_id,
                   or_(RecommendationLog.feedback.is_(None), RecommendationLog.feedback != "rated"))
            .values(feedback=feedback, feedback_at=utcnow()))
        return result.rowcount or 0

    def unanswered_counts(self, user_id: int) -> dict[int, int]:
        rows = self.session.execute(
            select(RecommendationLog.movie_id, func.count(RecommendationLog.id))
            .where(RecommendationLog.user_id == user_id, RecommendationLog.feedback.is_(None))
            .group_by(RecommendationLog.movie_id))
        return {movie_id: count for movie_id, count in rows}

    def for_user(self, user_id: int, limit: Optional[int] = None) -> list[RecommendationLog]:
        stmt = (select(RecommendationLog).where(RecommendationLog.user_id == user_id)
                .order_by(RecommendationLog.created_at.desc()))
        if limit:
            stmt = stmt.limit(limit)
        return list(self.session.scalars(stmt))


class ImportJobRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get_or_create(self, source: str) -> ImportJob:
        job = self.session.scalar(select(ImportJob).where(ImportJob.source == source))
        if job is None:
            job = ImportJob(source=source, next_page=1, status="idle", imported_count=0)
            self.session.add(job)
            self.session.flush()
        return job

    def all(self) -> list[ImportJob]:
        return list(self.session.scalars(select(ImportJob).order_by(ImportJob.source)))

    def reset(self, source: str) -> None:
        job = self.get_or_create(source)
        job.next_page = 1
        job.status = "idle"
        job.last_error = None


class EpisodeRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def for_series(self, series_id: int) -> list[Episode]:
        return list(self.session.scalars(select(Episode).where(Episode.series_id == series_id)
                                         .order_by(Episode.season_number, Episode.episode_number)))

    def replace_season(self, series_id: int, season_number: int, episodes: Sequence[dict]) -> int:
        """Egy évad részeinek mentése (upsert); a TMDB-n már nem szereplő részeket törli."""
        existing = {e.episode_number: e for e in self.session.scalars(select(Episode).where(
            Episode.series_id == series_id, Episode.season_number == season_number))}
        keep = set()
        for data in episodes:
            number = int(data["episode_number"])
            keep.add(number)
            episode = existing.get(number)
            if episode is None:
                episode = Episode(series_id=series_id, season_number=season_number, episode_number=number)
                self.session.add(episode)
            for field in ("name", "air_date", "runtime", "vote_average", "vote_count"):
                setattr(episode, field, data.get(field))
        for number, episode in existing.items():
            if number not in keep:
                self.session.delete(episode)
        return len(keep)

    def aired_counts(self, series_ids: Iterable[int], today: str) -> dict[int, int]:
        """Sorozatonként a már levetített (``air_date <= today``) részek száma."""
        ids = list(series_ids)
        if not ids:
            return {}
        return dict(self.session.execute(
            select(Episode.series_id, func.count(Episode.id))
            .where(Episode.series_id.in_(ids), Episode.air_date.isnot(None), Episode.air_date <= today)
            .group_by(Episode.series_id)).all())

    def counts_by_series(self, series_ids: Iterable[int]) -> dict[int, int]:
        ids = list(series_ids)
        if not ids:
            return {}
        return dict(self.session.execute(select(Episode.series_id, func.count(Episode.id))
                                         .where(Episode.series_id.in_(ids)).group_by(Episode.series_id)).all())


class EpisodeProgressRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def watched(self, user_id: int, series_id: int) -> set[tuple[int, int]]:
        return {(s, e) for s, e in self.session.execute(
            select(EpisodeProgress.season_number, EpisodeProgress.episode_number)
            .where(EpisodeProgress.user_id == user_id, EpisodeProgress.series_id == series_id))}

    def set_watched(self, user_id: int, series_id: int, episodes: Iterable[tuple[int, int]]) -> tuple[int, int]:
        """A megnézett részek halmazát a megadottra állítja. Visszatér: (hozzáadva, eltávolítva)."""
        wanted = {(int(s), int(e)) for s, e in episodes}
        current = self.watched(user_id, series_id)
        removed = current - wanted
        for s, e in removed:
            self.session.execute(delete(EpisodeProgress).where(
                EpisodeProgress.user_id == user_id, EpisodeProgress.series_id == series_id,
                EpisodeProgress.season_number == s, EpisodeProgress.episode_number == e))
        added = wanted - current
        for s, e in sorted(added):
            self.session.add(EpisodeProgress(user_id=user_id, series_id=series_id, season_number=s,
                                             episode_number=e))
        self.session.flush()
        return len(added), len(removed)

    def by_series(self, user_id: int) -> dict[int, set[tuple[int, int]]]:
        out: dict[int, set[tuple[int, int]]] = {}
        for sid, s, e in self.session.execute(
                select(EpisodeProgress.series_id, EpisodeProgress.season_number, EpisodeProgress.episode_number)
                .where(EpisodeProgress.user_id == user_id)):
            out.setdefault(sid, set()).add((s, e))
        return out

    def last_watched_at(self, user_id: int) -> dict[int, datetime]:
        return dict(self.session.execute(
            select(EpisodeProgress.series_id, func.max(EpisodeProgress.watched_at))
            .where(EpisodeProgress.user_id == user_id).group_by(EpisodeProgress.series_id)).all())

    def signature(self, user_id: int) -> tuple[int, str]:
        row = self.session.execute(
            select(func.count(EpisodeProgress.id), func.max(EpisodeProgress.watched_at))
            .where(EpisodeProgress.user_id == user_id)).one()
        return int(row[0] or 0), str(row[1])


class TrainedModelRepository:
    """Felhasználónként és típusonként (film / sorozat / könyv) külön modell."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, model: TrainedModel) -> TrainedModel:
        self.session.add(model)
        self.session.flush()
        return model

    def active(self, user_id: int, media: str = "movie") -> Optional[TrainedModel]:
        return self.session.scalar(select(TrainedModel).where(
            TrainedModel.user_id == user_id, TrainedModel.is_active.is_(True),
            func.coalesce(TrainedModel.media, "movie") == media)
            .order_by(TrainedModel.trained_at.desc()))

    def history(self, user_id: int, media: str = "movie") -> list[TrainedModel]:
        return list(self.session.scalars(select(TrainedModel).where(
            TrainedModel.user_id == user_id, func.coalesce(TrainedModel.media, "movie") == media)
            .order_by(TrainedModel.trained_at.desc())))

    def deactivate_all(self, user_id: int, media: str = "movie") -> None:
        self.session.execute(update(TrainedModel).where(
            TrainedModel.user_id == user_id, func.coalesce(TrainedModel.media, "movie") == media)
            .values(is_active=False))


def catalog_rows(session: Session, model_name: str):
    """Nyers, gyors lekérdezések az ajánló katalógusának felépítéséhez."""
    movies = session.execute(
        select(Movie.id, Movie.title, Movie.release_year, Movie.vote_average, Movie.vote_count,
               Movie.popularity, Movie.runtime, Movie.original_language, Movie.embedding, Movie.media_type)
        .where(Movie.embedding.isnot(None), Movie.embedding_model == model_name)
    ).all()
    genres = session.execute(select(movie_genres.c.movie_id, movie_genres.c.genre_id)).all()
    keywords = session.execute(
        select(movie_keywords.c.movie_id, movie_keywords.c.keyword_id, Keyword.name)
        .join(Keyword, Keyword.id == movie_keywords.c.keyword_id)).all()
    credits = session.execute(
        select(MovieCredit.movie_id, MovieCredit.person_id, MovieCredit.role, MovieCredit.order, Person.name)
        .join(Person, Person.id == MovieCredit.person_id)).all()
    genre_names = {g.id: g.name for g in session.scalars(select(Genre))}
    return movies, genres, keywords, credits, genre_names
