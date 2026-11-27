"""Kötegelt, folytatható filmimport a TMDB-ből."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable, Iterable, Optional

from ai.embeddings import build_movie_text, text_hash
from database.connection import Database
from database.models import utcnow
from database.repositories import GenreRepository, ImportJobRepository, MovieRepository
from services.tmdb_service import (
    LIST_SOURCES,
    TMDB_MAX_PAGE,
    TMDBClient,
    TMDBError,
    TMDBNotFound,
    parse_details,
    parse_list_item,
)

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[str, int, int], None]  # (szakasz, kész, összes)


@dataclass
class ImportReport:
    pages_fetched: int = 0
    new_movies: int = 0
    details_fetched: int = 0
    failed: list[int] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    api_requests: int = 0


class MovieImportService:
    def __init__(self, db: Database, client: TMDBClient, max_workers: int = 6,
                 detail_batch_size: int = 40) -> None:
        self.db = db
        self.client = client
        self.max_workers = max_workers
        self.detail_batch_size = detail_batch_size

    # --- Műfajok -----------------------------------------------------------------
    def sync_genres(self, force: bool = False) -> int:
        with self.db.session() as session:
            repo = GenreRepository(session)
            if repo.count() > 0 and not force:
                return 0
            hu = self.client.genres(self.client.language)
            en = self.client.genres("en-US")
            names_en = {g["id"]: g["name"] for g in en}
            for genre in hu:
                repo.upsert(int(genre["id"]), name_hu=genre.get("name"), name_en=names_en.get(genre["id"]))
            for gid, name in names_en.items():
                repo.upsert(int(gid), name_en=name)
            return len(hu)

    # --- Listák (oldalanként, folytatható) ------------------------------------------
    def import_list(self, source: str, pages: int, progress: Optional[ProgressCallback] = None,
                    should_stop: Optional[Callable[[], bool]] = None,
                    report: Optional[ImportReport] = None) -> ImportReport:
        """``pages`` darab listaoldalt tölt le, onnan folytatva, ahol az előző futás abbahagyta."""
        if source not in LIST_SOURCES:
            raise ValueError(f"Ismeretlen importforrás: {source}")
        report = report or ImportReport()
        with self.db.session() as session:
            job = ImportJobRepository(session).get_or_create(source)
            start_page = job.next_page
            total_pages = job.total_pages
            job.status = "running"
        end_page = start_page + pages - 1
        if total_pages:
            end_page = min(end_page, total_pages)
        end_page = min(end_page, TMDB_MAX_PAGE)

        page = start_page
        while page <= end_page:
            if should_stop and should_stop():
                break
            try:
                data = self.client.movie_list(source, page)
            except TMDBError as exc:
                logger.error("Listaoldal letöltése sikertelen (%s, %s. oldal): %s", source, page, exc)
                report.errors.append(f"{source} {page}. oldal: {exc}")
                with self.db.session() as session:
                    job = ImportJobRepository(session).get_or_create(source)
                    job.status, job.last_error = "error", str(exc)
                break
            items = [parse_list_item(i) for i in data.get("results", []) if not i.get("adult")]
            with self.db.session() as session:
                repo = MovieRepository(session)
                new_count = sum(1 for item in items if repo.upsert_stub(item)[1])
                job = ImportJobRepository(session).get_or_create(source)
                job.total_pages = min(int(data.get("total_pages") or page), TMDB_MAX_PAGE)
                job.next_page = page + 1
                job.imported_count += new_count
                job.status = "running"
                job.last_error = None
                end_page = min(end_page, job.total_pages)
            report.pages_fetched += 1
            report.new_movies += new_count
            if progress:
                progress("lista", page - start_page + 1, end_page - start_page + 1)
            page += 1

        with self.db.session() as session:
            job = ImportJobRepository(session).get_or_create(source)
            if job.status != "error":
                done = job.total_pages is not None and job.next_page > job.total_pages
                job.status = "completed" if done else "paused"
        return report

    # --- Részletes adatok (párhuzamos letöltés, kötegelt mentés) -------------------
    def fetch_details(self, movie_ids: Iterable[int], progress: Optional[ProgressCallback] = None,
                      should_stop: Optional[Callable[[], bool]] = None,
                      report: Optional[ImportReport] = None, stage: str = "részletek") -> ImportReport:
        report = report or ImportReport()
        ids = list(dict.fromkeys(movie_ids))
        total = len(ids)
        done = 0
        for start in range(0, total, self.detail_batch_size):
            if should_stop and should_stop():
                break
            batch = ids[start:start + self.detail_batch_size]
            results: list[dict] = []
            with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
                futures = {pool.submit(self.client.movie_details, mid): mid for mid in batch}
                for future in as_completed(futures):
                    movie_id = futures[future]
                    try:
                        results.append(parse_details(future.result()))
                    except TMDBNotFound:
                        logger.info("A film már nem érhető el a TMDB-n: %s", movie_id)
                        report.failed.append(movie_id)
                    except TMDBError as exc:
                        logger.warning("Részletek letöltése sikertelen (%s): %s", movie_id, exc)
                        report.failed.append(movie_id)
                        report.errors.append(f"{movie_id}: {exc}")
            self._save_details(results)
            report.details_fetched += len(results)
            done += len(batch)
            if progress:
                progress(stage, done, total)
        report.api_requests = self.client.request_count
        return report

    def _save_details(self, results: list[dict]) -> None:
        if not results:
            return
        with self.db.session() as session:
            repo = MovieRepository(session)
            preloaded = repo.preload(  # az identity map gyenge referenciái miatt meg kell tartani
                movie_ids=[d["id"] for d in results],
                keyword_ids=[k for d in results for k, _ in d.get("keywords", [])],
                person_ids=[c["person_id"] for d in results for c in d.get("credits", [])],
                genre_ids=[g for d in results for g, _ in d.get("genres", [])])
            logger.debug("Előbetöltve: %s sor", len(preloaded))
            for data in results:
                if data.get("adult"):
                    continue
                movie = repo.get(data["id"])
                old_hash = movie.embedding_hash if movie else None
                movie = repo.save_details(data)
                session.flush()
                # Ha a szöveg megváltozott, az embeddinget újra kell számolni.
                if old_hash and old_hash != text_hash(build_movie_text(movie)):
                    repo.clear_embedding(movie.id)

    def fetch_missing_details(self, limit: Optional[int] = None, **kwargs) -> ImportReport:
        with self.db.session() as session:
            ids = MovieRepository(session).ids_missing_details(limit)
        return self.fetch_details(ids, **kwargs)

    def refresh_stale(self, older_than_days: int = 30, limit: Optional[int] = None, **kwargs) -> ImportReport:
        cutoff = utcnow() - timedelta(days=older_than_days)
        with self.db.session() as session:
            ids = MovieRepository(session).ids_stale(cutoff, limit)
        return self.fetch_details(ids, stage="frissítés", **kwargs)

    def ensure_details(self, movie_ids: Iterable[int]) -> ImportReport:
        """Csak azokat a filmeket kéri le, amelyeknek még nincs részletes adata."""
        ids = list(movie_ids)
        with self.db.session() as session:
            have = MovieRepository(session).detailed_ids(ids)
        return self.fetch_details([i for i in ids if i not in have])

    def run_import(self, source: str, pages: int, progress: Optional[ProgressCallback] = None,
                   should_stop: Optional[Callable[[], bool]] = None) -> ImportReport:
        """Teljes import: műfajok → listaoldalak → hiányzó részletek."""
        report = ImportReport()
        self.sync_genres()
        self.import_list(source, pages, progress=progress, should_stop=should_stop, report=report)
        self.fetch_missing_details(progress=progress, should_stop=should_stop, report=report)
        report.api_requests = self.client.request_count
        return report

    def search_and_import(self, query: str, detail_limit: int = 10) -> list[int]:
        """TMDB-keresés; a találatokat elmenti, és a legjobbak részleteit letölti."""
        self.sync_genres()
        data = self.client.search_movies(query)
        items = [parse_list_item(i) for i in data.get("results", []) if not i.get("adult")]
        with self.db.session() as session:
            repo = MovieRepository(session)
            for item in items:
                repo.upsert_stub(item)
        ids = [i["id"] for i in items]
        self.ensure_details(ids[:detail_limit])
        return ids

    def job_states(self) -> list[dict]:
        with self.db.session() as session:
            return [
                {"source": j.source, "label": LIST_SOURCES.get(j.source, {}).get("label", j.source),
                 "next_page": j.next_page, "total_pages": j.total_pages, "status": j.status,
                 "imported_count": j.imported_count, "last_error": j.last_error,
                 "updated_at": j.updated_at}
                for j in ImportJobRepository(session).all()
            ]

    def reset_job(self, source: str) -> None:
        with self.db.session() as session:
            ImportJobRepository(session).reset(source)
