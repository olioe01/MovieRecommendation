"""Könyves műfajok: az Open Library szabad szöveges témáiból (subjects) képzett,
áttekinthető műfajlista.

Ahol van filmes megfelelő, ugyanazt az azonosítót kapja, mint a TMDB-műfaj
(pl. fantasy = 14) – így a hangulatok és a szabadszöveges kérések értelmezése
(``ai.facets``, ``ai.query_interpreter``) a könyveknél is működik. A csak
könyvekre jellemző műfajok 100 000 feletti azonosítót kapnak.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from core.constants import (
    GENRE_ADVENTURE,
    GENRE_COMEDY,
    GENRE_CRIME,
    GENRE_DRAMA,
    GENRE_FAMILY,
    GENRE_FANTASY,
    GENRE_HISTORY,
    GENRE_HORROR,
    GENRE_MYSTERY,
    GENRE_ROMANCE,
    GENRE_SCIFI,
    GENRE_THRILLER,
    GENRE_WAR,
    GENRE_WESTERN,
)

BOOK_FICTION = 100001
BOOK_CLASSIC = 100002
BOOK_YOUNG_ADULT = 100003
BOOK_BIOGRAPHY = 100004
BOOK_SCIENCE = 100005
BOOK_PSYCHOLOGY = 100006
BOOK_PHILOSOPHY = 100007
BOOK_SELF_HELP = 100008
BOOK_POETRY = 100009
BOOK_DYSTOPIA = 100010
BOOK_HUNGARIAN = 100011
BOOK_NONFICTION = 100012
BOOK_BUSINESS = 100013
BOOK_SHORT_STORIES = 100014
BOOK_PLAYS = 100015


@dataclass(frozen=True)
class BookGenre:
    id: int
    name: str            # magyar név
    name_en: str         # angol név (embeddinghez)
    patterns: tuple[str, ...]   # kisbetűs részszövegek az Open Library témáiban


BOOK_GENRES: list[BookGenre] = [
    BookGenre(GENRE_FANTASY, "Fantasy", "Fantasy", ("fantasy", "magic", "wizards", "dragons", "elves")),
    BookGenre(GENRE_SCIFI, "Sci-fi", "Science fiction", ("science fiction", "science-fiction", "space opera",
                                                         "time travel", "robots", "extraterrestrial")),
    BookGenre(BOOK_DYSTOPIA, "Disztópia", "Dystopian fiction", ("dystopia", "totalitarian", "post-apocalyptic")),
    BookGenre(GENRE_MYSTERY, "Rejtély, krimi", "Mystery", ("mystery", "detective", "private investigators",
                                                           "whodunit", "murder")),
    BookGenre(GENRE_THRILLER, "Thriller", "Thriller", ("thriller", "suspense", "spy", "espionage")),
    BookGenre(GENRE_CRIME, "Bűnügyi", "Crime fiction", ("crime", "criminals", "serial murderers", "police")),
    BookGenre(GENRE_HORROR, "Horror", "Horror", ("horror", "horror tales", "ghost stories", "haunted houses",
                                                 "zombies", "paranormal fiction")),
    BookGenre(GENRE_ROMANCE, "Romantikus", "Romance", ("romance", "love stories", "man-woman relationships",
                                                       "love")),
    BookGenre(GENRE_HISTORY, "Történelmi", "Historical fiction", ("historical fiction", "history",
                                                                  "middle ages", "nineteenth century")),
    BookGenre(GENRE_WAR, "Háborús", "War", ("war,", "world war", "war stories", "soldiers", "holocaust")),
    BookGenre(GENRE_ADVENTURE, "Kaland", "Adventure", ("adventure", "voyages", "pirates", "survival")),
    BookGenre(GENRE_COMEDY, "Humor", "Humor", ("humor", "humorous", "comic", "satire", "wit and humor")),
    BookGenre(GENRE_DRAMA, "Dráma, társadalmi regény", "Literary fiction", ("psychological fiction",
                                                                            "domestic fiction", "family",
                                                                            "literary fiction", "social life")),
    BookGenre(GENRE_WESTERN, "Western", "Western", ("western stories", "cowboys", "frontier and pioneer")),
    BookGenre(BOOK_CLASSIC, "Klasszikus", "Classic literature", ("classic", "classics", "classic literature")),
    BookGenre(BOOK_YOUNG_ADULT, "Ifjúsági", "Young adult", ("young adult", "juvenile fiction", "teen",
                                                            "coming of age", "schools")),
    BookGenre(GENRE_FAMILY, "Gyerekkönyv", "Children's book", ("children's", "picture books", "juvenile literature",
                                                              "fairy tales")),
    BookGenre(BOOK_SHORT_STORIES, "Novellák", "Short stories", ("short stories",)),
    BookGenre(BOOK_POETRY, "Költészet", "Poetry", ("poetry", "poems")),
    BookGenre(BOOK_PLAYS, "Színmű", "Drama (plays)", ("drama", "plays", "tragedies", "comedies")),
    BookGenre(BOOK_BIOGRAPHY, "Életrajz, memoár", "Biography and memoir", ("biography", "autobiography",
                                                                           "memoir", "diaries")),
    BookGenre(BOOK_SCIENCE, "Tudomány", "Popular science", ("science", "physics", "biology", "astronomy",
                                                            "evolution", "mathematics")),
    BookGenre(BOOK_PSYCHOLOGY, "Pszichológia", "Psychology", ("psychology", "mind", "emotions", "behavior")),
    BookGenre(BOOK_PHILOSOPHY, "Filozófia", "Philosophy", ("philosophy", "ethics", "existentialism")),
    BookGenre(BOOK_SELF_HELP, "Önfejlesztés", "Self-help", ("self-help", "self-actualization", "success",
                                                            "personal development", "conduct of life")),
    BookGenre(BOOK_BUSINESS, "Üzlet, pénz", "Business", ("business", "economics", "management", "finance")),
    BookGenre(BOOK_NONFICTION, "Ismeretterjesztő", "Nonfiction", ("nonfiction", "non-fiction", "essays",
                                                                  "civilization", "politics")),
    BookGenre(BOOK_HUNGARIAN, "Magyar irodalom", "Hungarian literature", ("hungarian",)),
    BookGenre(BOOK_FICTION, "Szépirodalom", "Fiction", ("fiction", "novel")),
]
BOOK_GENRE_BY_ID = {g.id: g for g in BOOK_GENRES}
BOOK_GENRE_NAMES = {g.id: g.name for g in BOOK_GENRES}

# Ezekből a témákból nem lesz kulcsszó: könyvtári/kiadói jelölések, nem tartalom.
_NOISE = re.compile(
    r"(collectionid|nyt:|new york times|reading level|accessible book|protected daisy|in library|large type|"
    r"open library|staff picks|lending library|translations? (into|from)|language materials|"
    r"^long now|^internet archive|^overdrive|textbooks|study guides|criticism and interpretation|"
    r"^fiction$|^fiction, general$|^general$|^literature$|^novela|^roman|^ficción|^juvenile works|"
    r"^english (fiction|literature|language)|^american (fiction|literature)|^\d|award|series?:)",
    re.IGNORECASE)


def clean_subjects(subjects: list[str] | None, limit: int = 30) -> list[str]:
    """Az Open Library témáiból a tartalomra utaló, egyedi, rövid kulcsszavak (kisbetűvel)."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in subjects or []:
        text = re.sub(r"\s+", " ", str(raw)).strip().strip(".")
        if not text or len(text) > 60 or _NOISE.search(text):
            continue
        # „Magic, fiction” → „magic”; „Fiction, fantasy, general” → „fantasy”
        parts = [p.strip() for p in text.split(",") if p.strip().lower() not in ("fiction", "general", "juvenile")]
        key = (parts[0] if parts else text).lower().replace(" in fiction", "").strip()
        if not key or key in seen or len(key) < 3:
            continue
        seen.add(key)
        out.append(key)
        if len(out) >= limit:
            break
    return out


