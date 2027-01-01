from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import db
from app.auth import issue_token
from app.config import Settings
from app.ledger import create_account_tx
from app.main import create_app

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"
DESCRIPTOR = "unused.db"


def _settings(admin_key: str = ADMIN) -> Settings:
    return Settings(
        db_path=DESCRIPTOR,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret=JWT_SECRET,
        admin_key=admin_key,
        debug_metrics=False,
    )


def _admin() -> dict[str, str]:
    return {"X-Admin-Key": ADMIN}


def _bearer(account_id: int) -> dict[str, str]:
    token = issue_token(account_id, _settings())
    return {"Authorization": f"Bearer {token}"}


def _acct(tid: int) -> int:
    return create_account_tx(tid).id


def _all(sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    return db.run_read(lambda c: [tuple(row) for row in c.execute(sql, params).fetchall()])


def _future(days: int = 30) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat(timespec="seconds")


def _wait_until(fn, timeout: float = 5.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(0.02)
    return last


def test_postgres_suggestions_schema_idempotent(pg_schema: str) -> None:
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
    assert "suggestions" in tables
    indexes = {
        row[0]
        for row in _all(
            "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"
        )
    }
    assert {
        "idx_suggestions_status_created",
        "idx_suggestions_account_status",
    } <= indexes
    columns = {
        (row[0], row[1]): row[2]
        for row in _all(
            "SELECT table_name, column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'suggestions'"
        )
    }
    assert columns[("suggestions", "id")] == "bigint"
    assert columns[("suggestions", "created_at")] == "timestamp with time zone"
    assert columns[("suggestions", "decided_at")] == "timestamp with time zone"

    account = _acct(5001)
    with pytest.raises(psycopg.errors.CheckViolation):
        db.run_tx(
            lambda c: c.execute(
                "INSERT INTO suggestions(account_id, question) VALUES (?, ?)",
                (account, "   "),
            )
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        db.run_tx(
            lambda c: c.execute(
                "INSERT INTO suggestions(account_id, question) VALUES (?, ?)",
                (account, "Q" * 201),
            )
        )
    assert _all("SELECT COUNT(*) FROM suggestions") == [(0,)]


def test_postgres_suggestions_flow_reject_validation_and_auth(pg_schema: str) -> None:
    db.init_schema()
    db.init_markets_schema()
    assert db.db_mode() == "postgres"
    aid = _acct(5101)
    app = create_app(_settings(), mm_enabled=False)
    with TestClient(app) as client:
        assert (
            client.post("/api/suggestions", json={"question": "No token?"}).status_code
            == 401
        )
        bad_cases = [
            {"question": ""},
            {"question": "   "},
            {"question": "Q" * 201},
            {"question": "Past?", "resolve_at": "2020-01-01T00:00:00Z"},
            {"question": "Bad date?", "resolve_at": "tomorrow"},
            {"question": "Empty date?", "resolve_at": ""},
            {"question": "Spoof?", "account_id": 1},
        ]
        for payload in bad_cases:
            r = client.post("/api/suggestions", json=payload, headers=_bearer(aid))
            assert r.status_code == 422, (payload, r.text)
        assert _all("SELECT COUNT(*) FROM suggestions") == [(0,)]

        first = client.post(
            "/api/suggestions",
            json={
                "question": "  PG suggestion one?  ",
                "resolution_source_hint": "  hint source  ",
                "resolve_at": _future(15),
            },
            headers=_bearer(aid),
        )
        assert first.status_code == 200, first.text
        one = first.json()
        assert one["status"] == "PENDING"
        assert one["account_id"] == aid
        assert one["question"] == "PG suggestion one?"
        assert one["resolution_source_hint"] == "hint source"
        assert one["resolve_at"] is not None
        assert one["market_id"] is None
        second = client.post(
            "/api/suggestions",
            json={"question": "PG suggestion two?"},
            headers=_bearer(aid),
        )
        assert second.status_code == 200, second.text

        # Admin auth: missing or wrong key rejected on every admin suggestion route.
        for headers in ({}, {"X-Admin-Key": "wrong"}):
            assert (
                client.get("/api/admin/suggestions", headers=headers).status_code == 403
            )
            assert (
                client.post(
                    f"/api/admin/suggestions/{one['id']}/approve",
                    json={},
                    headers=headers,
                ).status_code
                == 403
            )
            assert (
                client.post(
                    f"/api/admin/suggestions/{one['id']}/reject", headers=headers
                ).status_code
                == 403
            )

        listed = client.get("/api/admin/suggestions", headers=_admin())
        assert listed.status_code == 200, listed.text
        assert [item["id"] for item in listed.json()] == [
            one["id"],
            second.json()["id"],
        ]

        rejected = client.post(
            f"/api/admin/suggestions/{second.json()['id']}/reject", headers=_admin()
        )
        assert rejected.status_code == 200, rejected.text
        assert rejected.json()["status"] == "REJECTED"
        assert rejected.json()["market_id"] is None
        assert _all("SELECT COUNT(*) FROM markets") == [(0,)]
        double_reject = client.post(
            f"/api/admin/suggestions/{second.json()['id']}/reject", headers=_admin()
        )
        assert double_reject.status_code == 409
        approve_rejected = client.post(
            f"/api/admin/suggestions/{second.json()['id']}/approve",
            json={"resolution_source": "src"},
            headers=_admin(),
        )
        assert approve_rejected.status_code == 409

        # Approve override validation leaves the suggestion pending.
        for override in (
            {"question": "   ", "resolution_source": "src"},
            {"question": "Q" * 201, "resolution_source": "src"},
            {"resolution_source": "   "},
            {"fallback_source": "   ", "resolution_source": "src"},
            {"resolution_source": "src", "resolve_at": "2020-01-01T00:00:00Z"},
            {"resolution_source": "src", "extra_field": "no"},
        ):
            r = client.post(
                f"/api/admin/suggestions/{one['id']}/approve",
                json=override,
                headers=_admin(),
            )
            assert r.status_code == 422, (override, r.text)
        assert _all("SELECT COUNT(*) FROM markets") == [(0,)]
        assert _all(
            "SELECT status FROM suggestions WHERE id = ?", (one["id"],)
        ) == [("PENDING",)]

        approved = client.post(
            f"/api/admin/suggestions/{one['id']}/approve",
            json={
                "question": "Overridden PG question?",
                "resolution_source": "override source",
                "fallback_source": "override fallback",
                "resolve_at": _future(40),
            },
            headers=_admin(),
        )
        assert approved.status_code == 200, approved.text
        payload = approved.json()
        assert payload["suggestion"]["status"] == "APPROVED"
        assert payload["suggestion"]["market_id"] == payload["market"]["id"]
        assert payload["suggestion"]["decided_at"] is not None
        assert payload["market"]["question"] == "Overridden PG question?"
        assert payload["market"]["resolution_source"] == "override source"
        assert payload["market"]["fallback_source"] == "override fallback"
        assert payload["market"]["status"] == "OPEN"
        assert _all("SELECT COUNT(*) FROM markets") == [(1,)]
        assert _all("SELECT COUNT(*) FROM suggestions WHERE status = 'PENDING'") == [
            (0,)
        ]
        again = client.post(
            f"/api/admin/suggestions/{one['id']}/approve", json={}, headers=_admin()
        )
        assert again.status_code == 409
        assert _all("SELECT COUNT(*) FROM markets") == [(1,)]
        assert (
            client.post(
                "/api/admin/suggestions/99999/reject", headers=_admin()
            ).status_code
            == 404
        )

        missing_source = client.post(
            "/api/suggestions",
            json={"question": "No hint?"},
            headers=_bearer(aid),
        )
        no_source = client.post(
            f"/api/admin/suggestions/{missing_source.json()['id']}/approve",
            json={},
            headers=_admin(),
        )
        assert no_source.status_code == 422

        unconfigured = create_app(_settings(admin_key=""), mm_enabled=False)
        with TestClient(unconfigured) as client2:
            assert (
                client2.get("/api/admin/suggestions", headers=_admin()).status_code
                == 503
            )


def test_postgres_suggestions_pending_cap_429(pg_schema: str) -> None:
    db.init_schema()
    db.init_markets_schema()
    aid = _acct(5201)
    other = _acct(5202)
    app = create_app(_settings(), mm_enabled=False)
    with TestClient(app) as client:
        ids = []
        for index in range(5):
            r = client.post(
                "/api/suggestions",
                json={"question": f"PG pending {index}?"},
                headers=_bearer(aid),
            )
            assert r.status_code == 200, r.text
            ids.append(r.json()["id"])
        blocked = client.post(
            "/api/suggestions",
            json={"question": "PG sixth?"},
            headers=_bearer(aid),
        )
        assert blocked.status_code == 429, blocked.text
        assert blocked.json()["detail"] == "too many pending suggestions"
        other_ok = client.post(
            "/api/suggestions",
            json={"question": "PG other account?"},
            headers=_bearer(other),
        )
        assert other_ok.status_code == 200, other_ok.text
        assert _all("SELECT COUNT(*) FROM suggestions") == [(6,)]
        assert (
            client.post(
                f"/api/admin/suggestions/{ids[0]}/reject", headers=_admin()
            ).status_code
            == 200
        )
        freed = client.post(
            "/api/suggestions",
            json={"question": "PG after reject?"},
            headers=_bearer(aid),
        )
        assert freed.status_code == 200, freed.text
        assert _all("SELECT COUNT(*) FROM suggestions") == [(7,)]
        assert _all("SELECT COUNT(*) FROM suggestions WHERE status = 'PENDING'") == [
            (6,)
        ]


def test_postgres_suggestions_approve_creates_quoted_market(pg_schema: str) -> None:
    db.init_schema()
    db.init_markets_schema()
    aid = _acct(5301)
    app = create_app(_settings(), mm_enabled=True)
    with TestClient(app) as client:
        created = client.post(
            "/api/suggestions",
            json={
                "question": "PG approved quoted market?",
                "resolution_source_hint": "PG official source",
                "resolve_at": _future(30),
            },
            headers=_bearer(aid),
        )
        assert created.status_code == 200, created.text
        sid = created.json()["id"]
        approved = client.post(
            f"/api/admin/suggestions/{sid}/approve", json={}, headers=_admin()
        )
        assert approved.status_code == 200, approved.text
        market = approved.json()["market"]
        assert market["question"] == "PG approved quoted market?"
        assert market["resolution_source"] == "PG official source"
        assert market["fallback_source"] == "PG official source"
        mid = market["id"]

        def book_has_bot():
            book = client.get(f"/api/markets/{mid}/book").json()
            orders = [
                o
                for side in ("bids", "asks")
                for level in book[side]
                for o in level["orders"]
            ]
            bot_orders = [o for o in orders if o["is_bot"]]
            return book if len(bot_orders) == 2 else None

        book = _wait_until(book_has_bot)
        assert book, "approved PG market was not quoted by mm_bot"
        assert book["bids"][0]["price_mu"] == 460
        assert book["asks"][0]["price_mu"] == 540
        assert book["bids"][0]["qty"] == 100
        assert book["asks"][0]["qty"] == 100
