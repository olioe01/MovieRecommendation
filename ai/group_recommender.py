"""Közös filmnézés: több profil ízlésének összehangolása.

Nem csak az átlagot maximalizáljuk: minden résztvevőre kiszámoljuk a
várható értékelést, és büntetjük („misery penalty”) azokat a filmeket,
amelyek valakinek várhatóan a kényelmi küszöb alatt tetszenének. Szigorú
beállításnál a nagyon rossz várható értékelésű filmek ki is esnek (vétó).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ai.preference_model import TasteProfile
from ai.recommender import Recommender, RecommendationRequest, to_display_score


@dataclass
class GroupMember:
    profile: TasteProfile
    name: str
    weight: float = 1.0
    rating_model: object = None


@dataclass
class MemberFit:
    user_id: int
    name: str
    predicted_rating: float
    personal_score: float     # 0–100, az illető saját rangsorában
    top_reason: str
    low_data: bool


@dataclass
class GroupRecommendation:
    movie_id: int
    title: str
    group_score: float
    members: list[MemberFit] = field(default_factory=list)
    min_predicted: float = 0.0
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    verified_tags: list[str] = field(default_factory=list)
    estimated_tags: list[str] = field(default_factory=list)


class GroupRecommender:
    def __init__(self, recommender: Recommender) -> None:
        self.recommender = recommender

    def recommend(self, members: list[GroupMember], request: RecommendationRequest,
                  strictness: float = 0.5, comfort_rating: float = 6.5, veto_rating: float = 4.5,
                  exclude_seen_by_any: bool = True) -> list[GroupRecommendation]:
        if len(members) < 2:
            raise ValueError("A közös ajánláshoz legalább két profil szükséges.")
        rec = self.recommender
        cat = rec.catalog
        candidate_sets = [set(rec.candidate_rows(m.profile, request).tolist()) for m in members]
        if exclude_seen_by_any:
            common = set.intersection(*candidate_sets)
        else:
            common = set.union(*candidate_sets)
            # Az elutasított filmek továbbra is kiesnek.
            for m in members:
                common -= set(cat.rows_for(m.profile.dismissed).tolist())
        rows = np.array(sorted(common), dtype=np.int64)
        if rows.size == 0:
            return []

        weights = np.array([max(m.weight, 0.0) for m in members], dtype=float)
        weights = weights / weights.sum() if weights.sum() > 0 else np.full(len(members), 1 / len(members))

        satisfactions, predictions, scored_list = [], [], []
        for member in members:
            scored = rec.score(member.profile, request, rows=rows, rating_model=member.rating_model)
            pred = scored.predicted
            satisfaction = 0.6 * np.tanh(scored.final / 2.0) + 0.4 * np.tanh((pred - 6.0) / 2.0)
            satisfactions.append(satisfaction)
            predictions.append(pred)
            scored_list.append(scored)
        S = np.vstack(satisfactions)          # (tagok, jelöltek)
        P = np.vstack(predictions)

        strictness = float(np.clip(strictness, 0.0, 1.0))
        mean_satisfaction = weights @ S
        misery = weights @ (np.clip(comfort_rating - P, 0.0, None) ** 2) / 4.0
        least = S.min(axis=0)
        group = mean_satisfaction - strictness * 1.5 * misery + strictness * 0.4 * least
        if strictness >= 0.5:
            group = np.where(P.min(axis=0) < veto_rating, -np.inf, group)

        valid = np.isfinite(group)
        if not valid.any():
            return []
        order = [int(i) for i in np.argsort(-group) if np.isfinite(group[i])][: request.limit]
        finite = group[valid]
        z = (group - finite.mean()) / (finite.std() + 1e-9)

        results = []
        for i in order:
            row = int(rows[i])
            fits = []
            for k, member in enumerate(members):
                reasons, _ = rec.explain(member.profile, row, scored_list[k], i, request)
                fits.append(MemberFit(
                    user_id=member.profile.user_id, name=member.name,
                    predicted_rating=round(float(P[k, i]), 1),
                    personal_score=round(float(to_display_score(scored_list[k].final[i])), 1),
                    top_reason=reasons[0] if reasons else "",
                    low_data=member.profile.n_ratings < 5))
            min_pred = float(P[:, i].min())
            spread = float(P[:, i].max() - min_pred)
            reasons = ["Várható értékelések: " + ", ".join(f"{f.name} {f.predicted_rating:.1f}" for f in fits)]
            if spread < 1.0:
                reasons.append("A résztvevők várható értékelése közel azonos – kiegyensúlyozott választás.")
            warnings = []
            if min_pred < comfort_rating:
                weakest = min(fits, key=lambda f: f.predicted_rating)
                warnings.append(f"{weakest.name} számára kevésbé illeszkedő (várhatóan {weakest.predicted_rating:.1f}).")
            if any(f.low_data for f in fits):
                warnings.append("Valamelyik résztvevőnek még kevés értékelése van – a becslés bizonytalanabb.")
            verified, estimated = rec.tags(row)
            results.append(GroupRecommendation(
                movie_id=int(cat.ids[row]), title=cat.titles[row],
                group_score=round(float(to_display_score(z[i])), 1), members=fits,
                min_predicted=round(min_pred, 1), reasons=reasons, warnings=warnings,
                verified_tags=verified, estimated_tags=estimated))
        return results
