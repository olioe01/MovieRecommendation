"""Közös teszteszközök: hamis encoder és hamis TMDB-kliens (hálózat nélkül)."""
from __future__ import annotations

import hashlib
import os
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import Settings  # noqa: E402
from core.container import build_container  # noqa: E402
from services.tmdb_service import TMDBNotFound  # noqa: E402

DIM = 64


class FakeEncoder:
    """Determinisztikus „bag of words” hash-encoder: közös szavak → nagy hasonlóság."""

    dimension = DIM

    def encode(self, texts):
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        for i, text in enumerate(texts):
            for word in re.findall(r"[a-z]+", text.lower()):
                if len(word) < 3 or word in {"title", "genres", "keywords", "plot", "the", "and", "with", "film"}:
                    continue
                h = int(hashlib.md5(word.encode()).hexdigest(), 16)
                out[i, h % DIM] += 1.0 if (h >> 8) % 2 else -1.0
            norm = np.linalg.norm(out[i])
            out[i] = out[i] / norm if norm > 0 else out[i]
        return out


GENRES_HU = {28: "Akció", 35: "Vígjáték", 53: "Thriller", 878: "Sci-Fi", 10749: "Romantikus", 18: "Dráma",
             27: "Horror", 9648: "Rejtély"}
GENRES_EN = {28: "Action", 35: "Comedy", 53: "Thriller", 878: "Science Fiction", 10749: "Romance", 18: "Drama",
             27: "Horror", 9648: "Mystery"}

CLUSTERS = {
    "romance": ([10749, 18], "love wedding romance couple heart kiss", [(1, "love"), (2, "wedding")], 900),
    "thriller": ([53, 9648], "killer twist detective murder paranoia suspense", [(3, "plot twist"), (4, "serial killer")], 901),
    "comedy": ([35], "funny jokes laugh party friends prank", [(5, "comedy"), (6, "friendship")], 902),
    "scifi": ([878, 28], "space robots future planet alien spaceship", [(7, "space"), (8, "artificial intelligence")], 903),
    "horror": ([27], "ghost haunted blood scream demon night", [(9, "ghost"), (10, "supernatural")], 904),
}


def make_movies(per_cluster: int = 12) -> dict[int, dict]:
    movies = {}
    movie_id = 1000
    for c_index, (cluster, (genres, words, keywords, director)) in enumerate(CLUSTERS.items()):
        for i in range(per_cluster):
            movie_id += 1
            movies[movie_id] = {
                "id": movie_id, "title": f"{cluster.title()} Film {i}", "original_title": f"{cluster} movie {i}",
                "original_language": "en", "release_date": f"{1990 + (i * 3) % 34}-05-01",
                "overview": f"Magyar leírás {cluster} {i}",
                "vote_average": 6.0 + (i % 4) * 0.7, "vote_count": 400 + i * 150 + c_index * 10,
                "popularity": 10.0 + i * 3, "poster_path": f"/p{movie_id}.jpg", "backdrop_path": None,
                "runtime": 90 + i * 4, "imdb_id": f"tt{movie_id}", "adult": False, "tagline": "",
                "genres": [{"id": g, "name": GENRES_HU[g]} for g in genres],
                "genre_ids": genres,
                "keywords": {"keywords": [{"id": k, "name": n} for k, n in keywords]},
                "credits": {
                    "crew": [{"id": director, "name": f"Director {cluster}", "job": "Director"}],
                    "cast": [{"id": 2000 + c_index * 10 + (i % 3), "name": f"Actor {cluster} {i % 3}",
                              "order": 0, "character": "Hero"}],
                },
                "translations": {"translations": [{"iso_639_1": "en", "data": {
                    "title": f"{cluster} movie {i}",
                    "overview": f"A {words} story number {i} about {words.split()[i % 6]}"}}]},
            }
    return movies


TV_GENRES = {10759: "Action & Adventure", 10765: "Sci-Fi & Fantasy", 10764: "Reality", 10762: "Kids",
             10763: "News", 10766: "Soap", 10767: "Talk", 18: "Drama", 9648: "Mystery"}


