"""Filmek keresése, lekérdezése és a cold start filmválogatás."""
from __future__ import annotations

import logging
from typing import Optional, Sequence

from database.connection import Database
from database.models import Genre, Movie
from database.repositories import GenreRepository, MovieRepository, PersonRepository

logger = logging.getLogger(__name__)


class MovieService:
    def __init__(self, db: Database, importer=None) -> None:
        self.db = db
        self.importer = importer  # MovieImportService vagy None (API-kulcs nélkül)

    @property
    def online(self) -> bool:
        return self.importer is not None

    def get_movie(self, movie_id: int, fetch_if_missing: bool = False) -> Optional[Movie]:
        with self.db.session() as session:
            movie = MovieRepository(session).get(movie_id)
            if movie is not None and (movie.details_fetched or not fetch_if_missing):
                return movie
        if fetch_if_missing and self.importer:
            self.importer.ensure_details([movie_id])
            with self.db.session() as session:
                return MovieRepository(session).get(movie_id)
        return movie

    def get_movies(self, movie_ids: Sequence[int]) -> list[Movie]:
        with self.db.session() as session:
            return MovieRepository(session).get_many(list(movie_ids))

    def search(self, query: str = "", genre_ids: Sequence[int] = (), year_from: Optional[int] = None,
               year_to: Optional[int] = None, min_vote: Optional[float] = None,
               max_runtime: Optional[int] = None, order: str = "popularity", limit: int = 40,
               offset: int = 0, person_ids: Sequence[int] = (), media_type: Optional[str] = None) -> list[Movie]:
        """``media_type``: "movie" | "tv" | None (mindkettő)."""
        with self.db.session() as session:
            return MovieRepository(session).search(query, genre_ids, year_from, year_to, min_vote,
                                                   max_runtime, order, limit, offset, person_ids, media_type)

    def search_people(self, query: str, limit: int = 20) -> list[dict]:
        """Színész/rendező keresése név szerint: [{id, name, movies, directed}]."""
        with self.db.session() as session:
            return PersonRepository(session).search(query, limit)

    def search_online(self, query: str, media: str = "movie") -> list[Movie]:
        """TMDB-keresés (``media``: "movie" | "tv" | "all"): a találatok az adatbázisba kerülnek
        (duplikáció nélkül)."""
        if not self.importer or not query.strip():
            return []
        ids = self.importer.search_and_import(query.strip(), media=media)
        return self.get_movies(ids)

    def genres(self) -> list[Genre]:
        with self.db.session() as session:
            return GenreRepository(session).all()

    def genre_map(self) -> dict[int, str]:
        return {g.id: g.name for g in self.genres()}

    def onboarding_candidates(self, count: int = 30, exclude: Sequence[int] = (),
                              media_type: Optional[str] = "movie") -> list[Movie]:
        """Különböző műfajú, sokak által ismert filmek/sorozatok (sok szavazat) körforgásos válogatása.
        ``media_type``: "movie" | "tv" | None (vegyesen)."""
        exclude_set = set(exclude)
        min_votes = 200 if media_type == "tv" else 500  # a sorozatok kevesebb szavazatot kapnak
        with self.db.session() as session:
            repo = MovieRepository(session)
            genres = GenreRepository(session).all()
            per_genre = {g.id: repo.top_known_by_genre(g.id, limit=count, exclude=exclude_set,
                                                       min_votes=min_votes, media_type=media_type)
                         for g in genres}
            chosen: list[Movie] = []
            seen: set[int] = set(exclude_set)
            depth = 0
            while len(chosen) < count and depth < count:
                progressed = False
                for genre_id in sorted(per_genre, key=lambda g: -len(per_genre[g])):
                    movies = per_genre[genre_id]
                    if depth < len(movies) and movies[depth].id not in seen:
                        chosen.append(movies[depth])
                        seen.add(movies[depth].id)
                        progressed = True
                        if len(chosen) >= count:
                            break
                depth += 1
                if not progressed and depth > 3:
                    break
            if len(chosen) < count:  # kevés műfajadat esetén népszerűség szerint töltjük fel
                for movie in repo.search(order="vote_count", limit=count * 2, media_type=media_type):
                    if movie.id not in seen:
                        chosen.append(movie)
                        seen.add(movie.id)
                    if len(chosen) >= count:
                        break
            return chosen

    def counts(self) -> dict[str, int]:
        with self.db.session() as session:
            counts = MovieRepository(session).counts()
            counts["genres"] = GenreRepository(session).count()
            return counts
