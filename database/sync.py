"""Automatikus szinkron a közös (felhős) adatbázissal.

Működés:

* Ha a ``DATABASE_URL`` közös PostgreSQL-adatbázisra mutat, és az ott tárolt
  programverzió megegyezik a miénkkel, minden közvetlenül a közös adatbázisba
  íródik – a másik gép azonnal látja.
* Indításkor a helyi ``data/movies.db`` azóta keletkezett adatai (profilok,
  értékelések, listák, filmek) automatikusan átkerülnek a közös adatbázisba.
  A profilok név szerint párosulnak; ugyanarra a filmre a frissebb értékelés nyer.
* Ha a közös adatbázist már egy újabb programverzió használja, vagy nincs
  kapcsolat, a program a helyi adatbázisba ír. Frissítés / újracsatlakozás után
  ezek a változások a következő indításkor maguktól átkerülnek.
"""
from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from sqlalchemy import String, select
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from core.version import APP_VERSION, parse_version
from database.connection import Database
from database.models import (
    AppMeta,
    Episode,
    EpisodeProgress,
    Genre,
    GenrePreference,
    Keyword,
    Movie,
    MovieCredit,
    Person,
    Rating,
    RecommendationLog,
    TrainedModel,
    User,
    UserMovieEntry,
    movie_genres,
    movie_keywords,
    utcnow,
)

logger = logging.getLogger(__name__)

VERSION_KEY = "app_version"
_META = AppMeta.__table__


# --- Kulcs–érték tár ------------------------------------------------------------------
def get_meta(db: Database, key: str) -> Optional[str]:
    with db.engine.connect() as conn:
        return conn.execute(select(_META.c.value).where(_META.c.key == key)).scalar()


def set_meta(db: Database, key: str, value: str) -> None:
    for _ in range(2):  # két gép egyszerre írhatja: ütközésnél frissítéssel próbáljuk újra
        try:
            with db.engine.begin() as conn:
                updated = conn.execute(_META.update().where(_META.c.key == key)
                                       .values(value=value, updated_at=utcnow())).rowcount
                if not updated:
                    conn.execute(_META.insert().values(key=key, value=value, updated_at=utcnow()))
            return
        except IntegrityError:
            continue


DELETED_PREFIX = "deleted_profile:"


def mark_profile_deleted(db: Database, name: str) -> None:
    """Törölt profil jelölése: a szinkron a régebbi helyi példányait nem viszi vissza."""
    set_meta(db, f"{DELETED_PREFIX}{name.lower()}", utcnow().isoformat())


def deleted_profiles(conn: Connection) -> dict[str, datetime]:
    out = {}
    for key, value in conn.execute(select(_META.c.key, _META.c.value)
                                   .where(_META.c.key.like(f"{DELETED_PREFIX}%"))).all():
        try:
            out[key[len(DELETED_PREFIX):]] = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            continue
    return out


ENV_PREFIX = "env:"
# Az adatbázisban tárolható beállítások (a weboldal e-mail-küldése és profil-hozzárendelése).
DB_ENV_KEYS = {"PROFILE_CLAIMS", "MAIL_FROM", "MAIL_FROM_NAME", "SMTP_HOST", "SMTP_PORT", "SMTP_USER",
               "SMTP_PASSWORD", "BREVO_API_KEY"}


def apply_env_from_db(db: Database) -> list[str]:
    """Az ``env:``-kulcsú beállításokat környezeti változóként érvényesíti (ha nincs már megadva)."""
    applied = []
    with db.engine.connect() as conn:
        rows = conn.execute(select(_META.c.key, _META.c.value).where(_META.c.key.like(f"{ENV_PREFIX}%"))).all()
    for key, value in rows:
        name = key[len(ENV_PREFIX):]
        if name in DB_ENV_KEYS and value and not (os.getenv(name) or "").strip():
            os.environ[name] = value
            applied.append(name)
    return applied


def _sync_marker_key(target: Database) -> str:
    digest = hashlib.sha256(target.url.encode("utf-8")).hexdigest()[:16]
    return f"synced_with:{digest}"


