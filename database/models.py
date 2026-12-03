"""SQLAlchemy ORM-modellek."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import numpy as np
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/"


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


movie_genres = Table(
    "movie_genres",
    Base.metadata,
    Column("movie_id", ForeignKey("movies.id", ondelete="CASCADE"), primary_key=True),
    Column("genre_id", ForeignKey("genres.id", ondelete="CASCADE"), primary_key=True),
)

movie_keywords = Table(
    "movie_keywords",
    Base.metadata,
    Column("movie_id", ForeignKey("movies.id", ondelete="CASCADE"), primary_key=True),
    Column("keyword_id", ForeignKey("keywords.id", ondelete="CASCADE"), primary_key=True),
)


class SchemaVersion(Base):
    __tablename__ = "schema_version"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    description: Mapped[str] = mapped_column(String(255))
    applied_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AppMeta(Base):
    """Kulcs–érték beállítások (pl. a közös adatbázist használó programverzió)."""

    __tablename__ = "app_meta"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Optional[str]] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class SyncSnapshot(Base):
    """A felhővel utoljára egyeztetett felhasználói adatok lenyomata (helyi tábla).

    A szinkron ebből tudja, mi változott/törlődött helyben a legutóbbi egyeztetés óta."""

    __tablename__ = "sync_snapshot"

    entity: Mapped[str] = mapped_column(String(16), primary_key=True)
    key: Mapped[str] = mapped_column(String(400), primary_key=True)
    hash: Mapped[str] = mapped_column(String(40))


class Genre(Base):
    __tablename__ = "genres"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # TMDB genre id
    name_hu: Mapped[Optional[str]] = mapped_column(String(100))
    name_en: Mapped[Optional[str]] = mapped_column(String(100))

    @property
    def name(self) -> str:
        return self.name_hu or self.name_en or f"#{self.id}"


class Keyword(Base):
    __tablename__ = "keywords"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # TMDB keyword id
    name: Mapped[str] = mapped_column(String(255))


class Person(Base):
    __tablename__ = "people"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # TMDB person id
    name: Mapped[str] = mapped_column(String(255))
    profile_path: Mapped[Optional[str]] = mapped_column(String(255))


class MovieCredit(Base):
    __tablename__ = "movie_credits"
    __table_args__ = (
        UniqueConstraint("movie_id", "person_id", "role", name="uq_credit"),
        Index("ix_credit_person", "person_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    movie_id: Mapped[int] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(20))  # "director" | "cast"
    character: Mapped[Optional[str]] = mapped_column(String(255))
    order: Mapped[int] = mapped_column(Integer, default=0)

    person: Mapped[Person] = relationship(lazy="joined")


MEDIA_MOVIE = "movie"
MEDIA_TV = "tv"


def tv_key(tmdb_tv_id: int) -> int:
    """A sorozatok a ``movies`` táblában negatív azonosítóval szerepelnek (a TMDB film- és
    sorozat-azonosítói ütközhetnek): sorozat #1399 → -1399."""
    return -abs(int(tmdb_tv_id))


def is_tv_id(movie_id: int) -> bool:
    return int(movie_id) < 0


