from __future__ import annotations

import time
from datetime import UTC, date, datetime

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import daily_markets, db
from app.config import Settings
from app.daily_markets import ensure_daily_market, template_for_day
from app.main import create_app

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"
DESCRIPTOR = "unused.db"


def _settings(**overrides) -> Settings:
    values: dict[str, object] = {
        "db_path": DESCRIPTOR,
        "demo_deposits_enabled": False,
        "demo_webhook_secret": "",
        "bot_token": "",
        "jwt_secret": JWT_SECRET,
        "admin_key": ADMIN,
        "debug_metrics": False,
        "daily_markets_enabled": True,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _all(sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    return db.run_read(lambda c: [tuple(row) for row in c.execute(sql, params).fetchall()])


def _wait_until(fn, timeout: float = 5.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(0.02)
    return last


def _bot_quoted(client: TestClient, market_id: int):
    book = client.get(f"/api/markets/{market_id}/book").json()
    orders = [
        o
        for side in ("bids", "asks")
        for level in book[side]
        for o in level["orders"]
    ]
    bot_orders = [o for o in orders if o["is_bot"]]
    return book if len(bot_orders) == 2 else None


def test_postgres_daily_market_schema_boundary_idempotent_and_unique(
    pg_schema: str,
) -> None:
    assert pg_schema.startswith("enasiz_test_")
    db.init_schema()
    db.init_markets_schema()
    db.init_markets_schema()
    assert db.db_mode() == "postgres"

    tables = {
        row[0]
        for row in _all(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
        )
    }
    assert "daily_markets" in tables
    constraints = {
        row[0]
        for row in _all(
            "SELECT con.conname FROM pg_constraint con "
            "JOIN pg_namespace n ON n.oid = con.connamespace "
            "WHERE n.nspname = current_schema()"
        )
    }
    assert {
        "uq_daily_markets_addis_day",
        "uq_daily_markets_market",
        "fk_daily_markets_market",
    } <= constraints

    before = datetime(2027, 1, 2, 2, 59, 59, tzinfo=UTC)
    skipped = ensure_daily_market(now=before)
    assert skipped["created"] is False
    assert skipped["market"] is None
    assert _all("SELECT COUNT(*) FROM markets") == [(0,)]
    assert _all("SELECT COUNT(*) FROM daily_markets") == [(0,)]

    at_boundary = datetime(2027, 1, 2, 3, 0, 0, tzinfo=UTC)
    created = ensure_daily_market(now=at_boundary)
    assert created["created"] is True
    assert created["day"] == "2027-01-02"
    template = template_for_day(date(2027, 1, 2))
    assert created["template_key"] == template.key
    assert created["market"]["question"] == template.question
    assert created["market"]["resolve_at"] == "2027-01-03 18:00:00"
    assert created["market"]["category"] == template.category
    first_id = created["market"]["id"]

    repeated = ensure_daily_market(
        now=datetime(2027, 1, 2, 18, 0, 0, tzinfo=UTC)
    )
    assert repeated["created"] is False
    assert repeated["market"]["id"] == first_id
    assert _all("SELECT COUNT(*) FROM daily_markets") == [(1,)]

    next_day = ensure_daily_market(
        now=datetime(2027, 1, 3, 3, 0, 0, tzinfo=UTC)
    )
    assert next_day["created"] is True
    assert next_day["market"]["id"] != first_id
    assert next_day["template_key"] != template.key
    assert next_day["market"]["resolve_at"] == "2027-01-04 18:00:00"
    assert _all("SELECT COUNT(*) FROM daily_markets") == [(2,)]

    other_market_id = int(
        db.run_tx(
            lambda c: c.execute(
                "INSERT INTO markets(question, resolution_source, fallback_source) "
                "VALUES ('PG duplicate day?', 'src', 'fallback') RETURNING id"
            ).fetchone()[0]
        )
    )
    with pytest.raises(psycopg.errors.UniqueViolation):
        db.run_tx(
            lambda c: c.execute(
                "INSERT INTO daily_markets(addis_day, market_id, template_key) "
                "VALUES ('2027-01-02', ?, 'duplicate')",
                (other_market_id,),
            )
        )
    assert _all("SELECT COUNT(*) FROM daily_markets") == [(2,)]


def test_postgres_daily_market_startup_created_and_quoted(
    pg_schema: str, monkeypatch
) -> None:
    assert pg_schema.startswith("enasiz_test_")
    db.init_schema()
    db.init_markets_schema()
    fixed = datetime(2027, 1, 2, 4, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(daily_markets, "now_utc", lambda: fixed)

    app = create_app(_settings(), mm_enabled=True)
    with TestClient(app) as client:
        listed = client.get("/api/markets").json()
        assert len(listed) == 1
        template = template_for_day(date(2027, 1, 2))
        assert listed[0]["question"] == template.question
        assert listed[0]["resolve_at"] == "2027-01-03 18:00:00"
        mid = listed[0]["id"]
        book = _wait_until(lambda: _bot_quoted(client, mid))
        assert book is not None, "PG daily market was not quoted by mm_bot"
        assert book["bids"][0]["price_mu"] == 460
        assert book["asks"][0]["price_mu"] == 540
        assert book["bids"][0]["qty"] == 100
        assert book["asks"][0]["qty"] == 100
    assert _all("SELECT COUNT(*) FROM daily_markets") == [(1,)]

    # Redeploy/restart against the same schema does not create another issue.
    app2 = create_app(_settings(), mm_enabled=False)
    with TestClient(app2) as client:
        again = client.get("/api/markets").json()
        assert [m["id"] for m in again] == [mid]
    assert _all("SELECT COUNT(*) FROM daily_markets") == [(1,)]
