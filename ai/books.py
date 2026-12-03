"""A könyvajánló MI-része: ugyanaz a hibrid ajánlómotor, mint a filmeknél, de saját
katalógussal (könyvek), saját ízlésprofillal (csak a könyves jelzésekből) és könyves
szóhasználattal.

* szerző ↔ rendező (szerzői affinitás, „Kedvenc szerződtől”),
* Open Library-témák ↔ TMDB-kulcsszavak,
* oldalszám ↔ játékidő,
* olvasónapló-bejegyzések (népszerűség) és OL-értékelés ↔ közösségi értékelés.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Optional

import numpy as np

from ai.catalog import Catalog, MovieRecord
from ai.facets import ASPECT_FACETS, MOODS, Facet
from ai.preference_model import ProfileParams, TasteProfile
from ai.query_interpreter import QueryIntent
from ai.recommender import Recommender, RecommendationRequest, ScoredCandidates, Vocab
from core.book_genres import BOOK_GENRE_BY_ID, BOOK_GENRE_NAMES, subject_id
from core.constants import ALL_ASPECT_LABELS

logger = logging.getLogger(__name__)

BOOK_VOCAB = Vocab(
    item="könyv", item_plural_poss="könyveidhez", item_count="könyv", item_acc_poss="könyvét",
    item_to="könyvhöz", item_onto="könyvre", creator="Szerző", creator_work="A keresett szerző könyve: ",
    same_creator="Ugyanaz a szerző: ", source="Open Library", keyword="téma", keywords="témák",
    themes_from="Kedvelt témák a könyveid alapján: ",
    cold_start=("Még kevés könyvet értékeltél, ezért az ajánlás nagyobb részben a közösségi értékelésen, "
                "az „Érdekel” jelöléseiden és a kedvelt műfajokon alapul."),
)

# Kevés olvasott könyvnél az „Érdekel” / „Olvasandó” jelölés a fő jel: nagyobb súlyt kap, mint filmeknél.
BOOK_PROFILE_PARAMS = ProfileParams(interested_weight=1.0, watchlist_weight=0.6, dismissed_weight=0.5,
                                    confidence_k=6.0)


def _bookish(text: str) -> str:
    return (text.replace("a film ", "a book ").replace(" film ", " book ").replace(" film", " novel")
            .replace("film", "book"))


# A hangulatok és szempontok ugyanazok (a könyves műfajazonosítók a TMDB-sekkel egyeznek, ahol van megfelelő);
# csak a horgonymondatok szólnak könyvről.
BOOK_MOODS: list[Facet] = [replace(m, anchor=_bookish(m.anchor)) for m in MOODS]
BOOK_ASPECT_FACETS: list[Facet] = [replace(a, anchor=_bookish(a.anchor)) for a in ASPECT_FACETS] + [
    Facet("style", ALL_ASPECT_LABELS["style"], "a beautifully written book with masterful, poetic prose", (), (),
          ("literary", "prose", "poetry")),
    Facet("readability", ALL_ASPECT_LABELS["readability"], "a gripping page-turner that is easy and quick to read",
          (), (), ("page-turner", "bestseller", "suspense")),
]


def build_book_text(book) -> str:
    """A könyv szöveges reprezentációja az embeddinghez (angol modell → angol mezők elöl)."""
    title = book.original_title or book.title
    authors = ", ".join(book.author_names[:3])
    genres = ", ".join(BOOK_GENRE_BY_ID[g].name_en for g in (book.genres or []) if g in BOOK_GENRE_BY_ID)
    subjects = ", ".join((book.subjects or [])[:25])
    parts = [f"Book: {title}."]
    if authors:
        parts.append(f"Author: {authors}.")
    if genres:
        parts.append(f"Genres: {genres}.")
    if subjects:
        parts.append(f"Subjects: {subjects}.")
    text = book.description or book.first_sentence
    if text:
        parts.append(f"Description: {text[:1500]}")
    return " ".join(parts)


def load_book_catalog(db, model_name: str) -> Catalog:
    from database.book_repositories import BookRepository

    with db.session() as session:
        repo = BookRepository(session)
        signature = repo.embedding_signature(model_name)
        rows = repo.catalog_rows(model_name)
    keyword_names: dict[int, str] = {}
    person_names: dict[int, str] = {}
    records = []
    for row in rows:
        keywords = []
        for name in (row.subjects or [])[:30]:
            kid = subject_id(name)
            keyword_names[kid] = name
            keywords.append(kid)
        authors = []
        for author in row.authors or []:
            if author.get("id"):
                authors.append(int(author["id"]))
                person_names[int(author["id"])] = author.get("name", "?")
        records.append(MovieRecord(
            id=row.id, title=row.title, vector=np.frombuffer(row.embedding, dtype=np.float32),
            year=row.first_publish_year, vote_average=row.rating_average, vote_count=row.rating_count,
            popularity=row.readers, runtime=row.pages, genres=tuple(row.genres or ()), keywords=tuple(keywords),
            directors=tuple(authors[:3]), cast=(), media_type="book"))
    logger.info("Könyvkatalógus betöltve: %s könyv embeddinggel", len(records))
    return Catalog.from_records(records, dict(BOOK_GENRE_NAMES), keyword_names, person_names, model_name, signature)


def _pages_from_runtime(intent: QueryIntent) -> QueryIntent:
    """A szöveges kérés „rövid / hosszú” jelzése könyvnél oldalszámot jelent, nem percet."""
    return replace(intent, max_runtime=250 if intent.max_runtime else None,
                   min_runtime=450 if intent.min_runtime else None)


class BookRecommender(Recommender):
    def __init__(self, catalog, scorer, mood_bank, encode_query, interpreter=None) -> None:
        super().__init__(catalog, scorer, mood_bank, encode_query, interpreter, vocab=BOOK_VOCAB)

    def candidate_rows(self, profile: TasteProfile, request: RecommendationRequest,
                       intent: Optional[QueryIntent] = None) -> np.ndarray:
        request = replace(request, media_type="all")   # a könyvkatalógusban nincs film/sorozat
        return super().candidate_rows(profile, request, _pages_from_runtime(intent) if intent else None)

    def explain(self, profile: TasteProfile, row: int, scored: ScoredCandidates, i: int,
                request: RecommendationRequest) -> tuple[list[str], list[str]]:
        reasons, warnings = super().explain(profile, row, scored, i, request)
        # Kevés olvasott könyvnél a legbeszédesebb indok: mihez hasonlít abból, ami érdekel.
        wanted = (profile.interested | profile.watchlist | profile.favorites) - set(profile.rated)
        rows = self.catalog.rows_for(wanted)
        if rows.size:
            sims = self.catalog.vectors[rows] @ self.catalog.vectors[row]
            order = [j for j in np.argsort(-sims)[:2] if sims[j] >= 0.45 and rows[j] != row]
            if order:
                names = ", ".join(self.catalog.titles[rows[j]] for j in order)
                reasons.insert(0, f"Hasonlít azokhoz, amiket érdekesnek jelöltél: {names}")
        return reasons, warnings
