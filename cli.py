"""Parancssori eszköz hosszabb, kötegelt műveletekhez (több ezer film importja stb.).

Példák:
    python cli.py import --source most_voted --pages 100
    python cli.py details
    python cli.py embeddings
    python cli.py refresh --days 30 --limit 2000
    python cli.py evaluate --user Anna
    python cli.py train --user Anna
    python cli.py status
    python cli.py copy-db --target "sqlite:///mentes.db"
"""
from __future__ import annotations

import argparse
import json
import signal
import sys

from core.container import build_container
from services.tmdb_service import LIST_SOURCES

_stop = False


def _handle_sigint(_sig, _frame) -> None:
    global _stop
    if _stop:
        sys.exit(1)
    _stop = True
    print("\nLeállítás a jelenlegi köteg után… (az import később folytatható)")


def _progress(stage: str, done: int, total: int) -> None:
    print(f"\r{stage}: {done}/{total}", end="", flush=True)


def _user_id(container, name: str) -> int:
    for user in container.users.list_users():
        if user.name.lower() == name.lower():
            return user.id
    raise SystemExit(f"Nincs ilyen profil: {name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Filmajánló – kötegelt műveletek")
    sub = parser.add_subparsers(dest="command", required=True)
    p_import = sub.add_parser("import", help="Filmlista importálása a TMDB-ről (folytatható)")
    p_import.add_argument("--source", choices=list(LIST_SOURCES), default="most_voted")
    p_import.add_argument("--pages", type=int, default=50)
    p_import.add_argument("--no-embeddings", action="store_true")
    sub.add_parser("details", help="Hiányzó részletes adatlapok letöltése")
    sub.add_parser("embeddings", help="Hiányzó embeddingek generálása")
    p_refresh = sub.add_parser("refresh", help="Régi adatlapok frissítése")
    p_refresh.add_argument("--days", type=int, default=30)
    p_refresh.add_argument("--limit", type=int, default=1000)
    for name in ("evaluate", "train"):
        p = sub.add_parser(name, help="Modell kiértékelése" if name == "evaluate" else "Kiértékelés + tanítás")
        p.add_argument("--user", required=True)
    sub.add_parser("status", help="Adatbázis állapota")
    p_copy = sub.add_parser("copy-db", help="A helyi adatbázis teljes másolata egy (üres) céladatbázisba (biztonsági mentés)")
    p_copy.add_argument("--target", required=True, help="Cél adatbázis-URL, pl. a felhős PostgreSQL címe")
    p_copy.add_argument("--source", default=None, help="Forrás-URL (alapértelmezés: a jelenlegi beállítás)")
    sub.add_parser("seal-config", help="Közös beállítások (DATABASE_URL, TMDB-kulcs) titkosítása jelszóval")
    args = parser.parse_args(argv)

    if args.command == "seal-config":
        import getpass
        import os

        from core.secrets_box import SEALED_FILE, SHARED_KEYS, seal

        values = {k: os.getenv(k, "").strip() for k in SHARED_KEYS}
        values = {k: v for k, v in values.items() if v}
        if "DATABASE_URL" not in values:
            print("Előbb add meg a .env-ben a DATABASE_URL-t (és a TMDB-kulcsot).")
            return 1
        password = os.getenv("FILMAJANLO_SEAL_PASSWORD") or getpass.getpass("Jelszó: ")
        seal(values, password)
        print(f"Kész: {SEALED_FILE.name} ({', '.join(values)}) – ezt töltsd fel a repóba.")
        return 0

    if args.command == "copy-db":
        from config import get_settings, setup_logging
        from database.connection import Database
        from database.transfer import TransferError, copy_database

        setup_logging()
        from database.cloud_sync import local_database_url

        source = Database(args.source or local_database_url(get_settings()))
        source.init()
        target = Database(args.target)
        print(f"Másolás: {source.display_url}  →  {target.display_url}")
        try:
            copied = copy_database(source, target, progress=_progress)
        except TransferError as exc:
            raise SystemExit(f"\n{exc}")
        print("\nKész: " + ", ".join(f"{k}: {v}" for k, v in copied.items() if v))
        return 0

    signal.signal(signal.SIGINT, _handle_sigint)
    container = build_container()
    stop = lambda: _stop  # noqa: E731

    if args.command in ("import", "details", "refresh") and not container.online:
        raise SystemExit("Hiányzik a TMDB_API_KEY / TMDB_READ_TOKEN (lásd .env.example).")
    if args.command == "import":
        report = container.importer.run_import(args.source, args.pages, progress=_progress, should_stop=stop)
        print(f"\n{report.pages_fetched} oldal, {report.new_movies} új film, {report.details_fetched} adatlap, "
              f"{report.api_requests} API-hívás, {len(report.errors)} hiba")
        if not args.no_embeddings and not _stop:
            n = container.embeddings.generate_missing(progress=lambda d, t: _progress("embedding", d, t),
                                                      should_stop=stop)
            print(f"\n{n} embedding elkészült")
    elif args.command == "details":
        report = container.importer.fetch_missing_details(progress=_progress, should_stop=stop)
        print(f"\n{report.details_fetched} adatlap letöltve, {len(report.failed)} sikertelen")
    elif args.command == "embeddings":
        n = container.embeddings.generate_missing(progress=lambda d, t: _progress("embedding", d, t),
                                                  should_stop=stop)
        print(f"\n{n} embedding elkészült")
    elif args.command == "refresh":
        report = container.importer.refresh_stale(args.days, args.limit, progress=_progress, should_stop=stop)
        print(f"\n{report.details_fetched} film frissítve")
        container.embeddings.generate_missing()
    elif args.command in ("evaluate", "train"):
        uid = _user_id(container, args.user)
        rec = container.recommendations
        report = rec.evaluate_user(uid) if args.command == "evaluate" else rec.train_user_model(uid)
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    elif args.command == "status":
        print(json.dumps({"adatbázis": container.db.display_url,
                          "felhő": container.cloud.cloud.display_url if container.cloud else None,
                          "szinkron": container.sync.mode,
                          "filmek": container.movies.counts(), "importfeladatok": [
            {k: str(v) for k, v in j.items()} for j in container.importer.job_states()] if container.online else [],
            "profilok": [u.name for u in container.users.list_users()]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
