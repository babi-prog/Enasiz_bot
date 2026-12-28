"""Environment-driven settings. Secrets come from env only (never hardcoded)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

_TRUE = {"1", "true", "yes", "on"}

SYNCHRONOUS_MODES = ("FULL", "NORMAL")
WRITER_MODES = ("long-lived", "per-tx")


def parse_synchronous(raw: str | None) -> str:
    """Return the validated SQLite synchronous mode (FULL default)."""
    value = (raw or "").strip().upper() or "FULL"
    if value not in SYNCHRONOUS_MODES:
        raise ValueError("SQLITE_SYNCHRONOUS must be FULL or NORMAL")
    return value


def parse_writer_mode(raw: str | None) -> str:
    """Return the matcher writer mode (long-lived default; per-tx for comparison only)."""
    value = (raw or "").strip().lower() or "long-lived"
    if value not in WRITER_MODES:
        raise ValueError("MATCHER_WRITER_MODE must be long-lived or per-tx")
    return value


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: sets only keys not already present in the environment."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key not in os.environ:
            os.environ[key] = value.strip().strip('"')


def _flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in _TRUE


@dataclass(frozen=True)
class Settings:
    db_path: str
    demo_deposits_enabled: bool
    demo_webhook_secret: str
    bot_token: str
    jwt_secret: str
    admin_key: str
    debug_metrics: bool
    sqlite_synchronous: str = "FULL"
    matcher_writer_mode: str = "long-lived"


def load_settings(env_file: str | Path | None = None) -> Settings:
    if env_file is not None:
        _load_dotenv(Path(env_file))
    return Settings(
        db_path=os.environ.get("DB_PATH") or "enasiz.db",
        demo_deposits_enabled=_flag("DEMO_DEPOSITS_ENABLED", False),
        demo_webhook_secret=os.environ.get("DEMO_WEBHOOK_SECRET", ""),
        bot_token=os.environ.get("BOT_TOKEN", ""),
        jwt_secret=os.environ.get("JWT_SECRET", ""),
        admin_key=os.environ.get("ADMIN_KEY", ""),
        debug_metrics=_flag("DEBUG_METRICS", False),
        sqlite_synchronous=parse_synchronous(os.environ.get("SQLITE_SYNCHRONOUS")),
        matcher_writer_mode=parse_writer_mode(os.environ.get("MATCHER_WRITER_MODE")),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
