import numpy as np

from ai.preference_model import UserSignals
from tests.conftest import cluster_ids

TASTE = {"romance": 9, "thriller": 7, "comedy": 5, "scifi": 3, "horror": 1}


def _rate_many(c, user_id):
    rng = np.random.default_rng(0)
    for cluster, base in TASTE.items():
        for movie_id in cluster_ids(c, cluster)[:10]:
            score = int(np.clip(base + rng.integers(-1, 2), 1, 10))
            c.ratings.rate(user_id, movie_id, score)


def test_evaluation_requires_minimum(loaded):
    user = loaded.users.create_user("Kevés")
    loaded.ratings.rate(user.id, cluster_ids(loaded, "romance")[0], 8)
    report = loaded.recommendations.evaluate_user(user.id)
    assert not report.metrics and "Legalább" in report.message


def test_evaluation_is_reproducible_and_baseline_beats_mean(loaded):
    user = loaded.users.create_user("Sok")
    _rate_many(loaded, user.id)
    r1 = loaded.recommendations.evaluate_user(user.id)
    r2 = loaded.recommendations.evaluate_user(user.id)
    assert r1.metrics == r2.metrics
    assert r1.metrics["baseline"]["rmse"] < r1.metrics["mean"]["rmse"]
    assert r1.n_ratings == len(TASTE) * 10


def test_subset_removes_leaking_signals():
    s = UserSignals(user_id=1, favorites={1, 2}, interested={3})
    from ai.preference_model import RatingSignal
    s.ratings = [RatingSignal(1, 9), RatingSignal(2, 8), RatingSignal(3, 7)]
    sub = s.subset([1])
    assert [r.movie_id for r in sub.ratings] == [1]
    assert sub.favorites == {1} and sub.interested == set()


def test_training_activates_only_when_better(loaded):
    user = loaded.users.create_user("Tanuló")
    _rate_many(loaded, user.id)
    report = loaded.recommendations.train_user_model(user.id)
    model, model_type = loaded.recommendations.active_model(user.id)
    if report.accepted:
        assert model is not None and model_type in ("random_forest", "blend")
        recs = loaded.recommendations.recommend(user.id)
        assert recs  # az aktív modellel is működik az ajánlás
    else:
        assert model is None and model_type == "baseline"
    assert loaded.recommendations.model_history(user.id)
