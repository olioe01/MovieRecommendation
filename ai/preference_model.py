"""Felhasználói ízlésprofil és a profilból számolt filmjellemzők.

* ``UserSignals`` – a felhasználó nyers jelzései (értékelések, listák, műfajok).
* ``TasteProfileBuilder`` – súlyozott pozitív/negatív embedding-profil,
  zsugorított (shrinkage) műfaj-, rendező-, színész-, kulcsszó-affinitások,
  részletes értékelési szempontok preferenciája.
* ``ProfileScorer`` – vektorizált jellemzők tetszőleges filmhalmazra
  (ezt használja a rangsoroló és a regressziós modell is).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Iterable, Optional

import numpy as np

from core.constants import BOOK_ASPECT_KEYS as ASPECT_KEYS  # a filmes szempontok + a könyvesek


@dataclass(frozen=True)
class RatingSignal:
    movie_id: int
    score: float
    aspects: dict = field(default_factory=dict)
    created_at: Optional[datetime] = None


@dataclass
class UserSignals:
    user_id: int
    ratings: list[RatingSignal] = field(default_factory=list)
    favorites: set[int] = field(default_factory=set)
    watchlist: set[int] = field(default_factory=set)
    interested: set[int] = field(default_factory=set)
    dismissed: set[int] = field(default_factory=set)
    watched: set[int] = field(default_factory=set)
    not_seen: set[int] = field(default_factory=set)
    genre_preferences: dict[int, int] = field(default_factory=dict)
    # Elkezdett sorozatok: azonosító → a megjelent részek hányad részét látta (0–1).
    # Nem értékelés (részt nem lehet értékelni), hanem implicit pozitív jel.
    watching: dict[int, float] = field(default_factory=dict)

    def only_media(self, media: str) -> "UserSignals":
        """Csak a filmek (``"movie"``) vagy csak a sorozatok (``"tv"``) jelzései; ``"all"``: mind."""
        if media not in ("movie", "tv"):
            return self
        keep = (lambda m: m < 0) if media == "tv" else (lambda m: m >= 0)

        def ids(values: set[int]) -> set[int]:
            return {m for m in values if keep(m)}

        return replace(
            self, ratings=[r for r in self.ratings if keep(r.movie_id)],
            favorites=ids(self.favorites), watchlist=ids(self.watchlist), interested=ids(self.interested),
            dismissed=ids(self.dismissed), watched=ids(self.watched), not_seen=ids(self.not_seen),
            watching={m: f for m, f in self.watching.items() if keep(m)} if media == "tv" else {},
        )

    def subset(self, keep_movie_ids: Iterable[int]) -> "UserSignals":
        """Csak a megadott filmek értékeléseit tartja meg; a kihagyott filmekről
        minden más jelzést (kedvenc, érdekel …) is eltávolít – így a
        kiértékelésnél nincs adatszivárgás."""
        keep = set(keep_movie_ids)
        hidden = {r.movie_id for r in self.ratings} - keep
        return replace(
            self,
            ratings=[r for r in self.ratings if r.movie_id in keep],
            favorites=self.favorites - hidden, watchlist=self.watchlist - hidden,
            interested=self.interested - hidden, dismissed=self.dismissed - hidden,
            watched=self.watched - hidden, not_seen=self.not_seen - hidden,
            watching={m: f for m, f in self.watching.items() if m not in hidden},
        )


@dataclass
class TasteProfile:
    user_id: int
    n_ratings: int
    mean_rating: float
    std_rating: float
    positive_vector: Optional[np.ndarray]
    negative_vector: Optional[np.ndarray]
    positive_weight: float
    negative_weight: float
    rated: dict[int, float]
    rated_rows: np.ndarray
    rated_scores: np.ndarray
    genre_affinity: dict[int, float]
    genre_stats: dict[int, tuple[int, float]]
    director_affinity: dict[int, float]
    director_stats: dict[int, tuple[int, float]]
    cast_affinity: dict[int, float]
    cast_stats: dict[int, tuple[int, float]]
    keyword_affinity: dict[int, float]
    keyword_stats: dict[int, tuple[int, float]]
    aspect_preference: dict[str, float]
    aspect_stats: dict[str, tuple[int, float]]
    explicit_genres: dict[int, int]
    seen_ids: set[int]
    favorites: set[int]
    watchlist: set[int]
    interested: set[int]
    dismissed: set[int]
    confidence: float

    @property
    def is_cold_start(self) -> bool:
        return self.n_ratings < 5

    @property
    def liked_ids(self) -> list[int]:
        return [m for m, s in sorted(self.rated.items(), key=lambda x: -x[1]) if s >= 7]

    @property
    def disliked_ids(self) -> list[int]:
        return [m for m, s in sorted(self.rated.items(), key=lambda x: x[1]) if s <= 4]


@dataclass(frozen=True)
class ProfileParams:
    like_threshold: float = 7.0
    dislike_threshold: float = 4.0
    prior_mean: float = 6.5
    prior_strength: float = 2.0
    genre_shrinkage: float = 3.0
    person_shrinkage: float = 2.0
    keyword_shrinkage: float = 3.0
    favorite_bonus: float = 1.5
    interested_weight: float = 0.5
    watchlist_weight: float = 0.3
    watching_base_weight: float = 0.3   # elkezdett, még nem értékelt sorozat
    watching_progress_weight: float = 1.2  # + ennyi a látott részek arányában
    dismissed_weight: float = 0.35   # szándékosan jóval kisebb, mint egy rossz értékelés
    recency_half_life_days: float = 365.0
    max_cast: int = 5
    confidence_k: float = 8.0


def _normalize(v: np.ndarray) -> Optional[np.ndarray]:
    norm = float(np.linalg.norm(v))
    return (v / norm).astype(np.float32) if norm > 1e-9 else None


class TasteProfileBuilder:
    def __init__(self, catalog, params: ProfileParams = ProfileParams()) -> None:
        self.catalog = catalog
        self.params = params

    def _recency(self, created_at: Optional[datetime], now: datetime) -> float:
        if created_at is None:
            return 1.0
        age_days = max(0.0, (now - created_at).total_seconds() / 86400.0)
        return 0.5 + 0.5 * 0.5 ** (age_days / self.params.recency_half_life_days)

    def build(self, signals: UserSignals, now: Optional[datetime] = None) -> TasteProfile:
        p = self.params
        cat = self.catalog
        ratings = signals.ratings
        if now is None:
            # Determinisztikus referenciaidő: a legutolsó értékelés ideje (reprodukálható kiértékelés).
            stamps = [r.created_at for r in ratings if r.created_at is not None]
            now = max(stamps) if stamps else datetime.now(timezone.utc).replace(tzinfo=None)
        scores = np.array([r.score for r in ratings], dtype=float)
        n = len(ratings)
        mu = float((scores.sum() + p.prior_mean * p.prior_strength) / (n + p.prior_strength)) if n else p.prior_mean
        std = float(scores.std()) if n > 1 else 0.0

        dim = cat.vectors.shape[1] if len(cat) else 0
        pos = np.zeros(dim, dtype=np.float64)
        neg = np.zeros(dim, dtype=np.float64)
        pos_w = neg_w = 0.0

        genre_acc: dict[int, list[float]] = {}
        director_acc: dict[int, list[float]] = {}
        cast_acc: dict[int, list[float]] = {}
        keyword_acc: dict[int, list[float]] = {}
        genre_raw: dict[int, list[float]] = {}
        director_raw: dict[int, list[float]] = {}
        cast_raw: dict[int, list[float]] = {}
        keyword_raw: dict[int, list[float]] = {}
        aspect_num: dict[str, float] = {}
        aspect_den: dict[str, float] = {}
        aspect_raw: dict[str, list[float]] = {}

        rated_rows, rated_scores = [], []
        for r in ratings:
            row = cat.row(r.movie_id)
            recency = self._recency(r.created_at, now)
            if r.aspects:
                w_aspect = (r.score / 10.0) ** 2
                for key, value in r.aspects.items():
                    if key in ASPECT_KEYS and value is not None:
                        aspect_num[key] = aspect_num.get(key, 0.0) + w_aspect * (float(value) - 5.5) / 4.5
                        aspect_den[key] = aspect_den.get(key, 0.0) + w_aspect
                        aspect_raw.setdefault(key, []).append(float(value))
            if row is None:
                continue  # embedding nélküli film: csak a szempontokat tudjuk használni
            rated_rows.append(row)
            rated_scores.append(r.score)
            vec = cat.vectors[row]
            if r.score >= p.like_threshold:
                w = (r.score - (p.like_threshold - 1)) * recency
                if r.movie_id in signals.favorites:
                    w += p.favorite_bonus
                pos += w * vec
                pos_w += w
            elif r.score <= p.dislike_threshold:
                w = (p.dislike_threshold + 1 - r.score) * recency
                neg += w * vec
                neg_w += w
            centered = (r.score - mu) * recency
            for g in cat.genres[row]:
                genre_acc.setdefault(g, []).append(centered)
                genre_raw.setdefault(g, []).append(r.score)
            for d in cat.directors[row]:
                director_acc.setdefault(d, []).append(centered)
                director_raw.setdefault(d, []).append(r.score)
            for c in cat.cast[row][:p.max_cast]:
                cast_acc.setdefault(c, []).append(centered)
                cast_raw.setdefault(c, []).append(r.score)
            for k in cat.keywords[row]:
                keyword_acc.setdefault(k, []).append(centered)
                keyword_raw.setdefault(k, []).append(r.score)

        rated_ids = {r.movie_id for r in ratings}
        # Nem értékelt, de pozitív/negatív jelzéssel ellátott filmek gyengébb súllyal.
        for ids, weight, target in (
            (signals.favorites - rated_ids, p.favorite_bonus + 1.0, "pos"),
            (signals.interested - rated_ids, p.interested_weight, "pos"),
            (signals.watchlist - rated_ids, p.watchlist_weight, "pos"),
            (signals.dismissed - rated_ids, p.dismissed_weight, "neg"),
        ):
            for movie_id in ids:
                row = cat.row(movie_id)
                if row is None:
                    continue
                if target == "pos":
                    pos += weight * cat.vectors[row]
                    pos_w += weight
                else:
                    neg += weight * cat.vectors[row]
                    neg_w += weight

        # Elkezdett, de még nem értékelt sorozatok: minél többet látott, annál erősebb pozitív jel.
        for movie_id, fraction in signals.watching.items():
            if movie_id in rated_ids or movie_id in signals.favorites:
                continue
            row = cat.row(movie_id)
            if row is None or fraction <= 0:
                continue
            weight = p.watching_base_weight + p.watching_progress_weight * min(fraction, 1.0)
            pos += weight * cat.vectors[row]
            pos_w += weight

        def shrink(acc: dict[int, list[float]], k: float) -> dict[int, float]:
            return {key: float(sum(v) / (len(v) + k)) for key, v in acc.items()}

        def stats(raw: dict) -> dict:
            return {key: (len(v), float(np.mean(v))) for key, v in raw.items()}

        aspect_pref = {k: aspect_num[k] / (aspect_den[k] + 0.5) for k in aspect_num}
        n_eff = n + 0.3 * len(signals.favorites | signals.interested | signals.dismissed
                              | (set(signals.watching) - rated_ids))
        return TasteProfile(
            user_id=signals.user_id,
            n_ratings=n,
            mean_rating=mu,
            std_rating=std,
            positive_vector=_normalize(pos) if pos_w > 0 else None,
            negative_vector=_normalize(neg) if neg_w > 0 else None,
            positive_weight=pos_w,
            negative_weight=neg_w,
            rated={r.movie_id: r.score for r in ratings},
            rated_rows=np.array(rated_rows, dtype=np.int64),
            rated_scores=np.array(rated_scores, dtype=float),
            genre_affinity=shrink(genre_acc, p.genre_shrinkage),
            genre_stats=stats(genre_raw),
            director_affinity=shrink(director_acc, p.person_shrinkage),
            director_stats=stats(director_raw),
            cast_affinity=shrink(cast_acc, p.person_shrinkage),
            cast_stats=stats(cast_raw),
            keyword_affinity=shrink(keyword_acc, p.keyword_shrinkage),
            keyword_stats=stats(keyword_raw),
            aspect_preference=aspect_pref,
            aspect_stats={k: (len(v), float(np.mean(v))) for k, v in aspect_raw.items()},
            explicit_genres=dict(signals.genre_preferences),
            seen_ids=rated_ids | signals.watched | set(signals.watching),
            favorites=set(signals.favorites),
            watchlist=set(signals.watchlist),
            interested=set(signals.interested),
            dismissed=set(signals.dismissed),
            confidence=float(n_eff / (n_eff + p.confidence_k)),
        )


FEATURE_NAMES = [
    "sim_pos", "sim_neg", "knn_pred", "knn_max_sim", "genre_aff", "explicit_genre",
    "director_aff", "cast_aff", "keyword_aff", "aspect_bonus", "quality", "popularity",
    "vote_average", "log_votes", "year", "runtime", "baseline_pred",
]


class ProfileScorer:
    """A profil és tetszőleges katalógussorok közötti jellemzők vektorizált számítása."""

    def __init__(self, catalog, aspect_bank=None, k_neighbors: int = 20, knn_shrinkage: float = 0.3) -> None:
        self.catalog = catalog
        self.aspect_bank = aspect_bank
        self.k_neighbors = k_neighbors
        self.knn_shrinkage = knn_shrinkage

    def _knn(self, profile: TasteProfile, rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        mu = profile.mean_rating
        if profile.rated_rows.size == 0 or rows.size == 0:
            return np.full(rows.size, mu), np.zeros(rows.size)
        sims = self.catalog.vectors[rows] @ self.catalog.vectors[profile.rated_rows].T
        # Egy film önmagával nem lehet szomszéd (tanításnál fontos).
        sims[rows[:, None] == profile.rated_rows[None, :]] = -1.0
        k = min(self.k_neighbors, sims.shape[1])
        top = np.argpartition(-sims, k - 1, axis=1)[:, :k]
        top_sims = np.take_along_axis(sims, top, axis=1)
        top_scores = profile.rated_scores[top]
        weights = np.clip(top_sims, 0.0, None) ** 2
        pred = mu + (weights * (top_scores - mu)).sum(axis=1) / (weights.sum(axis=1) + self.knn_shrinkage)
        return pred, top_sims.max(axis=1)

    @staticmethod
    def _mean_affinity(lists: list[tuple[int, ...]], affinity: dict[int, float], limit: Optional[int] = None,
                       mode: str = "mean") -> np.ndarray:
        out = np.zeros(len(lists))
        if not affinity:
            return out
        for i, items in enumerate(lists):
            items = items[:limit] if limit else items
            values = [affinity[x] for x in items if x in affinity]
            if not values:
                continue
            if mode == "mean":
                out[i] = sum(values) / len(items)
            elif mode == "present":
                out[i] = (sum(values) / len(values)) * min(1.0, len(values) / 2)
            else:  # "sqrt": sok kulcsszó ne nyomja el a többit
                out[i] = sum(values) / math.sqrt(len(items))
        return out

    def features(self, profile: TasteProfile, rows: np.ndarray) -> dict[str, np.ndarray]:
        cat = self.catalog
        rows = np.asarray(rows, dtype=np.int64)
        vectors = cat.vectors[rows]
        zeros = np.zeros(rows.size)
        sim_pos = vectors @ profile.positive_vector if profile.positive_vector is not None else zeros
        sim_neg = vectors @ profile.negative_vector if profile.negative_vector is not None else zeros
        knn_pred, knn_max = self._knn(profile, rows)

        genre_lists = [cat.genres[r] for r in rows]
        genre_aff = self._mean_affinity(genre_lists, profile.genre_affinity)
        explicit = np.zeros(rows.size)
        if profile.explicit_genres:
            liked = {g for g, v in profile.explicit_genres.items() if v > 0}
            disliked = {g for g, v in profile.explicit_genres.items() if v < 0}
            for i, gs in enumerate(genre_lists):
                s = set(gs)
                explicit[i] = (1.0 if s & liked else 0.0) - (1.5 if s & disliked else 0.0)
        director_aff = self._mean_affinity([cat.directors[r] for r in rows], profile.director_affinity, mode="present")
        cast_aff = self._mean_affinity([cat.cast[r] for r in rows], profile.cast_affinity, limit=5, mode="present")
        keyword_aff = self._mean_affinity([cat.keywords[r] for r in rows], profile.keyword_affinity, mode="sqrt")

        aspect_bonus = zeros
        if self.aspect_bank is not None and profile.aspect_preference:
            aspect_bonus = self.aspect_bank.weighted_score(rows, profile.aspect_preference)

        baseline = np.clip(
            knn_pred + 0.5 * np.clip(genre_aff, -2, 2) + np.where(explicit < 0, -1.5, 0.3 * explicit)
            + 0.3 * np.clip(director_aff, -2, 2),
            1.0, 10.0)
        return {
            "sim_pos": sim_pos, "sim_neg": sim_neg, "knn_pred": knn_pred, "knn_max_sim": knn_max,
            "genre_aff": genre_aff, "explicit_genre": explicit, "director_aff": director_aff,
            "cast_aff": cast_aff, "keyword_aff": keyword_aff, "aspect_bonus": aspect_bonus,
            "quality": cat.quality_z[rows], "popularity": cat.popularity_z[rows],
            "vote_average": np.nan_to_num(cat.vote_average[rows], nan=cat.global_mean_vote),
            "log_votes": np.log1p(np.nan_to_num(cat.vote_count[rows])),
            "year": np.nan_to_num(cat.years[rows], nan=2000.0),
            "runtime": np.nan_to_num(cat.runtime[rows], nan=105.0),
            "baseline_pred": baseline,
        }

    def neighbors(self, profile: TasteProfile, row: int, top: int = 3, min_score: float = 7.0,
                  min_sim: float = 0.3) -> list[tuple[int, float, float]]:
        """A jelölthöz legjobban hasonlító, a felhasználó által magasra értékelt filmek."""
        if profile.rated_rows.size == 0:
            return []
        mask = (profile.rated_scores >= min_score) & (profile.rated_rows != row)
        if not mask.any():
            return []
        rows = profile.rated_rows[mask]
        scores = profile.rated_scores[mask]
        sims = self.catalog.vectors[rows] @ self.catalog.vectors[row]
        order = np.argsort(-sims)[:top]
        return [(int(self.catalog.ids[rows[i]]), float(scores[i]), float(sims[i]))
                for i in order if sims[i] >= min_sim]

    def closest_disliked(self, profile: TasteProfile, row: int, min_sim: float = 0.55):
        if profile.rated_rows.size == 0:
            return None
        mask = profile.rated_scores <= 4
        if not mask.any():
            return None
        rows = profile.rated_rows[mask]
        sims = self.catalog.vectors[rows] @ self.catalog.vectors[row]
        i = int(np.argmax(sims))
        if sims[i] < min_sim:
            return None
        return int(self.catalog.ids[rows[i]]), float(profile.rated_scores[mask][i]), float(sims[i])
