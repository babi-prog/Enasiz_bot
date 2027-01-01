from __future__ import annotations

import sqlite3
import time
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import daily_markets
from app.auth import issue_token
from app.config import Settings
from app.daily_markets import (
    DAILY_TEMPLATES,
    addis_day,
    create_at_for_day,
    ensure_daily_market,
    resolve_at_for_day,
    resolve_at_text,
    template_for_day,
)
from app.db import init_schema, run_read, run_tx
from app.ledger import create_account_tx
from app.main import create_app
from app.markets import CATEGORIES, init_markets_schema

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"


def _settings(db_path: str, **overrides) -> Settings:
    values: dict[str, object] = {
        "db_path": db_path,
        "demo_deposits_enabled": False,
        "demo_webhook_secret": "",
        "bot_token": "",
        "jwt_secret": JWT_SECRET,
        "admin_key": ADMIN,
        "debug_metrics": False,
        "daily_markets_enabled": False,
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def _db(tmp_path, name: str = "daily.db") -> str:
    path = str(tmp_path / name)
    init_schema(path)
    init_markets_schema(path)
    return path


def _scalar(db_path: str, sql: str, params: tuple[object, ...] = ()) -> object:
    return run_read(lambda c: c.execute(sql, params).fetchone()[0], db_path=db_path)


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


def test_addis_boundary_resolve_time_and_template_rotation() -> None:
    day = date(2027, 1, 2)
    # 05:59:59 EAT is still before the 06:00 create boundary.
    assert addis_day(datetime(2027, 1, 2, 2, 59, 59, tzinfo=UTC)) == day
    # 21:30 UTC on Jan 1 is already 00:30 EAT on Jan 2.
    assert addis_day(datetime(2027, 1, 1, 21, 30, tzinfo=UTC)) == day
    assert create_at_for_day(day) == datetime(2027, 1, 2, 3, 0, tzinfo=UTC)
    assert resolve_at_for_day(day) == datetime(2027, 1, 3, 18, 0, tzinfo=UTC)
    assert resolve_at_text(day) == "2027-01-03 18:00:00"

    keys = [
        template_for_day(day + timedelta(days=offset)).key
        for offset in range(len(DAILY_TEMPLATES))
    ]
    assert len(set(keys)) == len(DAILY_TEMPLATES)
    assert (
        template_for_day(day + timedelta(days=len(DAILY_TEMPLATES))).key == keys[0]
    )
    assert all(template.category in CATEGORIES for template in DAILY_TEMPLATES)


def test_sqlite_ensure_boundary_idempotent_and_unique_per_addis_day(tmp_path) -> None:
    db_path = _db(tmp_path)
    before = datetime(2027, 1, 2, 2, 59, 59, tzinfo=UTC)
    first = ensure_daily_market(db_path, now=before)
    assert first["created"] is False
    assert first["market"] is None
    assert first["reason"] == "before_create_time"
    assert first["day"] == "2027-01-02"
    assert _scalar(db_path, "SELECT COUNT(*) FROM markets") == 0
    assert _scalar(db_path, "SELECT COUNT(*) FROM daily_markets") == 0

    at_boundary = datetime(2027, 1, 2, 3, 0, 0, tzinfo=UTC)
    created = ensure_daily_market(db_path, now=at_boundary)
    assert created["created"] is True
    assert created["day"] == "2027-01-02"
    template = template_for_day(date(2027, 1, 2))
    assert created["template_key"] == template.key
    market = created["market"]
    assert market["question"] == template.question
    assert market["resolution_source"] == template.resolution_source
    assert market["fallback_source"] == template.fallback_source
    assert market["category"] == template.category
    assert market["resolve_at"] == "2027-01-03 18:00:00"
    assert market["status"] == "OPEN"
    first_id = market["id"]

    # Repeated calls later the same Addis day return the same market.
    repeated = ensure_daily_market(
        db_path, now=datetime(2027, 1, 2, 18, 0, 0, tzinfo=UTC)
    )
    assert repeated["created"] is False
    assert repeated["market"]["id"] == first_id
    assert _scalar(db_path, "SELECT COUNT(*) FROM markets") == 1
    assert _scalar(db_path, "SELECT COUNT(*) FROM daily_markets") == 1

    # Next Addis day before 06:00 does not create yet.
    before_next = ensure_daily_market(
        db_path, now=datetime(2027, 1, 3, 2, 0, 0, tzinfo=UTC)
    )
    assert before_next["created"] is False
    assert before_next["market"] is None
    assert before_next["day"] == "2027-01-03"
    assert _scalar(db_path, "SELECT COUNT(*) FROM daily_markets") == 1

    next_day = ensure_daily_market(
        db_path, now=datetime(2027, 1, 3, 3, 0, 0, tzinfo=UTC)
    )
    assert next_day["created"] is True
    assert next_day["template_key"] != template.key
    assert next_day["market"]["id"] != first_id
    assert next_day["market"]["resolve_at"] == "2027-01-04 18:00:00"
    assert _scalar(db_path, "SELECT COUNT(*) FROM daily_markets") == 2

    # DB-level uniqueness blocks a second issue for the same Addis day.
    other_market = run_tx(
        lambda conn: int(
            conn.execute(
                "INSERT INTO markets(question, resolution_source, fallback_source) "
                "VALUES ('Other?', 'src', 'fallback') RETURNING id"
            ).fetchone()["id"]
        ),
        db_path=db_path,
    )
    with pytest.raises(sqlite3.IntegrityError):
        run_tx(
            lambda conn: conn.execute(
                "INSERT INTO daily_markets(addis_day, market_id, template_key) "
                "VALUES ('2027-01-02', ?, 'duplicate')",
                (other_market,),
            ),
            db_path=db_path,
        )
    assert _scalar(db_path, "SELECT COUNT(*) FROM daily_markets") == 2


def test_startup_catchup_and_simulated_redeploy_are_idempotent(
    tmp_path, monkeypatch
) -> None:
    db_path = _db(tmp_path)
    fixed = datetime(2027, 1, 2, 4, 0, 0, tzinfo=UTC)  # 07:00 EAT
    monkeypatch.setattr(daily_markets, "now_utc", lambda: fixed)
    settings = _settings(db_path, daily_markets_enabled=True)

    app = create_app(settings, mm_enabled=False)
    with TestClient(app) as client:
        listed = client.get("/api/markets").json()
        assert len(listed) == 1
        mid = listed[0]["id"]
        assert listed[0]["question"] == template_for_day(date(2027, 1, 2)).question
        assert listed[0]["category"] == template_for_day(date(2027, 1, 2)).category
    assert _scalar(db_path, "SELECT COUNT(*) FROM daily_markets") == 1

    # Simulated sleep/redeploy: a fresh app against the same DB does not duplicate.
    app2 = create_app(settings, mm_enabled=False)
    with TestClient(app2) as client:
        listed_after = client.get("/api/markets").json()
        assert [m["id"] for m in listed_after] == [mid]
    assert _scalar(db_path, "SELECT COUNT(*) FROM daily_markets") == 1
    assert _scalar(db_path, "SELECT COUNT(*) FROM markets") == 1

    # Next day's startup after 06:00 EAT creates exactly one new issue.
    monkeypatch.setattr(
        daily_markets, "now_utc", lambda: datetime(2027, 1, 3, 4, 0, 0, tzinfo=UTC)
    )
    app3 = create_app(settings, mm_enabled=False)
    with TestClient(app3) as client:
        listed_next = client.get("/api/markets").json()
        assert len(listed_next) == 2
        assert listed_next[1]["id"] != mid
    assert _scalar(db_path, "SELECT COUNT(*) FROM daily_markets") == 2


def test_scheduler_creates_and_mm_bot_quotes_without_restart(
    tmp_path, monkeypatch
) -> None:
    db_path = _db(tmp_path)
    fake_clock = {"now": datetime(2027, 1, 2, 2, 59, 0, tzinfo=UTC)}  # 05:59 EAT
    monkeypatch.setattr(daily_markets, "now_utc", lambda: fake_clock["now"])
    monkeypatch.setattr(daily_markets, "POLL_INTERVAL_S", 0.05)
    settings = _settings(db_path, daily_markets_enabled=True)
    app = create_app(settings, mm_enabled=True)
    with TestClient(app) as client:
        assert client.get("/api/markets").json() == []

        fake_clock["now"] = datetime(2027, 1, 2, 3, 0, 0, tzinfo=UTC)  # 06:00 EAT
        listed = _wait_until(
            lambda: client.get("/api/markets").json() or None
        )
        assert listed is not None and len(listed) == 1
        mid = listed[0]["id"]

        book = _wait_until(lambda: _bot_quoted(client, mid))
        assert book is not None, "daily market was not quoted by mm_bot"
        assert book["bids"][0]["price_mu"] == 460
        assert book["asks"][0]["price_mu"] == 540
        assert book["bids"][0]["qty"] == 100
        assert book["asks"][0]["qty"] == 100

        # Let several more loop ticks run; the live app still has one issue.
        time.sleep(0.2)
        assert len(client.get("/api/markets").json()) == 1
        assert _scalar(db_path, "SELECT COUNT(*) FROM daily_markets") == 1


def test_daily_market_resolves_via_existing_admin_route_payout_and_notification(
    tmp_path, monkeypatch
) -> None:
    db_path = _db(tmp_path)
    fixed = datetime(2027, 1, 2, 4, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(daily_markets, "now_utc", lambda: fixed)
    settings = _settings(db_path, daily_markets_enabled=True)
    account_id = create_account_tx(8801, db_path=db_path).id
    token = issue_token(account_id, settings)
    app = create_app(settings, mm_enabled=True)
    with TestClient(app) as client:
        listed = client.get("/api/markets").json()
        assert len(listed) == 1
        mid = int(listed[0]["id"])
        book = _wait_until(lambda: _bot_quoted(client, mid))
        assert book is not None

        order = client.post(
            f"/api/markets/{mid}/orders",
            json={
                "account_id": account_id,
                "client_order_id": "daily-buy-yes",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 990,
                "qty": 10,
            },
            headers={"Authorization": f"Bearer {token}"},
        )
        assert order.status_code == 200, order.text
        assert sum(int(fill["qty"]) for fill in order.json()["fills"]) == 10

        resolved = client.post(
            f"/api/admin/markets/{mid}/resolve",
            json={"resolution": "YES"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert resolved.status_code == 200, resolved.text
        body = resolved.json()
        assert body["resolved"] is True
        assert body["market"]["status"] == "RESOLVED"
        assert body["market"]["resolution"] == "YES"
        assert {
            "account_id": account_id,
            "amount_mu": 10_000,
        } in body["settlements"]

        notification = run_read(
            lambda conn: dict(
                conn.execute(
                    "SELECT * FROM notifications WHERE market_id = ? AND account_id = ?",
                    (mid, account_id),
                ).fetchone()
            ),
            db_path=db_path,
        )
        assert notification["kind"] == "RESOLUTION"
        assert notification["status"] == "PENDING"
        question = listed[0]["question"]
        assert notification["payload_text"] == (
            f'enasiz: "{question}" resolved YES. Your payout: 10 points.'
        )
        settlement_delta = _scalar(
            db_path,
            "SELECT delta_mu FROM ledger_entries WHERE ref = ? AND kind = 'SETTLEMENT'",
            (f"settle:resolve:{mid}:{account_id}",),
        )
        assert settlement_delta == 10_000
