"""Reprodukálható modellértékelés, adatszivárgás nélkül.

Eljárás (k-szoros keresztvalidáció, rögzített véletlenmaggal):
  * a felhasználó értékeléseit k részre bontjuk; minden körben egy rész a teszt;
  * az ízlésprofil és minden jellemző **kizárólag** a tanítórészből készül;
    a tesztfilmekhez tartozó egyéb jelzéseket (kedvenc, érdekel …) is
    eltávolítjuk a tanítóprofilból;
  * a Random Forest tanítósorainak jellemzői out-of-fold módon készülnek;
  * összehasonlított modellek: tanítóátlag, alapmodell (kNN + affinitások),
    Random Forest, illetve RF + alapmodell keveréke.
A fejlettebb modell csak akkor aktiválódik, ha az RMSE legalább a megadott
arányban jobb az alapmodellnél.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
from scipy.stats import spearmanr
from sklearn.model_selection import KFold

from ai.preference_model import ProfileScorer, TasteProfileBuilder, UserSignals
from ai.rating_model import feature_matrix, make_estimator, out_of_fold_features, rated_in_catalog

MODELS = ("mean", "baseline", "random_forest", "blend")
MODEL_LABELS_HU = {
    "mean": "Átlag (naiv)",
    "baseline": "Alapmodell (embedding-kNN + affinitások)",
    "random_forest": "Random Forest",
    "blend": "Random Forest + alapmodell",
}


def _metrics(y: np.ndarray, pred: np.ndarray) -> dict[str, float]:
    err = pred - y
    rho = float(spearmanr(y, pred).statistic) if len(y) > 2 and np.std(pred) > 1e-9 and np.std(y) > 1e-9 else 0.0
    return {"rmse": float(np.sqrt(np.mean(err ** 2))), "mae": float(np.mean(np.abs(err))),
            "spearman": rho if np.isfinite(rho) else 0.0}


@dataclass
class EvaluationReport:
    user_id: int
    n_ratings: int
    n_folds: int
    seed: int
    metrics: dict[str, dict[str, float]] = field(default_factory=dict)
    fold_rmse: dict[str, list[float]] = field(default_factory=dict)
    best_model: str = "baseline"
    improvement: float = 0.0
    accepted: bool = False
    message: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def evaluate(signals: UserSignals, builder: TasteProfileBuilder, scorer: ProfileScorer, catalog,
             seed: int = 42, n_folds: int = 5, min_ratings: int = 30,
             improvement_threshold: float = 0.02) -> EvaluationReport:
    ratings = rated_in_catalog(signals, catalog)
    report = EvaluationReport(user_id=signals.user_id, n_ratings=len(ratings), n_folds=n_folds, seed=seed)
    if len(ratings) < min_ratings:
        report.message = (f"Legalább {min_ratings} értékelés kell (embeddinggel rendelkező filmekre), "
                          f"jelenleg {len(ratings)} van.")
        return report

    ids = np.array([r.movie_id for r in ratings])
    y_all = np.array([r.score for r in ratings], dtype=float)
    predictions = {m: np.zeros(len(ids)) for m in MODELS}
    fold_rmse = {m: [] for m in MODELS}
    splitter = KFold(n_splits=n_folds, shuffle=True, random_state=seed)
    for fold, (train_idx, test_idx) in enumerate(splitter.split(ids)):
        train_ids, test_ids = ids[train_idx].tolist(), ids[test_idx].tolist()
        assert not set(train_ids) & set(test_ids)
        train_signals = signals.subset(train_ids)
        profile = builder.build(train_signals)
        test_rows = catalog.rows_for(test_ids)
        test_features = scorer.features(profile, test_rows)
        y_test = y_all[test_idx]

        fold_preds = {"mean": np.full(len(test_idx), y_all[train_idx].mean()),
                      "baseline": test_features["baseline_pred"]}
        X_train, y_train = out_of_fold_features(train_signals, train_ids, builder, scorer, catalog, seed + fold)
        estimator = make_estimator(seed)
        estimator.fit(X_train, y_train)
        rf = np.clip(estimator.predict(feature_matrix(test_features)), 1, 10)
        fold_preds["random_forest"] = rf
        fold_preds["blend"] = 0.5 * rf + 0.5 * test_features["baseline_pred"]
        for model, pred in fold_preds.items():
            predictions[model][test_idx] = pred
            fold_rmse[model].append(float(np.sqrt(np.mean((pred - y_test) ** 2))))

    report.metrics = {m: _metrics(y_all, predictions[m]) for m in MODELS}
    report.fold_rmse = fold_rmse
    baseline_rmse = report.metrics["baseline"]["rmse"]
    best = min(("random_forest", "blend"), key=lambda m: report.metrics[m]["rmse"])
    improvement = (baseline_rmse - report.metrics[best]["rmse"]) / baseline_rmse if baseline_rmse > 0 else 0.0
    report.improvement = float(improvement)
    if improvement >= improvement_threshold:
        report.best_model, report.accepted = best, True
        report.message = (f"A(z) {MODEL_LABELS_HU[best]} {improvement:.1%}-kal kisebb RMSE-t ért el, "
                          "ezért aktiváljuk.")
    else:
        report.best_model, report.accepted = "baseline", False
        report.message = (f"A fejlettebb modell nem volt mérhetően jobb ({improvement:+.1%} RMSE-javulás, "
                          f"küszöb: {improvement_threshold:.0%}), ezért az alapmodell marad.")
    return report