def make_shows() -> dict[int, dict]:
    """Két sorozat: egy befejezett sci-fi (2 évad) és egy még futó krimi (2 évad, az utolsó rész a jövőben)."""
    shows = {
        77: {"id": 77, "name": "Space Saga", "original_name": "Space Saga", "original_language": "en",
             "first_air_date": "2015-01-10", "last_air_date": "2017-05-01", "status": "Ended",
             "overview": "Űrsorozat", "vote_average": 8.4, "vote_count": 900, "popularity": 80.0,
             "poster_path": "/s77.jpg", "backdrop_path": None, "adult": False,
             "genres": [{"id": 10765, "name": "Sci-Fi & Fantasy"}, {"id": 18, "name": "Dráma"}],
             "genre_ids": [10765, 18], "episode_run_time": [50], "number_of_seasons": 2, "number_of_episodes": 5,
             "created_by": [{"id": 903, "name": "Director scifi"}],
             "keywords": {"results": [{"id": 7, "name": "space"}]},
             "credits": {"cast": [{"id": 2030, "name": "Actor scifi 0", "order": 0, "character": "Captain"}]},
             "external_ids": {"imdb_id": "tt77"},
             "seasons": [{"season_number": 0}, {"season_number": 1}, {"season_number": 2}],
             "translations": {"translations": [{"iso_639_1": "en", "data": {
                 "name": "Space Saga", "overview": "A space robots future planet alien spaceship series"}}]},
             "episodes": {1: [(1, "2015-01-10", 8.1), (2, "2015-01-17", 8.6), (3, "2015-01-24", 9.2)],
                          2: [(1, "2017-04-24", 8.8), (2, "2017-05-01", 9.5)]}},
        88: {"id": 88, "name": "Murder Lane", "original_name": "Murder Lane", "original_language": "en",
             "first_air_date": "2022-03-01", "last_air_date": "2099-01-01", "status": "Returning Series",
             "overview": "Krimisorozat", "vote_average": 7.9, "vote_count": 300, "popularity": 40.0,
             "poster_path": "/s88.jpg", "backdrop_path": None, "adult": False,
             "genres": [{"id": 9648, "name": "Rejtély"}, {"id": 18, "name": "Dráma"}],
             "genre_ids": [9648, 18], "episode_run_time": [], "number_of_seasons": 2, "number_of_episodes": 4,
             "last_episode_to_air": {"runtime": 42}, "created_by": [],
             "keywords": {"results": [{"id": 4, "name": "serial killer"}]},
             "credits": {"cast": []}, "external_ids": {},
             "seasons": [{"season_number": 1}, {"season_number": 2}],
             "translations": {"translations": [{"iso_639_1": "en", "data": {
                 "name": "Murder Lane", "overview": "A killer twist detective murder paranoia suspense series"}}]},
             "episodes": {1: [(1, "2022-03-01", 7.5), (2, "2022-03-08", 0.0)],
                          2: [(1, "2024-01-01", 8.0), (2, "2099-01-01", 0.0)]}},
    }
    return shows


