"""Environment-driven settings. Secrets come from env only (never hardcoded)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

_TRUE = {"1", "true", "yes", "on"}

SYNCHRONOUS_MODES = ("FULL", "NORMAL")
WRITER_MODES = ("long-lived", "per-tx")

# Exact local dev origins only (Vite dev/preview on default ports).
DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
)
ETHIODE_DEPLOY_DOMAIN = ".ethiodeploy.app"
LOCALHOST_HOSTS = frozenset({"localhost", "127.0.0.1"})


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


def parse_cors_origins(raw: str | None) -> tuple[str, ...]:
    """Return exact allowed CORS origins.

    Empty/unset uses the localhost dev defaults. Explicit values may only be exact
    localhost dev origins or exact ``https://<app>.ethiodeploy.app`` origins. Wildcards,
    paths, credentials, and any other remote origins are rejected.
    """
    if raw is None or not raw.strip():
        return DEFAULT_CORS_ORIGINS
    origins: list[str] = []
    for item in raw.split(","):
        origin = item.strip()
        if not origin:
            continue
        if "*" in origin:
            raise ValueError("CORS_ORIGINS must not contain wildcards")
        parsed = urlsplit(origin)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "CORS_ORIGINS entries must be exact origins without paths or wildcards"
            )
        host = parsed.hostname.lower()
        if parsed.scheme == "http" and host in LOCALHOST_HOSTS:
            pass
        elif (
            parsed.scheme == "https"
            and host.endswith(ETHIODE_DEPLOY_DOMAIN)
            and host != ETHIODE_DEPLOY_DOMAIN.lstrip(".")
            and host.count(".") == 2
            and all(label for label in host.split("."))
        ):
            pass
        else:
            raise ValueError(
                "CORS_ORIGINS entries must be localhost dev origins or exact "
                "ethiodeploy.app origins"
            )
        normalized = f"{parsed.scheme}://{parsed.netloc}".lower().rstrip("/")
        if normalized not in origins:
            origins.append(normalized)
    if not origins:
        raise ValueError("CORS_ORIGINS must contain at least one origin")
    return tuple(origins)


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
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS
    telegram_webhook_secret: str = ""
    public_base_url: str = ""
    daily_markets_enabled: bool = False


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
        cors_origins=parse_cors_origins(os.environ.get("CORS_ORIGINS")),
        telegram_webhook_secret=os.environ.get("TELEGRAM_WEBHOOK_SECRET", ""),
        public_base_url=os.environ.get("PUBLIC_BASE_URL", "").strip(),
        daily_markets_enabled=_flag("DAILY_MARKETS_ENABLED", True),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
