"""A könyvek adatbázis-műveletei (a filmes repositoryktól független táblákon)."""
from __future__ import annotations

from typing import Iterable, Optional, Sequence

from sqlalchemy import cast, delete, func, or_, select, update, String
from sqlalchemy.orm import Session

from core.book_genres import classify, clean_subjects
from database.models import Book, BookEntry, BookGenrePreference, BookRating, User, utcnow

STUB_FIELDS = ("original_title", "title_hu", "authors", "first_publish_year", "languages", "has_hungarian",
               "pages", "cover_id", "rating_average", "rating_count", "readers", "edition_count", "first_sentence")
COMMUNITY_FIELDS = ("rating_average", "rating_count", "readers", "edition_count")


def display_title(data: dict, fallback: str = "?") -> str:
    return (data.get("title_hu") or data.get("original_title") or fallback).strip()[:500]


class BookRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # --- Olvasás --------------------------------------------------------------
    def get(self, book_id: int) -> Optional[Book]:
        return self.session.get(Book, book_id)

    def get_many(self, book_ids: Sequence[int]) -> list[Book]:
        """A megadott sorrendben (a hiányzókat kihagyja)."""
        ids = list(book_ids)
        if not ids:
            return []
        found: dict[int, Book] = {}
        for start in range(0, len(ids), 900):
            found.update({b.id: b for b in self.session.scalars(
                select(Book).where(Book.id.in_(ids[start:start + 900])))})
        return [found[i] for i in ids if i in found]

    def existing_ids(self, book_ids: Iterable[int]) -> set[int]:
        ids = list(book_ids)
        if not ids:
            return set()
        return set(self.session.scalars(select(Book.id).where(Book.id.in_(ids))))

    def search(self, query: str = "", genre_ids: Sequence[int] = (), year_from: Optional[int] = None,
               year_to: Optional[int] = None, max_pages: Optional[int] = None, hungarian_only: bool = False,
               author_id: Optional[int] = None, order: str = "readers", limit: int = 60,
               offset: int = 0) -> list[Book]:
        stmt = select(Book)
        if query:
            like = f"%{query.strip()}%"
            stmt = stmt.where(or_(Book.title.ilike(like), Book.original_title.ilike(like),
                                  Book.title_hu.ilike(like), cast(Book.authors, String).ilike(like)))
        if author_id:
            stmt = stmt.where(cast(Book.authors, String).like(f'%"id": {int(author_id)},%')
                              | cast(Book.authors, String).like(f'%"id":{int(author_id)},%'))
        if year_from:
            stmt = stmt.where(Book.first_publish_year >= year_from)
        if year_to:
            stmt = stmt.where(Book.first_publish_year <= year_to)
        if max_pages:
            stmt = stmt.where(or_(Book.pages.is_(None), Book.pages <= max_pages))
        if hungarian_only:
            stmt = stmt.where(Book.has_hungarian.is_(True))
        order_map = {
            "readers": Book.readers.desc().nullslast(),
            "rating": Book.rating_average.desc().nullslast(),
            "year": Book.first_publish_year.desc().nullslast(),
            "title": Book.title.asc(),
        }
        stmt = stmt.order_by(order_map.get(order, order_map["readers"]))
        if not genre_ids:
            return list(self.session.scalars(stmt.limit(limit).offset(offset)))
        # A műfajok JSON-listában vannak: Pythonban szűrünk (a könyvtár pár ezer tételes).
        wanted = set(genre_ids)
        out = [b for b in self.session.scalars(stmt) if wanted & set(b.genres or [])]
        return out[offset:offset + limit]

    def well_known(self, limit: int, exclude: Iterable[int] = (), genre_id: Optional[int] = None) -> list[Book]:
        """Ismert könyvek (sok olvasó; a magyarul is megjelentek előnyben) – az ismerkedéshez."""
        exclude = set(exclude)
        stmt = (select(Book).where(Book.readers.isnot(None), Book.embedding.isnot(None))
                .order_by(Book.readers.desc()).limit(limit * 10 + len(exclude)))
        pool = [b for b in self.session.scalars(stmt)
                if b.id not in exclude and (genre_id is None or genre_id in (b.genres or []))]
        pool.sort(key=lambda b: -(b.readers or 0) * (1.0 if b.has_hungarian else 0.4))
        return pool[:limit]

    def ids_missing_details(self, limit: Optional[int] = None) -> list[int]:
        stmt = select(Book.id).where(Book.details_fetched.is_(False)).order_by(Book.readers.desc().nullslast())
        if limit:
            stmt = stmt.limit(limit)
        return list(self.session.scalars(stmt))

    def needing_embedding(self, model_name: str, limit: int) -> list[Book]:
        return list(self.session.scalars(
            select(Book).where(or_(Book.embedding.is_(None), Book.embedding_model != model_name))
            .order_by(Book.readers.desc().nullslast()).limit(limit)))

    def count_needing_embedding(self, model_name: str) -> int:
        return self.session.scalar(select(func.count(Book.id)).where(
            or_(Book.embedding.is_(None), Book.embedding_model != model_name))) or 0

    def embedding_signature(self, model_name: str) -> tuple[int, str]:
        row = self.session.execute(
            select(func.count(Book.id), func.max(Book.embedding_updated_at))
            .where(Book.embedding.isnot(None), Book.embedding_model == model_name)).one()
        return int(row[0] or 0), str(row[1])

    def counts(self) -> dict[str, int]:
        total = self.session.scalar(select(func.count(Book.id))) or 0
        detailed = self.session.scalar(select(func.count(Book.id)).where(Book.details_fetched.is_(True))) or 0
        embedded = self.session.scalar(select(func.count(Book.id)).where(Book.embedding.isnot(None))) or 0
        hungarian = self.session.scalar(select(func.count(Book.id)).where(Book.has_hungarian.is_(True))) or 0
        return {"total": total, "detailed": detailed, "embedded": embedded, "hungarian": hungarian}

    def catalog_rows(self, model_name: str):
        return self.session.execute(
            select(Book.id, Book.title, Book.first_publish_year, Book.rating_average, Book.rating_count,
                   Book.readers, Book.pages, Book.genres, Book.subjects, Book.authors, Book.embedding)
            .where(Book.embedding.isnot(None), Book.embedding_model == model_name)).all()

    # --- Írás -----------------------------------------------------------------
    def upsert_stub(self, data: dict) -> tuple[Book, bool]:
        """Keresési/listás alapadatok mentése. Visszatér: (könyv, új-e)."""
        book = self.session.get(Book, data["id"])
        created = book is None
        if created:
            book = Book(id=data["id"], title=display_title(data), subjects=[], genres=[], authors=[], languages=[])
            self.session.add(book)
        for field in STUB_FIELDS:
            value = data.get(field)
            if value is None or value == [] or value == "":
                continue
            if created or field in COMMUNITY_FIELDS or not getattr(book, field):
                setattr(book, field, value)
        if data.get("title_hu") or created:
            book.title = display_title({"title_hu": book.title_hu, "original_title": book.original_title}, book.title)
        raw = data.get("subjects_raw")
        if raw:
            merged = clean_subjects(list(raw) + list(book.subjects or []))
            if created or not book.details_fetched or len(merged) > len(book.subjects or []):
                book.subjects = merged
                book.genres = classify(raw + list(book.subjects or []), book.languages)
        return book, created

    def save_details(self, book_id: int, details: dict) -> Optional[Book]:
        book = self.session.get(Book, book_id)
        if book is None:
            return None
        if details.get("description"):
            book.description = details["description"]
        raw = details.get("subjects_raw") or []
        if raw:
            book.subjects = clean_subjects(list(raw) + list(book.subjects or []))
            book.genres = classify(list(raw) + list(book.subjects or []), book.languages)
        book.details_fetched = True
        book.details_fetched_at = utcnow()
        return book

    def mark_details_fetched(self, book_id: int) -> None:
        self.session.execute(update(Book).where(Book.id == book_id).values(
            details_fetched=True, details_fetched_at=utcnow()))

    def set_embedding(self, book_id: int, vector: bytes, model_name: str, text_hash: str) -> None:
        self.session.execute(update(Book).where(Book.id == book_id).values(
            embedding=vector, embedding_model=model_name, embedding_hash=text_hash,
            embedding_updated_at=utcnow()))


class BookRatingRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: int, book_id: int) -> Optional[BookRating]:
        return self.session.scalar(select(BookRating).where(BookRating.user_id == user_id,
                                                            BookRating.book_id == book_id))

    def upsert(self, user_id: int, book_id: int, score: float, aspects: dict | None, review: str | None,
               source: str = "manual") -> BookRating:
        rating = self.get(user_id, book_id)
        if rating is None:
            rating = BookRating(user_id=user_id, book_id=book_id, source=source, created_at=utcnow())
            self.session.add(rating)
        rating.score = float(score)
        rating.aspects = dict(aspects or {})
        rating.review = review or None
        rating.updated_at = utcnow()
        self.session.flush()
        return rating

    def delete(self, user_id: int, book_id: int) -> bool:
        result = self.session.execute(delete(BookRating).where(BookRating.user_id == user_id,
                                                               BookRating.book_id == book_id))
        return bool(result.rowcount)

    def for_user(self, user_id: int) -> list[BookRating]:
        return list(self.session.scalars(select(BookRating).where(BookRating.user_id == user_id)
                                         .order_by(BookRating.created_at)))

    def book_ids(self, user_id: int) -> set[int]:
        return set(self.session.scalars(select(BookRating.book_id).where(BookRating.user_id == user_id)))

    def all_with_user_names(self) -> list[tuple[BookRating, str]]:
        rows = self.session.execute(select(BookRating, User.name).join(User, User.id == BookRating.user_id)
                                    .order_by(BookRating.updated_at.desc()))
        return [(r, name) for r, name in rows]

    def signature(self, user_id: int) -> tuple[int, str]:
        row = self.session.execute(select(func.count(BookRating.id), func.max(BookRating.updated_at))
                                   .where(BookRating.user_id == user_id)).one()
        return int(row[0] or 0), str(row[1])


class BookListRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def _entry(self, user_id: int, book_id: int, list_type: str) -> Optional[BookEntry]:
        return self.session.scalar(select(BookEntry).where(
            BookEntry.user_id == user_id, BookEntry.book_id == book_id, BookEntry.list_type == list_type))

    def add(self, user_id: int, book_id: int, list_type: str) -> bool:
        if self._entry(user_id, book_id, list_type) is not None:
            return False
        self.session.add(BookEntry(user_id=user_id, book_id=book_id, list_type=list_type))
        self.session.flush()
        return True

    def remove(self, user_id: int, book_id: int, list_type: str) -> bool:
        result = self.session.execute(delete(BookEntry).where(
            BookEntry.user_id == user_id, BookEntry.book_id == book_id, BookEntry.list_type == list_type))
        return bool(result.rowcount)

    def book_ids(self, user_id: int, list_type: str) -> set[int]:
        return set(self.session.scalars(select(BookEntry.book_id).where(
            BookEntry.user_id == user_id, BookEntry.list_type == list_type)))

    def entries(self, user_id: int, list_type: str) -> list[BookEntry]:
        return list(self.session.scalars(select(BookEntry).where(
            BookEntry.user_id == user_id, BookEntry.list_type == list_type)
            .order_by(BookEntry.updated_at.desc())))

    def statuses(self, user_id: int, book_id: int) -> set[str]:
        return set(self.session.scalars(select(BookEntry.list_type).where(
            BookEntry.user_id == user_id, BookEntry.book_id == book_id)))

    def all_for_user(self, user_id: int) -> list[BookEntry]:
        return list(self.session.scalars(select(BookEntry).where(BookEntry.user_id == user_id)))

    def set_page(self, user_id: int, book_id: int, page: Optional[int]) -> None:
        entry = self._entry(user_id, book_id, "reading")
        if entry is None:
            entry = BookEntry(user_id=user_id, book_id=book_id, list_type="reading")
            self.session.add(entry)
        entry.current_page = page
        entry.updated_at = utcnow()
        self.session.flush()

    def reading_pages(self, user_id: int) -> dict[int, Optional[int]]:
        return dict(self.session.execute(select(BookEntry.book_id, BookEntry.current_page).where(
            BookEntry.user_id == user_id, BookEntry.list_type == "reading")).all())

    def signature(self, user_id: int) -> tuple[int, str]:
        row = self.session.execute(select(func.count(BookEntry.id), func.max(BookEntry.updated_at))
                                   .where(BookEntry.user_id == user_id)).one()
        return int(row[0] or 0), str(row[1])


class BookGenrePreferenceRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def for_user(self, user_id: int) -> dict[int, int]:
        rows = self.session.scalars(select(BookGenrePreference).where(BookGenrePreference.user_id == user_id))
        return {r.genre_id: r.preference for r in rows}

    def replace(self, user_id: int, liked: Iterable[int], disliked: Iterable[int]) -> None:
        self.session.execute(delete(BookGenrePreference).where(BookGenrePreference.user_id == user_id))
        disliked = set(disliked)
        for g in set(liked) - disliked:
            self.session.add(BookGenrePreference(user_id=user_id, genre_id=g, preference=1))
        for g in disliked:
            self.session.add(BookGenrePreference(user_id=user_id, genre_id=g, preference=-1))