class FakeTMDBClient:
    language = "hu-HU"

    def __init__(self, movies=None, per_page: int = 20, shows=None) -> None:
        self.movies = movies or make_movies()
        self.shows = shows if shows is not None else make_shows()
        self.season_calls: list[tuple[int, int]] = []
        self.per_page = per_page
        self.request_count = 0
        self.detail_calls: list[int] = []
        self.list_calls: list[tuple[str, int]] = []
        self.fail_pages: set[int] = set()

    def genres(self, language=None, media="movie"):
        self.request_count += 1
        if media == "tv":
            return [{"id": g, "name": n} for g, n in TV_GENRES.items()]
        names = GENRES_EN if language and language.startswith("en") else GENRES_HU
        return [{"id": g, "name": n} for g, n in names.items()]

    def _tv_item(self, show):
        return {k: show[k] for k in ("id", "name", "original_name", "first_air_date", "overview", "vote_average",
                                     "vote_count", "popularity", "poster_path", "backdrop_path",
                                     "original_language", "adult", "genre_ids")}

    def movie_list(self, source, page):
        from services.tmdb_service import TMDBError

        self.request_count += 1
        self.list_calls.append((source, page))
        if page in self.fail_pages:
            raise TMDBError("szimulált hiba")
        if source.startswith("tv_"):
            return {"page": page, "total_pages": 1,
                    "results": [self._tv_item(s) for s in self.shows.values()] if page == 1 else []}
        ids = sorted(self.movies)
        total_pages = (len(ids) + self.per_page - 1) // self.per_page
        chunk = ids[(page - 1) * self.per_page: page * self.per_page]
        results = [{k: self.movies[i][k] for k in ("id", "title", "original_title", "release_date", "overview",
                                                    "vote_average", "vote_count", "popularity", "poster_path",
                                                    "backdrop_path", "original_language", "adult", "genre_ids")}
                   for i in chunk]
        return {"page": page, "total_pages": total_pages, "results": results}

    def movie_details(self, movie_id):
        self.request_count += 1
        self.detail_calls.append(movie_id)
        if movie_id not in self.movies:
            raise TMDBNotFound(str(movie_id))
        return self.movies[movie_id]

    def tv_details(self, tv_id):
        self.request_count += 1
        if tv_id not in self.shows:
            raise TMDBNotFound(str(tv_id))
        return {k: v for k, v in self.shows[tv_id].items() if k != "episodes"}

    def tv_season(self, tv_id, season_number):
        self.request_count += 1
        self.season_calls.append((tv_id, season_number))
        episodes = self.shows[tv_id]["episodes"].get(season_number)
        if episodes is None:
            raise TMDBNotFound(f"{tv_id}/{season_number}")
        return {"season_number": season_number, "episodes": [
            {"season_number": season_number, "episode_number": n, "name": f"Rész {n}", "air_date": d,
             "runtime": 45, "vote_average": v, "vote_count": 10 if v else 0} for n, d, v in episodes]}

    def search_tv(self, query, page=1):
        self.request_count += 1
        q = query.lower()
        return {"results": [self._tv_item(s) for s in self.shows.values() if q in s["name"].lower()]}

    def search_movies(self, query, page=1, year=None):
        self.request_count += 1
        q = query.lower()
        hits = [m for m in self.movies.values() if q in m["title"].lower()]
        return {"results": [{**{k: m[k] for k in ("id", "title", "original_title", "release_date", "overview",
                                                  "vote_average", "vote_count", "popularity", "poster_path",
                                                  "backdrop_path", "original_language", "adult")},
                             "genre_ids": m["genre_ids"]} for m in hits]}


TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "")


def _reset_database(url: str) -> None:
    """Külső (pl. PostgreSQL) tesztadatbázis kiürítése minden teszt előtt."""
    from sqlalchemy import text

    from database.connection import Database
    from database.models import Base

    db = Database(url)
    Base.metadata.drop_all(db.engine)
    with db.engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS schema_version"))
    db.dispose()


@pytest.fixture
def settings(tmp_path):
    """Alapból ideiglenes SQLite; ``TEST_DATABASE_URL`` megadásával a teljes csomag PostgreSQL-en fut."""
    url = TEST_DATABASE_URL or f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    if TEST_DATABASE_URL:
        _reset_database(url)
    return Settings(data_dir=tmp_path, database_url=url,
                    embedding_model_name="fake-encoder", min_ratings_for_ml=30, random_seed=7)


@pytest.fixture
def fake_tmdb():
    return FakeTMDBClient()


@pytest.fixture
def container(settings, fake_tmdb):
    c = build_container(settings, encoder=FakeEncoder(), tmdb_client=fake_tmdb, configure_logging=False)
    yield c
    c.db.dispose()


@pytest.fixture
def loaded(container):
    """Importált katalógus embeddingekkel."""
    container.importer.run_import("popular", pages=10)
    container.embeddings.generate_missing()
    return container


def cluster_ids(container, cluster: str) -> list[int]:
    movies = container.movies.search(query=cluster.title() + " Film", limit=100)
    return sorted(m.id for m in movies)
