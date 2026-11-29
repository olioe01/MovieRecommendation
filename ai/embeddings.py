"""Szemantikus embeddingek előállítása és tárolása (Sentence Transformers).

A filmek embeddingje egyszer készül el, és bináris formában (float32) az
SQLite adatbázisba kerül. Újraszámolás csak akkor történik, ha a filmhez
tartozó szöveg (cím, műfajok, kulcsszavak, leírás) megváltozik, vagy más
modellre váltunk.
"""
from __future__ import annotations

import hashlib
import logging
import threading
from collections import OrderedDict
from typing import Callable, Optional, Protocol, Sequence

import numpy as np

logger = logging.getLogger(__name__)

EMBEDDING_DTYPE = np.float32


class Encoder(Protocol):
    """Bármi, ami szövegeket normalizált vektorokká alakít."""

    dimension: int

    def encode(self, texts: Sequence[str]) -> np.ndarray: ...


class SentenceTransformerEncoder:
    """A helyi ``all-MiniLM-L6-v2`` modell lusta betöltéssel, CPU-n."""

    def __init__(self, model_name: str = "all-MiniLM-L6-v2", batch_size: int = 64,
                 device: str = "cpu", cache_folder: Optional[str] = None) -> None:
        self.model_name = model_name
        self.batch_size = batch_size
        self.device = device
        self.cache_folder = cache_folder
        self._model = None
        self._lock = threading.Lock()
        self.dimension = 384

    def _load(self):
        with self._lock:
            if self._model is None:
                from sentence_transformers import SentenceTransformer

                logger.info("Embeddingmodell betöltése: %s (%s)", self.model_name, self.device)
                self._model = SentenceTransformer(self.model_name, device=self.device,
                                                  cache_folder=self.cache_folder)
                getter = getattr(self._model, "get_embedding_dimension", None) or \
                    self._model.get_sentence_embedding_dimension
                self.dimension = int(getter())
        return self._model

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        model = self._load()
        vectors = model.encode(list(texts), batch_size=self.batch_size, show_progress_bar=False,
                               normalize_embeddings=True, convert_to_numpy=True)
        return vectors.astype(EMBEDDING_DTYPE)


class CachedQueryEncoder:
    """LRU-gyorsítótár rövid lekérdezésekhez (hangulatok, szabad szöveg)."""

    def __init__(self, encoder: Encoder, max_size: int = 512) -> None:
        self.encoder = encoder
        self.max_size = max_size
        self._cache: OrderedDict[str, np.ndarray] = OrderedDict()
        self._lock = threading.Lock()

    @property
    def dimension(self) -> int:
        return self.encoder.dimension

    def encode_one(self, text: str) -> np.ndarray:
        with self._lock:
            if text in self._cache:
                self._cache.move_to_end(text)
                return self._cache[text]
        vector = self.encoder.encode([text])[0]
        with self._lock:
            self._cache[text] = vector
            if len(self._cache) > self.max_size:
                self._cache.popitem(last=False)
        return vector

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        return np.vstack([self.encode_one(t) for t in texts])


def build_movie_text(movie) -> str:
    """A film szöveges reprezentációja az embeddinghez.

    Az ``all-MiniLM-L6-v2`` angol nyelvű modell, ezért elsődlegesen az angol
    címet, műfajneveket, a (TMDB-n angol) kulcsszavakat és az angol leírást
    használjuk; ha ezek hiányoznak, a magyar adatokra esünk vissza.
    """
    title = movie.title_en or movie.original_title or movie.title
    genres = ", ".join(g.name_en or g.name_hu or "" for g in movie.genres if (g.name_en or g.name_hu))
    keywords = ", ".join(k.name for k in movie.keywords[:25])
    overview = movie.overview_en or movie.overview or ""
    parts = [f"Title: {title}."]
    if getattr(movie, "media_type", "movie") == "tv":  # a filmek szövege (és embeddingje) változatlan marad
        parts.append("TV series.")
    if genres:
        parts.append(f"Genres: {genres}.")
    if keywords:
        parts.append(f"Keywords: {keywords}.")
    if movie.tagline and not movie.overview_en:
        parts.append(movie.tagline)
    if overview:
        parts.append(f"Plot: {overview}")
    return " ".join(parts)


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def vector_to_bytes(vector: np.ndarray) -> bytes:
    return np.asarray(vector, dtype=EMBEDDING_DTYPE).tobytes()


def bytes_to_vector(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=EMBEDDING_DTYPE)


def normalize(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm > 1e-12 else vector


class EmbeddingService:
    """A hiányzó filmembeddingek kötegelt előállítása és mentése."""

    def __init__(self, db, encoder: Encoder, model_name: str, batch_size: int = 64) -> None:
        self.db = db
        self.encoder = encoder
        self.query_encoder = CachedQueryEncoder(encoder)
        self.model_name = model_name
        self.batch_size = batch_size

    def pending_count(self) -> int:
        from database.repositories import MovieRepository

        with self.db.session() as session:
            return MovieRepository(session).count_needing_embedding(self.model_name)

    def generate_missing(self, limit: Optional[int] = None,
                         progress: Optional[Callable[[int, int], None]] = None,
                         should_stop: Optional[Callable[[], bool]] = None) -> int:
        """Embeddinget számol minden részletes adattal rendelkező, de vektor nélküli filmhez."""
        from database.repositories import MovieRepository

        total = self.pending_count()
        if limit is not None:
            total = min(total, limit)
        done = 0
        while done < total:
            if should_stop and should_stop():
                break
            with self.db.session() as session:
                repo = MovieRepository(session)
                movies = repo.needing_embedding(self.model_name, min(self.batch_size * 4, total - done))
                if not movies:
                    break
                texts = [build_movie_text(m) for m in movies]
                vectors = self.encoder.encode(texts)
                for movie, text, vector in zip(movies, texts, vectors):
                    repo.set_embedding(movie.id, vector_to_bytes(vector), self.model_name, text_hash(text))
            done += len(movies)
            if progress:
                progress(done, total)
            logger.info("Embeddingek: %s/%s", done, total)
        return done

    def encode_query(self, text: str) -> np.ndarray:
        return self.query_encoder.encode_one(text)
