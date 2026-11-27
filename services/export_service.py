"""CSV és JSON importálás / exportálás (felhasználói adatok és filmkatalógus)."""
from __future__ import annotations

import csv
import io
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from core.constants import ASPECT_KEYS, ListType
from database.connection import Database
from database.models import Movie
from database.repositories import (
    GenrePreferenceRepository,
    GenreRepository,
    ListRepository,
    MovieRepository,
    RatingRepository,
    UserRepository,
)

logger = logging.getLogger(__name__)
EXPORT_VERSION = 1


@dataclass
class ImportResult:
    imported: int = 0
    skipped: int = 0
    fetched_from_tmdb: int = 0
    problems: list[str] = field(default_factory=list)


def _parse_dt(value) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


class ExportService:
    def __init__(self, db: Database, ratings, users, importer=None) -> None:
        self.db = db
        self.ratings = ratings      # RatingService
        self.users = users          # UserService
        self.importer = importer    # MovieImportService | None

    # --- Felhasználói adatok exportja ---------------------------------------------
    def export_user_json(self, user_id: int) -> str:
        with self.db.session() as session:
            user = UserRepository(session).get(user_id)
            if user is None:
                raise ValueError("Ismeretlen profil.")
            ratings = RatingRepository(session).for_user(user_id)
            entries = ListRepository(session).all_for_user(user_id)
            prefs = GenrePreferenceRepository(session).for_user(user_id)
            data = {
                "format": "movie-recommender-user", "version": EXPORT_VERSION,
                "exported_at": datetime.now().isoformat(timespec="seconds"),
                "user": {"name": user.name, "onboarding_completed": user.onboarding_completed},
                "ratings": [{"tmdb_id": r.movie_id, "title": r.movie.title, "year": r.movie.release_year,
                             "score": r.score, "aspects": r.aspects or {}, "review": r.review,
                             "created_at": r.created_at.isoformat() if r.created_at else None}
                            for r in ratings],
                "lists": [{"tmdb_id": e.movie_id, "title": e.movie.title, "list": e.list_type,
                           "created_at": e.created_at.isoformat() if e.created_at else None} for e in entries],
                "genre_preferences": [{"genre_id": g, "preference": p} for g, p in prefs.items()],
            }
        return json.dumps(data, ensure_ascii=False, indent=2)

    def export_ratings_csv(self, user_id: int) -> str:
        out = io.StringIO()
        fields = ["tmdb_id", "title", "year", "score", "review", "created_at"] + [f"aspect_{k}" for k in ASPECT_KEYS]
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for r in self.ratings.user_ratings(user_id):
            row = {"tmdb_id": r.movie_id, "title": r.movie.title, "year": r.movie.release_year,
                   "score": r.score, "review": r.review or "",
                   "created_at": r.created_at.isoformat() if r.created_at else ""}
            for k in ASPECT_KEYS:
                row[f"aspect_{k}"] = (r.aspects or {}).get(k, "")
            writer.writerow(row)
        return out.getvalue()

    # --- Felhasználói adatok importja -----------------------------------------------
    def _resolve_movie(self, tmdb_id, title: Optional[str], year, result: ImportResult) -> Optional[int]:
        with self.db.session() as session:
            repo = MovieRepository(session)
            if tmdb_id not in (None, ""):
                movie_id = int(float(tmdb_id))
                if repo.get(movie_id):
                    return movie_id
                if self.importer:
                    report = self.importer.ensure_details([movie_id])
                    if report.details_fetched:
                        result.fetched_from_tmdb += 1
                        return movie_id
                return None
            if title:
                year_int = int(float(year)) if year not in (None, "") else None
                matches = repo.search(title, year_from=year_int, year_to=year_int, limit=5)
                exact = [m for m in matches if m.title.lower() == title.lower()
                         or (m.original_title or "").lower() == title.lower()]
                if exact or matches:
                    return (exact or matches)[0].id
        if title and self.importer:
            ids = self.importer.search_and_import(title, detail_limit=1)
            if ids:
                result.fetched_from_tmdb += 1
                return ids[0]
        return None

    def import_ratings_csv(self, user_id: int, content: str) -> ImportResult:
        result = ImportResult()
        reader = csv.DictReader(io.StringIO(content))
        if not reader.fieldnames or "score" not in reader.fieldnames:
            raise ValueError("A CSV-nek tartalmaznia kell a 'score' oszlopot, és a 'tmdb_id' vagy 'title' oszlopot.")
        for line_no, row in enumerate(reader, start=2):
            try:
                movie_id = self._resolve_movie(row.get("tmdb_id"), row.get("title"), row.get("year"), result)
                if movie_id is None:
                    result.skipped += 1
                    result.problems.append(f"{line_no}. sor: a film nem található ({row.get('title') or row.get('tmdb_id')}).")
                    continue
                aspects = {k: row.get(f"aspect_{k}") for k in ASPECT_KEYS if row.get(f"aspect_{k}") not in (None, "")}
                self.ratings.rate(user_id, movie_id, float(row["score"]), aspects, row.get("review"),
                                  source="import", created_at=_parse_dt(row.get("created_at")))
                result.imported += 1
            except (ValueError, KeyError) as exc:
                result.skipped += 1
                result.problems.append(f"{line_no}. sor: {exc}")
        return result

    def import_user_json(self, user_id: int, content: str) -> ImportResult:
        data = json.loads(content)
        if data.get("format") != "movie-recommender-user":
            raise ValueError("Ismeretlen JSON-formátum (felhasználói exportot várok).")
        result = ImportResult()
        for item in data.get("ratings", []):
            movie_id = self._resolve_movie(item.get("tmdb_id"), item.get("title"), item.get("year"), result)
            if movie_id is None:
                result.skipped += 1
                result.problems.append(f"Nem található: {item.get('title')}")
                continue
            try:
                self.ratings.rate(user_id, movie_id, item["score"], item.get("aspects"), item.get("review"),
                                  source="import", created_at=_parse_dt(item.get("created_at")))
                result.imported += 1
            except ValueError as exc:
                result.skipped += 1
                result.problems.append(str(exc))
        for item in data.get("lists", []):
            movie_id = self._resolve_movie(item.get("tmdb_id"), item.get("title"), None, result)
            if movie_id is None:
                continue
            try:
                self.users.add_to_list(user_id, movie_id, ListType(item["list"]))
            except ValueError as exc:
                result.problems.append(str(exc))
        prefs = data.get("genre_preferences", [])
        if prefs:
            known = {g.id for g in self.db_genres()}
            liked = [p["genre_id"] for p in prefs if p["preference"] > 0 and p["genre_id"] in known]
            disliked = [p["genre_id"] for p in prefs if p["preference"] < 0 and p["genre_id"] in known]
            self.users.set_genre_preferences(user_id, liked, disliked)
        return result

    def db_genres(self):
        with self.db.session() as session:
            return GenreRepository(session).all()

    # --- Filmkatalógus export / import (offline megosztáshoz) ------------------------
    @staticmethod
    def _movie_to_dict(m: Movie) -> dict:
        return {
            "id": m.id, "title": m.title, "title_en": m.title_en, "original_title": m.original_title,
            "release_date": m.release_date, "release_year": m.release_year, "overview": m.overview,
            "overview_en": m.overview_en, "tagline": m.tagline, "runtime": m.runtime,
            "vote_average": m.vote_average, "vote_count": m.vote_count, "popularity": m.popularity,
            "poster_path": m.poster_path, "backdrop_path": m.backdrop_path,
            "original_language": m.original_language, "imdb_id": m.imdb_id, "adult": m.adult,
            "genres": [[g.id, g.name_hu, g.name_en] for g in m.genres],
            "keywords": [[k.id, k.name] for k in m.keywords],
            "credits": [{"person_id": c.person_id, "name": c.person.name, "role": c.role, "order": c.order,
                         "character": c.character, "profile_path": c.person.profile_path} for c in m.credits],
        }

    def export_movies_json(self, limit: Optional[int] = None) -> str:
        with self.db.session() as session:
            movies = MovieRepository(session).search(order="popularity", limit=limit or 10_000_000)
            payload = {"format": "movie-recommender-catalog", "version": EXPORT_VERSION,
                       "movies": [self._movie_to_dict(m) for m in movies if m.details_fetched]}
        return json.dumps(payload, ensure_ascii=False)

    def export_movies_csv(self) -> str:
        out = io.StringIO()
        fields = ["tmdb_id", "title", "original_title", "year", "genres", "directors", "runtime",
                  "vote_average", "vote_count", "popularity", "original_language", "overview"]
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        with self.db.session() as session:
            for m in MovieRepository(session).search(order="popularity", limit=10_000_000):
                writer.writerow({"tmdb_id": m.id, "title": m.title, "original_title": m.original_title,
                                 "year": m.release_year, "genres": "|".join(m.genre_names),
                                 "directors": "|".join(p.name for p in m.directors), "runtime": m.runtime,
                                 "vote_average": m.vote_average, "vote_count": m.vote_count,
                                 "popularity": m.popularity, "original_language": m.original_language,
                                 "overview": m.overview})
        return out.getvalue()

    def import_movies_json(self, content: str) -> ImportResult:
        data = json.loads(content)
        if data.get("format") != "movie-recommender-catalog":
            raise ValueError("Ismeretlen JSON-formátum (katalógusexportot várok).")
        result = ImportResult()
        with self.db.session() as session:
            genres = GenreRepository(session)
            repo = MovieRepository(session)
            for item in data.get("movies", []):
                for gid, name_hu, name_en in item.get("genres", []):
                    genres.upsert(gid, name_hu=name_hu, name_en=name_en)
                session.flush()
                details = dict(item)
                details["genres"] = [(g[0], g[1]) for g in item.get("genres", [])]
                details["keywords"] = [tuple(k) for k in item.get("keywords", [])]
                repo.save_details(details)
                result.imported += 1
        return result
