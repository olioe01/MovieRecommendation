"""Statisztikák: megfigyelt preferenciák (közvetlenül az értékelésekből) és
becsült preferenciák (a tanult ízlésprofilból) külön-külön."""
from __future__ import annotations

from collections import Counter, defaultdict

import numpy as np
import pandas as pd

from core.constants import ASPECT_LABELS, POSITIVE_FEEDBACK, ListType
from core.media import matches
from database.connection import Database
from database.repositories import ListRepository, RatingRepository, RecommendationLogRepository


class StatsService:
    def __init__(self, db: Database, recommendations) -> None:
        self.db = db
        self.recommendations = recommendations

    def _ratings(self, user_id: int, media: str | None = None):
        """``media``: "movie" | "tv" | None (mind) – a filmek és sorozatok statisztikája külön."""
        with self.db.session() as session:
            return [r for r in RatingRepository(session).for_user(user_id) if matches(r.movie_id, media)]

    def overview(self, user_id: int, media: str | None = None) -> dict:
        ratings = self._ratings(user_id, media)
        with self.db.session() as session:
            lists = ListRepository(session)

            def ids(list_type: ListType) -> set[int]:
                return {m for m in lists.movie_ids(user_id, list_type.value) if matches(m, media)}

            watched = ids(ListType.WATCHED) | {r.movie_id for r in ratings}
            favorites = ids(ListType.FAVORITE)
            watchlist = ids(ListType.WATCHLIST)
            dismissed = ids(ListType.DISMISSED)
        scores = [r.score for r in ratings]
        return {
            "watched": len(watched), "rated": len(ratings),
            "mean": float(np.mean(scores)) if scores else None,
            "std": float(np.std(scores)) if len(scores) > 1 else None,
            "favorites": len(favorites), "watchlist": len(watchlist), "dismissed": len(dismissed),
            "reviews": sum(1 for r in ratings if r.review),
            "detailed": sum(1 for r in ratings if r.aspects),
        }

    def rating_distribution(self, user_id: int, media: str | None = None) -> pd.DataFrame:
        counts = Counter(int(round(r.score)) for r in self._ratings(user_id, media))
        return pd.DataFrame({"Pontszám": list(range(1, 11)), "Darab": [counts.get(i, 0) for i in range(1, 11)]})

    # --- Megfigyelt vs. becsült ---------------------------------------------------
    def genre_table(self, user_id: int, media: str | None = None) -> pd.DataFrame:
        acc: dict[str, list[float]] = defaultdict(list)
        ids: dict[str, int] = {}
        for r in self._ratings(user_id, media):
            for g in r.movie.genres:
                acc[g.name].append(r.score)
                ids[g.name] = g.id
        profile = self._profile(user_id, media)
        rows = []
        for name, scores in acc.items():
            estimated = profile.genre_affinity.get(ids[name]) if profile else None
            rows.append({"Műfaj": name, "Értékelt filmek": len(scores),
                         "Megfigyelt átlag": round(float(np.mean(scores)), 2),
                         "Becsült affinitás": round(estimated, 2) if estimated is not None else None})
        return pd.DataFrame(rows).sort_values(["Becsült affinitás", "Értékelt filmek"], ascending=False) \
            if rows else pd.DataFrame(columns=["Műfaj", "Értékelt filmek", "Megfigyelt átlag", "Becsült affinitás"])

    def people_table(self, user_id: int, role: str, min_count: int = 1, limit: int = 15,
                     media: str | None = None) -> pd.DataFrame:
        acc: dict[int, list[float]] = defaultdict(list)
        names: dict[int, str] = {}
        for r in self._ratings(user_id, media):
            people = r.movie.directors if role == "director" else r.movie.cast[:5]
            for p in people:
                acc[p.id].append(r.score)
                names[p.id] = p.name
        profile = self._profile(user_id, media)
        affinity = (profile.director_affinity if role == "director" else profile.cast_affinity) if profile else {}
        rows = [{"Név": names[pid], "Értékelt filmek": len(s), "Megfigyelt átlag": round(float(np.mean(s)), 2),
                 "Becsült affinitás": round(affinity[pid], 2) if pid in affinity else None}
                for pid, s in acc.items() if len(s) >= min_count]
        df = pd.DataFrame(rows, columns=["Név", "Értékelt filmek", "Megfigyelt átlag", "Becsült affinitás"])
        if df.empty:
            return df
        return df.sort_values(["Értékelt filmek", "Megfigyelt átlag"], ascending=False).head(limit)

    def theme_table(self, user_id: int, limit: int = 20, media: str | None = None) -> pd.DataFrame:
        liked_counts: Counter = Counter()
        all_scores: dict[str, list[float]] = defaultdict(list)
        kw_ids: dict[str, int] = {}
        for r in self._ratings(user_id, media):
            for k in r.movie.keywords:
                all_scores[k.name].append(r.score)
                kw_ids[k.name] = k.id
                if r.score >= 7:
                    liked_counts[k.name] += 1
        profile = self._profile(user_id, media)
        rows = []
        for name, count in liked_counts.most_common(limit * 3):
            if count < 2:
                continue
            est = profile.keyword_affinity.get(kw_ids[name]) if profile else None
            rows.append({"Téma (TMDB-kulcsszó)": name, "Kedvelt filmekben": count,
                         "Megfigyelt átlag": round(float(np.mean(all_scores[name])), 2),
                         "Becsült affinitás": round(est, 2) if est is not None else None})
        df = pd.DataFrame(rows, columns=["Téma (TMDB-kulcsszó)", "Kedvelt filmekben", "Megfigyelt átlag",
                                         "Becsült affinitás"])
        return df.sort_values("Becsült affinitás", ascending=False).head(limit) if not df.empty else df

    def aspect_table(self, user_id: int, media: str | None = None) -> pd.DataFrame:
        profile = self._profile(user_id, media)
        if not profile:
            return pd.DataFrame()
        rows = []
        for key, label in ASPECT_LABELS.items():
            stats = profile.aspect_stats.get(key)
            pref = profile.aspect_preference.get(key)
            if stats or pref is not None:
                rows.append({"Szempont": label, "Részletes értékelések": stats[0] if stats else 0,
                             "Megfigyelt átlag": round(stats[1], 2) if stats else None,
                             "Becsült fontosság (−1…+1)": round(pref, 2) if pref is not None else None})
        return pd.DataFrame(rows)

    # --- Profilok áttekintése (minden profil együtt) --------------------------------
    def all_ratings(self) -> pd.DataFrame:
        """Minden profil minden értékelése egy táblában (szűréshez, kereséshez)."""
        with self.db.session() as session:
            pairs = RatingRepository(session).all_with_user_names()
            favorites = ListRepository(session).pairs_of_type(ListType.FAVORITE.value)
            rows = []
            for r, name in pairs:
                m = r.movie
                rows.append({
                    "user_id": r.user_id, "Profil": name, "movie_id": m.id,
                    "Poszter": m.poster_url("w92"), "Film": m.title, "Eredeti cím": m.original_title or "",
                    "Év": m.release_year, "Pontszám": r.score,
                    "Kedvenc": (r.user_id, m.id) in favorites,
                    "Vélemény": r.review or "",
                    "Részletes": ", ".join(f"{ASPECT_LABELS.get(k, k)}: {v}" for k, v in (r.aspects or {}).items()),
                    "Műfajok": ", ".join(m.genre_names), "genre_ids": [g.id for g in m.genres],
                    "Rendező": ", ".join(p.name for p in m.directors),
                    "Közösségi": m.vote_average, "Dátum": r.updated_at,
                })
        columns = ["user_id", "Profil", "movie_id", "Poszter", "Film", "Eredeti cím", "Év", "Pontszám", "Kedvenc",
                   "Vélemény", "Részletes", "Műfajok", "genre_ids", "Rendező", "Közösségi", "Dátum"]
        return pd.DataFrame(rows, columns=columns)

    def profile_summaries(self, ratings: pd.DataFrame | None = None) -> list[dict]:
        ratings = self.all_ratings() if ratings is None else ratings
        with self.db.session() as session:
            from database.repositories import UserRepository

            users = UserRepository(session).all()
            list_counts = ListRepository(session).counts_by_user()
        summaries = []
        for u in users:
            mine = ratings[ratings["user_id"] == u.id]
            genre_scores: dict[str, list[float]] = defaultdict(list)
            for genres, score in zip(mine["Műfajok"], mine["Pontszám"]):
                for g in filter(None, (x.strip() for x in genres.split(","))):
                    genre_scores[g].append(score)
            top_genres = sorted(((g, float(np.mean(s)), len(s)) for g, s in genre_scores.items() if len(s) >= 2),
                                key=lambda x: (-x[1], -x[2]))[:3]
            best = mine.sort_values(["Pontszám", "Dátum"], ascending=False).head(5)
            summaries.append({
                "id": u.id, "name": u.name, "created_at": u.created_at,
                "rated": len(mine), "mean": float(mine["Pontszám"].mean()) if len(mine) else None,
                "favorites": list_counts.get((u.id, ListType.FAVORITE.value), 0),
                "watchlist": list_counts.get((u.id, ListType.WATCHLIST.value), 0),
                "reviews": int((mine["Vélemény"] != "").sum()),
                "last_activity": mine["Dátum"].max() if len(mine) else None,
                "top_genres": top_genres,
                "best": list(zip(best["Film"], best["Pontszám"])),
            })
        return summaries

    def _profile(self, user_id: int, media: str | None = None):
        try:
            return self.recommendations.profile(user_id, media or "all")
        except Exception:  # pragma: no cover - üres katalógus esetén is működjön a statisztika
            return None

    # --- Ajánlások eredményessége --------------------------------------------------
    def recommendation_effectiveness(self, user_id: int, media: str | None = None) -> dict:
        with self.db.session() as session:
            logs = [log for log in RecommendationLogRepository(session).for_user(user_id)
                    if matches(log.movie_id, media)]
            ratings = {r.movie_id: r for r in RatingRepository(session).for_user(user_id)
                       if matches(r.movie_id, media)}
        if not logs:
            return {"shown": 0}
        by_movie: dict[int, list] = defaultdict(list)
        for log in logs:
            by_movie[log.movie_id].append(log)
        feedback = Counter(log.feedback or "nincs" for log in logs)
        recommended_then_rated = []
        for movie_id, entries in by_movie.items():
            r = ratings.get(movie_id)
            first = min(e.created_at for e in entries)
            if r and r.created_at >= first:
                predicted = next((e.predicted_rating for e in entries if e.predicted_rating is not None), None)
                recommended_then_rated.append({"Film": r.movie.title, "Értékelésed": r.score,
                                               "Becsült érték az ajánláskor": predicted})
        other = [r.score for mid, r in ratings.items() if mid not in by_movie]
        positive = sum(v for k, v in feedback.items() if k in POSITIVE_FEEDBACK)
        answered = sum(v for k, v in feedback.items() if k != "nincs")
        by_context = Counter(log.context for log in logs)
        df_rated = pd.DataFrame(recommended_then_rated)
        mae = None
        if not df_rated.empty and df_rated["Becsült érték az ajánláskor"].notna().any():
            valid = df_rated.dropna()
            mae = float((valid["Értékelésed"] - valid["Becsült érték az ajánláskor"]).abs().mean())
        return {
            "shown": len(by_movie), "log_entries": len(logs), "answered": answered, "positive": positive,
            "positive_rate": positive / answered if answered else None,
            "feedback": dict(feedback), "by_context": dict(by_context),
            "rated_after_recommendation": df_rated,
            "mean_rating_recommended": float(df_rated["Értékelésed"].mean()) if not df_rated.empty else None,
            "mean_rating_other": float(np.mean(other)) if other else None,
            "prediction_mae": mae,
        }

    # --- Időbeli változás ------------------------------------------------------------
    def timeline(self, user_id: int, media: str | None = None) -> pd.DataFrame:
        ratings = self._ratings(user_id, media)
        if not ratings:
            return pd.DataFrame()
        df = pd.DataFrame({"created_at": [r.created_at for r in ratings], "score": [r.score for r in ratings]})
        df = df.sort_values("created_at").reset_index(drop=True)
        df["Értékelés sorszáma"] = np.arange(1, len(df) + 1)
        df["Mozgóátlag (10)"] = df["score"].rolling(10, min_periods=1).mean()
        df["Kumulált átlag"] = df["score"].expanding().mean()
        return df

    def profile_drift(self, user_id: int, points: int = 25, media: str | None = None) -> pd.DataFrame:
        """A pozitív ízlésvektor alakulása: a k. értékelésig épített profil
        koszinusz-hasonlósága a jelenlegi profilhoz, és a top műfajok affinitása."""
        engine = self.recommendations.engine()
        signals = self.recommendations.signals(user_id, media or "all")
        ratings = sorted(signals.ratings, key=lambda r: (r.created_at is None, r.created_at))
        if len(ratings) < 3:
            return pd.DataFrame()
        final = engine.builder.build(signals)
        if final.positive_vector is None:
            return pd.DataFrame()
        top_genres = sorted(final.genre_affinity.items(), key=lambda x: -abs(x[1]))[:4]
        steps = sorted(set(np.linspace(3, len(ratings), num=min(points, len(ratings) - 2)).astype(int)))
        rows = []
        for k in steps:
            subset = signals.subset([r.movie_id for r in ratings[:k]])
            prof = engine.builder.build(subset)
            sim = float(prof.positive_vector @ final.positive_vector) if prof.positive_vector is not None else None
            row = {"Értékelések száma": k, "Hasonlóság a mostani profilhoz": sim,
                   "Időpont": ratings[k - 1].created_at}
            for g, _ in top_genres:
                row[engine.catalog.genre_label(g)] = prof.genre_affinity.get(g, 0.0)
            rows.append(row)
        return pd.DataFrame(rows)