NONFICTION_GENRES = {BOOK_SCIENCE, BOOK_PSYCHOLOGY, BOOK_SELF_HELP, BOOK_BUSINESS, BOOK_NONFICTION,
                     BOOK_BIOGRAPHY, BOOK_PHILOSOPHY}
_PATTERN_RE = {g.id: re.compile(r"\b(" + "|".join(re.escape(p.strip(" ,")) for p in g.patterns) + r")s?\b")
               for g in BOOK_GENRES}


def classify(subjects: list[str] | None, languages: list[str] | None = None) -> list[int]:
    """Az Open Library témái alapján a könyv műfajai (legfeljebb 4).

    Témánként számoljuk, hány téma utal egy műfajra; a gyenge (egyetlen, mellékes témán
    alapuló) egyezéseket elhagyjuk, ha van erősebb. Szépirodalomnál az ismeretterjesztő
    műfajok csak erős egyezéssel maradnak."""
    items = [str(x).lower() for x in (subjects or []) if x]
    if not items:
        return []
    text = " | ".join(items)
    fiction = any(re.search(r"\bfiction\b|\bnovel", i) for i in items)
    counts: dict[int, int] = {}
    for item in items:
        if "collectionid" in item or "nyt:" in item or "reading level" in item:
            continue
        for genre in BOOK_GENRES:
            if genre.id in (BOOK_FICTION, BOOK_HUNGARIAN, BOOK_PLAYS):
                continue
            if genre.id == BOOK_SCIENCE and "fiction" in item:
                continue    # „science fiction” ≠ tudomány
            if genre.id == GENRE_HISTORY and not ("historical fiction" in item or "history" in item
                                                  or "historical" in item):
                continue
            if _PATTERN_RE[genre.id].search(item):
                # Ha maga a téma a műfaj neve („Science fiction”, „Fiction, fantasy, general”), az erős jel.
                core = item.replace("fiction, ", "").replace(", general", "").strip(" .")
                strong = core in genre.patterns or core == genre.name_en.lower()
                counts[genre.id] = counts.get(genre.id, 0) + (2 if strong else 1)
    if "hungarian fiction" in text or "hungarian literature" in text or "hungarian poetry" in text:
        counts[BOOK_HUNGARIAN] = 99
    if re.search(r"(^|\| )(plays|tragedies)\b", text) or (not fiction and re.search(r"(^|\| )drama\b", text)):
        counts[BOOK_PLAYS] = counts.get(BOOK_PLAYS, 0) + 2
    if fiction:
        counts = {g: n for g, n in counts.items() if g not in NONFICTION_GENRES or n >= 3}
    if not counts:
        return [BOOK_FICTION] if fiction else []
    best = max(counts.values())
    threshold = 1 if best <= 2 else 2
    ranked = sorted((g for g, n in counts.items() if n >= threshold), key=lambda g: -counts[g])
    return ranked[:4]


def subject_id(name: str) -> int:
    """Stabil egész azonosító egy kulcsszóhoz (a katalógus egész kulcsokkal dolgozik)."""
    import zlib

    return zlib.crc32(name.lower().encode("utf-8")) & 0x7FFFFFFF
