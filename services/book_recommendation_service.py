"""Könyvajánlás: saját katalógus, csak a könyves jelzésekből tanuló ízlésprofil,
saját (opcionális) Random Forest-modell. A filmes/sorozatos adatok nem számítanak bele."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Optional

from ai.books import BOOK_ASPECT_FACETS, BOOK_MOODS, BOOK_PROFILE_PARAMS, BookRecommender, load_book_catalog
from ai.catalog import Catalog
from ai.evaluation import EvaluationReport, evaluate
from ai.facets import FacetBank
from ai.preference_model import ProfileScorer, RatingSignal, TasteProfile, TasteProfileBuilder, UserSignals
from ai.rating_model import RatingModel, train_final
from ai.recommender import Recommendation, RecommendationRequest
from config import Settings
from core.constants import BookList
from database.book_repositories import (
    BookGenrePreferenceRepository,
    BookListRepository,
    BookRatingRepository,
    BookRepository,
)
from database.connection import Database
from database.models import TrainedModel, utcnow
from database.repositories import TrainedModelRepository

logger = logging.getLogger(__name__)
MEDIA = "book"


@dataclass
class BookEngine:
    catalog: Catalog
    builder: TasteProfileBuilder
    scorer: ProfileScorer
    mood_bank: FacetBank
    recommender: BookRecommender


class BookRecommendationService:
    def __init__(self, db: Database, books, embeddings, settings: Settings) -> None:
        self.db = db
        self.books = books            # BookService
        self.embeddings = embeddings  # EmbeddingService (a lekérdezések kódolásához)
        self.settings = settings
        self._engine: Optional[BookEngine] = None
        self._signature: Optional[tuple] = None
        self._profiles: dict[int, tuple[tuple, TasteProfile]] = {}
        self._models: dict[int, tuple[int, Optional[RatingModel], str]] = {}
        self._lock = threading.RLock()

    @property
    def model_name(self) -> str:
        return self.books.model_name

    def catalog_size(self) -> int:
        with self.db.session() as session:
            return BookRepository(session).embedding_signature(self.model_name)[0]

    def engine(self) -> BookEngine:
        with self.db.session() as session:
            signature = BookRepository(session).embedding_signature(self.model_name)
        with self._lock:
            if self._engine is None or signature != self._signature:
                catalog = load_book_catalog(self.db, self.model_name)
                encode = self.embeddings.query_encoder.encode
                mood_bank = FacetBank(catalog, BOOK_MOODS, encode)
                aspect_bank = FacetBank(catalog, BOOK_ASPECT_FACETS, encode)
                scorer = ProfileScorer(catalog, aspect_bank)
                recommender = BookRecommender(catalog, scorer, mood_bank, self.embeddings.encode_query)
                self._engine = BookEngine(catalog, TasteProfileBuilder(catalog, BOOK_PROFILE_PARAMS), scorer,
                                          mood_bank, recommender)
                self._signature = signature
                self._profiles.clear()
            return self._engine

    # --- Profil ------------------------------------------------------------------
    def signals(self, user_id: int) -> UserSignals:
        with self.db.session() as session:
            ratings = BookRatingRepository(session).for_user(user_id)
            lists = BookListRepository(session)

            def ids(t: BookList) -> set[int]:
                return lists.book_ids(user_id, t.value)

            return UserSignals(
                user_id=user_id,
                ratings=[RatingSignal(r.book_id, r.score, dict(r.aspects or {}), r.created_at) for r in ratings],
                favorites=ids(BookList.FAVORITE), watchlist=ids(BookList.TO_READ),
                interested=ids(BookList.INTERESTED),
                dismissed=ids(BookList.DISMISSED) | ids(BookList.DNF),   # félbehagyott: enyhe negatív jel
                watched=ids(BookList.READ), not_seen=ids(BookList.NOT_READ),
                genre_preferences=BookGenrePreferenceRepository(session).for_user(user_id),
                watching=self.books.reading_progress(user_id),
            )

    def profile(self, user_id: int) -> TasteProfile:
        engine = self.engine()
        signature = self.books.user_signature(user_id)
        with self._lock:
            cached = self._profiles.get(user_id)
            if cached and cached[0] == signature:
                return cached[1]
        profile = engine.builder.build(self.signals(user_id))
        with self._lock:
            self._profiles[user_id] = (signature, profile)
        return profile

    def invalidate(self, user_id: int) -> None:
        with self._lock:
            self._profiles.pop(user_id, None)

    # --- Modell -------------------------------------------------------------------
    def active_model(self, user_id: int) -> tuple[Optional[RatingModel], str]:
        with self.db.session() as session:
            record = TrainedModelRepository(session).active(user_id, MEDIA)
            if record is None:
                return None, "baseline"
            with self._lock:
                cached = self._models.get(user_id)
                if cached and cached[0] == record.id:
                    return cached[1], cached[2]
            blob = record.model_blob
        model = RatingModel.from_bytes(blob) if blob else RatingModel.load(record.path)
        model_type = record.model_type if model else "baseline"
        with self._lock:
            self._models[user_id] = (record.id, model, model_type)
        return model, model_type

    def evaluate_user(self, user_id: int) -> EvaluationReport:
        engine = self.engine()
        return evaluate(self.signals(user_id), engine.builder, engine.scorer, engine.catalog,
                        seed=self.settings.random_seed, min_ratings=self.settings.min_ratings_for_ml,
                        improvement_threshold=self.settings.ml_improvement_threshold)

    def train_user_model(self, user_id: int) -> EvaluationReport:
        report = self.evaluate_user(user_id)
        if not report.metrics:
            return report
        engine = self.engine()
        with self.db.session() as session:
            repo = TrainedModelRepository(session)
            repo.deactivate_all(user_id, MEDIA)
            if report.accepted:
                model = train_final(self.signals(user_id), engine.builder, engine.scorer, engine.catalog,
                                    report.best_model, self.settings.random_seed)
                path = self.settings.models_dir / f"user_{user_id}_book_{utcnow():%Y%m%d_%H%M%S}.joblib"
                model.save(path)
                repo.add(TrainedModel(user_id=user_id, media=MEDIA, model_type=report.best_model, path=str(path),
                                      model_blob=model.to_bytes(), n_ratings=report.n_ratings,
                                      metrics=report.to_dict(), is_active=True))
            else:
                repo.add(TrainedModel(user_id=user_id, media=MEDIA, model_type="baseline", path="",
                                      n_ratings=report.n_ratings, metrics=report.to_dict(), is_active=False))
        with self._lock:
            self._models.pop(user_id, None)
        return report

    def model_history(self, user_id: int) -> list[TrainedModel]:
        with self.db.session() as session:
            return TrainedModelRepository(session).history(user_id, MEDIA)

    def deactivate_model(self, user_id: int) -> None:
        with self.db.session() as session:
            TrainedModelRepository(session).deactivate_all(user_id, MEDIA)
        with self._lock:
            self._models.pop(user_id, None)

    # --- Ajánlás ------------------------------------------------------------------
    def recommend(self, user_id: int, request: Optional[RecommendationRequest] = None) -> list[Recommendation]:
        request = request or RecommendationRequest()
        engine = self.engine()
        model, _ = self.active_model(user_id)
        return engine.recommender.recommend(self.profile(user_id), request, rating_model=model)

    def similar(self, book_id: int, user_id: Optional[int] = None, limit: int = 12) -> list[Recommendation]:
        engine = self.engine()
        profile = self.profile(user_id) if user_id else None
        return engine.recommender.similar_to(book_id, profile, limit=limit)

    def interpret_query(self, text: str):
        return self.engine().recommender.interpreter.interpret(text)

    def home_sections(self, user_id: int, per_row: int = 12) -> list[tuple[str, list[Recommendation]]]:
        engine = self.engine()
        profile = self.profile(user_id)
        cat = engine.catalog
        model, _ = self.active_model(user_id)
        recommender = engine.recommender
        sections: list[tuple[str, list[Recommendation]]] = []
        used: set[int] = set()

        def add(title: str, recs: list[Recommendation], min_items: int = 3) -> None:
            recs = [r for r in recs if r.movie_id not in used][:per_row]
            if len(recs) >= min_items:
                sections.append((title, recs))
                used.update(r.movie_id for r in recs)

        def rank(request: RecommendationRequest) -> list[Recommendation]:
            return recommender.recommend(profile, request, rating_model=model)

        add("Neked ajánlott könyvek", rank(RecommendationRequest(limit=per_row, context="home")))
        anchors = profile.liked_ids[:2] or sorted(profile.interested | profile.watchlist)[:2]
        for book_id in anchors:
            if cat.row(book_id) is None:
                continue
            title = cat.titles[cat.index[book_id]]
            prefix = "Mert tetszett" if book_id in profile.rated else "Mert érdekel"
            add(f"{prefix}: {title}", recommender.similar_to(book_id, profile, limit=per_row * 2))
        top_genres = sorted(((g, a) for g, a in profile.genre_affinity.items() if a > 0.2), key=lambda x: -x[1])
        liked_explicit = [g for g, v in profile.explicit_genres.items() if v > 0]
        for genre_id in list(dict.fromkeys([g for g, _ in top_genres] + liked_explicit))[:3]:
            add(f"Kedvenc műfajodból: {cat.genre_label(genre_id)}",
                rank(RecommendationRequest(limit=per_row * 2, genre_ids=(genre_id,), context="home")))
        favorites = sorted(((p, a) for p, a in profile.director_affinity.items()
                            if a > 0.3 and profile.director_stats.get(p, (0,))[0] >= 2), key=lambda x: -x[1])
        for author_id, _ in favorites[:3]:
            before = len(sections)
            add(f"Kedvenc szerződtől: {cat.person_names.get(author_id, '?')}",
                rank(RecommendationRequest(limit=per_row * 3, person_ids=(author_id,), context="home",
                                           diversify=False)), min_items=2)
            if len(sections) > before:
                break
        add("Klasszikusok, amiket érdemes ismerni",
            rank(RecommendationRequest(limit=per_row * 2, year_to=1960, context="home")))
        add("Rejtett kincsek – kevésbé ismert, jól értékelt könyvek",
            [r for r in rank(RecommendationRequest(limit=per_row * 4, min_vote_average=7.6, context="home"))
             if cat.row(r.movie_id) is not None and cat.popularity_z[cat.index[r.movie_id]] < 0][:per_row])
        add("Felfedezés – a megszokottól eltérő könyvek",
            rank(RecommendationRequest(limit=per_row, diversity=0.7, context="home")))
        return sections