class Movie(Base):
    """Film vagy sorozat (``media_type``). Sorozatnál az ``id`` negatív (lásd ``tv_key``),
    a ``release_date`` az első rész vetítési dátuma, a ``runtime`` egy rész hossza."""

    __tablename__ = "movies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # TMDB movie id (sorozatnál -tv_id)
    media_type: Mapped[str] = mapped_column(String(10), default=MEDIA_MOVIE, index=True)
    title: Mapped[str] = mapped_column(String(500))              # magyar (lokalizált) cím
    title_en: Mapped[Optional[str]] = mapped_column(String(500))
    original_title: Mapped[Optional[str]] = mapped_column(String(500))
    release_date: Mapped[Optional[str]] = mapped_column(String(10))
    release_year: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    overview: Mapped[Optional[str]] = mapped_column(Text)         # magyar leírás
    overview_en: Mapped[Optional[str]] = mapped_column(Text)      # angol leírás (embeddinghez)
    tagline: Mapped[Optional[str]] = mapped_column(String(500))
    runtime: Mapped[Optional[int]] = mapped_column(Integer)
    vote_average: Mapped[Optional[float]] = mapped_column(Float)
    vote_count: Mapped[Optional[int]] = mapped_column(Integer)
    popularity: Mapped[Optional[float]] = mapped_column(Float)
    poster_path: Mapped[Optional[str]] = mapped_column(String(255))
    backdrop_path: Mapped[Optional[str]] = mapped_column(String(255))
    original_language: Mapped[Optional[str]] = mapped_column(String(10))
    imdb_id: Mapped[Optional[str]] = mapped_column(String(20))
    adult: Mapped[bool] = mapped_column(Boolean, default=False)

    # Csak sorozatoknál
    number_of_seasons: Mapped[Optional[int]] = mapped_column(Integer)
    number_of_episodes: Mapped[Optional[int]] = mapped_column(Integer)
    series_status: Mapped[Optional[str]] = mapped_column(String(30))   # Returning Series | Ended | Canceled …
    last_air_date: Mapped[Optional[str]] = mapped_column(String(10))
    episodes_fetched_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    details_fetched: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    details_fetched_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    embedding: Mapped[Optional[bytes]] = mapped_column(LargeBinary)
    embedding_model: Mapped[Optional[str]] = mapped_column(String(255))
    embedding_hash: Mapped[Optional[str]] = mapped_column(String(64))
    embedding_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    genres: Mapped[list[Genre]] = relationship(secondary=movie_genres, lazy="selectin")
    keywords: Mapped[list[Keyword]] = relationship(secondary=movie_keywords, lazy="selectin")
    credits: Mapped[list[MovieCredit]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by="MovieCredit.order"
    )

    # --- Kényelmi tulajdonságok ---------------------------------------
    @property
    def is_tv(self) -> bool:
        return self.media_type == MEDIA_TV or (self.id is not None and self.id < 0)

    @property
    def tmdb_id(self) -> int:
        return abs(self.id)

    @property
    def kind_label(self) -> str:
        return "sorozat" if self.is_tv else "film"

    @property
    def end_year(self) -> Optional[int]:
        d = self.last_air_date
        return int(d[:4]) if d and d[:4].isdigit() else None

    @property
    def directors(self) -> list[Person]:
        return [c.person for c in self.credits if c.role == "director"]

    @property
    def cast(self) -> list[Person]:
        return [c.person for c in sorted(self.credits, key=lambda c: c.order) if c.role == "cast"]

    @property
    def genre_names(self) -> list[str]:
        return [g.name for g in self.genres]

    @property
    def keyword_names(self) -> list[str]:
        return [k.name for k in self.keywords]

    def poster_url(self, size: str = "w342") -> Optional[str]:
        return f"{TMDB_IMAGE_BASE}{size}{self.poster_path}" if self.poster_path else None

    @property
    def embedding_vector(self) -> Optional[np.ndarray]:
        if self.embedding is None:
            return None
        return np.frombuffer(self.embedding, dtype=np.float32)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Movie {self.id} {self.title!r} ({self.release_year})>"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    onboarding_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    preferences: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Account(Base):
    """Webes bejelentkezés: felhasználónév/e-mail + jelszó, profilhoz kötve."""

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)        # kisbetűsen tárolva
    email: Mapped[str] = mapped_column(String(255), unique=True)          # kisbetűsen tárolva
    password_hash: Mapped[str] = mapped_column(String(255))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime)


