"""Hangulatok és értékelési szempontok („facetek”) filmes jellemzőkké alakítása.

Minden facethez tartozik
  * egy angol horgonymondat, amelyet a helyi embeddingmodell vektorrá alakít
    (→ *becsült* szemantikai illeszkedés),
  * TMDB-műfajok, illetve kizáró műfajok (→ *ellenőrzött* adat),
  * TMDB-kulcsszó-minták (→ *ellenőrzött* adat).

A felületen a kettőt szigorúan megkülönböztetjük: a szemantikai becslés
soha nem jelenik meg tényként.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Sequence

import numpy as np

from core.constants import (
    ASPECT_LABELS,
    GENRE_ACTION,
    GENRE_ADVENTURE,
    GENRE_ANIMATION,
    GENRE_COMEDY,
    GENRE_CRIME,
    GENRE_DRAMA,
    GENRE_FAMILY,
    GENRE_FANTASY,
    GENRE_HORROR,
    GENRE_MYSTERY,
    GENRE_ROMANCE,
    GENRE_SCIFI,
    GENRE_THRILLER,
    GENRE_WAR,
)


@dataclass(frozen=True)
class Facet:
    key: str
    label: str
    anchor: str
    genres: tuple[int, ...] = ()
    anti_genres: tuple[int, ...] = ()
    keyword_patterns: tuple[str, ...] = ()


MOODS: list[Facet] = [
    Facet("romantic", "Romantikus", "a romantic love story about falling in love and relationships",
          (GENRE_ROMANCE,), (GENRE_HORROR,), ("love", "romance", "romantic", "lovers", "wedding")),
    Facet("funny", "Vicces", "a hilarious funny comedy full of jokes and laughs",
          (GENRE_COMEDY,), (GENRE_HORROR, GENRE_WAR), ("comedy", "parody", "satire", "slapstick", "spoof")),
    Facet("psych_thriller", "Pszichológiai thriller",
          "a tense psychological thriller with mind games, paranoia and obsession",
          (GENRE_THRILLER, GENRE_MYSTERY), (GENRE_FAMILY, GENRE_ANIMATION),
          ("psychological", "paranoia", "obsession", "mind game", "psychopath", "manipulation")),
    Facet("plot_twist", "Nagy plot twist",
          "a film with a shocking plot twist ending that changes everything you thought",
          (), (), ("twist", "surprise ending", "unreliable narrator", "plot twist")),
    Facet("thought_provoking", "Elgondolkodtató",
          "a thought-provoking philosophical film about existential questions and the meaning of life",
          (GENRE_DRAMA, GENRE_SCIFI), (), ("philosophy", "existential", "moral dilemma", "meaning of life", "identity")),
    Facet("abstract", "Elvont", "a surreal, abstract, dreamlike and experimental art film",
          (), (GENRE_FAMILY,), ("surreal", "dream", "experimental", "nonlinear", "avant-garde", "metaphysical")),
    Facet("dark", "Sötét és nyomasztó", "a dark, bleak, disturbing and depressing film",
          (GENRE_HORROR, GENRE_THRILLER, GENRE_CRIME), (GENRE_COMEDY, GENRE_FAMILY, GENRE_ANIMATION),
          ("dystopia", "despair", "violence", "nihilism", "serial killer", "torture", "bleak")),
    Facet("emotional", "Érzelmes", "a deeply emotional and moving tear-jerker drama",
          (GENRE_DRAMA, GENRE_ROMANCE), (), ("tragedy", "grief", "loss", "death of", "tearjerker", "illness")),
    Facet("light", "Könnyed", "a light-hearted, feel-good, easy-going fun film",
          (GENRE_COMEDY, GENRE_FAMILY, GENRE_ANIMATION), (GENRE_HORROR, GENRE_WAR),
          ("feel-good", "friendship", "road trip", "holiday", "lighthearted")),
    Facet("mysterious", "Misztikus", "a mysterious and enigmatic story full of secrets and the supernatural",
          (GENRE_MYSTERY, GENRE_FANTASY), (), ("mystery", "supernatural", "secret", "enigma", "occult", "ghost")),
    Facet("action", "Akciódús", "an action-packed film with fights, chases and explosions",
          (GENRE_ACTION, GENRE_ADVENTURE), (), ("martial arts", "shootout", "chase", "explosion", "heist", "fight")),
    Facet("unpredictable", "Kiszámíthatatlan", "an unpredictable film full of unexpected surprises and turns",
          (GENRE_THRILLER, GENRE_MYSTERY), (), ("twist", "nonlinear", "unreliable narrator", "time loop", "surprise")),
]
MOOD_BY_KEY = {m.key: m for m in MOODS}

ASPECT_FACETS: list[Facet] = [
    Facet("story", ASPECT_LABELS["story"], "a film with a rich, intricate and complex story", (), (),
          ("based on novel", "multiple storylines", "nonlinear")),
    Facet("plot_twist", ASPECT_LABELS["plot_twist"], "a shocking plot twist that changes everything", (), (),
          ("twist", "surprise ending", "unreliable narrator")),
    Facet("romance", ASPECT_LABELS["romance"], "a romantic love story", (GENRE_ROMANCE,), (), ("love", "romance")),
    Facet("humor", ASPECT_LABELS["humor"], "a funny comedy with a lot of humor", (GENRE_COMEDY,), (),
          ("comedy", "satire", "parody")),
    Facet("abstraction", ASPECT_LABELS["abstraction"], "a surreal, abstract and dreamlike film", (), (),
          ("surreal", "dream", "experimental", "metaphysical")),
    Facet("psychological_depth", ASPECT_LABELS["psychological_depth"],
          "a film with deep psychological insight into the human mind", (), (),
          ("psychological", "mental illness", "trauma", "psychology")),
    Facet("excitement", ASPECT_LABELS["excitement"], "a thrilling, suspenseful and exciting film",
          (GENRE_THRILLER, GENRE_ACTION), (), ("suspense", "chase", "race against time")),
    Facet("emotional_impact", ASPECT_LABELS["emotional_impact"], "an emotionally powerful and moving film",
          (GENRE_DRAMA,), (), ("tragedy", "grief", "loss")),
    Facet("character_development", ASPECT_LABELS["character_development"],
          "a character study about personal growth and transformation", (GENRE_DRAMA,), (),
          ("coming of age", "character study", "redemption")),
    Facet("atmosphere", ASPECT_LABELS["atmosphere"], "a moody, atmospheric film with striking visuals", (), (),
          ("noir", "atmospheric", "neo-noir", "gothic")),
    Facet("ending", ASPECT_LABELS["ending"], "a film with a memorable and powerful ending", (), (),
          ("twist ending", "open ending", "ambiguous ending", "surprise ending")),
    Facet("originality", ASPECT_LABELS["originality"], "a highly original and unconventional film", (), (),
          ("cult film", "experimental", "avant-garde", "independent film")),
]


class FacetBank:
    """Facet-pontszámok előszámítása a teljes katalógusra.

    ``scores[i, j]``: az i. film illeszkedése a j. facethez (kb. −1 … +1,2).
    ``semantic_z``: a szemantikai (becsült) rész z-pontszáma.
    ``keyword_hits`` / ``genre_hits``: ellenőrzött TMDB-adatokon alapuló jelzők.
    """

    SEMANTIC_WEIGHT = 0.45
    GENRE_WEIGHT = 0.35
    KEYWORD_WEIGHT = 0.35

    def __init__(self, catalog, facets: Sequence[Facet], encode: Callable[[list[str]], np.ndarray]) -> None:
        self.catalog = catalog
        self.facets = list(facets)
        self.keys = [f.key for f in self.facets]
        self.key_index = {k: j for j, k in enumerate(self.keys)}
        n, k = len(catalog), len(self.facets)
        if n == 0:
            self.semantic_z = np.zeros((0, k))
            self.genre_hits = np.zeros((0, k))
            self.keyword_hits = np.zeros((0, k), dtype=bool)
            self.scores = np.zeros((0, k))
            self.matched_keywords: list[dict[int, list[str]]] = [{} for _ in range(k)]
            return
        anchors = np.asarray(encode([f.anchor for f in self.facets]), dtype=np.float32)
        semantic = catalog.vectors @ anchors.T
        std = semantic.std(axis=0)
        self.semantic_z = (semantic - semantic.mean(axis=0)) / np.where(std > 1e-9, std, 1.0)

        self.genre_hits = np.zeros((n, k))
        self.keyword_hits = np.zeros((n, k), dtype=bool)
        self.matched_keywords = [{} for _ in range(k)]
        kw_match_cache: dict[int, list[int]] = {}
        lowered = {kid: name.lower() for kid, name in catalog.keyword_names.items()}
        for j, facet in enumerate(self.facets):
            positive, negative = set(facet.genres), set(facet.anti_genres)
            for i, genres in enumerate(catalog.genres):
                gs = set(genres)
                self.genre_hits[i, j] = (1.0 if gs & positive else 0.0) - (0.8 if gs & negative else 0.0)
        for kid, name in lowered.items():
            kw_match_cache[kid] = [j for j, f in enumerate(self.facets)
                                   if any(p in name for p in f.keyword_patterns)]
        for i, kws in enumerate(catalog.keywords):
            for kid in kws:
                for j in kw_match_cache.get(kid, ()):
                    self.keyword_hits[i, j] = True
                    self.matched_keywords[j].setdefault(i, []).append(catalog.keyword_names[kid])
        self.scores = (self.SEMANTIC_WEIGHT * np.tanh(self.semantic_z / 1.5)
                       + self.GENRE_WEIGHT * self.genre_hits
                       + self.KEYWORD_WEIGHT * self.keyword_hits)

    def weighted_score(self, rows: np.ndarray, weights: dict[str, float]) -> np.ndarray:
        vector = np.zeros(len(self.facets))
        for key, w in weights.items():
            if key in self.key_index:
                vector[self.key_index[key]] = w
        total = float(np.abs(vector).sum())
        if total < 1e-9:
            return np.zeros(len(rows))
        return self.scores[rows] @ vector / total

    def evidence(self, row: int, key: str) -> dict:
        """Mi támasztja alá, hogy a film illik a facethez? (ellenőrzött vs. becsült)"""
        j = self.key_index[key]
        facet = self.facets[j]
        genres = [self.catalog.genre_label(g) for g in self.catalog.genres[row] if g in facet.genres]
        keywords = self.matched_keywords[j].get(row, [])
        return {
            "label": facet.label,
            "genres": genres,
            "keywords": keywords[:3],
            "semantic_z": float(self.semantic_z[row, j]),
            "verified": bool(genres or keywords),
        }
