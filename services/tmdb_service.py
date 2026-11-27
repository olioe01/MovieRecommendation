"""TMDB API kliens: rate limit, újrapróbálkozás, válaszok normalizálása."""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Optional

import requests

logger = logging.getLogger(__name__)

LIST_SOURCES: dict[str, dict[str, Any]] = {
    "popular": {"path": "/movie/popular", "params": {}, "label": "Népszerű filmek"},
    "top_rated": {"path": "/movie/top_rated", "params": {}, "label": "Legjobbra értékelt filmek"},
    "most_voted": {
        "path": "/discover/movie",
        "params": {"sort_by": "vote_count.desc", "include_adult": "false"},
        "label": "Legtöbb szavazatot kapott (ismert) filmek",
    },
    "now_playing": {"path": "/movie/now_playing", "params": {}, "label": "Most a mozikban"},
}
TMDB_MAX_PAGE = 500  # a TMDB listavégpontjai legfeljebb 500 oldalt adnak vissza


class TMDBError(Exception):
    """Általános TMDB-hiba."""


class TMDBAuthError(TMDBError):
    """Hiányzó vagy érvénytelen API-kulcs."""


class TMDBNotFound(TMDBError):
    """A kért erőforrás nem létezik."""


class RateLimiter:
    """Szálbiztos, egyenletes ütemezésű kéréskorlátozó (kérés/másodperc)."""

    def __init__(self, requests_per_second: float) -> None:
        self.interval = 1.0 / max(requests_per_second, 0.1)
        self._lock = threading.Lock()
        self._next_time = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait_for = self._next_time - now
            self._next_time = max(now, self._next_time) + self.interval
        if wait_for > 0:
            time.sleep(wait_for)

    def penalize(self, seconds: float) -> None:
        """429-es válasz után mindenki vár a megadott ideig."""
        with self._lock:
            self._next_time = max(self._next_time, time.monotonic() + seconds)


class TMDBClient:
    BASE_URL = "https://api.themoviedb.org/3"

    def __init__(
        self,
        api_key: str = "",
        read_token: str = "",
        language: str = "hu-HU",
        requests_per_second: float = 20.0,
        timeout: float = 15.0,
        max_retries: int = 5,
        session: Optional[requests.Session] = None,
    ) -> None:
        if not api_key and not read_token:
            raise TMDBAuthError("Nincs megadva TMDB_API_KEY vagy TMDB_READ_TOKEN környezeti változó.")
        self.api_key = api_key
        self.read_token = read_token
        self.language = language
        self.timeout = timeout
        self.max_retries = max_retries
        self.rate_limiter = RateLimiter(requests_per_second)
        self.session = session or requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        if read_token:
            self.session.headers["Authorization"] = f"Bearer {read_token}"
        self.request_count = 0
        self._count_lock = threading.Lock()

    # --- Alacsony szintű HTTP -------------------------------------------------
    def _get(self, path: str, params: Optional[dict] = None) -> dict:
        params = dict(params or {})
        if self.api_key and not self.read_token:
            params["api_key"] = self.api_key
        url = f"{self.BASE_URL}{path}"
        backoff = 1.0
        last_error: Optional[Exception] = None
        for attempt in range(1, self.max_retries + 1):
            self.rate_limiter.wait()
            with self._count_lock:
                self.request_count += 1
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
            except requests.RequestException as exc:
                last_error = exc
                logger.warning("TMDB hálózati hiba (%s/%s) %s: %s", attempt, self.max_retries, path, exc)
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue
            if response.status_code == 200:
                return response.json()
            if response.status_code == 401:
                raise TMDBAuthError("A TMDB elutasította az API-kulcsot (401).")
            if response.status_code == 404:
                raise TMDBNotFound(f"Nem található: {path}")
            if response.status_code == 429:
                retry_after = float(response.headers.get("Retry-After", backoff))
                logger.warning("TMDB rate limit (429), várakozás %.1f s", retry_after)
                self.rate_limiter.penalize(retry_after)
                last_error = TMDBError("429 Too Many Requests")
                continue
            if response.status_code >= 500:
                last_error = TMDBError(f"TMDB szerverhiba: {response.status_code}")
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue
            raise TMDBError(f"Váratlan TMDB-válasz {response.status_code}: {response.text[:200]}")
        raise TMDBError(f"Sikertelen TMDB-kérés {self.max_retries} próbálkozás után: {last_error}")

    # --- Végpontok -------------------------------------------------------
    def test_connection(self) -> bool:
        self._get("/configuration")
        return True

    def genres(self, language: Optional[str] = None) -> list[dict]:
        data = self._get("/genre/movie/list", {"language": language or self.language})
        return data.get("genres", [])

    def movie_list(self, source: str, page: int) -> dict:
        if source not in LIST_SOURCES:
            raise ValueError(f"Ismeretlen forrás: {source}")
        spec = LIST_SOURCES[source]
        params = {**spec["params"], "page": page, "language": self.language}
        return self._get(spec["path"], params)

    def movie_details(self, movie_id: int) -> dict:
        return self._get(f"/movie/{movie_id}", {
            "language": self.language,
            "append_to_response": "credits,keywords,translations",
        })

    def search_movies(self, query: str, page: int = 1, year: Optional[int] = None) -> dict:
        params: dict[str, Any] = {"query": query, "page": page, "language": self.language,
                                  "include_adult": "false"}
        if year:
            params["year"] = year
        return self._get("/search/movie", params)