# --- Állapot ---------------------------------------------------------------------------
@dataclass
class SyncStatus:
    mode: str                        # local | shared | outdated | offline
    app_version: str = APP_VERSION
    shared_version: Optional[str] = None
    merged: dict[str, int] = field(default_factory=dict)
    error: Optional[str] = None

    @property
    def synced(self) -> bool:
        return self.mode == "shared"

    @property
    def configured(self) -> bool:
        """Be van-e állítva közös adatbázis (akkor is, ha épp nem érhető el)."""
        return self.mode != "local"


def local_database_url(settings) -> str:
    return f"sqlite:///{(settings.data_dir / 'movies.db').as_posix()}"


def open_database(settings) -> tuple[Database, SyncStatus]:
    """Megnyitja a megfelelő adatbázist, és elvégzi az automatikus szinkront."""
    db = Database(settings.database_url)
    if db.is_sqlite:
        db.init()
        return db, SyncStatus("local")

    try:
        db.init()
        shared_version = get_meta(db, VERSION_KEY)
    except Exception as exc:  # noqa: BLE001 - hálózati / hitelesítési hiba: helyi módra váltunk
        logger.warning("A közös adatbázis nem érhető el (%s), helyi adatbázist használok.", type(exc).__name__)
        db.dispose()
        return _open_local(settings), SyncStatus("offline", error=type(exc).__name__)

    if parse_version(shared_version) > parse_version(APP_VERSION):
        logger.warning("A közös adatbázist újabb verzió (%s) használja, ez a példány: %s – helyi mód.",
                       shared_version, APP_VERSION)
        db.dispose()
        return _open_local(settings), SyncStatus("outdated", shared_version=shared_version)

    if shared_version != APP_VERSION:
        set_meta(db, VERSION_KEY, APP_VERSION)
    status = SyncStatus("shared", shared_version=APP_VERSION)

    local_path = settings.data_dir / "movies.db"
    if local_path.exists():
        local = Database(local_database_url(settings))
        try:
            local.init()
            marker = _sync_marker_key(db)
            since_raw = get_meta(local, marker)
            since = datetime.fromisoformat(since_raw) if since_raw else None
            started = utcnow()
            status.merged = merge_database(local, db, since=since)
            set_meta(local, marker, started.isoformat())
            if any(status.merged.values()):
                logger.info("Helyi adatok átvive a közös adatbázisba: %s", status.merged)
        except Exception as exc:  # noqa: BLE001 - a szinkron hibája ne akadályozza az indulást
            logger.exception("A helyi adatok átvitele a közös adatbázisba nem sikerült.")
            status.error = type(exc).__name__
        finally:
            local.dispose()
    return db, status


def _open_local(settings) -> Database:
    local = Database(local_database_url(settings))
    local.init()
    return local


def shared_version_now(db: Database) -> Optional[str]:
    """A közös adatbázisban jelenleg rögzített programverzió (futás közbeni ellenőrzéshez)."""
    return get_meta(db, VERSION_KEY)


def shared_reachable(url: str) -> bool:
    db = Database(url)
    try:
        with db.engine.connect():
            return True
    except Exception:  # noqa: BLE001
        return False
    finally:
        db.dispose()


# --- Összefésülés ----------------------------------------------------------------------
def _limits(table) -> dict[str, int]:
    return {c.name: c.type.length for c in table.columns
            if isinstance(c.type, String) and getattr(c.type, "length", None)}


def _fit(row: dict, limits: dict[str, int]) -> dict:
    for name, length in limits.items():
        value = row.get(name)
        if isinstance(value, str) and len(value) > length:
            row[name] = value[:length]
    return row


def _insert_batched(dst: Connection, table, rows, batch_size: int) -> int:
    limits = _limits(table)
    batch: list[dict] = []
    total = 0
    for row in rows:
        batch.append(_fit(row, limits))
        if len(batch) >= batch_size:
            dst.execute(table.insert(), batch)
            total += len(batch)
            batch = []
    if batch:
        dst.execute(table.insert(), batch)
        total += len(batch)
    return total


def _rows(src: Connection, table, *, drop: tuple[str, ...] = ()):
    result = src.execution_options(stream_results=True).execute(select(table))
    for row in result.mappings():
        data = dict(row)
        for name in drop:
            data.pop(name, None)
        yield data


def _newer(value: Optional[datetime], since: Optional[datetime]) -> bool:
    return since is None or (value is not None and value > since)


