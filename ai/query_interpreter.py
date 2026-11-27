"""Magyar nyelvű szabadszöveges filmkérések helyi értelmezése.

Az ``all-MiniLM-L6-v2`` modell elsősorban angol szövegen tanult, ezért a
magyar kérést egy determinisztikus, filmes szókincsre épülő szótárral angol
kulcskifejezésekre bővítjük, majd az eredeti szöveggel együtt embeddeljük.
A szótár emellett hangulatokat, műfajokat, évtizedet és hosszt is felismer,
tagadással („ne legyen horror”, „horror nélkül”) együtt. Külső szolgáltatás
nincs: minden helyben fut.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional

from core.constants import (
    GENRE_ACTION,
    GENRE_ADVENTURE,
    GENRE_ANIMATION,
    GENRE_COMEDY,
    GENRE_CRIME,
    GENRE_DOCUMENTARY,
    GENRE_DRAMA,
    GENRE_FAMILY,
    GENRE_FANTASY,
    GENRE_HISTORY,
    GENRE_HORROR,
    GENRE_MUSIC,
    GENRE_MYSTERY,
    GENRE_ROMANCE,
    GENRE_SCIFI,
    GENRE_THRILLER,
    GENRE_WAR,
    GENRE_WESTERN,
)


@dataclass(frozen=True)
class LexiconEntry:
    patterns: tuple[str, ...]      # ékezet nélküli, kisbetűs szótövek
    english: str
    mood: Optional[str] = None
    genre: Optional[int] = None
    label: str = ""


LEXICON: list[LexiconEntry] = [
    LexiconEntry(("romantik", "szerelm", "romanc"), "romantic love story", "romantic", GENRE_ROMANCE, "romantikus"),
    LexiconEntry(("vicces", "humor", "komedi", "nevet", "mulatsag"), "funny comedy", "funny", GENRE_COMEDY, "vicces"),
    LexiconEntry(("pszichologiai thriller", "pszicho"), "psychological thriller mind games", "psych_thriller", None,
                 "pszichológiai"),
    LexiconEntry(("thriller", "feszult", "feszultseg"), "suspenseful thriller", None, GENRE_THRILLER, "thriller"),
    LexiconEntry(("fordulat", "csavar", "twist", "meglepo"), "shocking plot twist surprise ending", "plot_twist",
                 None, "fordulat"),
    LexiconEntry(("elgondolkodtat", "filozof", "egzisztencial", "melyenszanto"),
                 "thought-provoking philosophical", "thought_provoking", None, "elgondolkodtató"),
    LexiconEntry(("elvont", "szurrealis", "absztrakt", "alomszeru", "kiserleti"),
                 "surreal abstract dreamlike", "abstract", None, "elvont"),
    LexiconEntry(("sotet", "nyomaszt", "komor", "depresszi", "nyugtalanito", "felkavaro"),
                 "dark bleak disturbing", "dark", None, "sötét"),
    LexiconEntry(("erzelm", "meghato", "szomoru", "konnyfakaszto", "sirni"),
                 "emotional moving tear-jerker", "emotional", None, "érzelmes"),
    LexiconEntry(("konnyed", "lazit", "feel good", "feel-good", "vidam", "kikapcsol"),
                 "light-hearted feel-good fun", "light", None, "könnyed"),
    LexiconEntry(("misztikus", "rejtely", "titokzatos", "termeszetfeletti"),
                 "mysterious enigmatic supernatural", "mysterious", GENRE_MYSTERY, "misztikus"),
    LexiconEntry(("akcio", "loveold", "lovold", "robban", "uldoz", "harc"),
                 "action-packed fights chases explosions", "action", GENRE_ACTION, "akció"),
    LexiconEntry(("kiszamithatatlan", "varatlan"), "unpredictable unexpected surprises", "unpredictable", None,
                 "kiszámíthatatlan"),
    LexiconEntry(("osszetett", "bonyolult", "komplex", "tobbretegu", "tobbszalu"),
                 "complex intricate multi-layered plot", None, None, "összetett történet"),
    LexiconEntry(("sci-fi", "scifi", "tudomanyos-fantasztikus", "tudomanyos fantasztikus", "urhajo", "urben",
                  "jovo"), "science fiction future space", None, GENRE_SCIFI, "sci-fi"),
    LexiconEntry(("horror", "ijeszt", "remiszto", "felelmetes"), "scary horror", None, GENRE_HORROR,
                 "horror"),
    LexiconEntry(("krimi", "bunugy", "nyomoz", "detektiv", "gyilkossag", "maffia"),
                 "crime detective murder investigation", None, GENRE_CRIME, "krimi"),
    LexiconEntry(("haborus", "haboru"), "war film", None, GENRE_WAR, "háborús"),
    LexiconEntry(("tortenelmi", "kosztumos"), "historical period drama", None, GENRE_HISTORY, "történelmi"),
    LexiconEntry(("animacios", "rajzfilm", "animalt"), "animated film", None, GENRE_ANIMATION, "animációs"),
    LexiconEntry(("csaladi", "gyerek"), "family film for kids", None, GENRE_FAMILY, "családi"),
    LexiconEntry(("fantasy", "varazs", "sarkany", "mesebeli"), "fantasy magic", None, GENRE_FANTASY, "fantasy"),
    LexiconEntry(("dokumentum",), "documentary", None, GENRE_DOCUMENTARY, "dokumentum"),
    LexiconEntry(("zenes", "musical"), "music musical", None, GENRE_MUSIC, "zenés"),
    LexiconEntry(("western", "vadnyugat", "cowboy"), "western cowboys", None, GENRE_WESTERN, "western"),
    LexiconEntry(("kaland",), "adventure journey", None, GENRE_ADVENTURE, "kaland"),
    LexiconEntry(("drama",), "drama", None, GENRE_DRAMA, "dráma"),
    # Témák (csak szemantikai bővítés)
    LexiconEntry(("idoutaz", "idohurok"), "time travel time loop", None, None, "időutazás"),
    LexiconEntry(("baratsag",), "friendship", None, None, "barátság"),
    LexiconEntry(("bosszu",), "revenge", None, None, "bosszú"),
    LexiconEntry(("sorozatgyilkos",), "serial killer", None, None, "sorozatgyilkos"),
    LexiconEntry(("mesterseges intelligencia", "robot", "android"), "artificial intelligence robots", None, None,
                 "MI / robot"),
    LexiconEntry(("zombi",), "zombies", None, None, "zombi"),
    LexiconEntry(("vampir",), "vampires", None, None, "vámpír"),
    LexiconEntry(("kemfilm", "titkosugynok", "kemkedes", "kemthriller"), "spy espionage", None, None, "kém"),
    LexiconEntry(("rablas", "betores", "pancelszekreny"), "heist robbery", None, None, "rablás"),
    LexiconEntry(("borton",), "prison escape", None, None, "börtön"),
    LexiconEntry(("sport",), "sports", None, None, "sport"),
    LexiconEntry(("utazas", "road movie"), "road trip journey", None, None, "utazás"),
    LexiconEntry(("alom", "almok"), "dreams", None, None, "álom"),
    LexiconEntry(("emlekezet", "emlek", "amnezia"), "memory amnesia", None, None, "emlékezet"),
    LexiconEntry(("magany",), "loneliness isolation", None, None, "magány"),
    LexiconEntry(("csalad",), "family relationships", None, None, "család"),
    LexiconEntry(("valosag", "szimulacio"), "nature of reality simulation", None, None, "valóság"),
    LexiconEntry(("parhuzamos", "multiverzum"), "parallel worlds multiverse", None, None, "párhuzamos világok"),
    LexiconEntry(("tulel", "apokalip", "posztapokalip"), "survival post-apocalyptic", None, None, "túlélés"),
]

NEGATION_RE = re.compile(r"\b(ne|nem|nelkul|semmi|semmilyen|kerul\w*|kiveve|utalom)\b")
SPLIT_RE = re.compile(r"[,.;!?]|\bde\b|\bviszont\b|\bes\b|\bmeg\b")


def strip_accents(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch)).lower()


@dataclass
class QueryIntent:
    original: str
    english_expansion: str = ""
    negative_expansion: str = ""
    matched: list[str] = field(default_factory=list)
    negated: list[str] = field(default_factory=list)
    mood_weights: dict[str, float] = field(default_factory=dict)
    genre_boosts: dict[int, float] = field(default_factory=dict)
    year_from: Optional[int] = None
    year_to: Optional[int] = None
    max_runtime: Optional[int] = None
    min_runtime: Optional[int] = None

    @property
    def embedding_text(self) -> str:
        """Amit a helyi modell kap: eredeti szöveg + angol bővítés."""
        if self.english_expansion:
            return f"{self.english_expansion}. {self.original}"
        return self.original

    def describe_hu(self) -> list[str]:
        lines = []
        if self.matched:
            lines.append("Felismert igények: " + ", ".join(self.matched))
        if self.negated:
            lines.append("Kerülendő: " + ", ".join(self.negated))
        if self.year_from or self.year_to:
            lines.append(f"Időszak: {self.year_from or '…'} – {self.year_to or '…'}")
        if self.max_runtime:
            lines.append(f"Legfeljebb {self.max_runtime} perc")
        if self.min_runtime:
            lines.append(f"Legalább {self.min_runtime} perc")
        if not lines:
            lines.append("Nem ismertem fel konkrét kulcsszót – a kérés teljes szövegét szemantikusan hasonlítom.")
        return lines


class QueryInterpreter:
    def __init__(self, lexicon: list[LexiconEntry] = LEXICON) -> None:
        self.lexicon = [e for e in lexicon if e.english]

    def interpret(self, text: str) -> QueryIntent:
        intent = QueryIntent(original=text.strip())
        normalized = strip_accents(text)
        clauses = [c.strip() for c in SPLIT_RE.split(normalized) if c and c.strip()]
        positives: list[str] = []
        negatives: list[str] = []
        for clause in clauses:
            negated = NEGATION_RE.search(clause) is not None
            for entry in self.lexicon:
                if not any(self._match(p, clause) for p in entry.patterns):
                    continue
                if negated:
                    if entry.english not in negatives:
                        negatives.append(entry.english)
                        intent.negated.append(entry.label)
                    if entry.genre:
                        intent.genre_boosts[entry.genre] = -1.0
                    if entry.mood:
                        intent.mood_weights[entry.mood] = min(intent.mood_weights.get(entry.mood, 0.0), -0.5)
                else:
                    if entry.english not in positives:
                        positives.append(entry.english)
                        intent.matched.append(entry.label)
                    if entry.genre and intent.genre_boosts.get(entry.genre, 0) >= 0:
                        intent.genre_boosts[entry.genre] = 1.0
                    if entry.mood:
                        intent.mood_weights[entry.mood] = 1.0
        intent.english_expansion = ", ".join(positives)
        intent.negative_expansion = ", ".join(negatives)
        self._parse_time(normalized, intent)
        return intent

    @staticmethod
    def _match(pattern: str, clause: str) -> bool:
        # Rövid tövek csak szó elején illeszkedjenek (pl. "kem" ne találjon a "kemeny"-re is)
        if len(pattern) <= 4:
            return re.search(rf"\b{re.escape(pattern)}(?:[a-z]{{0,3}})\b", clause) is not None
        return pattern in clause

    @staticmethod
    def _parse_time(text: str, intent: QueryIntent) -> None:
        decade = re.search(r"\b(?:19)?([2-9]0)-?(?:as|es)\s+ev", text)
        if decade:
            start = 1900 + int(decade.group(1))
            intent.year_from, intent.year_to = start, start + 9
        decade_2000 = re.search(r"\b20(00|10|20)-?(?:as|es)\s+ev", text)
        if decade_2000:
            start = 2000 + int(decade_2000.group(1))
            intent.year_from, intent.year_to = start, start + 9
        after = re.search(r"\b(19\d{2}|20\d{2})\s*(?:utan|utani|ota)", text)
        if after:
            intent.year_from = int(after.group(1))
        before = re.search(r"\b(19\d{2}|20\d{2})\s*(?:elott|elotti)", text)
        if before:
            intent.year_to = int(before.group(1))
        if re.search(r"\b(regi|klasszikus)\b", text) and not intent.year_to:
            intent.year_to = 1995
        if re.search(r"\b(uj|friss|mostani|modern|legujabb)\b", text) and not intent.year_from:
            intent.year_from = 2015
        if re.search(r"\brovid\b|\bnem tul hosszu\b", text):
            intent.max_runtime = 105
        elif re.search(r"\bhosszu\b|\beposz", text):
            intent.min_runtime = 140
