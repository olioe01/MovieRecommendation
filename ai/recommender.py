"""Személyre szabott, tartalomalapú hibrid ajánlórendszer.

Rangsorolás lépései egy felhasználóra:
 1. jelöltek: a katalógus még nem látott, nem elutasított, szűrőknek megfelelő filmjei;
 2. jellemzők (``ProfileScorer``): koszinusz-hasonlóság a pozitív és negatív
    ízlésprofilhoz, kNN-alapú várható értékelés, műfaj-/rendező-/színész-/
    kulcsszó-affinitás, szempont-preferencia, közösségi minőség, népszerűség;
 3. súlyozott összegzés – kevés adatnál a közösségi/általános jelek, sok
    adatnál a személyes jelek dominálnak (``profile.confidence``);
 4. opcionálisan az aktuális hangulat / szöveges kérés keverése;
 5. MMR-diverzifikáció, majd indoklás a ténylegesen felhasznált jellemzőkből.

A 0–100-as pontszám relatív rangsorolási érték, nem kalibrált valószínűség.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

from ai.facets import MOOD_BY_KEY, FacetBank
from ai.preference_model import ProfileScorer, TasteProfile
from ai.query_interpreter import QueryIntent, QueryInterpreter


@dataclass
class RecommendationRequest:
    limit: int = 20
    mood_weights: dict[str, float] = field(default_factory=dict)
    query: Optional[str] = None
    context_weight: float = 0.5           # 0 = csak tanult ízlés, 1 = csak az aktuális igény
    genre_ids: tuple[int, ...] = ()       # legalább az egyik műfaj legyen meg
    exclude_genre_ids: tuple[int, ...] = ()
    person_ids: tuple[int, ...] = ()      # csak ezekkel a színészekkel/rendezőkkel készült filmek
    year_from: Optional[int] = None
    year_to: Optional[int] = None
    min_vote_average: Optional[float] = None
    min_vote_count: int = 0
    max_runtime: Optional[int] = None
    min_runtime: Optional[int] = None
    include_watchlist: bool = True
    exclude_ids: frozenset[int] = frozenset()
    diversify: bool = True
    diversity: float = 0.2                # MMR: 0 = nincs, 1 = csak változatosság
    context: str = "personal"
    media_type: str = "movie"             # mit ajánljon: "movie" | "tv" | "all"
    profile_source: str = "all"           # milyen adatokból tanuljon: "all" | "movie" | "tv"


@dataclass(frozen=True)
class Vocab:
    """Az indoklások szóhasználata (filmek/sorozatok vagy könyvek)."""

    item: str = "film"                       # „… ez a film”
    item_plural_poss: str = "filmjeidhez"    # „Hasonló a nagyra értékelt filmjeidhez”
    item_count: str = "film"                 # „(3 film)”
    item_acc_poss: str = "filmjét"           # „4 filmjét átlagosan …”
    item_to: str = "filmhez"                 # „hasonlóság a(z) X filmhez”
    item_onto: str = "filmre"                # „Hasonlít a gyengébbre értékelt X filmre”
    creator: str = "Rendező"
    creator_work: str = "A keresett rendező filmje: "
    same_creator: str = "Ugyanaz a rendező: "
    source: str = "TMDB"
    keyword: str = "TMDB-kulcsszó"
    keywords: str = "TMDB-kulcsszavak"
    themes_from: str = "Kedvelt témák a filmjeid alapján (TMDB-kulcsszavak): "
    cold_start: str = ("Még kevés értékelésed van, ezért az ajánlás nagyobb részben a közösségi "
                       "értékelésen és a megadott műfajokon alapul.")


MOVIE_VOCAB = Vocab()
TV_VOCAB = Vocab(item="sorozat", item_plural_poss="sorozataidhoz", item_count="sorozat",
                 item_acc_poss="sorozatát", item_to="sorozathoz", item_onto="sorozatra", creator="Alkotó",
                 creator_work="A keresett alkotó sorozata: ", same_creator="Ugyanaz az alkotó: ",
                 themes_from="Kedvelt témák a sorozataid alapján (TMDB-kulcsszavak): ")


@dataclass
class Recommendation:
    movie_id: int
    title: str
    score: float                    # 0–100, relatív rangsorolási érték
    raw_score: float
    predicted_rating: Optional[float]
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    similar_liked: list[dict] = field(default_factory=list)
    verified_tags: list[str] = field(default_factory=list)
    estimated_tags: list[str] = field(default_factory=list)
    components: dict[str, float] = field(default_factory=dict)

    def to_log(self, rank: int) -> dict:
        return {"movie_id": self.movie_id, "score": self.score, "rank": rank,
                "predicted_rating": self.predicted_rating, "reasons": self.reasons}


@dataclass
class ScoredCandidates:
    rows: np.ndarray
    final: np.ndarray            # z-normalizált összpontszám
    base: np.ndarray             # tanult ízlés szerinti pontszám (z)
    context: Optional[np.ndarray]
    predicted: np.ndarray        # várható értékelés 1–10 (becslés)
    features: dict[str, np.ndarray]
    contributions: dict[str, np.ndarray]
    intent: Optional[QueryIntent] = None


def _z(values: np.ndarray) -> np.ndarray:
    if values.size == 0:
        return values
    std = float(values.std())
    if std < 1e-9:
        return np.zeros_like(values)
    return (values - values.mean()) / std


def to_display_score(z: np.ndarray | float) -> np.ndarray | float:
    """z-pontszám → 0–100 skála (monoton, nem valószínűség)."""
    return 50.0 + 50.0 * np.tanh(np.asarray(z) / 2.0)


class Recommender:
    # A személyes komponensek súlyai (tanult ízlés)
    PERSONAL_WEIGHTS = {
        "semantic": 0.9, "rating": 0.9, "genre": 0.5, "director": 0.35,
        "cast": 0.25, "keyword": 0.3, "aspect": 0.3,
    }

    def __init__(self, catalog, scorer: ProfileScorer, mood_bank: FacetBank,
                 encode_query: Callable[[str], np.ndarray],
                 interpreter: Optional[QueryInterpreter] = None, vocab: Vocab = MOVIE_VOCAB) -> None:
        self.catalog = catalog
        self.vocab = vocab
        self.scorer = scorer
        self.mood_bank = mood_bank
        self.encode_query = encode_query
        self.interpreter = interpreter or QueryInterpreter()

    # --- Jelöltek ----------------------------------------------------------------
    def candidate_rows(self, profile: TasteProfile, request: RecommendationRequest,
                       intent: Optional[QueryIntent] = None) -> np.ndarray:
        cat = self.catalog
        n = len(cat)
        if n == 0:
            return np.zeros(0, dtype=np.int64)
        mask = np.ones(n, dtype=bool)
        if request.media_type == "movie":
            mask &= ~cat.is_tv
        elif request.media_type == "tv":
            mask &= cat.is_tv
        excluded = set(profile.seen_ids) | set(profile.dismissed) | set(request.exclude_ids)
        if not request.include_watchlist:
            excluded |= profile.watchlist
        rows = cat.rows_for(excluded)
        mask[rows] = False

        year_from = request.year_from or (intent.year_from if intent else None)
        year_to = request.year_to or (intent.year_to if intent else None)
        max_runtime = request.max_runtime or (intent.max_runtime if intent else None)
        min_runtime = request.min_runtime or (intent.min_runtime if intent else None)
        with np.errstate(invalid="ignore"):
            if year_from:
                mask &= cat.years >= year_from
            if year_to:
                mask &= cat.years <= year_to
            if max_runtime:
                mask &= ~(cat.runtime > max_runtime)
            if min_runtime:
                mask &= cat.runtime >= min_runtime
            if request.min_vote_average:
                mask &= cat.vote_average >= request.min_vote_average
            if request.min_vote_count:
                mask &= np.nan_to_num(cat.vote_count) >= request.min_vote_count
        if request.person_ids:
            wanted_people = set(request.person_ids)
            for i in np.flatnonzero(mask):
                if not (wanted_people & set(cat.cast[i]) or wanted_people & set(cat.directors[i])):
                    mask[i] = False
        # A szöveges kérésben kifejezetten tiltott műfajok („ne legyen horror”) kizáró szűrők.
        negated = {g for g, v in intent.genre_boosts.items() if v < 0} if intent else set()
        if request.genre_ids or request.exclude_genre_ids or negated:
            wanted, unwanted = set(request.genre_ids), set(request.exclude_genre_ids) | negated
            for i in np.flatnonzero(mask):
                gs = set(cat.genres[i])
                if (wanted and not gs & wanted) or gs & unwanted:
                    mask[i] = False
        return np.flatnonzero(mask)

    # --- Pontozás ----------------------------------------------------------------
    def score(self, profile: TasteProfile, request: RecommendationRequest,
              rows: Optional[np.ndarray] = None, shown_counts: Optional[dict[int, int]] = None,
              rating_model=None) -> ScoredCandidates:
        intent = self.interpreter.interpret(request.query) if request.query else None
        if rows is None:
            rows = self.candidate_rows(profile, request, intent)
        f = self.scorer.features(profile, rows)
        predicted = f["baseline_pred"]
        if rating_model is not None and rows.size:
            predicted = rating_model.predict(f)

        w = self.PERSONAL_WEIGHTS
        semantic = np.zeros(rows.size)
        if profile.positive_vector is not None:
            semantic = semantic + _z(f["sim_pos"])
        if profile.negative_vector is not None:
            semantic = semantic - 0.6 * _z(f["sim_neg"])
        contributions = {
            "semantic": w["semantic"] * np.tanh(semantic / 2.0),
            "rating": w["rating"] * np.tanh((predicted - profile.mean_rating) / 2.0),
            "genre": w["genre"] * np.tanh(f["genre_aff"]),
            "director": w["director"] * np.tanh(f["director_aff"]),
            "cast": w["cast"] * np.tanh(f["cast_aff"]),
            "keyword": w["keyword"] * np.tanh(f["keyword_aff"]),
            "aspect": w["aspect"] * f["aspect_bonus"],
        }
        personal = sum(contributions.values())
        general = 0.6 * np.tanh(f["quality"]) + 0.2 * np.tanh(f["popularity"])
        c = profile.confidence
        contributions = {k: c * v for k, v in contributions.items()}
        contributions["community"] = (1 - c) * general + 0.25 * np.tanh(f["quality"])
        contributions["explicit_genre"] = 0.6 * f["explicit_genre"]

        feedback = np.zeros(rows.size)
        if shown_counts:
            ids = self.catalog.ids[rows]
            feedback -= 0.05 * np.array([min(shown_counts.get(int(m), 0), 6) for m in ids])
        if profile.interested or profile.watchlist:
            positive = profile.interested | profile.watchlist
            feedback += 0.1 * np.isin(self.catalog.ids[rows], list(positive))
        contributions["feedback"] = feedback

        base = c * personal + contributions["community"] + contributions["explicit_genre"] + feedback
        base_z = _z(base)

        context = self._context_score(rows, request, intent)
        if context is not None:
            cw = float(np.clip(request.context_weight, 0.0, 1.0))
            final = (1 - cw) * base_z + cw * _z(context)
        else:
            final = base_z
        return ScoredCandidates(rows=rows, final=final, base=base_z, context=context, predicted=predicted,
                                features=f, contributions=contributions, intent=intent)

    def _context_score(self, rows: np.ndarray, request: RecommendationRequest,
                       intent: Optional[QueryIntent]) -> Optional[np.ndarray]:
        parts: list[np.ndarray] = []
        mood_weights = {k: v for k, v in request.mood_weights.items() if abs(v) > 1e-6}
        if mood_weights:
            parts.append(_z(self.mood_bank.weighted_score(rows, mood_weights)))
        if intent is not None and rows.size:
            vectors = self.catalog.vectors[rows]
            q = self.encode_query(intent.embedding_text)
            query_score = _z(vectors @ q)
            if intent.negative_expansion:
                query_score = query_score - 0.5 * _z(vectors @ self.encode_query(intent.negative_expansion))
            if intent.genre_boosts:
                boost = np.zeros(rows.size)
                for i, r in enumerate(rows):
                    gs = self.catalog.genres[r]
                    boost[i] = sum(v if v > 0 else 1.5 * v for g, v in intent.genre_boosts.items() if g in gs)
                query_score = query_score + 0.6 * boost
            if intent.mood_weights:
                query_score = query_score + 0.5 * _z(self.mood_bank.weighted_score(rows, intent.mood_weights))
            parts.append(_z(query_score))
        if not parts:
            return None
        return sum(parts) / len(parts)

    # --- Ajánlás -------------------------------------------------------------------
    def recommend(self, profile: TasteProfile, request: RecommendationRequest,
                  shown_counts: Optional[dict[int, int]] = None, rating_model=None) -> list[Recommendation]:
        scored = self.score(profile, request, shown_counts=shown_counts, rating_model=rating_model)
        if scored.rows.size == 0:
            return []
        order = self._select(scored, request)
        return [self._build(profile, scored, i, request) for i in order]

    def _select(self, scored: ScoredCandidates, request: RecommendationRequest) -> list[int]:
        limit = request.limit
        ranked = np.argsort(-scored.final)
        if not request.diversify or request.diversity <= 0:
            return [int(i) for i in ranked[:limit]]
        pool = ranked[: max(limit * 5, 50)]
        vectors = self.catalog.vectors[scored.rows[pool]]
        rel = scored.final[pool]
        rel = (rel - rel.min()) / (rel.max() - rel.min() + 1e-9)
        lam = 1.0 - float(np.clip(request.diversity, 0.0, 0.9))
        selected: list[int] = []
        max_sim = np.zeros(len(pool))
        available = np.ones(len(pool), dtype=bool)
        while len(selected) < min(limit, len(pool)):
            mmr = lam * rel - (1 - lam) * max_sim
            mmr[~available] = -np.inf
            j = int(np.argmax(mmr))
            selected.append(j)
            available[j] = False
            max_sim = np.maximum(max_sim, vectors @ vectors[j])
        return [int(pool[j]) for j in selected]

    def _build(self, profile: TasteProfile, scored: ScoredCandidates, i: int,
               request: RecommendationRequest) -> Recommendation:
        row = int(scored.rows[i])
        cat = self.catalog
        movie_id = int(cat.ids[row])
        components = {k: float(v[i]) for k, v in scored.contributions.items()}
        if scored.context is not None:
            components["context"] = float(scored.context[i])
        reasons, warnings = self.explain(profile, row, scored, i, request)
        neighbors = self.scorer.neighbors(profile, row)
        verified, estimated = self.tags(row)
        has_personal_data = profile.n_ratings > 0
        return Recommendation(
            movie_id=movie_id, title=cat.titles[row],
            score=round(float(to_display_score(scored.final[i])), 1),
            raw_score=float(scored.final[i]),
            predicted_rating=round(float(scored.predicted[i]), 1) if has_personal_data else None,
            reasons=reasons, warnings=warnings,
            similar_liked=[{"movie_id": m, "title": cat.titles[cat.index[m]], "user_score": s,
                            "similarity": round(sim, 2)} for m, s, sim in neighbors],
            verified_tags=verified, estimated_tags=estimated, components=components,
        )

    # --- Indoklás ------------------------------------------------------------------
    def vocab_for(self, row: int) -> Vocab:
        """Filmes katalógusban a sorozatokról sorozatként beszélünk."""
        if self.vocab is MOVIE_VOCAB and bool(self.catalog.is_tv[row]):
            return TV_VOCAB
        return self.vocab

    def tags(self, row: int, top: int = 3) -> tuple[list[str], list[str]]:
        """Hangulati címkék: TMDB-adatokkal alátámasztott vs. csak szemantikailag becsült."""
        verified, estimated = [], []
        bank = self.mood_bank
        if bank is None or len(self.catalog) == 0:
            return verified, estimated
        order = np.argsort(-bank.scores[row])
        for j in order[: top + 2]:
            if bank.scores[row, j] < 0.45:
                continue
            key = bank.keys[j]
            ev = bank.evidence(row, key)
            if ev["keywords"]:
                verified.append(f"{ev['label']} ({self.vocab.keyword}: {', '.join(ev['keywords'][:2])})")
            elif ev["genres"]:
                verified.append(f"{ev['label']} (műfaj: {', '.join(ev['genres'][:2])})")
            elif ev["semantic_z"] > 1.2:
                estimated.append(ev["label"])
        return verified[:top], estimated[:top]

    def explain(self, profile: TasteProfile, row: int, scored: ScoredCandidates, i: int,
                request: RecommendationRequest) -> tuple[list[str], list[str]]:
        cat = self.catalog
        v = self.vocab_for(row)
        reasons: list[str] = []
        warnings: list[str] = []
        contrib = {k: float(v[i]) for k, v in scored.contributions.items()}

        if scored.context is not None and request.mood_weights:
            mood_bits = []
            for key, weight in sorted(request.mood_weights.items(), key=lambda x: -x[1]):
                if weight <= 0 or key not in MOOD_BY_KEY:
                    continue
                ev = self.mood_bank.evidence(row, key)
                if ev["keywords"]:
                    mood_bits.append(f"{ev['label']} – {self.vocab.keyword}: {', '.join(ev['keywords'][:2])}")
                elif ev["genres"]:
                    mood_bits.append(f"{ev['label']} – műfaj: {', '.join(ev['genres'][:2])}")
                elif ev["semantic_z"] > 0.8:
                    mood_bits.append(f"{ev['label']} – a leírás alapján (szemantikai becslés)")
                if len(mood_bits) >= 2:
                    break
            if mood_bits:
                reasons.append("Illik a választott hangulathoz: " + "; ".join(mood_bits))
        if scored.intent is not None and scored.context is not None and float(scored.context[i]) > 0.5:
            reasons.append("A leírás, a műfajok és a kulcsszavak szemantikailag illeszkednek a szöveges kérésedhez.")

        if request.person_ids:
            wanted_people = set(request.person_ids)
            directors = [cat.person_names.get(p, "?") for p in cat.directors[row] if p in wanted_people]
            actors = [cat.person_names.get(p, "?") for p in cat.cast[row] if p in wanted_people]
            if directors:
                reasons.append(v.creator_work + ", ".join(directors))
            if actors:
                reasons.append("Szerepel benne: " + ", ".join(actors))

        neighbors = self.scorer.neighbors(profile, row)
        if neighbors:
            names = ", ".join(f"{cat.titles[cat.index[m]]} ({s:g}/10)" for m, s, _ in neighbors[:3])
            reasons.append(f"Hasonló a nagyra értékelt {v.item_plural_poss}: {names}")

        liked_genres = []
        for g in cat.genres[row]:
            aff = profile.genre_affinity.get(g, 0.0)
            stats = profile.genre_stats.get(g)
            if aff > 0.25 and stats and stats[0] >= 2:
                liked_genres.append(f"{cat.genre_label(g)} (átlagod {stats[1]:.1f}, {stats[0]} {v.item_count})")
        if liked_genres:
            reasons.append("Átlag felett értékelt műfaj: " + ", ".join(liked_genres[:2]))
        explicit_liked = [cat.genre_label(g) for g in cat.genres[row] if profile.explicit_genres.get(g, 0) > 0]
        if explicit_liked:
            reasons.append("Kedvelt műfajként jelölted: " + ", ".join(explicit_liked))

        for d in cat.directors[row]:
            stats = profile.director_stats.get(d)
            if stats and profile.director_affinity.get(d, 0) > 0.2:
                reasons.append(f"{v.creator}: {cat.person_names.get(d, '?')} – {stats[0]} {v.item_acc_poss} átlagosan "
                               f"{stats[1]:.1f}-re értékelted")
                break
        actor_bits = []
        for a in cat.cast[row][:5]:
            stats = profile.cast_stats.get(a)
            if stats and profile.cast_affinity.get(a, 0) > 0.2:
                actor_bits.append(f"{cat.person_names.get(a, '?')} ({stats[0]} film, átlag {stats[1]:.1f})")
        if actor_bits:
            reasons.append("Kedvelt szereplő: " + ", ".join(actor_bits[:2]))

        shared_kw = [cat.keyword_names.get(k, "") for k in cat.keywords[row]
                     if profile.keyword_affinity.get(k, 0) > 0.2 and profile.keyword_stats.get(k, (0,))[0] >= 2]
        if shared_kw:
            reasons.append(v.themes_from + ", ".join(shared_kw[:4]))

        if contrib.get("aspect", 0) > 0.08 and profile.aspect_preference:
            top_aspects = sorted(profile.aspect_preference.items(), key=lambda x: -x[1])[:2]
            from core.constants import ALL_ASPECT_LABELS as ASPECT_LABELS
            labels = ", ".join(ASPECT_LABELS.get(k, k) for k, v in top_aspects if v > 0)
            if labels:
                reasons.append(f"A részletes értékeléseid szerint fontos neked: {labels} – "
                               f"ez a {v.item} ezekben erősnek tűnik (becslés)")

        if contrib.get("explicit_genre", 0) < 0:
            disliked = [cat.genre_label(g) for g in cat.genres[row] if profile.explicit_genres.get(g, 0) < 0]
            if disliked:
                warnings.append("Nem kedvelt műfajként jelölted: " + ", ".join(disliked))
        disliked_match = self.scorer.closest_disliked(profile, row)
        if disliked_match:
            m, s, sim = disliked_match
            warnings.append(f"Hasonlít a gyengébbre értékelt {cat.titles[cat.index[m]]} {v.item_onto} ({s:g}/10)")

        votes = cat.vote_count[row]
        avg = cat.vote_average[row]
        if cat.quality_z[row] > 0.8 and np.isfinite(avg) and np.isfinite(votes):
            count = f"{int(votes):,}".replace(",", " ")
            reasons.append(f"Kiemelkedő közösségi értékelés: {avg:.1f}/10 ({count} szavazat, {v.source})")
        if profile.confidence < 0.4:
            reasons.append(v.cold_start)
        if not reasons:
            reasons.append("Általános illeszkedés az eddigi értékeléseidhez (gyenge jel).")
        return reasons, warnings

    # --- Hasonló filmek ------------------------------------------------------------
    def similar_to(self, movie_id: int, profile: Optional[TasteProfile], limit: int = 12,
                   personal_weight: float = 0.25) -> list[Recommendation]:
        cat = self.catalog
        seed = cat.row(movie_id)
        if seed is None:
            return []
        media = "tv" if cat.is_tv[seed] else "movie"  # filmhez filmet, sorozathoz sorozatot
        request = RecommendationRequest(limit=limit, diversify=False, context="similar",
                                        exclude_ids=frozenset({movie_id}), media_type=media)
        if profile is None:
            rows = np.array([r for r in range(len(cat)) if r != seed and cat.is_tv[r] == cat.is_tv[seed]],
                            dtype=np.int64)
            sims = cat.vectors[rows] @ cat.vectors[seed]
            order = np.argsort(-sims)[:limit]
            return [self._similar_item(seed, int(rows[j]), float(sims[j]), None, float(_z(sims)[j])) for j in order]
        scored = self.score(profile, request)
        if scored.rows.size == 0:
            return []
        sims = cat.vectors[scored.rows] @ cat.vectors[seed]
        final = (1 - personal_weight) * _z(sims) + personal_weight * scored.base
        order = np.argsort(-final)[:limit]
        return [self._similar_item(seed, int(scored.rows[j]), float(sims[j]),
                                   float(scored.predicted[j]) if profile.n_ratings else None, float(final[j]))
                for j in order]

    def _similar_item(self, seed: int, row: int, sim: float, predicted: Optional[float],
                      final: float) -> Recommendation:
        cat = self.catalog
        v = self.vocab_for(seed)
        reasons = [f"Szemantikai hasonlóság a(z) {cat.titles[seed]} {v.item_to}: {sim:.2f} (koszinusz)"]
        shared_genres = [cat.genre_label(g) for g in cat.genres[row] if g in cat.genres[seed]]
        if shared_genres:
            reasons.append("Közös műfajok: " + ", ".join(shared_genres))
        shared_kw = [cat.keyword_names.get(k, "") for k in cat.keywords[row] if k in set(cat.keywords[seed])]
        if shared_kw:
            reasons.append(f"Közös {v.keywords}: " + ", ".join(shared_kw[:5]))
        shared_dir = [cat.person_names.get(d, "?") for d in cat.directors[row] if d in cat.directors[seed]]
        if shared_dir:
            reasons.append(v.same_creator + ", ".join(shared_dir))
        verified, estimated = self.tags(row)
        return Recommendation(movie_id=int(cat.ids[row]), title=cat.titles[row],
                              score=round(float(to_display_score(final)), 1), raw_score=final,
                              predicted_rating=round(predicted, 1) if predicted is not None else None,
                              reasons=reasons, verified_tags=verified, estimated_tags=estimated,
                              components={"similarity": sim})
