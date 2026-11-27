"""Alkalmazás-konfiguráció.

Minden beállítás környezeti változóból (vagy a projekt gyökerében lévő
``.env`` fájlból) olvasható, így az API-kulcs soha nem kerül a forráskódba.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from functools import lru_cache
from logging.handlers import RotatingFileHandler
from pathlib import Path

try:  # a python-dotenv opcionális, de a requirements.txt tartalmazza
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

BASE_DIR = Path(__file__).resolve().parent

if load_dotenv is not None:
    load_dotenv(BASE_DIR / ".env", override=False)


def _apply_builtin_defaults(path: Path = BASE_DIR / "defaults.env") -> None:
    """A beépített alapértékek (defaults.env) kitöltik a .env-ben üresen hagyott beállításokat."""
    if os.getenv("FILMAJANLO_NO_DEFAULTS") or not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if value and not (os.getenv(key) or "").strip():
            os.environ[key] = value


_apply_builtin_defaults()


def _env_str(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return value.strip() if value is not None else default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Settings:
    """Az alkalmazás összes futásidejű beállítása."""

    tmdb_api_key: str = ""
    tmdb_read_token: str = ""
    tmdb_language: str = "hu-HU"
    tmdb_requests_per_second: float = 20.0
    tmdb_max_workers: int = 6
    tmdb_timeout: float = 15.0
    tmdb_max_retries: int = 5

    data_dir: Path = BASE_DIR / "data"
    database_url: str = ""

    embedding_model_name: str = "all-MiniLM-L6-v2"
    embedding_batch_size: int = 64

    min_ratings_for_ml: int = 30
    ml_improvement_threshold: float = 0.02
    random_seed: int = 42

    log_level: str = "INFO"

    # Származtatott könyvtárak
    models_dir: Path = field(init=False)
    cache_dir: Path = field(init=False)
    logs_dir: Path = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "models_dir", self.data_dir / "models")
        object.__setattr__(self, "cache_dir", self.data_dir / "cache")
        object.__setattr__(self, "logs_dir", self.data_dir / "logs")
        if not self.database_url:
            db_path = (self.data_dir / "movies.db").as_posix()
            object.__setattr__(self, "database_url", f"sqlite:///{db_path}")

    @property
    def has_tmdb_credentials(self) -> bool:
        return bool(self.tmdb_api_key or self.tmdb_read_token)

    def ensure_directories(self) -> None:
        for directory in (self.data_dir, self.models_dir, self.cache_dir, self.logs_dir):
            directory.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    data_dir = Path(_env_str("DATA_DIR", str(BASE_DIR / "data"))).expanduser()
    settings = Settings(
        tmdb_api_key=_env_str("TMDB_API_KEY"),
        tmdb_read_token=_env_str("TMDB_READ_TOKEN"),
        tmdb_language=_env_str("TMDB_LANGUAGE", "hu-HU"),
        tmdb_requests_per_second=_env_float("TMDB_REQUESTS_PER_SECOND", 20.0),
        tmdb_max_workers=_env_int("TMDB_MAX_WORKERS", 6),
        tmdb_timeout=_env_float("TMDB_TIMEOUT", 15.0),
        data_dir=data_dir,
        database_url=_env_str("DATABASE_URL"),
        embedding_model_name=_env_str("EMBEDDING_MODEL", "all-MiniLM-L6-v2"),
        embedding_batch_size=_env_int("EMBEDDING_BATCH_SIZE", 64),
        min_ratings_for_ml=_env_int("MIN_RATINGS_FOR_ML", 30),
        ml_improvement_threshold=_env_float("ML_IMPROVEMENT_THRESHOLD", 0.02),
        random_seed=_env_int("RANDOM_SEED", 42),
        log_level=_env_str("LOG_LEVEL", "INFO").upper(),
    )
    settings.ensure_directories()
    return settings


_LOGGING_CONFIGURED = False


def setup_logging(settings: Settings | None = None) -> None:
    """Konzolra és forgó naplófájlba (data/logs/app.log) naplóz."""
    global _LOGGING_CONFIGURED
    if _LOGGING_CONFIGURED:
        return
    settings = settings or get_settings()
    settings.ensure_directories()
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(settings.log_level)
    file_handler = RotatingFileHandler(
        settings.logs_dir / "app.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(file_handler)
    root.addHandler(console)
    for noisy in ("urllib3", "sentence_transformers", "httpx", "filelock"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _LOGGING_CONFIGURED = True


ENV_FILE = BASE_DIR / ".env"


def save_env_values(values: dict[str, str], env_file: Path = ENV_FILE) -> None:
    """Kulcs–érték párok mentése a .env fájlba (meglévő sorok cseréje, újak hozzáfűzése),
    és azonnali érvényesítése a futó folyamatban."""
    lines = env_file.read_text(encoding="utf-8").splitlines() if env_file.exists() else []
    remaining = dict(values)
    for i, line in enumerate(lines):
        key = line.split("=", 1)[0].strip()
        if key in remaining:
            lines[i] = f"{key}={remaining.pop(key)}"
    lines.extend(f"{k}={v}" for k, v in remaining.items())
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(env_file, 0o600)
    except OSError:  # pragma: no cover - Windows
        pass
    os.environ.update(values)
    get_settings.cache_clear()
