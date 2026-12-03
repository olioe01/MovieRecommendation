"""Helyi-első működés, minimális felhős szinkronnal.

* A program **mindig a helyi** ``data/movies.db`` adatbázissal dolgozik: a filmkatalógus,
  az embeddingek, a listák, a sorozatok haladása és a modellek csak helyben vannak.
* A felhőbe (``DATABASE_URL``, pl. Neon PostgreSQL) csak egyetlen kis tábla kerül
  (``sync_records``): a **profilok** (név) és az **értékelések** (melyik film/sorozat,
  pontszám, vélemény + egy pár mezős filmcsonk, hogy a másik gépen is megjelenjen).
* Szinkron: a helyi állapotot a legutóbbi egyeztetés lenyomatához (``sync_snapshot``)
  hasonlítjuk – így a törlés is átmegy –, a felhőből pedig csak a legutóbbi óta
  változott rekordokat kérjük le (``seq`` sorszám alapján). Üresjáratban egy lekérdezés
  pár bájtot mozgat.
* Ütközésnél (ugyanaz a rekord mindkét oldalon változott) a frissebb nyer.

Régi (≤ 1.5.x) közös adatbázisból az első induláskor egyszer átkerülnek a profilok és
értékelések a szinkrontáblába, és gépenként egyszer a filmkatalógus is letöltődik.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional

from sqlalchemy import (BigInteger, Boolean, Column, DateTime, MetaData, String, Table, Text, func, inspect,
                        select, text)
from sqlalchemy.engine import Connection

from core.version import APP_VERSION
from database.connection import Database
from database.models import (Book, BookRating, EpisodeProgress, Genre, GenrePreference, Movie, Rating,
                             RecommendationLog, SyncSnapshot, User, UserMovieEntry, utcnow)
from database.sync import VERSION_KEY, deleted_profiles, get_meta, merge_database, set_meta

logger = logging.getLogger(__name__)

FORMAT = 1                     # a felhős szinkrontábla formátuma
_LOCK_ID = 7_310_552_401       # PostgreSQL advisory lock: egyszerre egy gép ír
USER, RATING, BOOK_RATING = "user", "rating", "book_rating"
ENTITIES = (USER, RATING, BOOK_RATING)   # a régebbi verziók a könyves rekordokat egyszerűen átugorják

cloud_metadata = MetaData()
sync_records = Table(
    "sync_records", cloud_metadata,
    Column("entity", String(16), primary_key=True),
    Column("key", String(400), primary_key=True),
    Column("data", Text),
    Column("deleted", Boolean, nullable=False, default=False),
    Column("seq", BigInteger, nullable=False, index=True),
    Column("origin", String(40)),
    Column("updated_at", DateTime),
)
sync_info = Table(
    "sync_meta", cloud_metadata,
    Column("key", String(100), primary_key=True),
    Column("value", Text),
)

_users = User.__table__
_ratings = Rating.__table__
_movies = Movie.__table__
_snapshot = SyncSnapshot.__table__
_books = Book.__table__
_book_ratings = BookRating.__table__
STUB_FIELDS = ("media_type", "title", "original_title", "release_date", "release_year", "poster_path")
BOOK_STUB_FIELDS = ("title", "original_title", "title_hu", "authors", "first_publish_year", "cover_id", "pages",
                    "subjects", "genres", "languages", "has_hungarian")


# --- Segédfüggvények -------------------------------------------------------------------
def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def _dt(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _hash(data: dict) -> str:
    return hashlib.sha1(_dumps(data).encode("utf-8")).hexdigest()


def _key(*parts) -> str:
    return json.dumps(list(parts), ensure_ascii=False, separators=(",", ":"))


def _digest(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


@dataclass
class Item:
    data: dict
    ts: Optional[datetime] = None          # mikor változott (ütközésfeloldáshoz)
    stub: Optional[dict] = None            # a filmcsonk (nem része a lenyomatnak)

    @property
    def hash(self) -> str:
        return _hash(self.data)

    def payload(self) -> str:
        return _dumps({"d": self.data, "m": self.stub} if self.stub else {"d": self.data})


def collect_state(conn: Connection) -> dict[tuple[str, str], Item]:
    """A szinkronizált felhasználói adatok jelenlegi állapota (helyi vagy régi közös adatbázisból)."""
    state: dict[tuple[str, str], Item] = {}
    names: dict[int, str] = {}
    for row in conn.execute(select(_users.c.id, _users.c.name, _users.c.onboarding_completed,
                                   _users.c.created_at)):
        names[row.id] = row.name
        state[(USER, _key(row.name))] = Item(
            {"onboarding_completed": bool(row.onboarding_completed), "created_at": _iso(row.created_at)},
            ts=row.created_at)

    rows = conn.execute(select(_ratings.c.user_id, _ratings.c.movie_id, _ratings.c.score, _ratings.c.aspects,
                               _ratings.c.review, _ratings.c.source, _ratings.c.created_at,
                               _ratings.c.updated_at)).all()
    stubs = _stubs(conn, {r.movie_id for r in rows})
    for r in rows:
        name = names.get(r.user_id)
        if name is None:
            continue
        state[(RATING, _key(name, int(r.movie_id)))] = Item(
            {"score": float(r.score), "aspects": r.aspects or {}, "review": r.review, "source": r.source,
             "created_at": _iso(r.created_at), "updated_at": _iso(r.updated_at)},
            ts=r.updated_at or r.created_at, stub=stubs.get(r.movie_id))

    if inspect(conn).has_table(_book_ratings.name):
        rows = conn.execute(select(_book_ratings.c.user_id, _book_ratings.c.book_id, _book_ratings.c.score,
                                   _book_ratings.c.aspects, _book_ratings.c.review, _book_ratings.c.source,
                                   _book_ratings.c.created_at, _book_ratings.c.updated_at)).all()
        book_stubs = _book_stubs(conn, {r.book_id for r in rows})
        for r in rows:
            name = names.get(r.user_id)
            if name is None:
                continue
            state[(BOOK_RATING, _key(name, int(r.book_id)))] = Item(
                {"score": float(r.score), "aspects": r.aspects or {}, "review": r.review, "source": r.source,
                 "created_at": _iso(r.created_at), "updated_at": _iso(r.updated_at)},
                ts=r.updated_at or r.created_at, stub=book_stubs.get(r.book_id))
    return state


def _book_stubs(conn: Connection, book_ids: set[int]) -> dict[int, dict]:
    out: dict[int, dict] = {}
    ids = list(book_ids)
    for start in range(0, len(ids), 500):
        cols = [_books.c.id] + [_books.c[f] for f in BOOK_STUB_FIELDS]
        for row in conn.execute(select(*cols).where(_books.c.id.in_(ids[start:start + 500]))).mappings():
            out[row["id"]] = {f: row[f] for f in BOOK_STUB_FIELDS if row[f] is not None}
    return out


def _stubs(conn: Connection, movie_ids: set[int]) -> dict[int, dict]:
    out: dict[int, dict] = {}
    ids = list(movie_ids)
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        cols = [_movies.c.id] + [_movies.c[f] for f in STUB_FIELDS]
        for row in conn.execute(select(*cols).where(_movies.c.id.in_(chunk))).mappings():
            out[row["id"]] = {f: row[f] for f in STUB_FIELDS if row[f] is not None}
    return out


# --- Állapot ---------------------------------------------------------------------------
@dataclass
class SyncStatus:
    mode: str                        # local | shared | offline | outdated
    app_version: str = APP_VERSION
    shared_version: Optional[str] = None
    last_sync: Optional[datetime] = None
    pulled: int = 0                  # a legutóbbi szinkronnál érkezett változások
    pushed: int = 0                  # … és feltöltött változások
    error: Optional[str] = None
    merged: dict[str, int] = field(default_factory=dict)   # régi közösből egyszeri átvétel

    @property
    def synced(self) -> bool:
        return self.mode == "shared"

    @property
    def configured(self) -> bool:
        return self.mode != "local"


@dataclass
class SyncResult:
    pulled: int = 0
    pushed: int = 0
    users: set[int] = field(default_factory=set)       # helyi profilazonosítók, amelyek változtak
    new_movies: set[int] = field(default_factory=set)  # csonkként létrehozott filmek (adatlap kell)
    new_books: set[int] = field(default_factory=set)   # csonkként létrehozott könyvek (vektor, adatlap kell)


# --- Szinkronmotor ---------------------------------------------------------------------
class CloudSync:
    def __init__(self, local: Database, cloud_url: str,
                 on_applied: Optional[Callable[[SyncResult], None]] = None) -> None:
        self.local = local
        self.cloud = Database(cloud_url)
        self.digest = _digest(self.cloud.url)
        self.status = SyncStatus("offline")
        self.on_applied = on_applied
        self._lock = threading.Lock()
        self._prepared = False
        self._last_attempt = 0.0
        self._pending = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self.new_movies: set[int] = set()   # csonkként létrehozott filmek, adatlapra várnak
        self.new_books: set[int] = set()    # csonkként létrehozott könyvek
        self.machine_id = get_meta(local, "machine_id") or str(uuid.uuid4())
        set_meta(local, "machine_id", self.machine_id)

    # --- Időzítés ----------------------------------------------------------------
    def maybe_sync(self, interval: float = 60.0) -> None:
        """Háttérben szinkronizál, ha a legutóbbi próbálkozás óta eltelt ``interval`` másodperc."""
        if time.monotonic() - self._last_attempt >= interval:
            self.request(delay=0.0)

    def request(self, delay: float = 1.5) -> None:
        """Változás után: rövid várakozással (több gyors módosítás egy körben megy át) háttérszinkron."""
        self._pending.set()
        if self._worker is not None and self._worker.is_alive():
            return

        def run() -> None:
            time.sleep(delay)
            while self._pending.is_set():
                self._pending.clear()
                self.sync_quietly()

        self._worker = threading.Thread(target=run, name="cloud-sync", daemon=True)
        self._worker.start()

    def sync_quietly(self) -> Optional[SyncResult]:
        try:
            return self.sync()
        except Exception as exc:  # noqa: BLE001 - hálózati hiba: helyben megy tovább, később újrapróbáljuk
            if self.status.mode != "outdated":
                self.status.mode = "offline"
            self.status.error = type(exc).__name__
            logger.warning("Felhős szinkron sikertelen (%s): %s", type(exc).__name__, str(exc)[:200])
            return None

    # --- Előkészítés ------------------------------------------------------------
    def _prepare(self) -> None:
        with self.cloud.engine.begin() as conn:
            if conn.dialect.name == "postgresql":
                conn.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": _LOCK_ID})
            cloud_metadata.create_all(conn, checkfirst=True)
            if conn.dialect.name == "postgresql":
                conn.execute(text("CREATE SEQUENCE IF NOT EXISTS sync_seq"))
            fmt = conn.execute(select(sync_info.c.value).where(sync_info.c.key == "format")).scalar()
            if fmt is not None and int(fmt) > FORMAT:
                self.status.mode = "outdated"
                self.status.shared_version = conn.execute(
                    select(sync_info.c.value).where(sync_info.c.key == "app_version")).scalar()
                raise RuntimeError("A felhős adatokat újabb programverzió használja.")
            legacy = inspect(conn).has_table("users") and inspect(conn).has_table("ratings")
            if fmt is None:
                if legacy:
                    n = self._migrate_legacy(conn)
                    self.status.merged = {"ratings": n}
                    logger.info("Régi közös adatbázisból átvéve a szinkrontáblába: %s rekord", n)
                conn.execute(sync_info.insert().values(key="format", value=str(FORMAT)))
            _put_info(conn, "app_version", APP_VERSION)
            if legacy and inspect(conn).has_table("app_meta"):
                # A régi (≤ 1.5.x) példányok ettől helyi módba váltanak, és frissítésre szólítanak fel:
                # nem töltik le többé a teljes katalógust a felhőből.
                _set_legacy_version(conn, APP_VERSION)
        self._import_legacy_catalog_once()
        self._prepared = True

    def _migrate_legacy(self, conn: Connection) -> int:
        state = collect_state(conn)
        now = utcnow()
        ops = [(e, k, item.payload(), False, item.ts or now) for (e, k), item in state.items()]
        existing = {json.loads(k)[0].lower() for e, k in state if e == USER}
        deleted = deleted_profiles(conn) if inspect(conn).has_table("app_meta") else {}
        for name, at in deleted.items():
            if name not in existing:
                # Törölt profil: sírkő, hogy a gépek régi helyi példányai ne jöjjenek vissza.
                ops.append((USER, _key(name), None, True, at))
        _write_records(conn, ops, origin="legacy")
        return len(ops)

    def _import_legacy_catalog_once(self) -> None:
        marker = f"legacy_catalog:{self.digest}"
        if get_meta(self.local, marker):
            return
        with self.cloud.engine.connect() as conn:
            has_movies = inspect(conn).has_table("movies") and inspect(conn).has_table("schema_version")
            remote_count = conn.execute(select(func.count()).select_from(_movies)).scalar() if has_movies else 0
        with self.local.engine.connect() as conn:
            local_count = conn.execute(select(func.count()).select_from(_movies)).scalar() or 0
        if remote_count and local_count < remote_count * 0.9:
            logger.info("Filmkatalógus egyszeri letöltése a régi közös adatbázisból (%s film)…", remote_count)
            counts = merge_database(self.cloud, self.local, catalog_only=True)
            self.status.merged.update({"movies": counts.get("movies", 0)})
        set_meta(self.local, marker, utcnow().isoformat())

    def _import_legacy_userdata_once(self) -> set[int]:
        """A régi (≤ 1.5.x) közös adatbázisból a csak helyben tárolt felhasználói adatok egyszeri átvétele.

        Listák (megnézett, nem láttam, megnézendő …), sorozatok haladása, műfaj-preferenciák és az
        ajánlási napló: az 1.6.0 ezeket nem hozta át. Csak a hiányzó sorok kerülnek be (semmi nem
        íródik felül), és csak a helyben létező profiloké – törölt profil nem jön vissza. Pár száz kB."""
        marker = f"legacy_userdata:{self.digest}"
        if get_meta(self.local, marker):
            return set()
        touched: set[int] = set()
        counts: dict[str, int] = {}
        with self.cloud.engine.connect() as src:
            insp = inspect(src)
            if insp.has_table("users") and insp.has_table("schema_version"):
                with self.local.engine.begin() as dst:
                    local_users = {r.name: r.id for r in dst.execute(select(_users.c.id, _users.c.name))}
                    user_map = {r.id: local_users[r.name] for r in src.execute(select(_users.c.id, _users.c.name))
                                if r.name in local_users}
                    known = {"movie_id": set(dst.execute(select(_movies.c.id)).scalars()),
                             "genre_id": set(dst.execute(select(Genre.__table__.c.id)).scalars())}
                    known["series_id"] = known["movie_id"]
                    for model, key_cols in ((UserMovieEntry, ("user_id", "movie_id", "list_type")),
                                            (EpisodeProgress, ("user_id", "series_id", "season_number",
                                                               "episode_number")),
                                            (GenrePreference, ("user_id", "genre_id")),
                                            (RecommendationLog, ("user_id", "movie_id", "created_at"))):
                        table = model.__table__
                        if not user_map or not insp.has_table(table.name):
                            continue
                        refs = [c for c in key_cols if c in known]
                        existing = {tuple(r) for r in dst.execute(select(*[table.c[c] for c in key_cols]))}
                        rows = []
                        for row in src.execute(select(table).where(table.c.user_id.in_(list(user_map)))).mappings():
                            data = dict(row)
                            data.pop("id", None)
                            data["user_id"] = user_map[row["user_id"]]
                            key = tuple(data[c] for c in key_cols)
                            if key in existing or any(data[c] not in known[c] for c in refs):
                                continue
                            existing.add(key)
                            rows.append(data)
                            touched.add(data["user_id"])
                        if rows:
                            dst.execute(table.insert(), rows)
                        counts[table.name] = len(rows)
        if any(counts.values()):
            logger.info("Régi közös adatbázisból átvett helyi adatok: %s", counts)
            self.status.merged.update({k: v for k, v in counts.items() if v})
        set_meta(self.local, marker, utcnow().isoformat())
        return touched

    # --- Maga a szinkron -----------------------------------------------------
    def sync(self) -> SyncResult:
        with self._lock:
            self._last_attempt = time.monotonic()
            if not self._prepared:
                self._prepare()
            result = self._sync_locked()
            # A profilok már megvannak helyben: a régi közösből egyszer a listák/haladás is átjön
            result.users |= self._import_legacy_userdata_once()
            self.status.mode = "shared"
            self.status.error = None
            self.status.shared_version = APP_VERSION
            self.status.last_sync = utcnow()
            self.status.pulled, self.status.pushed = result.pulled, result.pushed
            self.new_movies |= result.new_movies
            self.new_books |= result.new_books
            if result.pulled or result.pushed:
                logger.info("Felhős szinkron: %s érkezett, %s feltöltve", result.pulled, result.pushed)
        if self.on_applied and (result.users or result.new_movies or result.new_books):
            try:
                self.on_applied(result)
            except Exception:  # noqa: BLE001
                logger.exception("A szinkron utáni frissítés nem sikerült.")
        return result

    def _local_meta_keys(self) -> tuple[str, str]:
        return f"cloud_seq:{self.digest}", "cloud_snapshot_for"

    def _load_snapshot(self) -> tuple[dict[tuple[str, str], str], int]:
        seq_key, owner_key = self._local_meta_keys()
        if get_meta(self.local, owner_key) != self.digest:
            # Új (vagy másik) felhős adatbázis: az egyeztetés elölről indul.
            with self.local.engine.begin() as conn:
                conn.execute(_snapshot.delete())
            set_meta(self.local, seq_key, "0")
            set_meta(self.local, owner_key, self.digest)
        if get_meta(self.local, "sync_has_books") != "1":
            # A könyvek előtti (≤ 1.6.x) verzió átugrotta a könyves rekordokat: egyszer mindent újra lekérünk.
            set_meta(self.local, seq_key, "0")
            set_meta(self.local, "sync_has_books", "1")
        with self.local.engine.connect() as conn:
            snap = {(r.entity, r.key): r.hash for r in conn.execute(select(_snapshot))}
        return snap, int(get_meta(self.local, seq_key) or 0)

    def _sync_locked(self) -> SyncResult:
        result = SyncResult()
        seq_key, _ = self._local_meta_keys()
        snapshot, last_seq = self._load_snapshot()
        with self.local.engine.connect() as conn:
            local_changes = _diff(collect_state(conn), snapshot)

        if not local_changes:
            # Üresjárat: egyetlen pár bájtos lekérdezés, zár és írótranzakció nélkül
            with self.cloud.engine.connect() as cloud:
                newest = cloud.execute(select(func.max(sync_records.c.seq))).scalar() or 0
            if newest <= last_seq:
                return result

        with self.cloud.engine.begin() as cloud:
            if cloud.dialect.name == "postgresql":
                cloud.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": _LOCK_ID})
            remote = cloud.execute(
                select(sync_records).where(sync_records.c.seq > last_seq).order_by(sync_records.c.seq)).all()
            max_seq = max([last_seq] + [r.seq for r in remote])

            # 1) A felhő változásainak alkalmazása helyben (ütközésnél a frissebb nyer)
            with self.local.engine.begin() as lconn:
                applier = _Applier(lconn)
                order = {(USER, False): 0, (RATING, False): 1, (BOOK_RATING, False): 1, (RATING, True): 2,
                         (BOOK_RATING, True): 2, (USER, True): 3}
                for rec in sorted(remote, key=lambda r: (order.get((r.entity, bool(r.deleted)), 9), r.seq)):
                    if rec.entity not in ENTITIES:
                        continue
                    k = (rec.entity, rec.key)
                    body = json.loads(rec.data) if rec.data else {}
                    remote_hash = None if rec.deleted else _hash(body.get("d", {}))
                    if k in local_changes:
                        local_item = local_changes[k]
                        local_hash = local_item.hash if local_item else None
                        if local_hash == remote_hash:
                            _snap_set(lconn, k, remote_hash)
                            local_changes.pop(k)
                            continue
                        local_ts = local_item.ts if local_item else utcnow()
                        if local_ts and rec.updated_at and local_ts > rec.updated_at:
                            continue  # a helyi változás frissebb: azt töltjük fel
                    if applier.apply(rec.entity, rec.key, body, bool(rec.deleted), rec.updated_at):
                        _snap_set(lconn, k, remote_hash)
                        result.pulled += 1
                    elif rec.deleted:
                        _snap_set(lconn, k, None)
                result.users |= applier.touched_users
                result.new_movies |= applier.new_movies
                result.new_books |= applier.new_books
                _snap_set_meta(lconn, seq_key, max_seq)

            # 2) A helyi változások feltöltése (újraszámolva, a most alkalmazottak után)
            snapshot, _ = self._load_snapshot()
            with self.local.engine.connect() as conn:
                changes = _diff(collect_state(conn), snapshot)
            now = utcnow()
            ops = [(e, k, item.payload() if item else None, item is None, (item.ts if item else None) or now)
                   for (e, k), item in changes.items()]
            seqs = _write_records(cloud, ops, origin=self.machine_id)
            result.pushed = len(ops)

        # 3) A feltöltöttek lenyomata (a felhő tranzakciója már véglegesült)
        if ops:
            with self.local.engine.begin() as lconn:
                for (e, k), item in changes.items():
                    _snap_set(lconn, (e, k), item.hash if item else None)
                _snap_set_meta(lconn, seq_key, max([max_seq] + seqs))
        return result


def _diff(state: dict[tuple[str, str], Item], snapshot: dict[tuple[str, str], str]
          ) -> dict[tuple[str, str], Optional[Item]]:
    """Ami a legutóbbi egyeztetés óta helyben változott: Item = új/módosult, None = törölt."""
    changes: dict[tuple[str, str], Optional[Item]] = {}
    for k, item in state.items():
        if snapshot.get(k) != item.hash:
            changes[k] = item
    for k in snapshot:
        if k not in state:
            changes[k] = None
    return changes


def _snap_set(conn: Connection, k: tuple[str, str], value: Optional[str]) -> None:
    conn.execute(_snapshot.delete().where(_snapshot.c.entity == k[0], _snapshot.c.key == k[1]))
    if value is not None:
        conn.execute(_snapshot.insert().values(entity=k[0], key=k[1], hash=value))


def _snap_set_meta(conn: Connection, key: str, value: int) -> None:
    from database.models import AppMeta

    meta = AppMeta.__table__
    if not conn.execute(meta.update().where(meta.c.key == key).values(value=str(value), updated_at=utcnow())).rowcount:
        conn.execute(meta.insert().values(key=key, value=str(value), updated_at=utcnow()))


def _put_info(conn: Connection, key: str, value: str) -> None:
    if not conn.execute(sync_info.update().where(sync_info.c.key == key).values(value=value)).rowcount:
        conn.execute(sync_info.insert().values(key=key, value=value))


def _set_legacy_version(conn: Connection, version: str) -> None:
    from database.models import AppMeta

    meta = AppMeta.__table__
    if not conn.execute(meta.update().where(meta.c.key == VERSION_KEY)
                        .values(value=version, updated_at=utcnow())).rowcount:
        conn.execute(meta.insert().values(key=VERSION_KEY, value=version, updated_at=utcnow()))


def _next_seqs(conn: Connection, n: int) -> list[int]:
    if n <= 0:
        return []
    if conn.dialect.name == "postgresql":
        return [r[0] for r in conn.execute(
            text("SELECT nextval('sync_seq') FROM generate_series(1, :n)"), {"n": n})]
    start = (conn.execute(select(func.max(sync_records.c.seq))).scalar() or 0) + 1
    return list(range(start, start + n))


def _write_records(conn: Connection, ops: list[tuple], origin: str, batch_size: int = 500) -> list[int]:
    """(entity, key, data, deleted, updated_at) műveletek beírása a felhős táblába (upsert)."""
    seqs = _next_seqs(conn, len(ops))
    rows = [{"entity": e, "key": k, "data": d, "deleted": bool(deleted), "seq": s, "origin": origin,
             "updated_at": ts} for (e, k, d, deleted, ts), s in zip(ops, seqs)]
    if conn.dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    for start in range(0, len(rows), batch_size):
        stmt = insert(sync_records).values(rows[start:start + batch_size])
        stmt = stmt.on_conflict_do_update(
            index_elements=["entity", "key"],
            set_={c: stmt.excluded[c] for c in ("data", "deleted", "seq", "origin", "updated_at")})
        conn.execute(stmt)
    return seqs


class _Applier:
    """Felhős rekordok alkalmazása a helyi adatbázisban."""

    def __init__(self, conn: Connection) -> None:
        self.conn = conn
        self.touched_users: set[int] = set()
        self.new_movies: set[int] = set()
        self.new_books: set[int] = set()

    def _user_id(self, name: str) -> Optional[int]:
        return self.conn.execute(select(_users.c.id).where(_users.c.name == name)).scalar()

    def _ensure_movie(self, movie_id: int, stub: Optional[dict]) -> bool:
        if self.conn.execute(select(_movies.c.id).where(_movies.c.id == movie_id)).scalar() is not None:
            return True
        if not stub:
            return False
        now = utcnow()
        values = {f: stub.get(f) for f in STUB_FIELDS}
        values["title"] = values.get("title") or f"#{abs(movie_id)}"
        values["media_type"] = values.get("media_type") or ("tv" if movie_id < 0 else "movie")
        self.conn.execute(_movies.insert().values(id=movie_id, adult=False, details_fetched=False,
                                                  created_at=now, updated_at=now, **values))
        self.new_movies.add(movie_id)
        return True

    def _ensure_book(self, book_id: int, stub: Optional[dict]) -> bool:
        if self.conn.execute(select(_books.c.id).where(_books.c.id == book_id)).scalar() is not None:
            return True
        if not stub:
            return False
        now = utcnow()
        values = {f: stub.get(f) for f in BOOK_STUB_FIELDS}
        values["title"] = values.get("title") or f"#{book_id}"
        for f in ("authors", "subjects", "genres", "languages"):
            values[f] = values.get(f) or []
        values["has_hungarian"] = bool(values.get("has_hungarian"))
        self.conn.execute(_books.insert().values(id=book_id, details_fetched=False, created_at=now, updated_at=now,
                                                 **values))
        self.new_books.add(book_id)
        return True

    def apply(self, entity: str, key: str, body: dict, deleted: bool,
              changed_at: Optional[datetime] = None) -> bool:
        parts = json.loads(key)
        data = body.get("d", {})
        if entity == USER:
            name = parts[0]
            if deleted:
                # A törlés előtt létrehozott, azonos nevű helyi profil törlődik (kis-nagybetűtől
                # függetlenül); a törlés után újonnan létrehozott megmarad.
                rows = self.conn.execute(select(_users.c.id, _users.c.created_at)
                                         .where(func.lower(_users.c.name) == name.lower())).all()
                gone = [r.id for r in rows
                        if changed_at is None or r.created_at is None or r.created_at <= changed_at]
                for uid in gone:
                    self.conn.execute(_users.delete().where(_users.c.id == uid))   # értékelések kaszkáddal
                    self.touched_users.add(uid)
                return True
            uid = self._user_id(name)
            if uid is None:
                self.conn.execute(_users.insert().values(
                    name=name, onboarding_completed=bool(data.get("onboarding_completed")), preferences={},
                    created_at=_dt(data.get("created_at")) or utcnow()))
                uid = self._user_id(name)
            elif data.get("onboarding_completed"):
                self.conn.execute(_users.update().where(_users.c.id == uid).values(onboarding_completed=True))
            self.touched_users.add(uid)
            return True

        if entity == RATING:
            name, movie_id = parts[0], int(parts[1])
            uid = self._user_id(name)
            if uid is None:
                return False
            where = (_ratings.c.user_id == uid) & (_ratings.c.movie_id == movie_id)
            if deleted:
                self.conn.execute(_ratings.delete().where(where))
                self.touched_users.add(uid)
                return True
            if not self._ensure_movie(movie_id, body.get("m")):
                return False
            values = {"score": float(data["score"]), "aspects": data.get("aspects") or {},
                      "review": data.get("review"), "source": data.get("source") or "manual",
                      "updated_at": _dt(data.get("updated_at")) or utcnow()}
            if not self.conn.execute(_ratings.update().where(where).values(**values)).rowcount:
                self.conn.execute(_ratings.insert().values(
                    user_id=uid, movie_id=movie_id, created_at=_dt(data.get("created_at")) or utcnow(), **values))
            self.touched_users.add(uid)
            return True

        if entity == BOOK_RATING:
            name, book_id = parts[0], int(parts[1])
            uid = self._user_id(name)
            if uid is None:
                return False
            where = (_book_ratings.c.user_id == uid) & (_book_ratings.c.book_id == book_id)
            if deleted:
                self.conn.execute(_book_ratings.delete().where(where))
                self.touched_users.add(uid)
                return True
            if not self._ensure_book(book_id, body.get("m")):
                return False
            values = {"score": float(data["score"]), "aspects": data.get("aspects") or {},
                      "review": data.get("review"), "source": data.get("source") or "manual",
                      "updated_at": _dt(data.get("updated_at")) or utcnow()}
            if not self.conn.execute(_book_ratings.update().where(where).values(**values)).rowcount:
                self.conn.execute(_book_ratings.insert().values(
                    user_id=uid, book_id=book_id, created_at=_dt(data.get("created_at")) or utcnow(), **values))
            self.touched_users.add(uid)
            return True
        return False


# --- Indítás ---------------------------------------------------------------------------
def local_database_url(settings) -> str:
    return f"sqlite:///{(settings.data_dir / 'movies.db').as_posix()}"


def open_database(settings) -> tuple[Database, Optional[CloudSync], SyncStatus]:
    """A helyi adatbázis és (ha van ``DATABASE_URL`` PostgreSQL-címmel) a felhős szinkron.

    Ha a ``DATABASE_URL`` SQLite-címet ad meg, az maga a helyi adatbázis (felhő nélkül)."""
    url = (settings.database_url or "").strip()
    if not url or url.startswith("sqlite"):
        db = Database(url or local_database_url(settings))
        db.init()
        return db, None, SyncStatus("local")
    local = Database(local_database_url(settings))
    local.init()
    cloud = CloudSync(local, url)
    cloud.sync_quietly()          # induláskor egyszer, megvárva: rögtön látszanak a profilok
    return local, cloud, cloud.status
