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
from database.repositories import EpisodeRepository, GenreRepository, ImportJobRepository, MovieRepository
from services.tmdb_service import (
    LIST_SOURCES,
    TMDB_MAX_PAGE,
    TV_ONLY_GENRES,
    TMDBClient,
    TMDBError,
    TMDBNotFound,
    parse_details,
    parse_list_item,
    parse_season,
    parse_tv_details,
    source_media,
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
    def sync_genres(self, force: bool = False, media: str = "movie") -> int:
        """Filmes műfajok; ``media="tv"`` esetén a csak sorozatoknál létező műfajok is."""
        with self.db.session() as session:
            repo = GenreRepository(session)
            synced = 0
            if repo.count() == 0 or force:
                synced += self._store_genres(repo, "movie")
            if media == "tv" and (force or len(repo.by_ids(TV_ONLY_GENRES)) < len(TV_ONLY_GENRES)):
                synced += self._store_genres(repo, "tv", only=TV_ONLY_GENRES)
            return synced

    def _store_genres(self, repo: GenreRepository, media: str, only: Optional[set[int]] = None) -> int:
        extra = {} if media == "movie" else {"media": media}
        hu = self.client.genres(self.client.language, **extra)
        en = self.client.genres("en-US", **extra)
        names_en = {int(g["id"]): g["name"] for g in en}
        stored = 0
        for genre in hu:
            gid = int(genre["id"])
            if only is None or gid in only:
                repo.upsert(gid, name_hu=genre.get("name"), name_en=names_en.get(gid))
                stored += 1
        for gid, name in names_en.items():
            if only is None or gid in only:
                repo.upsert(gid, name_en=name)
        return stored

    def _details(self, movie_id: int) -> dict:
        """Film vagy sorozat (negatív azonosító) részletes adatai, normalizálva."""
        if movie_id < 0:
            return parse_tv_details(self.client.tv_details(-movie_id))
        return parse_details(self.client.movie_details(movie_id))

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
            media = source_media(source)
            items = [parse_list_item(i, media) for i in data.get("results", []) if not i.get("adult")]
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
                futures = {pool.submit(self._details, mid): mid for mid in batch}
                for future in as_completed(futures):
                    movie_id = futures[future]
                    try:
                        results.append(future.result())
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
        self.sync_genres(media=source_media(source))
        self.import_list(source, pages, progress=progress, should_stop=should_stop, report=report)
        self.fetch_missing_details(progress=progress, should_stop=should_stop, report=report)
        report.api_requests = self.client.request_count
        return report

    def search_and_import(self, query: str, detail_limit: int = 10, media: str = "movie") -> list[int]:
        """TMDB-keresés (``media``: "movie" | "tv" | "all"); a találatokat elmenti, és a
        legjobbak részleteit letölti."""
        items: list[dict] = []
        if media in ("movie", "all"):
            self.sync_genres()
            data = self.client.search_movies(query)
            items += [parse_list_item(i) for i in data.get("results", []) if not i.get("adult")]
        if media in ("tv", "all"):
            self.sync_genres(media="tv")
            data = self.client.search_tv(query)
            items += [parse_list_item(i, "tv") for i in data.get("results", []) if not i.get("adult")]
        items.sort(key=lambda i: -(i.get("popularity") or 0))
        with self.db.session() as session:
            repo = MovieRepository(session)
            for item in items:
                repo.upsert_stub(item)
        ids = [i["id"] for i in items]
        self.ensure_details(ids[:detail_limit])
        return ids

    # --- Sorozatrészek (igény szerint) -------------------------------------------------
    def ensure_episodes(self, series_id: int, max_age_hours: float = 24.0, force: bool = False) -> int:
        """Letölti a sorozat összes évadának részeit (rész-értékelésekkel), ha még nincsenek meg,
        vagy egy még futó sorozatnál elavultak. Visszatér: a mentett részek száma (0 = nem kellett)."""
        if series_id >= 0:
            return 0
        with self.db.session() as session:
            movie = MovieRepository(session).get(series_id)
            if movie is None:
                return 0
            fetched_at = movie.episodes_fetched_at
            ended = (movie.series_status or "") in ("Ended", "Canceled")
        if not force and fetched_at is not None and (ended or utcnow() - fetched_at < timedelta(hours=max_age_hours)):
            return 0
        details = parse_tv_details(self.client.tv_details(-series_id))
        self._save_details([details])
        seasons: dict[int, list[dict]] = {}
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            futures = {pool.submit(self.client.tv_season, -series_id, n): n for n in details["season_numbers"]}
            for future in as_completed(futures):
                try:
                    seasons[futures[future]] = parse_season(future.result())
                except TMDBNotFound:
                    seasons[futures[future]] = []
        total = 0
        with self.db.session() as session:
            repo = EpisodeRepository(session)
            for number, episodes in seasons.items():
                total += repo.replace_season(series_id, number, episodes)
            movie = MovieRepository(session).get(series_id)
            if movie is not None:
                movie.episodes_fetched_at = utcnow()
        return total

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
