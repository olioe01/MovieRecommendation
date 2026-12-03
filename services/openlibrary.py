"""Open Library (openlibrary.org) kliens: ingyenes, API-kulcs nélküli könyvadatok.

* ``search`` – keresés / toplisták (népszerűség = olvasónapló-bejegyzések száma),
  a magyar kiadás címével együtt (``lang=hu``);
* ``work`` – egy mű adatlapja (leírás, témák).

Az Open Library kéri, hogy az automatikus kliensek ne terheljék: másodpercenként
legfeljebb néhány kérés megy ki, 429/5xx esetén visszalépéssel újrapróbálunk.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Optional

import requests

logger = logging.getLogger(__name__)

BASE_URL = "https://openlibrary.org"
USER_AGENT = "Filmajanlo/1.7 (personal book recommender)"
SEARCH_FIELDS = ",".join([
    "key", "title", "author_name", "author_key", "first_publish_year", "cover_i", "subject", "language",
    "ratings_average", "ratings_count", "readinglog_count", "number_of_pages_median", "edition_count",
    "first_sentence", "editions", "editions.title", "editions.language", "editions.cover_i",
])


class OpenLibraryError(RuntimeError):
    pass


class OpenLibraryNotFound(OpenLibraryError):
    pass


def work_number(key: str) -> Optional[int]:
    """``/works/OL82563W`` → 82563."""
    match = re.search(r"OL(\d+)W", key or "")
    return int(match.group(1)) if match else None


def author_number(key: str) -> Optional[int]:
    match = re.search(r"OL(\d+)A", key or "")
    return int(match.group(1)) if match else None


def _text(value) -> Optional[str]:
    """Az OL a szöveget hol sima stringként, hol {"type": …, "value": …} objektumként adja."""
    if isinstance(value, dict):
        value = value.get("value")
    if isinstance(value, list):
        value = value[0] if value else None
    if not value:
        return None
    text = str(value).replace("\r\n", "\n").strip()
    # A leírások végén gyakran forráshivatkozás / link-lista áll: levágjuk.
    text = re.split(r"\n-{3,}|\n\(\[source\]|\n\[source\]|\nContains:", text)[0].strip()
    text = re.sub(r"\[([^\]]+)\]\[\d+\]", r"\1", text)          # markdown hivatkozások
    text = re.sub(r"\n\s*\[\d+\]:\s*\S+", "", text)
    return text[:4000] or None


def parse_search_doc(doc: dict) -> Optional[dict]:
    """Egy keresési találat → könyvadat (a ``BookRepository.upsert_stub`` formátumában)."""
    book_id = work_number(doc.get("key", ""))
    if not book_id or not doc.get("title"):
        return None
    authors = []
    for key, name in zip(doc.get("author_key") or [], doc.get("author_name") or []):
        number = author_number(key)
        if number and name and all(a["id"] != number for a in authors):
            authors.append({"id": number, "name": name})
    languages = list(doc.get("language") or [])
    title_hu = None
    cover = doc.get("cover_i")
    for edition in ((doc.get("editions") or {}).get("docs") or [])[:1]:
        if "hun" in (edition.get("language") or []) and edition.get("title"):
            title_hu = edition["title"].strip()
            cover = edition.get("cover_i") or cover
    rating = doc.get("ratings_average")
    first_sentence = doc.get("first_sentence")
    return {
        "id": book_id,
        "original_title": doc["title"].strip(),
        "title_hu": title_hu,
        "authors": authors[:5],
        "first_publish_year": doc.get("first_publish_year"),
        "subjects_raw": list(doc.get("subject") or [])[:80],
        "languages": languages[:60],
        "has_hungarian": "hun" in languages,
        "pages": doc.get("number_of_pages_median"),
        "cover_id": cover,
        "rating_average": round(float(rating) * 2, 2) if rating else None,
        "rating_count": doc.get("ratings_count"),
        "readers": doc.get("readinglog_count"),
        "edition_count": doc.get("edition_count"),
        "first_sentence": _text(first_sentence),
    }


def parse_work(data: dict) -> dict:
    """Egy mű adatlapja (``/works/OL…W.json``) → leírás és témák."""
    subjects = list(data.get("subjects") or []) + [f"{s}" for s in (data.get("subject_places") or [])[:5]]
    return {"description": _text(data.get("description")), "subjects_raw": subjects[:80]}


class OpenLibraryClient:
    def __init__(self, requests_per_second: float = 3.0, timeout: float = 20.0, max_retries: int = 4,
                 session: Optional[requests.Session] = None) -> None:
        self.min_interval = 1.0 / max(requests_per_second, 0.1)
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
        self._lock = threading.Lock()
        self._next_slot = 0.0
        self.request_count = 0

    def _wait_slot(self) -> None:
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + self.min_interval
        delay = slot - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    def _get(self, path: str, params: Optional[dict] = None) -> dict:
        url = f"{BASE_URL}{path}"
        backoff = 2.0
        for attempt in range(self.max_retries + 1):
            self._wait_slot()
            self.request_count += 1
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
            except requests.RequestException as exc:
                if attempt >= self.max_retries:
                    raise OpenLibraryError(f"Hálózati hiba: {exc}") from exc
                time.sleep(backoff)
                backoff *= 2
                continue
            if response.status_code == 404:
                raise OpenLibraryNotFound(path)
            if response.status_code == 429 or response.status_code >= 500:
                if attempt >= self.max_retries:
                    raise OpenLibraryError(f"Az Open Library nem válaszol ({response.status_code}).")
                retry_after = response.headers.get("Retry-After")
                time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else backoff)
                backoff *= 2
                continue
            if response.status_code >= 400:
                raise OpenLibraryError(f"Open Library-hiba: {response.status_code}")
            try:
                return response.json()
            except ValueError as exc:
                raise OpenLibraryError("Érvénytelen válasz az Open Librarytől.") from exc
        raise OpenLibraryError("Az Open Library nem érhető el.")  # pragma: no cover

    # --- Végpontok -------------------------------------------------------------
    def search(self, query: str, page: int = 1, limit: int = 100, sort: Optional[str] = None) -> dict:
        """Keresés vagy toplista. ``sort``: pl. "readinglog" (népszerűség) vagy None (relevancia)."""
        params = {"q": query, "page": page, "limit": limit, "fields": SEARCH_FIELDS, "lang": "hu"}
        if sort:
            params["sort"] = sort
        return self._get("/search.json", params)

    def work(self, book_id: int) -> dict:
        return self._get(f"/works/OL{int(book_id)}W.json")