class AuthCode(Base):
    """E-mailben küldött egyszer használatos kódok (belépés, regisztráció, jelszó-visszaállítás)."""

    __tablename__ = "auth_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    purpose: Mapped[str] = mapped_column(String(20))       # login | register | reset
    code_hash: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    used: Mapped[bool] = mapped_column(Boolean, default=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuthSession(Base):
    """Bejelentkezett munkamenetek („emlékezz rám” süti); csak a token hash-e tárolódik."""

    __tablename__ = "auth_sessions"

    token_hash: Mapped[str] = mapped_column(String(128), primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)


class Rating(Base):
    __tablename__ = "ratings"
    __table_args__ = (UniqueConstraint("user_id", "movie_id", name="uq_rating_user_movie"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    movie_id: Mapped[int] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    score: Mapped[float] = mapped_column(Float)
    aspects: Mapped[dict] = mapped_column(JSON, default=dict)
    review: Mapped[Optional[str]] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(20), default="manual")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    movie: Mapped[Movie] = relationship(lazy="joined")


class UserMovieEntry(Base):
    """Felhasználói listák (megnézett, kedvenc, megnézendő, elutasított …)."""

    __tablename__ = "user_movie_entries"
    __table_args__ = (
        UniqueConstraint("user_id", "movie_id", "list_type", name="uq_entry"),
        Index("ix_entry_user_type", "user_id", "list_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    movie_id: Mapped[int] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"))
    list_type: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    movie: Mapped[Movie] = relationship(lazy="joined")


class Episode(Base):
    """Egy sorozat egy része (TMDB-évadadatokból, igény szerint letöltve)."""

    __tablename__ = "episodes"
    __table_args__ = (
        UniqueConstraint("series_id", "season_number", "episode_number", name="uq_episode"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    season_number: Mapped[int] = mapped_column(Integer)
    episode_number: Mapped[int] = mapped_column(Integer)
    name: Mapped[Optional[str]] = mapped_column(String(500))
    air_date: Mapped[Optional[str]] = mapped_column(String(10))
    runtime: Mapped[Optional[int]] = mapped_column(Integer)
    vote_average: Mapped[Optional[float]] = mapped_column(Float)
    vote_count: Mapped[Optional[int]] = mapped_column(Integer)


class EpisodeProgress(Base):
    """Melyik részt nézte meg a felhasználó (a rész nem értékelhető, csak a teljes sorozat)."""

    __tablename__ = "episode_progress"
    __table_args__ = (
        UniqueConstraint("user_id", "series_id", "season_number", "episode_number", name="uq_episode_progress"),
        Index("ix_progress_user_series", "user_id", "series_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    series_id: Mapped[int] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"))
    season_number: Mapped[int] = mapped_column(Integer)
    episode_number: Mapped[int] = mapped_column(Integer)
    watched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class GenrePreference(Base):
    __tablename__ = "genre_preferences"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    genre_id: Mapped[int] = mapped_column(ForeignKey("genres.id", ondelete="CASCADE"), primary_key=True)
    preference: Mapped[int] = mapped_column(Integer)  # +1 kedvelt, -1 nem kedvelt


class RecommendationLog(Base):
    """Korábbi ajánlások és az azokra adott visszajelzések."""

    __tablename__ = "recommendation_logs"
    __table_args__ = (Index("ix_reclog_user_movie", "user_id", "movie_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    movie_id: Mapped[int] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"))
    context: Mapped[str] = mapped_column(String(30))  # personal | mood | group | home | similar
    score: Mapped[float] = mapped_column(Float)
    rank: Mapped[int] = mapped_column(Integer)
    predicted_rating: Mapped[Optional[float]] = mapped_column(Float)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    model_type: Mapped[str] = mapped_column(String(30), default="baseline")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    feedback: Mapped[Optional[str]] = mapped_column(String(20))
    feedback_at: Mapped[Optional[datetime]] = mapped_column(DateTime)

    movie: Mapped[Movie] = relationship(lazy="joined")


class ImportJob(Base):
    """Folytatható kötegelt import állapota forrásonként."""

    __tablename__ = "import_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(50), unique=True)
    next_page: Mapped[int] = mapped_column(Integer, default=1)
    total_pages: Mapped[Optional[int]] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="idle")
    imported_count: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class TrainedModel(Base):
    """Betanított, felhasználónkénti regressziós modellek nyilvántartása."""

    __tablename__ = "trained_models"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    media: Mapped[str] = mapped_column(String(10), default="movie")   # movie | tv | book
    model_type: Mapped[str] = mapped_column(String(30))   # random_forest | blend
    path: Mapped[str] = mapped_column(String(500))
    model_blob: Mapped[Optional[bytes]] = mapped_column(LargeBinary, deferred=True)
    n_ratings: Mapped[int] = mapped_column(Integer)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    trained_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# --- Könyvek (a filmektől teljesen független táblák) ---------------------------------
OL_COVER_BASE = "https://covers.openlibrary.org/b/id/"


class Book(Base):
    """Egy könyv (az Open Library „mű” szintje: egy regény minden kiadása egy tétel).

    Az ``id`` az Open Library mű-azonosítójának száma: ``/works/OL82563W`` → 82563."""

    __tablename__ = "books"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(500))                 # megjelenített (magyar, ha van) cím
    original_title: Mapped[Optional[str]] = mapped_column(String(500))
    title_hu: Mapped[Optional[str]] = mapped_column(String(500))     # magyar kiadás címe
    authors: Mapped[list] = mapped_column(JSON, default=list)        # [{"id": 23919, "name": "J. K. Rowling"}]
    first_publish_year: Mapped[Optional[int]] = mapped_column(Integer, index=True)
    description: Mapped[Optional[str]] = mapped_column(Text)
    first_sentence: Mapped[Optional[str]] = mapped_column(Text)
    subjects: Mapped[list] = mapped_column(JSON, default=list)       # tisztított kulcsszavak
    genres: Mapped[list] = mapped_column(JSON, default=list)         # core.book_genres azonosítók
    languages: Mapped[list] = mapped_column(JSON, default=list)      # pl. ["eng", "hun"]
    has_hungarian: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    pages: Mapped[Optional[int]] = mapped_column(Integer)
    cover_id: Mapped[Optional[int]] = mapped_column(Integer)
    rating_average: Mapped[Optional[float]] = mapped_column(Float)   # 0–10 skálán (OL: 1–5 × 2)
    rating_count: Mapped[Optional[int]] = mapped_column(Integer)
    readers: Mapped[Optional[int]] = mapped_column(Integer, index=True)  # OL olvasónapló-bejegyzések (népszerűség)
    edition_count: Mapped[Optional[int]] = mapped_column(Integer)

    details_fetched: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    details_fetched_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    embedding: Mapped[Optional[bytes]] = mapped_column(LargeBinary)
    embedding_model: Mapped[Optional[str]] = mapped_column(String(255))
    embedding_hash: Mapped[Optional[str]] = mapped_column(String(64))
    embedding_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    # --- Kényelmi tulajdonságok (a filmkártyákkal azonos nevek, ahol értelmes) ---
    @property
    def ol_key(self) -> str:
        return f"/works/OL{self.id}W"

    @property
    def author_names(self) -> list[str]:
        return [a.get("name", "") for a in (self.authors or []) if a.get("name")]

    @property
    def author_ids(self) -> list[int]:
        return [int(a["id"]) for a in (self.authors or []) if a.get("id")]

    @property
    def author_text(self) -> str:
        return ", ".join(self.author_names[:3]) or "Ismeretlen szerző"

    @property
    def genre_names(self) -> list[str]:
        from core.book_genres import BOOK_GENRE_NAMES

        return [BOOK_GENRE_NAMES[g] for g in (self.genres or []) if g in BOOK_GENRE_NAMES]

    def cover_url(self, size: str = "M") -> Optional[str]:
        return f"{OL_COVER_BASE}{self.cover_id}-{size}.jpg" if self.cover_id else None

    @property
    def openlibrary_url(self) -> str:
        return f"https://openlibrary.org{self.ol_key}"

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Book {self.id} {self.title!r}>"


class BookRating(Base):
    __tablename__ = "book_ratings"
    __table_args__ = (UniqueConstraint("user_id", "book_id", name="uq_book_rating"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id", ondelete="CASCADE"), index=True)
    score: Mapped[float] = mapped_column(Float)
    aspects: Mapped[dict] = mapped_column(JSON, default=dict)
    review: Mapped[Optional[str]] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(20), default="manual")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    book: Mapped[Book] = relationship(lazy="joined")


class BookEntry(Base):
    """Könyves listák (elolvasott, most olvasom, olvasandó, érdekel …); olvasásnál az aktuális oldal."""

    __tablename__ = "book_entries"
    __table_args__ = (
        UniqueConstraint("user_id", "book_id", "list_type", name="uq_book_entry"),
        Index("ix_book_entry_user_type", "user_id", "list_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    book_id: Mapped[int] = mapped_column(ForeignKey("books.id", ondelete="CASCADE"))
    list_type: Mapped[str] = mapped_column(String(20))
    current_page: Mapped[Optional[int]] = mapped_column(Integer)   # csak a „most olvasom” listán
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    book: Mapped[Book] = relationship(lazy="joined")


class BookGenrePreference(Base):
    __tablename__ = "book_genre_preferences"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    genre_id: Mapped[int] = mapped_column(Integer, primary_key=True)   # core.book_genres
    preference: Mapped[int] = mapped_column(Integer)  # +1 kedvelt, -1 nem kedvelt
