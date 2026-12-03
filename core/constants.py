"""Domain-szintű állandók, amelyeket több réteg is használ."""
from __future__ import annotations

from enum import Enum


class ListType(str, Enum):
    """Felhasználói filmlisták típusai."""

    WATCHED = "watched"          # Megnézett (értékeléssel vagy anélkül)
    FAVORITE = "favorite"        # Kedvenc
    WATCHLIST = "watchlist"      # Megnézendő
    DISMISSED = "dismissed"      # „Nem érdekel” – elutasított ajánlás
    INTERESTED = "interested"    # „Érdekel”
    NOT_SEEN = "not_seen"        # Cold start: „nem láttam”


LIST_LABELS_HU = {
    ListType.WATCHED: "Megnézett",
    ListType.FAVORITE: "Kedvenc",
    ListType.WATCHLIST: "Megnézendő",
    ListType.DISMISSED: "Nem érdekel",
    ListType.INTERESTED: "Érdekel",
    ListType.NOT_SEEN: "Nem láttam",
}


class Feedback(str, Enum):
    """Ajánlásokra adott visszajelzések (RecommendationLog.feedback)."""

    INTERESTED = "interested"
    DISMISSED = "dismissed"
    WATCHLIST = "watchlist"
    WATCHED = "watched"
    RATED = "rated"


POSITIVE_FEEDBACK = {Feedback.INTERESTED.value, Feedback.WATCHLIST.value,
                     Feedback.WATCHED.value, Feedback.RATED.value}


# A részletes értékelés szempontjai: (kulcs, magyar címke)
ASPECTS: list[tuple[str, str]] = [
    ("story", "Történet"),
    ("plot_twist", "Plot twist"),
    ("romance", "Romantika"),
    ("humor", "Humor"),
    ("abstraction", "Elvontság"),
    ("psychological_depth", "Pszichológiai mélység"),
    ("excitement", "Izgalom"),
    ("emotional_impact", "Érzelmi hatás"),
    ("character_development", "Karakterfejlődés"),
    ("atmosphere", "Atmoszféra"),
    ("ending", "Befejezés"),
    ("originality", "Eredetiség"),
]
ASPECT_KEYS = [key for key, _ in ASPECTS]
ASPECT_LABELS = dict(ASPECTS)

# Könyveknél ugyanezek, plusz két olvasásra jellemző szempont.
BOOK_ASPECTS: list[tuple[str, str]] = ASPECTS + [
    ("style", "Nyelvezet, stílus"),
    ("readability", "Olvasmányosság"),
]
BOOK_ASPECT_KEYS = [key for key, _ in BOOK_ASPECTS]
ALL_ASPECT_LABELS = dict(BOOK_ASPECTS)


class BookList(str, Enum):
    """Könyves listák."""

    READ = "read"                # Elolvasott (értékeléssel vagy anélkül)
    READING = "reading"          # Most olvasom
    DNF = "dnf"                  # Félbehagytam
    FAVORITE = "favorite"        # Kedvenc
    TO_READ = "to_read"          # Olvasandó
    INTERESTED = "interested"    # Érdekel
    DISMISSED = "dismissed"      # Nem érdekel
    NOT_READ = "not_read"        # Ismerkedésnél: „nem olvastam”


BOOK_LIST_LABELS = {
    BookList.READ: "Elolvasott", BookList.READING: "Most olvasom", BookList.DNF: "Félbehagyott",
    BookList.FAVORITE: "Kedvenc", BookList.TO_READ: "Olvasandó", BookList.INTERESTED: "Érdekel",
    BookList.DISMISSED: "Nem érdekel", BookList.NOT_READ: "Nem olvastam",
}

MIN_SCORE = 1
MAX_SCORE = 10

# TMDB műfajazonosítók (stabilak a TMDB API-ban)
GENRE_ACTION = 28
GENRE_ADVENTURE = 12
GENRE_ANIMATION = 16
GENRE_COMEDY = 35
GENRE_CRIME = 80
GENRE_DOCUMENTARY = 99
GENRE_DRAMA = 18
GENRE_FAMILY = 10751
GENRE_FANTASY = 14
GENRE_HISTORY = 36
GENRE_HORROR = 27
GENRE_MUSIC = 10402
GENRE_MYSTERY = 9648
GENRE_ROMANCE = 10749
GENRE_SCIFI = 878
GENRE_TV_MOVIE = 10770
GENRE_THRILLER = 53
GENRE_WAR = 10752
GENRE_WESTERN = 37