def merge_database(source: Database, target: Database, since: Optional[datetime] = None,
                   batch_size: int = 500) -> dict[str, int]:
    """A ``source`` adatait hozzáfűzi a ``target``-hez anélkül, hogy bármit törölne.

    ``since`` megadásakor a felhasználói adatokból (értékelések, listák, ajánlási napló)
    csak az azóta keletkezett/módosult sorok kerülnek át; a filmkatalógus hiányzó elemei
    mindig átkerülnek.
    """
    target.init()
    counts: dict[str, int] = {}
    with source.engine.connect() as src, target.engine.begin() as dst:
        # 1) Törzsadatok: hiányzó műfajok, kulcsszavak, személyek, filmek
        for model in (Genre, Keyword, Person):
            table = model.__table__
            existing = set(dst.execute(select(table.c.id)).scalars())
            counts[table.name] = _insert_batched(
                dst, table, (r for r in _rows(src, table) if r["id"] not in existing), batch_size)

        movies = Movie.__table__
        existing_movies = set(dst.execute(select(movies.c.id)).scalars())
        new_movie_ids: set[int] = set()

        def new_movies():
            for row in _rows(src, movies):
                if row["id"] not in existing_movies:
                    new_movie_ids.add(row["id"])
                    yield row

        counts["movies"] = _insert_batched(dst, movies, new_movies(), batch_size)
        if new_movie_ids:
            for table, drop in ((movie_genres, ()), (movie_keywords, ()), (MovieCredit.__table__, ("id",))):
                _insert_batched(dst, table, (r for r in _rows(src, table, drop=drop)
                                             if r["movie_id"] in new_movie_ids), batch_size)

        # Sorozatrészek: a célban még nem szereplők
        episodes = Episode.__table__
        target_episodes = {tuple(r) for r in dst.execute(
            select(episodes.c.series_id, episodes.c.season_number, episodes.c.episode_number))}
        counts["episodes"] = _insert_batched(
            dst, episodes,
            (r for r in _rows(src, episodes, drop=("id",))
             if (r["series_id"], r["season_number"], r["episode_number"]) not in target_episodes),
            batch_size)

        # 2) Profilok: név szerint párosítva
        users = User.__table__
        target_users = {name: uid for uid, name in dst.execute(select(users.c.id, users.c.name))}
        user_map: dict[int, int] = {}
        created_users: set[int] = set()
        deleted = deleted_profiles(dst)
        for row in _rows(src, users):
            deleted_at = deleted.get((row["name"] or "").lower())
            if row["name"] not in target_users and deleted_at is not None and (
                    row.get("created_at") is None or row["created_at"] <= deleted_at):
                continue  # a közösből törölt profil régi helyi példánya: nem hozzuk vissza
            if row["name"] in target_users:
                tid = target_users[row["name"]]
                current = dst.execute(select(users.c.onboarding_completed, users.c.preferences)
                                      .where(users.c.id == tid)).one()
                values = {}
                if row["onboarding_completed"] and not current.onboarding_completed:
                    values["onboarding_completed"] = True
                if row["preferences"] and not current.preferences:
                    values["preferences"] = row["preferences"]
                if values:
                    dst.execute(users.update().where(users.c.id == tid).values(**values))
            else:
                data = _fit({k: v for k, v in row.items() if k != "id"}, _limits(users))
                dst.execute(users.insert().values(**data))
                tid = dst.execute(select(users.c.id).where(users.c.name == data["name"])).scalar_one()
                created_users.add(tid)
            user_map[row["id"]] = tid
        counts["users"] = len(created_users)
        if not user_map:
            return counts
        target_user_ids = list(set(user_map.values()))

        # 3) Értékelések: hiányzó beszúrása, közös filmnél a frissebb nyer
        ratings = Rating.__table__
        target_ratings = {
            (r.user_id, r.movie_id): (r.id, r.updated_at)
            for r in dst.execute(select(ratings.c.id, ratings.c.user_id, ratings.c.movie_id, ratings.c.updated_at)
                                 .where(ratings.c.user_id.in_(target_user_ids)))
        }
        inserted = updated = 0
        to_insert = []
        for row in _rows(src, ratings, drop=("id",)):
            if row["user_id"] not in user_map:
                continue
            changed_at = row.get("updated_at") or row.get("created_at")
            if not _newer(changed_at, since) and (user_map[row["user_id"]] not in created_users):
                continue
            row["user_id"] = user_map[row["user_id"]]
            existing = target_ratings.get((row["user_id"], row["movie_id"]))
            if existing is None:
                to_insert.append(row)
                target_ratings[(row["user_id"], row["movie_id"])] = (None, changed_at)
            elif existing[0] is not None and changed_at and (existing[1] is None or changed_at > existing[1]):
                dst.execute(ratings.update().where(ratings.c.id == existing[0]).values(
                    score=row["score"], aspects=row["aspects"], review=row["review"], source=row["source"],
                    updated_at=changed_at))
                updated += 1
        inserted = _insert_batched(dst, ratings, to_insert, batch_size)
        counts["ratings"] = inserted + updated

        # 4) Listák (megnézett, kedvenc, megnézendő …)
        entries = UserMovieEntry.__table__
        target_entries = set(tuple(r) for r in dst.execute(select(entries.c.user_id, entries.c.movie_id, entries.c.list_type)
                                         .where(entries.c.user_id.in_(target_user_ids))))

        new_entries = []
        for row in _rows(src, entries, drop=("id",)):
            if row["user_id"] not in user_map:
                continue
            tid = user_map[row["user_id"]]
            if not _newer(row.get("created_at"), since) and tid not in created_users:
                continue
            key = (tid, row["movie_id"], row["list_type"])
            if key not in target_entries:
                row["user_id"] = tid
                target_entries.add(key)
                new_entries.append(row)
        counts["user_movie_entries"] = _insert_batched(dst, entries, new_entries, batch_size)

        # 5) Műfaj-preferenciák (csak a hiányzók)
        prefs = GenrePreference.__table__
        target_prefs = set(tuple(r) for r in dst.execute(select(prefs.c.user_id, prefs.c.genre_id)
                                       .where(prefs.c.user_id.in_(target_user_ids))))

        new_prefs = []
        for row in _rows(src, prefs):
            if row["user_id"] not in user_map:
                continue
            row["user_id"] = user_map[row["user_id"]]
            if (row["user_id"], row["genre_id"]) not in target_prefs:
                target_prefs.add((row["user_id"], row["genre_id"]))
                new_prefs.append(row)
        counts["genre_preferences"] = _insert_batched(dst, prefs, new_prefs, batch_size)

        # 6) Ajánlási napló
        logs = RecommendationLog.__table__
        target_logs = set(tuple(r) for r in dst.execute(select(logs.c.user_id, logs.c.movie_id, logs.c.created_at)
                                      .where(logs.c.user_id.in_(target_user_ids))))

        new_logs = []
        for row in _rows(src, logs, drop=("id",)):
            if row["user_id"] not in user_map:
                continue
            tid = user_map[row["user_id"]]
            if not _newer(row.get("created_at"), since) and tid not in created_users:
                continue
            key = (tid, row["movie_id"], row["created_at"])
            if key not in target_logs:
                row["user_id"] = tid
                target_logs.add(key)
                new_logs.append(row)
        counts["recommendation_logs"] = _insert_batched(dst, logs, new_logs, batch_size)

        # 6b) Sorozatok nézési haladása (megnézett részek)
        progress = EpisodeProgress.__table__
        target_progress = {tuple(r) for r in dst.execute(
            select(progress.c.user_id, progress.c.series_id, progress.c.season_number, progress.c.episode_number)
            .where(progress.c.user_id.in_(target_user_ids)))}
        new_progress = []
        for row in _rows(src, progress, drop=("id",)):
            if row["user_id"] not in user_map:
                continue
            tid = user_map[row["user_id"]]
            if not _newer(row.get("watched_at"), since) and tid not in created_users:
                continue
            key = (tid, row["series_id"], row["season_number"], row["episode_number"])
            if key not in target_progress:
                row["user_id"] = tid
                target_progress.add(key)
                new_progress.append(row)
        counts["episode_progress"] = _insert_batched(dst, progress, new_progress, batch_size)

        # 7) Betanított modellek – csak az újonnan átvitt profiloké (a többi újratanítható)
        models = TrainedModel.__table__
        counts["trained_models"] = _insert_batched(
            dst, models,
            ({**r, "user_id": user_map[r["user_id"]]} for r in _rows(src, models, drop=("id",))
             if r["user_id"] in user_map and user_map[r["user_id"]] in created_users),
            batch_size)
    return counts
