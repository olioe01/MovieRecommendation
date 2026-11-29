"""Memóriában tartott, vektorizált filmkatalógus az ajánláshoz.

Az embeddingek egyetlen (n × d) float32 mátrixba kerülnek, így egy
felhasználó összes jelöltjének pontozása néhány mátrixszorzás.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Iterable, Optional

import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class MovieRecord:
    id: int
    title: str
    vector: np.ndarray
    year: Optional[int] = None
    vote_average: Optional[float] = None
    vote_count: Optional[int] = None
    popularity: Optional[float] = None
    runtime: Optional[int] = None
    language: Optional[str] = None
    genres: tuple[int, ...] = ()
    keywords: tuple[int, ...] = ()
    directors: tuple[int, ...] = ()
    cast: tuple[int, ...] = ()
    media_type: str = "movie"


def _zscore(values: np.ndarray) -> np.ndarray:
    std = float(np.nanstd(values))
    mean = float(np.nanmean(values)) if values.size else 0.0
    if not np.isfinite(std) or std < 1e-9:
        return np.zeros_like(values)
    return np.nan_to_num((values - mean) / std)


@dataclass
class Catalog:
    ids: np.ndarray
    titles: list[str]
    vectors: np.ndarray
    years: np.ndarray
    vote_average: np.ndarray
    vote_count: np.ndarray
    popularity: np.ndarray
    runtime: np.ndarray
    languages: list[Optional[str]]
    genres: list[tuple[int, ...]]
    keywords: list[tuple[int, ...]]
    directors: list[tuple[int, ...]]
    cast: list[tuple[int, ...]]
    genre_names: dict[int, str] = field(default_factory=dict)
    keyword_names: dict[int, str] = field(default_factory=dict)
    person_names: dict[int, str] = field(default_factory=dict)
    model_name: str = ""
    signature: tuple = ()
    media_types: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.index: dict[int, int] = {int(mid): i for i, mid in enumerate(self.ids)}
        if len(self.media_types) != len(self.ids):  # régi hívók: a negatív azonosító sorozatot jelent
            self.media_types = ["tv" if int(m) < 0 else "movie" for m in self.ids]
        self.is_tv = np.array([t == "tv" for t in self.media_types], dtype=bool)
        self.genre_order: list[int] = sorted({g for gs in self.genres for g in gs})
        col = {g: j for j, g in enumerate(self.genre_order)}
        self.genre_matrix = np.zeros((len(self.ids), len(self.genre_order)), dtype=np.float32)
        for i, gs in enumerate(self.genres):
            for g in gs:
                self.genre_matrix[i, col[g]] = 1.0
        self._compute_quality()

    def _compute_quality(self) -> None:
        """Bayes-i súlyozott közösségi értékelés (IMDb-formula) és népszerűség.

        Filmekre és sorozatokra külön számoljuk: a sorozatok nagyságrendekkel kevesebb
        szavazatot kapnak, közös skálán indokolatlanul rosszabbnak tűnnének."""
        n = len(self.ids)
        self.weighted_rating = np.zeros(n)
        self.quality_z = np.zeros(n)
        self.popularity_z = np.zeros(n)
        self.global_mean_vote, self.min_votes = 6.5, 50.0
        for group in (~self.is_tv, self.is_tv):
            if not group.any():
                continue
            votes = np.nan_to_num(self.vote_count[group].astype(float))
            avg = np.nan_to_num(self.vote_average[group].astype(float), nan=0.0)
            has = votes > 0
            mean_vote = float(np.average(avg[has], weights=votes[has])) if has.any() else 6.5
            min_votes = float(max(50.0, np.percentile(votes, 50))) if len(votes) else 50.0
            weighted = (votes / (votes + min_votes)) * avg + (min_votes / (votes + min_votes)) * mean_vote
            self.weighted_rating[group] = weighted
            self.quality_z[group] = _zscore(weighted)
            self.popularity_z[group] = _zscore(np.log1p(np.nan_to_num(self.popularity[group].astype(float))))
            if group is not self.is_tv or not (~self.is_tv).any():  # a filmek értékei az alapértelmezettek
                self.global_mean_vote, self.min_votes = mean_vote, min_votes

    def __len__(self) -> int:
        return len(self.ids)

    def rows_for(self, movie_ids: Iterable[int]) -> np.ndarray:
        return np.array([self.index[m] for m in movie_ids if m in self.index], dtype=np.int64)

    def row(self, movie_id: int) -> Optional[int]:
        return self.index.get(movie_id)

    def genre_label(self, genre_id: int) -> str:
        return self.genre_names.get(genre_id, f"#{genre_id}")

    # --- Építés ----------------------------------------------------------------
    @classmethod
    def from_records(cls, records: list[MovieRecord], genre_names: dict | None = None,
                     keyword_names: dict | None = None, person_names: dict | None = None,
                     model_name: str = "", signature: tuple = ()) -> "Catalog":
        dim = records[0].vector.shape[0] if records else 384
        vectors = np.vstack([r.vector for r in records]).astype(np.float32) if records else np.zeros((0, dim), np.float32)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        vectors = vectors / np.where(norms > 1e-12, norms, 1.0)

        def arr(attr: str) -> np.ndarray:
            return np.array([getattr(r, attr) if getattr(r, attr) is not None else math.nan for r in records],
                            dtype=float)

        return cls(
            ids=np.array([r.id for r in records], dtype=np.int64),
            titles=[r.title for r in records],
            vectors=vectors,
            years=arr("year"), vote_average=arr("vote_average"), vote_count=arr("vote_count"),
            popularity=arr("popularity"), runtime=arr("runtime"),
            languages=[r.language for r in records],
            genres=[tuple(r.genres) for r in records],
            keywords=[tuple(r.keywords) for r in records],
            directors=[tuple(r.directors) for r in records],
            cast=[tuple(r.cast) for r in records],
            genre_names=dict(genre_names or {}),
            keyword_names=dict(keyword_names or {}),
            person_names=dict(person_names or {}),
            model_name=model_name,
            signature=signature,
            media_types=[r.media_type for r in records],
        )

    @classmethod
    def load(cls, db, model_name: str) -> "Catalog":
        from database.repositories import MovieRepository, catalog_rows

        with db.session() as session:
            signature = MovieRepository(session).embedding_signature(model_name)
            movies, genre_rows, keyword_rows, credit_rows, genre_names = catalog_rows(session, model_name)
        genres: dict[int, list[int]] = {}
        for movie_id, genre_id in genre_rows:
            genres.setdefault(movie_id, []).append(genre_id)
        keywords: dict[int, list[int]] = {}
        keyword_names: dict[int, str] = {}
        for movie_id, kw_id, kw_name in keyword_rows:
            keywords.setdefault(movie_id, []).append(kw_id)
            keyword_names[kw_id] = kw_name
        directors: dict[int, list[int]] = {}
        cast: dict[int, list[tuple[int, int]]] = {}
        person_names: dict[int, str] = {}
        for movie_id, person_id, role, order, name in credit_rows:
            person_names[person_id] = name
            if role == "director":
                directors.setdefault(movie_id, []).append(person_id)
            else:
                cast.setdefault(movie_id, []).append((order, person_id))
        records = []
        for row in movies:
            vector = np.frombuffer(row.embedding, dtype=np.float32)
            records.append(MovieRecord(
                id=row.id, title=row.title, vector=vector, year=row.release_year,
                vote_average=row.vote_average, vote_count=row.vote_count, popularity=row.popularity,
                runtime=row.runtime, language=row.original_language,
                genres=tuple(genres.get(row.id, ())), keywords=tuple(keywords.get(row.id, ())),
                directors=tuple(directors.get(row.id, ())),
                cast=tuple(pid for _, pid in sorted(cast.get(row.id, []))[:8]),
                media_type=row.media_type or ("tv" if row.id < 0 else "movie"),
            ))
        logger.info("Katalógus betöltve: %s film embeddinggel", len(records))
        return cls.from_records(records, genre_names, keyword_names, person_names, model_name, signature)
