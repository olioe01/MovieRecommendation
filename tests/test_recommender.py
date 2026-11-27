import pytest

from ai.query_interpreter import QueryInterpreter
from ai.recommender import RecommendationRequest
from core.constants import ListType
from tests.conftest import cluster_ids


def _rate_cluster(c, user_id, cluster, score, n=6):
    for movie_id in cluster_ids(c, cluster)[:n]:
        c.ratings.rate(user_id, movie_id, score)


def test_recommendations_follow_taste_and_exclude_seen(loaded):
    user = loaded.users.create_user("Anna")
    _rate_cluster(loaded, user.id, "romance", 9)
    _rate_cluster(loaded, user.id, "horror", 2)
    recs = loaded.recommendations.recommend(user.id, RecommendationRequest(limit=6, diversify=False))
    seen = loaded.users.seen_movie_ids(user.id)
    assert recs and not {r.movie_id for r in recs} & seen
    romance = set(cluster_ids(loaded, "romance"))
    horror = set(cluster_ids(loaded, "horror"))
    top_ids = [r.movie_id for r in recs[:4]]
    assert sum(m in romance for m in top_ids) >= 3
    assert not set(top_ids) & horror
    assert all(0 <= r.score <= 100 for r in recs)
    assert any("Hasonló a nagyra értékelt" in reason for reason in recs[0].reasons)
    assert recs[0].similar_liked and recs[0].similar_liked[0]["user_score"] == 9


def test_profile_updates_after_each_rating(loaded):
    user = loaded.users.create_user("Béla")
    p0 = loaded.recommendations.profile(user.id)
    assert p0.n_ratings == 0 and p0.positive_vector is None
    loaded.ratings.rate(user.id, cluster_ids(loaded, "scifi")[0], 10)
    p1 = loaded.recommendations.profile(user.id)
    assert p1.n_ratings == 1 and p1.positive_vector is not None


def test_dismiss_is_weaker_than_bad_rating(loaded):
    user = loaded.users.create_user("Cili")
    _rate_cluster(loaded, user.id, "comedy", 8, n=3)
    target = cluster_ids(loaded, "thriller")[0]
    loaded.users.add_to_list(user.id, target, ListType.DISMISSED)
    dismissed = loaded.recommendations.profile(user.id)
    assert dismissed.negative_weight == pytest.approx(0.35)
    assert target not in dismissed.rated
    recs = loaded.recommendations.recommend(user.id, RecommendationRequest(limit=50))
    assert target not in {r.movie_id for r in recs}

    other = loaded.users.create_user("Dóra")
    _rate_cluster(loaded, other.id, "comedy", 8, n=3)
    loaded.ratings.rate(other.id, target, 1)
    assert loaded.recommendations.profile(other.id).negative_weight > dismissed.negative_weight * 5


def test_cold_start_uses_genre_preferences(loaded):
    user = loaded.users.create_user("Ede")
    loaded.users.set_genre_preferences(user.id, liked=[27], disliked=[10749])
    recs = loaded.recommendations.recommend(user.id, RecommendationRequest(limit=5, diversify=False))
    horror = set(cluster_ids(loaded, "horror"))
    romance = set(cluster_ids(loaded, "romance"))
    assert sum(r.movie_id in horror for r in recs) >= 4
    assert not {r.movie_id for r in recs} & romance
    assert recs[0].predicted_rating is None  # nincs még értékelés → nincs személyes becslés


def test_mood_and_query_change_ranking(loaded):
    user = loaded.users.create_user("Feri")
    _rate_cluster(loaded, user.id, "comedy", 8, n=4)
    req = RecommendationRequest(limit=5, query="romantikus film esküvővel, love wedding", context_weight=0.9,
                                diversify=False)
    recs = loaded.recommendations.recommend(user.id, req)
    romance = set(cluster_ids(loaded, "romance"))
    assert sum(r.movie_id in romance for r in recs) >= 3


def test_negated_genre_in_query_is_excluded(loaded):
    user = loaded.users.create_user("Tiltó")
    _rate_cluster(loaded, user.id, "horror", 10, n=4)   # az ízlés horrort preferálna
    req = RecommendationRequest(limit=10, query="vicces film, ne legyen horror", context_weight=0.3)
    recs = loaded.recommendations.recommend(user.id, req, log=False)
    horror = set(cluster_ids(loaded, "horror"))
    assert recs and not {r.movie_id for r in recs} & horror


def test_similar_movies(loaded):
    seed = cluster_ids(loaded, "scifi")[0]
    recs = loaded.recommendations.similar_movies(seed, None, limit=5)
    scifi = set(cluster_ids(loaded, "scifi"))
    assert seed not in {r.movie_id for r in recs}
    assert sum(r.movie_id in scifi for r in recs) >= 4


