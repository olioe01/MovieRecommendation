"""Könyvek: katalógus (Open Library-import, keresés), embeddingek és a felhasználói
könyves adatok (értékelések, listák, olvasási haladás, műfaji preferenciák).

A könyvek teljesen függetlenek a filmektől és sorozatoktól: saját táblák, saját
ízlésprofil, saját ajánlás.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

from ai.books import build_book_text
from ai.embeddings import text_hash, vector_to_bytes
from core.book_genres import BOOK_GENRES
from core.constants import BOOK_ASPECT_KEYS, MAX_SCORE, MIN_SCORE, BookList
from database.book_repositories import (
    BookGenrePreferenceRepository,
    BookListRepository,
    BookRatingRepository,
    BookRepository,
)
from database.connection import Database
from database.models import Book, BookEntry, BookRating, ImportJob
from database.repositories import ImportJobRepository
from services.openlibrary import (
    OpenLibraryClient,
    OpenLibraryError,
    OpenLibraryNotFound,
    parse_search_doc,
    parse_work,
)

logger = logging.getLogger(__name__)

# Importforrások: (felirat, Open Library-lekérdezés). Mindegyik népszerűség (olvasónapló) szerint rendezve.
BOOK_SOURCES: dict[str, tuple[str, str]] = {
    "book:popular": ("Legnépszerűbb regények", "subject:fiction"),
    "book:hungarian_editions": ("Magyarul is megjelent népszerű könyvek", "language:hun"),
    "book:hungarian_literature": ("Magyar irodalom", 'subject:"hungarian fiction" OR subject:"hungarian literature"'),
    "book:classics": ("Klasszikusok", 'subject:classics OR subject:"classic literature"'),
    "book:fantasy": ("Fantasy", "subject:fantasy"),
    "book:science_fiction": ("Sci-fi", 'subject:"science fiction"'),
    "book:mystery": ("Krimi, rejtély", "subject:mystery OR subject:detective"),
    "book:thriller": ("Thriller", "subject:thriller OR subject:suspense"),
    "book:romance": ("Romantikus", "subject:romance"),
    "book:horror": ("Horror", "subject:horror"),
    "book:historical": ("Történelmi regény", 'subject:"historical fiction"'),
    "book:young_adult": ("Ifjúsági", 'subject:"young adult fiction"'),
    "book:dystopia": ("Disztópia", "subject:dystopias OR subject:dystopian"),
    "book:biography": ("Életrajz, memoár", "subject:biography OR subject:autobiography"),
    "book:psychology": ("Pszichológia", "subject:psychology"),
    "book:philosophy": ("Filozófia", "subject:philosophy"),
    "book:self_help": ("Önfejlesztés", 'subject:"self-help"'),
    "book:science": ("Tudomány, ismeretterjesztő", 'subject:"popular works" OR subject:science'),
    "book:history": ("Történelem", "subject:history -subject:fiction"),
}
STARTER_SOURCES = ["book:popular", "book:hungarian_editions", "book:hungarian_literature", "book:classics",
                   "book:fantasy", "book:science_fiction", "book:mystery", "book:thriller", "book:romance",
                   "book:historical", "book:young_adult", "book:dystopia", "book:biography", "book:psychology",
                   "book:philosophy", "book:self_help", "book:science", "book:horror"]
PAGE_SIZE = 100

Progress = Optional[Callable[[str, int, int], None]]


class BookError(ValueError):
    pass


@dataclass
class BookImportReport:
    pages: int = 0
    new_books: int = 0
    updated_books: int = 0
    embedded: int = 0
    errors: list[str] = field(default_factory=list)


class BookService:
    def __init__(self, db: Database, client: Optional[OpenLibraryClient], encoder, model_name: str,
                 on_change: Optional[Callable[[int], None]] = None, batch_size: int = 64) -> None:
        self.db = db
        self.client = client
        self.encoder = encoder
        self.model_name = model_name
        self.on_change = on_change
        self.batch_size = batch_size
        self._details_lock = threading.Lock()
        self._details_thread: Optional[threading.Thread] = None
        self.background_details = True   # tesztekben False: a leírások azonnal, szinkron töltődnek le

    @property
    def online(self) -> bool:
        return self.client is not None

    def _changed(self, user_id: int) -> None:
        if self.on_change:
            self.on_change(user_id)

    # --- Katalógus ------------------------------------------------------------------
    def get_book(self, book_id: int, fetch_details: bool = False) -> Optional[Book]:
        with self.db.session() as session:
            book = BookRepository(session).get(book_id)
        if book is not None and fetch_details and not book.details_fetched and self.client:
            self.fetch_details([book_id])
            self.generate_missing_embeddings()
            with self.db.session() as session:
                book = BookRepository(session).get(book_id)
        return book

    def get_books(self, book_ids: Sequence[int]) -> list[Book]:
        with self.db.session() as session:
            return BookRepository(session).get_many(list(book_ids))

    def search(self, query: str = "", genre_ids: Sequence[int] = (), year_from: Optional[int] = None,
               year_to: Optional[int] = None, max_pages: Optional[int] = None, hungarian_only: bool = False,
               author_id: Optional[int] = None, order: str = "readers", limit: int = 60) -> list[Book]:
        with self.db.session() as session:
            return BookRepository(session).search(query, genre_ids, year_from, year_to, max_pages, hungarian_only,
                                                  author_id, order, limit)

    def counts(self) -> dict[str, int]:
        with self.db.session() as session:
            return BookRepository(session).counts()

    def genre_map(self) -> dict[int, str]:
        return {g.id: g.name for g in BOOK_GENRES}

    def onboarding_candidates(self, count: int, exclude: Sequence[int] = (),
                              genre_ids: Sequence[int] = ()) -> list[Book]:
        """Ismert könyvek az ismerkedéshez: a kiválasztott (vagy minden) műfajból felváltva."""
        exclude = set(exclude)
        with self.db.session() as session:
            repo = BookRepository(session)
            genres = list(genre_ids) or [g.id for g in BOOK_GENRES]
            per_genre = {g: repo.well_known(count, exclude, g) for g in genres}
            chosen: list[Book] = []
            seen = set(exclude)
            depth = 0
            while len(chosen) < count and depth < count:
                progressed = False
                for g in genres:
                    books = per_genre[g]
                    if depth < len(books) and books[depth].id not in seen:
                        chosen.append(books[depth])
                        seen.add(books[depth].id)
                        progressed = True
                        if len(chosen) >= count:
                            break
                depth += 1
                if not progressed and depth > 3:
                    break
            if len(chosen) < count and not genre_ids:
                for book in repo.well_known(count * 2, seen):
                    chosen.append(book)
                    if len(chosen) >= count:
                        break
            return chosen

    # --- Import (Open Library) -----------------------------------------------------
    def _require_client(self) -> OpenLibraryClient:
        if self.client is None:
            raise BookError("Az Open Library nem érhető el.")
        return self.client

    def _save_docs(self, docs: list[dict], report: BookImportReport) -> list[int]:
        parsed = [d for d in (parse_search_doc(doc) for doc in docs) if d]
        ids = []
        with self.db.session() as session:
            repo = BookRepository(session)
            existing = repo.existing_ids(d["id"] for d in parsed)
            for data in parsed:
                repo.upsert_stub(data)
                ids.append(data["id"])
                if data["id"] in existing:
                    report.updated_books += 1
                else:
                    report.new_books += 1
        return ids

    def job_states(self) -> list[dict]:
        with self.db.session() as session:
            jobs = [j for j in ImportJobRepository(session).all() if j.source.startswith("book:")]
            return [{"source": j.source, "label": BOOK_SOURCES.get(j.source, (j.source,))[0], "status": j.status,
                     "next_page": j.next_page, "total_pages": j.total_pages, "imported_count": j.imported_count,
                     "updated_at": j.updated_at} for j in jobs]

    def run_import(self, source: str, pages: int = 1, progress: Progress = None,
                   embed: bool = True) -> BookImportReport:
        """Folytatható import egy forrásból (oldalanként 100 könyv, népszerűség szerint)."""
        client = self._require_client()
        if source not in BOOK_SOURCES:
            raise BookError(f"Ismeretlen forrás: {source}")
        label, query = BOOK_SOURCES[source]
        report = BookImportReport()
        with self.db.session() as session:
            job = ImportJobRepository(session).get_or_create(source)
            start = job.next_page
        for step, page in enumerate(range(start, start + pages)):
            if progress:
                progress(f"{label} – letöltés", step, pages)
            try:
                data = client.search(query, page=page, limit=PAGE_SIZE, sort="readinglog")
            except OpenLibraryError as exc:
                report.errors.append(f"{label}, {page}. oldal: {exc}")
                self._update_job(source, page, None, "error", str(exc), 0)
                break
            docs = data.get("docs") or []
            before = report.new_books
            self._save_docs(docs, report)
            report.pages += 1
            total = (int(data.get("numFound") or 0) + PAGE_SIZE - 1) // PAGE_SIZE
            done = not docs or page >= total
            self._update_job(source, page + 1, total, "done" if done else "idle", None, report.new_books - before)
            if done:
                break
        if embed:
            report.embedded = self.generate_missing_embeddings(
                progress=(lambda d, t: progress("Ajánlásra előkészítés", d, t)) if progress else None)
        self.fetch_details_in_background()
        return report

    def _update_job(self, source: str, next_page: int, total: Optional[int], status: str,
                    error: Optional[str], new_count: int) -> None:
        with self.db.session() as session:
            job: ImportJob = ImportJobRepository(session).get_or_create(source)
            if status != "error":
                job.next_page = next_page
            if total is not None:
                job.total_pages = total
            job.status = status
            job.last_error = error
            job.imported_count = (job.imported_count or 0) + new_count

    def reset_job(self, source: str) -> None:
        with self.db.session() as session:
            ImportJobRepository(session).reset(source)

    def import_starter_pack(self, progress: Progress = None) -> BookImportReport:
        """Első indítás: minden műfajból a 100 legismertebb könyv (kb. 1–1,5 ezer könyv, pár perc)."""
        total = BookImportReport()
        for i, source in enumerate(STARTER_SOURCES):
            if progress:
                progress(f"{BOOK_SOURCES[source][0]} – letöltés", i, len(STARTER_SOURCES))
            report = self.run_import(source, pages=1, embed=False)
            total.pages += report.pages
            total.new_books += report.new_books
            total.updated_books += report.updated_books
            total.errors += report.errors
        total.embedded = self.generate_missing_embeddings(
            progress=(lambda d, t: progress("Ajánlásra előkészítés", d, t)) if progress else None)
        self.fetch_details_in_background()
        return total

    def search_online(self, query: str, limit: int = 30) -> list[Book]:
        """Keresés az Open Libraryben; a találatok bekerülnek a helyi könyvtárba."""
        client = self._require_client()
        query = (query or "").strip()
        if not query:
            return []
        report = BookImportReport()
        data = client.search(query, limit=limit)
        ids = self._save_docs(data.get("docs") or [], report)
        if not ids and " " not in query:
            data = client.search(f"title:({query})", limit=limit)
            ids = self._save_docs(data.get("docs") or [], report)
        self.generate_missing_embeddings()
        self.fetch_details_in_background()
        return self.get_books(ids)

    # --- Adatlapok (leírás, bővebb témák) -----------------------------------------
    def fetch_details(self, book_ids: Sequence[int], workers: int = 3,
                      progress: Optional[Callable[[int, int], None]] = None) -> int:
        client = self._require_client()
        ids = list(book_ids)
        done = 0

        def fetch(book_id: int):
            try:
                return book_id, parse_work(client.work(book_id))
            except OpenLibraryNotFound:
                return book_id, {}
            except OpenLibraryError as exc:
                logger.info("Könyv-adatlap nem tölthető le (%s): %s", book_id, exc)
                return book_id, None

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for book_id, details in pool.map(fetch, ids):
                if details is not None:
                    with self.db.session() as session:
                        BookRepository(session).save_details(book_id, details)
                    done += 1
                if progress:
                    progress(done, len(ids))
        return done

    def fetch_missing_details(self, limit: Optional[int] = None,
                              progress: Optional[Callable[[int, int], None]] = None) -> int:
        with self.db.session() as session:
            ids = BookRepository(session).ids_missing_details(limit)
        if not ids:
            return 0
        fetched = 0
        for start in range(0, len(ids), 50):  # kötegenként, hogy közben is frissüljenek a vektorok
            fetched += self.fetch_details(ids[start:start + 50],
                                          progress=(lambda d, t, s=start: progress(s + d, len(ids)))
                                          if progress else None)
            self.generate_missing_embeddings()
        return fetched

    def fetch_details_in_background(self) -> None:
        """A leírások letöltése a háttérben (az ajánlás addig is működik a címek, szerzők és témák alapján)."""
        if self.client is None:
            return
        if not self.background_details:
            self.fetch_missing_details()
            return
        with self._details_lock:
            if self._details_thread is not None and self._details_thread.is_alive():
                return

            def run() -> None:
                try:
                    self.fetch_missing_details()
                except Exception:  # noqa: BLE001
                    logger.warning("A könyvek adatlapjainak letöltése megszakadt.", exc_info=True)

            self._details_thread = threading.Thread(target=run, name="book-details", daemon=True)
            self._details_thread.start()

    # --- Embeddingek -----------------------------------------------------------------
    def pending_embeddings(self) -> int:
        with self.db.session() as session:
            return BookRepository(session).count_needing_embedding(self.model_name)

    def generate_missing_embeddings(self, progress: Optional[Callable[[int, int], None]] = None) -> int:
        """Vektor minden olyan könyvhöz, amelynek nincs, vagy megváltozott a szövege."""
        done = 0
        total = self.pending_embeddings()
        while True:
            with self.db.session() as session:
                repo = BookRepository(session)
                books = repo.needing_embedding(self.model_name, self.batch_size * 4)
                if not books:
                    break
                texts = [build_book_text(b) for b in books]
                vectors = self.encoder.encode(texts)
                for book, text, vector in zip(books, texts, vectors):
                    repo.set_embedding(book.id, vector_to_bytes(vector), self.model_name, text_hash(text))
            done += len(books)
            if progress:
                progress(done, max(total, done))
        self._refresh_changed_texts()
        return done

    def _refresh_changed_texts(self) -> None:
        """Ha egy könyv szövege megváltozott (pl. megjött a leírása), az embeddingje újraszámolódik."""
        with self.db.session() as session:
            repo = BookRepository(session)
            stale = [b for b in session.query(Book).filter(Book.embedding.isnot(None),
                                                           Book.details_fetched.is_(True))
                     if b.embedding_hash != text_hash(build_book_text(b))]
            if not stale:
                return
            for start in range(0, len(stale), self.batch_size * 4):
                chunk = stale[start:start + self.batch_size * 4]
                texts = [build_book_text(b) for b in chunk]
                for book, text, vector in zip(chunk, texts, self.encoder.encode(texts)):
                    repo.set_embedding(book.id, vector_to_bytes(vector), self.model_name, text_hash(text))

    # --- Felhasználói könyves adatok ------------------------------------------------
    def rate(self, user_id: int, book_id: int, score: float, aspects: Optional[dict] = None,
             review: Optional[str] = None, source: str = "manual") -> BookRating:
        try:
            score = float(score)
        except (TypeError, ValueError):
            raise BookError("Az értékelés 1 és 10 közötti szám.") from None
        if not MIN_SCORE <= score <= MAX_SCORE:
            raise BookError("Az értékelés 1 és 10 közötti szám.")
        clean = {}
        for key, value in (aspects or {}).items():
            if value is None or value == "":
                continue
            if key not in BOOK_ASPECT_KEYS:
                raise BookError(f"Ismeretlen értékelési szempont: {key}")
            value = int(round(float(value)))
            if not MIN_SCORE <= value <= MAX_SCORE:
                raise BookError(f"{key}: 1 és 10 közötti érték kell.")
            clean[key] = value
        review = (review or "").strip()[:2000] or None
        with self.db.session() as session:
            if BookRepository(session).get(book_id) is None:
                raise BookError("A könyv nem található.")
            rating = BookRatingRepository(session).upsert(user_id, book_id, score, clean, review, source)
            lists = BookListRepository(session)
            lists.add(user_id, book_id, BookList.READ.value)
            for gone in (BookList.TO_READ, BookList.NOT_READ, BookList.READING, BookList.DNF, BookList.DISMISSED):
                lists.remove(user_id, book_id, gone.value)
        self._changed(user_id)
        return rating

    def delete_rating(self, user_id: int, book_id: int) -> bool:
        with self.db.session() as session:
            deleted = BookRatingRepository(session).delete(user_id, book_id)
        if deleted:
            self._changed(user_id)
        return deleted

    def get_rating(self, user_id: int, book_id: int) -> Optional[BookRating]:
        with self.db.session() as session:
            return BookRatingRepository(session).get(user_id, book_id)

    def user_ratings(self, user_id: int) -> list[BookRating]:
        with self.db.session() as session:
            return BookRatingRepository(session).for_user(user_id)

    def add_to_list(self, user_id: int, book_id: int, list_type: BookList) -> bool:
        list_type = BookList(list_type)
        with self.db.session() as session:
            if BookRepository(session).get(book_id) is None:
                raise BookError("Ismeretlen könyv.")
            lists = BookListRepository(session)
            added = lists.add(user_id, book_id, list_type.value)
            # Egymást kizáró állapotok
            exclusive = {
                BookList.READ: (BookList.TO_READ, BookList.READING, BookList.NOT_READ, BookList.DNF,
                                BookList.DISMISSED),
                BookList.READING: (BookList.TO_READ, BookList.NOT_READ, BookList.DNF, BookList.DISMISSED),
                BookList.DNF: (BookList.READING, BookList.TO_READ, BookList.INTERESTED),
                BookList.TO_READ: (BookList.DISMISSED, BookList.NOT_READ),
                BookList.INTERESTED: (BookList.DISMISSED, BookList.NOT_READ),
                BookList.DISMISSED: (BookList.INTERESTED, BookList.TO_READ, BookList.NOT_READ),
                BookList.FAVORITE: (BookList.TO_READ, BookList.DISMISSED, BookList.NOT_READ),
                BookList.NOT_READ: (),
            }[list_type]
            for other in exclusive:
                lists.remove(user_id, book_id, other.value)
            if list_type == BookList.FAVORITE:
                lists.add(user_id, book_id, BookList.READ.value)
                lists.remove(user_id, book_id, BookList.READING.value)
        self._changed(user_id)
        return added

    def remove_from_list(self, user_id: int, book_id: int, list_type: BookList) -> bool:
        with self.db.session() as session:
            removed = BookListRepository(session).remove(user_id, book_id, BookList(list_type).value)
        self._changed(user_id)
        return removed

    def toggle(self, user_id: int, book_id: int, list_type: BookList) -> bool:
        if BookList(list_type).value in self.statuses(user_id, book_id):
            self.remove_from_list(user_id, book_id, list_type)
            return False
        self.add_to_list(user_id, book_id, list_type)
        return True

    def statuses(self, user_id: int, book_id: int) -> set[str]:
        with self.db.session() as session:
            out = BookListRepository(session).statuses(user_id, book_id)
            if BookRatingRepository(session).get(user_id, book_id):
                out.add("rated")
            return out

    def all_statuses(self, user_id: int) -> dict[int, set[str]]:
        with self.db.session() as session:
            out: dict[int, set[str]] = {}
            for entry in BookListRepository(session).all_for_user(user_id):
                out.setdefault(entry.book_id, set()).add(entry.list_type)
            for book_id in BookRatingRepository(session).book_ids(user_id):
                out.setdefault(book_id, set()).add("rated")
            return out

    def list_ids(self, user_id: int, list_type: BookList) -> set[int]:
        with self.db.session() as session:
            return BookListRepository(session).book_ids(user_id, BookList(list_type).value)

    def list_entries(self, user_id: int, list_type: BookList) -> list[BookEntry]:
        with self.db.session() as session:
            return BookListRepository(session).entries(user_id, BookList(list_type).value)

    def list_books(self, user_id: int, list_type: BookList) -> list[Book]:
        return [e.book for e in self.list_entries(user_id, list_type)]

    def seen_ids(self, user_id: int) -> set[int]:
        """Elolvasott, értékelt vagy épp olvasott könyvek."""
        with self.db.session() as session:
            lists = BookListRepository(session)
            return (BookRatingRepository(session).book_ids(user_id) | lists.book_ids(user_id, BookList.READ.value)
                    | lists.book_ids(user_id, BookList.READING.value))

    def start_reading(self, user_id: int, book_id: int, page: Optional[int] = None) -> None:
        with self.db.session() as session:
            if BookRepository(session).get(book_id) is None:
                raise BookError("Ismeretlen könyv.")
            lists = BookListRepository(session)
            lists.set_page(user_id, book_id, page)
            for gone in (BookList.TO_READ, BookList.NOT_READ, BookList.DNF, BookList.DISMISSED):
                lists.remove(user_id, book_id, gone.value)
        self._changed(user_id)

    def set_page(self, user_id: int, book_id: int, page: Optional[int]) -> None:
        if page is not None and page < 0:
            raise BookError("Az oldalszám nem lehet negatív.")
        with self.db.session() as session:
            BookListRepository(session).set_page(user_id, book_id, page)
        self._changed(user_id)

    def reading_progress(self, user_id: int) -> dict[int, float]:
        """Most olvasott könyvek: hol tart (0–1); ismeretlen oldalszámnál 0,3."""
        with self.db.session() as session:
            pages = BookListRepository(session).reading_pages(user_id)
            books = {b.id: b for b in BookRepository(session).get_many(list(pages))}
        out = {}
        for book_id, page in pages.items():
            total = books[book_id].pages if book_id in books else None
            out[book_id] = min(1.0, page / total) if page and total else 0.3
        return out

    def genre_preferences(self, user_id: int) -> dict[int, int]:
        with self.db.session() as session:
            return BookGenrePreferenceRepository(session).for_user(user_id)

    def set_genre_preferences(self, user_id: int, liked: Sequence[int], disliked: Sequence[int]) -> None:
        if set(liked) & set(disliked):
            raise BookError("Egy műfaj nem lehet egyszerre kedvelt és nem kedvelt.")
        with self.db.session() as session:
            BookGenrePreferenceRepository(session).replace(user_id, liked, disliked)
        self._changed(user_id)

    def user_signature(self, user_id: int) -> tuple:
        with self.db.session() as session:
            return (BookRatingRepository(session).signature(user_id), BookListRepository(session).signature(user_id),
                    tuple(sorted(BookGenrePreferenceRepository(session).for_user(user_id).items())))

    def overview(self, user_id: int) -> dict:
        ratings = self.user_ratings(user_id)
        scores = [r.score for r in ratings]
        with self.db.session() as session:
            lists = BookListRepository(session)

            def n(t: BookList) -> int:
                return len(lists.book_ids(user_id, t.value))

            read = lists.book_ids(user_id, BookList.READ.value) | {r.book_id for r in ratings}
            return {"read": len(read), "rated": len(ratings), "reading": n(BookList.READING),
                    "to_read": n(BookList.TO_READ), "interested": n(BookList.INTERESTED),
                    "favorites": n(BookList.FAVORITE), "dnf": n(BookList.DNF), "dismissed": n(BookList.DISMISSED),
                    "mean": sum(scores) / len(scores) if scores else None,
                    "detailed": sum(1 for r in ratings if r.aspects)}