# --- Válaszok normalizálása -----------------------------------------------------
def _year(date: Optional[str]) -> Optional[int]:
    if date and len(date) >= 4 and date[:4].isdigit():
        return int(date[:4])
    return None


def _cut(value: Optional[str], length: int) -> Optional[str]:
    return value[:length] if isinstance(value, str) else value


def parse_list_item(item: dict) -> dict:
    return {
        "id": int(item["id"]),
        "title": _cut(item.get("title") or item.get("original_title") or "?", 500),
        "original_title": _cut(item.get("original_title"), 500),
        "release_date": item.get("release_date") or None,
        "release_year": _year(item.get("release_date")),
        "overview": item.get("overview") or None,
        "vote_average": item.get("vote_average"),
        "vote_count": item.get("vote_count"),
        "popularity": item.get("popularity"),
        "poster_path": item.get("poster_path"),
        "backdrop_path": item.get("backdrop_path"),
        "original_language": item.get("original_language"),
        "adult": bool(item.get("adult", False)),
        "genre_ids": list(item.get("genre_ids") or []),
    }


def parse_details(data: dict, max_cast: int = 10) -> dict:
    translations = (data.get("translations") or {}).get("translations", [])
    english = next((t.get("data", {}) for t in translations if t.get("iso_639_1") == "en"), {})
    overview_hu = data.get("overview") or None
    overview_en = english.get("overview") or None
    title_en = english.get("title") or (data.get("original_title") if data.get("original_language") == "en" else None)

    credits = data.get("credits") or {}
    parsed_credits: list[dict] = []
    for crew in credits.get("crew", []):
        if crew.get("job") == "Director":
            parsed_credits.append({"person_id": int(crew["id"]), "name": _cut(crew.get("name", "?"), 255),
                                   "role": "director", "order": 0,
                                   "profile_path": crew.get("profile_path")})
    for cast in sorted(credits.get("cast", []), key=lambda c: c.get("order", 999))[:max_cast]:
        parsed_credits.append({"person_id": int(cast["id"]), "name": _cut(cast.get("name", "?"), 255),
                               "role": "cast", "order": int(cast.get("order", 0)),
                               "character": _cut(cast.get("character"), 255),
                               "profile_path": cast.get("profile_path")})

    keywords = (data.get("keywords") or {}).get("keywords", [])
    return {
        "id": int(data["id"]),
        "title": _cut(data.get("title") or title_en or data.get("original_title") or "?", 500),
        "title_en": _cut(title_en, 500),
        "original_title": _cut(data.get("original_title"), 500),
        "release_date": data.get("release_date") or None,
        "release_year": _year(data.get("release_date")),
        # Ha nincs magyar leírás, az angolt jelenítjük meg.
        "overview": overview_hu or overview_en,
        "overview_en": overview_en,
        "tagline": _cut(data.get("tagline") or None, 500),
        "runtime": data.get("runtime") or None,
        "vote_average": data.get("vote_average"),
        "vote_count": data.get("vote_count"),
        "popularity": data.get("popularity"),
        "poster_path": data.get("poster_path"),
        "backdrop_path": data.get("backdrop_path"),
        "original_language": data.get("original_language"),
        "imdb_id": data.get("imdb_id"),
        "adult": bool(data.get("adult", False)),
        "genres": [(int(g["id"]), g.get("name")) for g in data.get("genres", [])],
        "keywords": [(int(k["id"]), _cut(k.get("name", ""), 255)) for k in keywords],
        "credits": parsed_credits,
    }
