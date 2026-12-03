"""Az MI-modulok összefogása: katalógus- és profil-gyorsítótár, ajánlások,
hangulatalapú és közös ajánlás, modelltanítás."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Optional, Sequence

from ai.catalog import Catalog
from ai.embeddings import EmbeddingService
from ai.evaluation import EvaluationReport, evaluate
from ai.facets import ASPECT_FACETS, MOODS, FacetBank
from ai.group_recommender import GroupMember, GroupRecommendation, GroupRecommender
from ai.preference_model import ProfileScorer, RatingSignal, TasteProfile, TasteProfileBuilder, UserSignals
from ai.rating_model import RatingModel, train_final
from ai.recommender import Recommendation, RecommendationRequest, Recommender
from config import Settings
from core.constants import ListType
from database.connection import Database
from database.models import TrainedModel, utcnow
from database.repositories import (
    EpisodeProgressRepository,
    EpisodeRepository,
    GenrePreferenceRepository,
    ListRepository,
    MovieRepository,
    RatingRepository,
    RecommendationLogRepository,
    TrainedModelRepository,
    UserRepository,
)

logger = logging.getLogger(__name__)


@dataclass
class Engine:
    catalog: Catalog
    builder: TasteProfileBuilder
    scorer: ProfileScorer
    mood_bank: FacetBank
    aspect_bank: FacetBank
    recommender: Recommender
    group: GroupRecommender


class RecommendationService:
    def __init__(self, db: Database, embeddings: EmbeddingService, settings: Settings) -> None:
        self.db = db
        self.embeddings = embeddings
        self.settings = settings
        self._engine: Optional[Engine] = None
        self._engine_signature: Optional[tuple] = None
        self._profiles: dict[tuple[int, str], tuple[tuple, TasteProfile]] = {}
        self._models: dict[tuple[int, str], tuple[int, Optional[RatingModel], str]] = {}
        self._lock = threading.RLock()

    # --- Motor (katalógus + előszámított facetek) ------------------------------
    def engine(self) -> Engine:
        with self.db.session() as session:
            signature = MovieRepository(session).embedding_signature(self.embeddings.model_name)
        with self._lock:
            if self._engine is None or signature != self._engine_signature:
                catalog = Catalog.load(self.db, self.embeddings.model_name)
                encode = self.embeddings.query_encoder.encode
                mood_bank = FacetBank(catalog, MOODS, encode)
                aspect_bank = FacetBank(catalog, ASPECT_FACETS, encode)
                scorer = ProfileScorer(catalog, aspect_bank)
                recommender = Recommender(catalog, scorer, mood_bank, self.embeddings.encode_query)
                self._engine = Engine(catalog, TasteProfileBuilder(catalog), scorer, mood_bank, aspect_bank,
                                      recommender, GroupRecommender(recommender))
                self._engine_signature = signature
                self._profiles.clear()
            return self._engine

    def catalog_size(self) -> int:
        with self.db.session() as session:
            return MovieRepository(session).embedding_signature(self.embeddings.model_name)[0]

    # --- Profilok ---------------------------------------------------------------
    def signals(self, user_id: int, source: str = "all") -> UserSignals:
        """A felhasználó jelzései; ``source``: "all" | "movie" | "tv" (mely adatokból tanuljon)."""
        with self.db.session() as session:
            ratings = RatingRepository(session).for_user(user_id)
            lists = ListRepository(session)
            return UserSignals(
                user_id=user_id,
                ratings=[RatingSignal(r.movie_id, r.score, dict(r.aspects or {}), r.created_at) for r in ratings],
                favorites=lists.movie_ids(user_id, ListType.FAVORITE.value),
                watchlist=lists.movie_ids(user_id, ListType.WATCHLIST.value),
                interested=lists.movie_ids(user_id, ListType.INTERESTED.value),
                dismissed=lists.movie_ids(user_id, ListType.DISMISSED.value),
                watched=lists.movie_ids(user_id, ListType.WATCHED.value),
                not_seen=lists.movie_ids(user_id, ListType.NOT_SEEN.value),
                genre_preferences=GenrePreferenceRepository(session).for_user(user_id),
                watching=self._watching(session, user_id),
            ).only_media(source)

    @staticmethod
    def _watching(session, user_id: int) -> dict[int, float]:
        """Elkezdett sorozatok: a látott részek aránya a már megjelent részekhez képest."""
        progress = EpisodeProgressRepository(session).by_series(user_id)
        if not progress:
            return {}
        today = utcnow().date().isoformat()
        aired = EpisodeRepository(session).aired_counts(progress, today)
        movies = {m.id: m for m in MovieRepository(session).get_many(list(progress))}
        out = {}
        for series_id, episodes in progress.items():
            total = aired.get(series_id) or (movies[series_id].number_of_episodes if series_id in movies else 0)
            out[series_id] = min(1.0, len(episodes) / total) if total else 0.5
        return out

    def user_signature(self, user_id: int) -> tuple:
        with self.db.session() as session:
            return (RatingRepository(session).signature(user_id), ListRepository(session).signature(user_id),
                    tuple(sorted(GenrePreferenceRepository(session).for_user(user_id).items())),
                    EpisodeProgressRepository(session).signature(user_id))

    def profile(self, user_id: int, source: str = "all") -> TasteProfile:
        """Az ízlésprofil; minden értékelés/listaváltozás után automatikusan újraépül.
        ``source``: "all" (filmek és sorozatok), "movie" vagy "tv" – mely adatokból tanuljon."""
        engine = self.engine()
        signature = self.user_signature(user_id)
        key = (user_id, source)
        with self._lock:
            cached = self._profiles.get(key)
            if cached and cached[0] == signature:
                return cached[1]
        profile = engine.builder.build(self.signals(user_id, source))
        if source != "all":  # a másik típus látott elemei se kerüljenek az ajánlásba
            full = self.signals(user_id)
            profile.seen_ids |= {r.movie_id for r in full.ratings} | full.watched | set(full.watching)
            profile.dismissed |= full.dismissed
        with self._lock:
            self._profiles[key] = (signature, profile)
        return profile

    def invalidate(self, user_id: int) -> None:
        with self._lock:
            for key in [k for k in self._profiles if k[0] == user_id]:
                self._profiles.pop(key, None)

    # --- Regressziós modell (felhasználónként és típusonként külön) ----------------------
    @staticmethod
    def _model_media(media: str) -> str:
        return media if media in ("movie", "tv") else "movie"

    def active_model(self, user_id: int, media: str = "movie") -> tuple[Optional[RatingModel], str]:
        media = self._model_media(media)
        with self.db.session() as session:
            record = TrainedModelRepository(session).active(user_id, media)
            if record is None:
                return None, "baseline"
            with self._lock:
                cached = self._models.get((user_id, media))
                if cached and cached[0] == record.id:
                    return cached[1], cached[2]
            blob = record.model_blob  # késleltetett oszlop: a sessionön belül töltjük be
        # Elsődlegesen az adatbázisból (minden gépen elérhető), másodlagosan a helyi fájlból.
        model = RatingModel.from_bytes(blob) if blob else RatingModel.load(record.path)
        model_type = record.model_type if model else "baseline"
        with self._lock:
            self._models[(user_id, media)] = (record.id, model, model_type)
        return model, model_type

    def evaluate_user(self, user_id: int, media: str = "movie") -> EvaluationReport:
        engine = self.engine()
        return evaluate(self.signals(user_id, self._model_media(media)), engine.builder, engine.scorer,
                        engine.catalog, seed=self.settings.random_seed, min_ratings=self.settings.min_ratings_for_ml,
                        improvement_threshold=self.settings.ml_improvement_threshold)

    def train_user_model(self, user_id: int, media: str = "movie") -> EvaluationReport:
        """Kiértékel, és csak mérhető javulás esetén aktiválja a fejlettebb modellt (csak az adott
        típus – film vagy sorozat – értékeléseiből)."""
        media = self._model_media(media)
        report = self.evaluate_user(user_id, media)
        if not report.metrics:
            return report
        engine = self.engine()
        with self.db.session() as session:
            repo = TrainedModelRepository(session)
            if report.accepted:
                model = train_final(self.signals(user_id, media), engine.builder, engine.scorer, engine.catalog,
                                    report.best_model, self.settings.random_seed)
                path = self.settings.models_dir / f"user_{user_id}_{media}_{utcnow():%Y%m%d_%H%M%S}.joblib"
                model.save(path)
                repo.deactivate_all(user_id, media)
                repo.add(TrainedModel(user_id=user_id, media=media, model_type=report.best_model, path=str(path),
                                      model_blob=model.to_bytes(), n_ratings=report.n_ratings,
                                      metrics=report.to_dict(), is_active=True))
            else:
                repo.deactivate_all(user_id, media)
                repo.add(TrainedModel(user_id=user_id, media=media, model_type="baseline", path="",
                                      n_ratings=report.n_ratings, metrics=report.to_dict(), is_active=False))
        with self._lock:
            self._models.pop((user_id, media), None)
        return report

    def model_history(self, user_id: int, media: str = "movie") -> list[TrainedModel]:
        with self.db.session() as session:
            return TrainedModelRepository(session).history(user_id, self._model_media(media))

    def deactivate_model(self, user_id: int, media: str = "movie") -> None:
        media = self._model_media(media)
        with self.db.session() as session:
            TrainedModelRepository(session).deactivate_all(user_id, media)
        with self._lock:
            self._models.pop((user_id, media), None)

    # --- Ajánlások -----------------------------------------------------------------
    def _shown_counts(self, user_id: int) -> dict[int, int]:
        with self.db.session() as session:
            return RecommendationLogRepository(session).unanswered_counts(user_id)

    def recommend(self, user_id: int, request: Optional[RecommendationRequest] = None,
                  log: bool = True) -> list[Recommendation]:
        request = request or RecommendationRequest()
        engine = self.engine()
        profile = self.profile(user_id, request.profile_source)
        model, model_type = self.active_model(user_id, request.media_type)
        recs = engine.recommender.recommend(profile, request, shown_counts=self._shown_counts(user_id),
                                            rating_model=model)
        if log and recs:
            with self.db.session() as session:
                RecommendationLogRepository(session).log(
                    user_id, [r.to_log(i + 1) for i, r in enumerate(recs)], request.context, model_type)
        return recs

    def similar_movies(self, movie_id: int, user_id: Optional[int] = None, limit: int = 12) -> list[Recommendation]:
        engine = self.engine()
        from core.media import media_of_id

        profile = self.profile(user_id, media_of_id(movie_id)) if user_id else None
        return engine.recommender.similar_to(movie_id, profile, limit=limit)

    def interpret_query(self, text: str):
        return self.engine().recommender.interpreter.interpret(text)

    def group_recommend(self, user_ids: Sequence[int], weights: Sequence[float],
                        request: Optional[RecommendationRequest] = None, strictness: float = 0.5,
                        exclude_seen_by_any: bool = True, log: bool = True) -> list[GroupRecommendation]:
        request = request or RecommendationRequest(context="group")
        engine = self.engine()
        with self.db.session() as session:
            users = {u.id: u.name for u in UserRepository(session).all()}
        members = []
        for uid, weight in zip(user_ids, weights):
            model, _ = self.active_model(uid, request.media_type)
            members.append(GroupMember(self.profile(uid, request.profile_source), users.get(uid, f"#{uid}"), weight, model))
        results = engine.group.recommend(members, request, strictness=strictness,
                                         exclude_seen_by_any=exclude_seen_by_any)
        if log and results:
            with self.db.session() as session:
                repo = RecommendationLogRepository(session)
                for member in members:
                    repo.log(member.profile.user_id,
                             [{"movie_id": r.movie_id, "score": r.group_score, "rank": i + 1,
                               "predicted_rating": next(f.predicted_rating for f in r.members
                                                        if f.user_id == member.profile.user_id),
                               "reasons": r.reasons} for i, r in enumerate(results)], "group")
        return results

    def home_sections(self, user_id: int, per_row: int = 12,
                      media: str = "movie") -> list[tuple[str, list[Recommendation]]]:
        """Egy rész (filmek vagy sorozatok) főoldalának kategóriái: mind valódi rangsorolásból
        származnak, és csak az adott típus értékeléseiből tanulnak."""
        engine = self.engine()
        profile = self.profile(user_id, media)
        cat = engine.catalog
        tv = media == "tv"
        sections: list[tuple[str, list[Recommendation]]] = []
        used: set[int] = set()

        def add(title: str, recs: list[Recommendation], min_items: int = 3) -> None:
            recs = [r for r in recs if r.movie_id not in used][:per_row]
            if len(recs) >= min_items:
                sections.append((title, recs))
                used.update(r.movie_id for r in recs)

        # Egyszer töltjük be a modellt és a visszajelzéseket (távoli adatbázisnál sok körutat spórol).
        model, model_type = self.active_model(user_id, media)
        shown = self._shown_counts(user_id)
        recommender = engine.recommender

        def rank(request: RecommendationRequest) -> list[Recommendation]:
            request.media_type, request.profile_source = media, media
            return recommender.recommend(profile, request, shown_counts=shown, rating_model=model)

        main = rank(RecommendationRequest(limit=per_row, context="home"))
        if main:
            with self.db.session() as session:
                RecommendationLogRepository(session).log(
                    user_id, [r.to_log(i + 1) for i, r in enumerate(main)], "home", model_type)
        add("Sorozatok neked" if tv else "Neked ajánlott", main)
        for movie_id in profile.liked_ids[:2]:
            if cat.row(movie_id) is None:
                continue
            title = cat.titles[cat.index[movie_id]]
            add(f"Mert tetszett: {title}", recommender.similar_to(movie_id, profile, limit=per_row * 2))
        top_genres = sorted(((g, a) for g, a in profile.genre_affinity.items() if a > 0.2), key=lambda x: -x[1])
        liked_explicit = [g for g, v in profile.explicit_genres.items() if v > 0]
        for genre_id in ([g for g, _ in top_genres] + liked_explicit)[:2]:
            add(f"Kedvenc műfajodból: {cat.genre_label(genre_id)}",
                rank(RecommendationRequest(limit=per_row * 2, genre_ids=(genre_id,), context="home")))
        # Kedvenc színész és rendező: legalább 2 értékelt filmje alapján, átlag feletti affinitással.
        for label, affinity, stats in (("Kedvenc alkotódtól" if tv else "Kedvenc rendeződtől",
                                        profile.director_affinity, profile.director_stats),
                                       ("Kedvenc színészedtől", profile.cast_affinity, profile.cast_stats)):
            favorites = sorted(((p, a) for p, a in affinity.items() if a > 0.3 and stats.get(p, (0,))[0] >= 2),
                               key=lambda x: -x[1])
            for person_id, _ in favorites[:3]:
                recs = rank(RecommendationRequest(limit=per_row * 3, person_ids=(person_id,), context="home",
                                                  diversify=False))
                before = len(sections)
                add(f"{label}: {cat.person_names.get(person_id, '?')}", recs, min_items=2)
                if len(sections) > before:
                    break
        noun = "sorozatok" if tv else "filmek"
        add(f"Rejtett kincsek – kevésbé ismert, jól értékelt {noun}",
            [r for r in rank(RecommendationRequest(limit=per_row * 4, min_vote_average=7.0, context="home"))
             if cat.row(r.movie_id) is not None and cat.popularity_z[cat.index[r.movie_id]] < 0][:per_row])
        add("Felfedezés – a megszokottól eltérő ajánlások",
            rank(RecommendationRequest(limit=per_row, diversity=0.7, context="home")))
        return sections