def test_group_recommendation_penalizes_misery(loaded):
    a = loaded.users.create_user("A")
    b = loaded.users.create_user("B")
    _rate_cluster(loaded, a.id, "romance", 10, n=5)
    _rate_cluster(loaded, a.id, "comedy", 8, n=5)
    _rate_cluster(loaded, b.id, "romance", 1, n=5)
    _rate_cluster(loaded, b.id, "comedy", 9, n=5)
    results = loaded.recommendations.group_recommend([a.id, b.id], [1.0, 1.0], strictness=0.8)
    comedy = set(cluster_ids(loaded, "comedy"))
    romance = set(cluster_ids(loaded, "romance"))
    top = [r.movie_id for r in results[:3]]
    assert all(m in comedy for m in top)
    assert not set(top) & romance
    assert all(len(r.members) == 2 for r in results)


def test_group_weight_shifts_result(loaded):
    a = loaded.users.create_user("G1")
    b = loaded.users.create_user("G2")
    _rate_cluster(loaded, a.id, "scifi", 10, n=5)
    _rate_cluster(loaded, b.id, "thriller", 10, n=5)
    heavy_a = loaded.recommendations.group_recommend([a.id, b.id], [0.95, 0.05], strictness=0.0, log=False)
    heavy_b = loaded.recommendations.group_recommend([a.id, b.id], [0.05, 0.95], strictness=0.0, log=False)
    scifi, thriller = set(cluster_ids(loaded, "scifi")), set(cluster_ids(loaded, "thriller"))
    assert heavy_a[0].movie_id in scifi
    assert heavy_b[0].movie_id in thriller


def test_query_interpreter_hungarian():
    intent = QueryInterpreter().interpret(
        "Olyan romantikus thrillert szeretnék, amelynek összetett története van, kissé elvont, "
        "és a végén nagy fordulat történik. Horror ne legyen, 90-es évekbeli.")
    assert intent.mood_weights.get("romantic") == 1.0
    assert intent.mood_weights.get("plot_twist") == 1.0
    assert intent.mood_weights.get("abstract") == 1.0
    assert 53 in intent.genre_boosts and intent.genre_boosts[27] < 0
    assert "complex" in intent.english_expansion
    assert intent.year_from == 1990 and intent.year_to == 1999


def test_query_interpreter_does_not_misread_negation():
    intent = QueryInterpreter().interpret("jó lenne egy vicces film")
    assert intent.mood_weights.get("funny") == 1.0
    assert not intent.negated


def test_recommendation_feedback_logged(loaded):
    user = loaded.users.create_user("Log")
    _rate_cluster(loaded, user.id, "scifi", 9, n=3)
    recs = loaded.recommendations.recommend(user.id, RecommendationRequest(limit=5))
    loaded.users.add_to_list(user.id, recs[0].movie_id, ListType.INTERESTED)
    eff = loaded.stats.recommendation_effectiveness(user.id)
    assert eff["shown"] >= 5 and eff["positive"] >= 1
    # deduplikáció: azonnali újrakérés nem naplózza újra
    loaded.recommendations.recommend(user.id, RecommendationRequest(limit=5))
    from database.repositories import RecommendationLogRepository
    with loaded.db.session() as session:
        rows = RecommendationLogRepository(session).for_user(user.id)
    movie_ids = [r.movie_id for r in rows]
    assert len(movie_ids) == len(set(movie_ids))


def test_person_search_and_person_filtered_recommendations(loaded):
    people = loaded.movies.search_people("Actor romance")
    assert people and all("romance" in p["name"].lower() for p in people)
    actor = people[0]
    movies = loaded.movies.search(person_ids=(actor["id"],), limit=100)
    assert len(movies) == actor["movies"]
    assert all(actor["id"] in {p.id for p in m.cast} for m in movies)
    director = loaded.movies.search_people("Director thriller")[0]
    assert director["directed"] > 0

    user = loaded.users.create_user("Színészkedvelő")
    recs = loaded.recommendations.recommend(
        user.id, RecommendationRequest(limit=50, person_ids=(actor["id"],)), log=False)
    assert recs and {r.movie_id for r in recs} <= {m.id for m in movies}
    assert any("Szerepel benne" in reason for reason in recs[0].reasons)


def test_home_has_favorite_actor_row(loaded):
    user = loaded.users.create_user("Rajongó")
    actor = loaded.movies.search_people("Actor scifi 1")[0]
    movies = loaded.movies.search(person_ids=(actor["id"],), limit=100)
    for m in movies[:2]:
        loaded.ratings.rate(user.id, m.id, 10)
    for m in loaded.movies.search(query="Horror Film", limit=3):
        loaded.ratings.rate(user.id, m.id, 3)
    titles = [title for title, _ in loaded.recommendations.home_sections(user.id, per_row=3)]
    assert any(t.startswith("Kedvenc színészedtől: Actor scifi 1") or t.startswith("Kedvenc rendeződtől")
               for t in titles), titles
