from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict, make_conninfo

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import db  # noqa: E402
from app.db import init_schema  # noqa: E402

LOCAL_POSTGRES_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def validate_local_test_database_url(raw: str) -> dict[str, object]:
    """Parse TEST_DATABASE_URL and refuse any non-localhost host.

    Never include the connection string in the error message.
    """
    try:
        params = conninfo_to_dict(raw)
    except Exception:
        raise ValueError("TEST_DATABASE_URL is not a valid Postgres connection string") from None
    hosts: list[str] = []
    for key in ("host", "hostaddr"):
        value = params.get(key)
        if value:
            hosts.extend(part.strip() for part in str(value).split(",") if part.strip())
    if not hosts:
        hosts = ["localhost"]
    if any(host not in LOCAL_POSTGRES_HOSTS for host in hosts):
        raise ValueError("TEST_DATABASE_URL must point to localhost")
    return params


@pytest.fixture(autouse=True)
def _sqlite_default_env(monkeypatch: pytest.MonkeyPatch):
    """Every test defaults to SQLite unless it explicitly asks for pg_schema."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    yield
    db.reset_pg_pool()


@pytest.fixture(autouse=True)
def _block_real_telegram(monkeypatch: pytest.MonkeyPatch):
    """Never let any test reach the real Telegram API."""
    from app import notifications, telegram_bot

    def _blocked(*args, **kwargs):
        raise AssertionError("real Telegram is disabled in tests")

    monkeypatch.setattr(notifications, "send_telegram", _blocked)
    monkeypatch.setattr(telegram_bot, "send_message", _blocked)
    monkeypatch.setattr(telegram_bot, "_post_telegram", _blocked)


@pytest.fixture()
def db_path(tmp_path: Path) -> str:
    path = str(tmp_path / "test.db")
    init_schema(path)
    return path


@pytest.fixture()
def pg_schema(monkeypatch: pytest.MonkeyPatch):
    """Create an isolated Postgres schema and point DATABASE_URL at it.

    Requires TEST_DATABASE_URL (localhost only). The URL is passed to psycopg
    via the environment and is never printed or returned to test output.
    """
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw:
        pytest.skip(
            "Postgres tests NOT run: set TEST_DATABASE_URL (see backend/README.md)"
        )
    params = validate_local_test_database_url(raw)
    schema = f"enasiz_test_{uuid.uuid4().hex[:12]}"
    admin = psycopg.connect(raw, autocommit=True)
    try:
        admin.execute(f'CREATE SCHEMA "{schema}"')
    finally:
        admin.close()

    env_params = dict(params)
    options = str(env_params.get("options", "")).strip()
    search_option = f"-c search_path={schema}"
    env_params["options"] = f"{options} {search_option}".strip()
    monkeypatch.setenv("DATABASE_URL", make_conninfo(**env_params))
    db.reset_pg_pool()
    try:
        yield schema
    finally:
        db.reset_pg_pool()
        cleanup = psycopg.connect(raw, autocommit=True)
        try:
            cleanup.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        finally:
            cleanup.close()
