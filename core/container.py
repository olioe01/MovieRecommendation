"""Függőségek összekötése (egyszerű „dependency injection” konténer)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from ai.embeddings import Encoder, EmbeddingService, SentenceTransformerEncoder
from config import Settings, get_settings, setup_logging
from database.connection import Database
from database.cloud_sync import CloudSync, SyncResult, SyncStatus, open_database
from database.sync import apply_env_from_db
from services.auth_service import AuthService
from services.book_recommendation_service import BookRecommendationService
from services.book_service import BookService
from services.export_service import ExportService
from services.import_service import MovieImportService
from services.movie_service import MovieService
from services.openlibrary import OpenLibraryClient
from services.rating_service import RatingService
from services.recommendation_service import RecommendationService
from services.series_service import SeriesService
from services.stats_service import StatsService
from services.tmdb_service import TMDBClient
from services.user_service import UserService

logger = logging.getLogger(__name__)


@dataclass
class ServiceContainer:
    settings: Settings
    db: Database
    tmdb: Optional[TMDBClient]
    importer: Optional[MovieImportService]
    movies: MovieService
    users: UserService
    ratings: RatingService
    embeddings: EmbeddingService
    recommendations: RecommendationService
    stats: StatsService
    exports: ExportService
    sync: SyncStatus = field(default_factory=lambda: SyncStatus("local"))
    auth: Optional[AuthService] = None
    series: Optional[SeriesService] = None
    cloud: Optional[CloudSync] = None
    books: Optional[BookService] = None
    book_recs: Optional[BookRecommendationService] = None

    @property
    def online(self) -> bool:
        return self.importer is not None


def build_container(settings: Optional[Settings] = None, encoder: Optional[Encoder] = None,
                    tmdb_client: Optional[TMDBClient] = None, configure_logging: bool = True,
                    openlibrary_client: Optional[OpenLibraryClient] = None) -> ServiceContainer:
    settings = settings or get_settings()
    if configure_logging:
        setup_logging(settings)
    settings.ensure_directories()
    # Mindig a helyi adatbázis; a felhőbe (ha van) csak a profilok és az értékelések szinkronizálódnak.
    db, cloud, sync = open_database(settings)
    try:  # a weboldal e-mail- és profilbeállításai a közös adatbázisból is jöhetnek
        apply_env_from_db(db)
    except Exception:  # noqa: BLE001
        logger.warning("Az adatbázisban tárolt beállítások nem olvashatók.")

    if tmdb_client is None and settings.has_tmdb_credentials:
        tmdb_client = TMDBClient(api_key=settings.tmdb_api_key, read_token=settings.tmdb_read_token,
                                 language=settings.tmdb_language,
                                 requests_per_second=settings.tmdb_requests_per_second,
                                 timeout=settings.tmdb_timeout, max_retries=settings.tmdb_max_retries)
    importer = MovieImportService(db, tmdb_client, settings.tmdb_max_workers) if tmdb_client else None

    encoder = encoder or SentenceTransformerEncoder(settings.embedding_model_name, settings.embedding_batch_size)
    embeddings = EmbeddingService(db, encoder, settings.embedding_model_name, settings.embedding_batch_size)
    recommendations = RecommendationService(db, embeddings, settings)
    book_recs: Optional[BookRecommendationService] = None

    def changed(user_id: int) -> None:
        recommendations.invalidate(user_id)
        if book_recs is not None:
            book_recs.invalidate(user_id)
        if cloud is not None:
            cloud.request()              # háttérben feltölti a változást

    # Könyvek: az Open Library-hez nem kell kulcs.
    books = BookService(db, openlibrary_client or OpenLibraryClient(), encoder, settings.embedding_model_name,
                        on_change=changed, batch_size=settings.embedding_batch_size)
    book_recs = BookRecommendationService(db, books, embeddings, settings)
    if openlibrary_client is None:
        try:  # félbemaradt leírásletöltés folytatása (pl. a program bezárása után)
            book_counts = books.counts()
            if book_counts["total"] > book_counts["detailed"]:
                books.fetch_details_in_background()
        except Exception:  # noqa: BLE001
            logger.warning("A könyvek állapota nem olvasható.", exc_info=True)

    ratings = RatingService(db, on_change=changed)
    users = UserService(db, on_change=changed)
    if cloud is not None:
        cloud.on_applied = lambda result: _after_pull(result, cloud, recommendations, importer, embeddings,
                                                      book_recs, books)
        if cloud.new_movies:
            # Az induló szinkron még a szolgáltatások előtt futott: most töltjük le, ami kell.
            _fetch_stub_details(cloud, importer, embeddings)
        if cloud.new_books:
            _fetch_book_details(cloud, books)
    return ServiceContainer(
        settings=settings, db=db, tmdb=tmdb_client, importer=importer,
        movies=MovieService(db, importer), users=users, ratings=ratings, embeddings=embeddings,
        recommendations=recommendations, stats=StatsService(db, recommendations),
        exports=ExportService(db, ratings, users, importer), sync=sync, auth=AuthService(db),
        series=SeriesService(db, importer, on_change=changed), cloud=cloud, books=books, book_recs=book_recs,
    )


def _after_pull(result: SyncResult, cloud: CloudSync, recommendations: RecommendationService,
                importer: Optional[MovieImportService], embeddings: EmbeddingService,
                book_recs: Optional[BookRecommendationService] = None, books: Optional[BookService] = None) -> None:
    for user_id in result.users:
        recommendations.invalidate(user_id)
        if book_recs is not None:
            book_recs.invalidate(user_id)
    if cloud.new_movies:
        _fetch_stub_details(cloud, importer, embeddings)
    if cloud.new_books and books is not None:
        _fetch_book_details(cloud, books)


def _fetch_book_details(cloud: CloudSync, books: BookService) -> None:
    """A másik gépen értékelt, itt még hiányzó könyvek vektora és adatlapja (háttérben)."""
    import threading

    cloud.new_books = set()

    def run() -> None:
        try:
            books.generate_missing_embeddings()
            books.fetch_details_in_background()
        except Exception:  # noqa: BLE001
            logger.warning("A szinkronnal érkezett könyvek előkészítése nem sikerült.", exc_info=True)

    threading.Thread(target=run, name="book-stubs", daemon=True).start()


def _fetch_stub_details(cloud: CloudSync, importer: Optional[MovieImportService],
                        embeddings: EmbeddingService) -> None:
    """A másik gépen értékelt, itt még hiányzó filmek adatlapja és vektora (háttérben, TMDB-ről)."""
    if importer is None:
        return
    import threading

    ids, cloud.new_movies = set(cloud.new_movies), set()

    def run() -> None:
        try:
            report = importer.ensure_details(ids)
            if report.details_fetched:
                embeddings.generate_missing()
        except Exception:  # noqa: BLE001
            logger.warning("A hiányzó filmadatlapok letöltése nem sikerült.", exc_info=True)

    threading.Thread(target=run, name="stub-details", daemon=True).start()
