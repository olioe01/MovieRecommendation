"""Tanítható regressziós modell a felhasználó várható értékelésének becslésére.

A jellemzőket a ``ProfileScorer`` állítja elő. A tanítósorok jellemzőit
*out-of-fold* módon számoljuk: minden értékelt film jellemzőit olyan
profilból kapjuk, amely az adott filmet nem tartalmazza – így a modell nem
„látja” a saját célváltozóját (nincs adatszivárgás).
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import joblib
import numpy as np
from sklearn.ensemble import RandomForestRegressor
from sklearn.model_selection import KFold

from ai.preference_model import FEATURE_NAMES, ProfileScorer, TasteProfileBuilder, UserSignals


def make_estimator(seed: int) -> RandomForestRegressor:
    return RandomForestRegressor(n_estimators=300, min_samples_leaf=3, max_features=0.6,
                                 random_state=seed, n_jobs=1)


def feature_matrix(features: dict[str, np.ndarray]) -> np.ndarray:
    return np.column_stack([features[name] for name in FEATURE_NAMES])


def rated_in_catalog(signals: UserSignals, catalog) -> list:
    return [r for r in signals.ratings if catalog.row(r.movie_id) is not None]


def out_of_fold_features(signals: UserSignals, train_ids: list[int], builder: TasteProfileBuilder,
                         scorer: ProfileScorer, catalog, seed: int, folds: int = 5) -> tuple[np.ndarray, np.ndarray]:
    """Tanítómátrix: minden sor jellemzői a saját filmje nélkül épített profilból."""
    score_by_id = {r.movie_id: r.score for r in signals.ratings}
    ids = np.array(train_ids)
    X = np.zeros((len(ids), len(FEATURE_NAMES)))
    y = np.array([score_by_id[i] for i in ids], dtype=float)
    k = max(2, min(folds, len(ids)))
    splitter = KFold(n_splits=k, shuffle=True, random_state=seed)
    for inner_train, inner_hold in splitter.split(ids):
        profile = builder.build(signals.subset(ids[inner_train].tolist()))
        rows = catalog.rows_for(ids[inner_hold].tolist())
        X[inner_hold] = feature_matrix(scorer.features(profile, rows))
    return X, y


@dataclass
class RatingModel:
    """Betanított modell. ``mode``: ``random_forest`` vagy ``blend`` (RF + alapmodell átlaga)."""

    mode: str
    estimator: RandomForestRegressor
    blend_weight: float = 0.5
    feature_names: tuple[str, ...] = tuple(FEATURE_NAMES)

    def predict(self, features: dict[str, np.ndarray]) -> np.ndarray:
        X = feature_matrix(features)
        rf = self.estimator.predict(X)
        if self.mode == "blend":
            rf = self.blend_weight * rf + (1 - self.blend_weight) * features["baseline_pred"]
        return np.clip(rf, 1.0, 10.0)

    def feature_importances(self) -> dict[str, float]:
        return dict(zip(self.feature_names, map(float, self.estimator.feature_importances_)))

    def _payload(self) -> dict:
        return {"mode": self.mode, "estimator": self.estimator, "blend_weight": self.blend_weight,
                "feature_names": self.feature_names}

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self._payload(), path)

    def to_bytes(self) -> bytes:
        buffer = io.BytesIO()
        joblib.dump(self._payload(), buffer, compress=3)
        return buffer.getvalue()

    @classmethod
    def from_bytes(cls, blob: bytes) -> Optional["RatingModel"]:
        return cls._from_payload(joblib.load(io.BytesIO(blob)))

    @classmethod
    def load(cls, path: Path) -> Optional["RatingModel"]:
        if not path or not Path(path).is_file():
            return None
        return cls._from_payload(joblib.load(path))

    @classmethod
    def _from_payload(cls, data: dict) -> Optional["RatingModel"]:
        if tuple(data.get("feature_names", ())) != tuple(FEATURE_NAMES):
            return None  # elavult jellemzőkészlettel tanított modell
        return cls(mode=data["mode"], estimator=data["estimator"], blend_weight=data["blend_weight"],
                   feature_names=tuple(data["feature_names"]))


def train_final(signals: UserSignals, builder: TasteProfileBuilder, scorer: ProfileScorer, catalog,
                mode: str, seed: int) -> RatingModel:
    ids = [r.movie_id for r in rated_in_catalog(signals, catalog)]
    X, y = out_of_fold_features(signals, ids, builder, scorer, catalog, seed)
    estimator = make_estimator(seed)
    estimator.fit(X, y)
    return RatingModel(mode=mode, estimator=estimator)
