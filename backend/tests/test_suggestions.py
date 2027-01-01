from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.auth import issue_token
from app.config import Settings
from app.db import connect, init_schema
from app.ledger import create_account_tx
from app.main import create_app
from app.markets import init_markets_schema

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"


def _settings(db_path: str, admin_key: str = ADMIN) -> Settings:
    return Settings(
        db_path=db_path,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret=JWT_SECRET,
        admin_key=admin_key,
        debug_metrics=False,
    )


def _db(tmp_path, name: str = "suggestions.db") -> str:
    path = str(tmp_path / name)
    init_schema(path)
    init_markets_schema(path)
    return path


def _acct(db_path: str, tid: int) -> int:
    return create_account_tx(tid, db_path=db_path).id


def _bearer(account_id: int, settings: Settings) -> dict[str, str]:
    token = issue_token(account_id, settings)
    return {"Authorization": f"Bearer {token}"}


def _admin() -> dict[str, str]:
    return {"X-Admin-Key": ADMIN}


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def _future(days: int = 30) -> str:
    return _iso(datetime.now(UTC) + timedelta(days=days))


def _rows(db_path: str) -> list[dict[str, object]]:
    conn = connect(db_path)
    try:
        return [
            dict(row)
            for row in conn.execute("SELECT * FROM suggestions ORDER BY id").fetchall()
        ]
    finally:
        conn.close()


def _market_count(db_path: str) -> int:
    conn = connect(db_path)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM markets").fetchone()[0])
    finally:
        conn.close()


def _wait_until(fn, timeout: float = 5.0):
    import time

    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(0.02)
    return last


def test_create_suggestion_pending_and_admin_list_oldest_first(tmp_path) -> None:
    db_path = _db(tmp_path)
    settings = _settings(db_path)
    aid = _acct(db_path, 4001)
    other = _acct(db_path, 4002)
    app = create_app(settings, mm_enabled=False)
    with TestClient(app) as client:
        first = client.post(
            "/api/suggestions",
            json={
                "question": "  Will it rain in Addis on Sunday?  ",
                "resolution_source_hint": "  weather station  ",
                "resolve_at": _future(20),
            },
            headers=_bearer(aid, settings),
        )
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["status"] == "PENDING"
        assert body["account_id"] == aid
        assert body["question"] == "Will it rain in Addis on Sunday?"
        assert body["resolution_source_hint"] == "weather station"
        assert body["resolve_at"] is not None
        assert body["market_id"] is None
        assert body["decided_at"] is None

        minimal = client.post(
            "/api/suggestions",
            json={"question": "Will the demo reach 30 users?"},
            headers=_bearer(other, settings),
        )
        assert minimal.status_code == 200, minimal.text
        assert minimal.json()["resolution_source_hint"] is None
        assert minimal.json()["resolve_at"] is None

        listed = client.get("/api/admin/suggestions", headers=_admin())
        assert listed.status_code == 200, listed.text
        items = listed.json()
        assert [item["id"] for item in items] == [body["id"], minimal.json()["id"]]
        assert [item["question"] for item in items] == [
            "Will it rain in Addis on Sunday?",
            "Will the demo reach 30 users?",
        ]
        assert len(_rows(db_path)) == 2


def test_pending_cap_429_per_account(tmp_path) -> None:
    db_path = _db(tmp_path)
    settings = _settings(db_path)
    aid = _acct(db_path, 4101)
    other = _acct(db_path, 4102)
    app = create_app(settings, mm_enabled=False)
    with TestClient(app) as client:
        headers = _bearer(aid, settings)
        created_ids = []
        for index in range(5):
            r = client.post(
                "/api/suggestions",
                json={"question": f"Pending question {index}?"},
                headers=headers,
            )
            assert r.status_code == 200, r.text
            created_ids.append(r.json()["id"])
        blocked = client.post(
            "/api/suggestions",
            json={"question": "Sixth pending question?"},
            headers=headers,
        )
        assert blocked.status_code == 429, blocked.text
        assert blocked.json()["detail"] == "too many pending suggestions"

        other_ok = client.post(
            "/api/suggestions",
            json={"question": "Other account question?"},
            headers=_bearer(other, settings),
        )
        assert other_ok.status_code == 200, other_ok.text
        assert len(_rows(db_path)) == 6

        rejected = client.post(
            f"/api/admin/suggestions/{created_ids[0]}/reject", headers=_admin()
        )
        assert rejected.status_code == 200, rejected.text
        freed = client.post(
            "/api/suggestions",
            json={"question": "After reject question?"},
            headers=headers,
        )
        assert freed.status_code == 200, freed.text
        assert len(_rows(db_path)) == 7
        pending = [r for r in _rows(db_path) if r["status"] == "PENDING"]
        assert len(pending) == 6


def test_approve_creates_market_with_bot_quotes_and_defaults(tmp_path) -> None:
    db_path = _db(tmp_path)
    settings = _settings(db_path)
    aid = _acct(db_path, 4201)
    resolve_at = _future(30)
    app = create_app(settings, mm_enabled=True)
    with TestClient(app) as client:
        created = client.post(
            "/api/suggestions",
            json={
                "question": "Will the approved market get bot quotes?",
                "resolution_source_hint": "official results page",
                "resolve_at": resolve_at,
            },
            headers=_bearer(aid, settings),
        )
        assert created.status_code == 200, created.text
        sid = created.json()["id"]

        approved = client.post(
            f"/api/admin/suggestions/{sid}/approve", json={}, headers=_admin()
        )
        assert approved.status_code == 200, approved.text
        result = approved.json()
        market = result["market"]
        suggestion = result["suggestion"]
        assert suggestion["status"] == "APPROVED"
        assert suggestion["market_id"] == market["id"]
        assert suggestion["decided_at"] is not None
        assert market["question"] == "Will the approved market get bot quotes?"
        assert market["resolution_source"] == "official results page"
        assert market["fallback_source"] == "official results page"
        assert market["status"] == "OPEN"
        assert market["resolve_at"] is not None
        mid = market["id"]

        listed = client.get("/api/markets")
        assert listed.status_code == 200
        assert [m["id"] for m in listed.json()] == [mid]
        pending_after = client.get("/api/admin/suggestions", headers=_admin())
        assert pending_after.json() == []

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
        assert book, "approved market was not quoted by mm_bot"
        assert book["bids"][0]["price_mu"] == 460
        assert book["asks"][0]["price_mu"] == 540
        assert book["bids"][0]["qty"] == 100
        assert book["asks"][0]["qty"] == 100


def test_approve_overrides_question_source_and_date(tmp_path) -> None:
    db_path = _db(tmp_path)
    settings = _settings(db_path)
    aid = _acct(db_path, 4251)
    app = create_app(settings, mm_enabled=False)
    override_date = _future(60)
    with TestClient(app) as client:
        created = client.post(
            "/api/suggestions",
            json={
                "question": "Original question?",
                "resolution_source_hint": "original hint",
                "resolve_at": _future(10),
            },
            headers=_bearer(aid, settings),
        )
        sid = created.json()["id"]
        approved = client.post(
            f"/api/admin/suggestions/{sid}/approve",
            json={
                "question": "  Cleaned override question?  ",
                "resolution_source": "  override source  ",
                "fallback_source": "  override fallback  ",
                "resolve_at": override_date,
            },
            headers=_admin(),
        )
        assert approved.status_code == 200, approved.text
        market = approved.json()["market"]
        assert market["question"] == "Cleaned override question?"
        assert market["resolution_source"] == "override source"
        assert market["fallback_source"] == "override fallback"
        assert market["resolve_at"] is not None
        assert market["bucket"] == "long"

        # An explicit null date clears the suggestion date on approval.
        created2 = client.post(
            "/api/suggestions",
            json={"question": "Clear date?", "resolve_at": _future(5)},
            headers=_bearer(aid, settings),
        )
        approved2 = client.post(
            f"/api/admin/suggestions/{created2.json()['id']}/approve",
            json={"resolution_source": "src", "resolve_at": None},
            headers=_admin(),
        )
        assert approved2.status_code == 200, approved2.text
        assert approved2.json()["market"]["resolve_at"] is None


def test_reject_marks_rejected_and_creates_nothing(tmp_path) -> None:
    db_path = _db(tmp_path)
    settings = _settings(db_path)
    aid = _acct(db_path, 4301)
    app = create_app(settings, mm_enabled=False)
    with TestClient(app) as client:
        created = client.post(
            "/api/suggestions",
            json={"question": "Should be rejected?"},
            headers=_bearer(aid, settings),
        )
        sid = created.json()["id"]
        rejected = client.post(
            f"/api/admin/suggestions/{sid}/reject", headers=_admin()
        )
        assert rejected.status_code == 200, rejected.text
        body = rejected.json()
        assert body["status"] == "REJECTED"
        assert body["market_id"] is None
        assert body["decided_at"] is not None
        assert _market_count(db_path) == 0
        assert client.get("/api/markets").json() == []
        assert client.get("/api/admin/suggestions", headers=_admin()).json() == []
        conn = connect(db_path)
        try:
            row = conn.execute(
                "SELECT status, market_id FROM suggestions WHERE id = ?", (sid,)
            ).fetchone()
            assert (row["status"], row["market_id"]) == ("REJECTED", None)
        finally:
            conn.close()


def test_double_decide_conflict_409(tmp_path) -> None:
    db_path = _db(tmp_path)
    settings = _settings(db_path)
    aid = _acct(db_path, 4401)
    app = create_app(settings, mm_enabled=False)
    with TestClient(app) as client:
        headers = _bearer(aid, settings)
        first = client.post(
            "/api/suggestions",
            json={"question": "Approve once?", "resolution_source_hint": "src"},
            headers=headers,
        ).json()
        sid = first["id"]
        assert (
            client.post(
                f"/api/admin/suggestions/{sid}/approve", json={}, headers=_admin()
            ).status_code
            == 200
        )
        again = client.post(
            f"/api/admin/suggestions/{sid}/approve", json={}, headers=_admin()
        )
        assert again.status_code == 409, again.text
        reject_after = client.post(
            f"/api/admin/suggestions/{sid}/reject", headers=_admin()
        )
        assert reject_after.status_code == 409, reject_after.text
        assert _market_count(db_path) == 1
        assert len(_rows(db_path)) == 1

        second = client.post(
            "/api/suggestions",
            json={"question": "Reject once?"},
            headers=headers,
        ).json()
        sid2 = second["id"]
        assert (
            client.post(
                f"/api/admin/suggestions/{sid2}/reject", headers=_admin()
            ).status_code
            == 200
        )
        reject_twice = client.post(
            f"/api/admin/suggestions/{sid2}/reject", headers=_admin()
        )
        assert reject_twice.status_code == 409, reject_twice.text
        approve_after = client.post(
            f"/api/admin/suggestions/{sid2}/approve",
            json={"resolution_source": "src"},
            headers=_admin(),
        )
        assert approve_after.status_code == 409, approve_after.text
        assert _market_count(db_path) == 1

        assert (
            client.post(
                "/api/admin/suggestions/99999/approve", json={}, headers=_admin()
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/admin/suggestions/99999/reject", headers=_admin()
            ).status_code
            == 404
        )


def test_admin_and_user_auth_errors(tmp_path) -> None:
    db_path = _db(tmp_path)
    settings = _settings(db_path)
    aid = _acct(db_path, 4501)
    app = create_app(settings, mm_enabled=False)
    with TestClient(app) as client:
        no_auth = client.post("/api/suggestions", json={"question": "No token?"})
        assert no_auth.status_code == 401
        bad_token = client.post(
            "/api/suggestions",
            json={"question": "Bad token?"},
            headers={"Authorization": "Bearer not-a-token"},
        )
        assert bad_token.status_code == 401
        assert _rows(db_path) == []

        created = client.post(
            "/api/suggestions",
            json={"question": "Auth check?", "resolution_source_hint": "src"},
            headers=_bearer(aid, settings),
        )
        assert created.status_code == 200
        sid = created.json()["id"]

        for headers in ({}, {"X-Admin-Key": "wrong"}):
            assert client.get("/api/admin/suggestions", headers=headers).status_code == 403
            assert (
                client.post(
                    f"/api/admin/suggestions/{sid}/approve", json={}, headers=headers
                ).status_code
                == 403
            )
            assert (
                client.post(
                    f"/api/admin/suggestions/{sid}/reject", headers=headers
                ).status_code
                == 403
            )
        assert _market_count(db_path) == 0
        assert _rows(db_path)[0]["status"] == "PENDING"

        unconfigured = create_app(_settings(db_path, admin_key=""), mm_enabled=False)
        with TestClient(unconfigured) as client2:
            assert client2.get("/api/admin/suggestions", headers=_admin()).status_code == 503


def test_validation_422s(tmp_path) -> None:
    db_path = _db(tmp_path)
    settings = _settings(db_path)
    aid = _acct(db_path, 4601)
    app = create_app(settings, mm_enabled=False)
    headers = _bearer(aid, settings)
    with TestClient(app) as client:
        cases = [
            {"question": ""},
            {"question": "   "},
            {"question": "Q" * 201},
            {"question": "Past date?", "resolve_at": "2020-01-01T00:00:00Z"},
            {"question": "Invalid date?", "resolve_at": "tomorrow"},
            {"question": "Empty date?", "resolve_at": ""},
            {"question": "Spoof?", "account_id": 1},
        ]
        for payload in cases:
            r = client.post("/api/suggestions", json=payload, headers=headers)
            assert r.status_code == 422, (payload, r.text)
        boundary = client.post(
            "/api/suggestions",
            json={"question": "Q" * 200},
            headers=headers,
        )
        assert boundary.status_code == 200, boundary.text
        assert len(_rows(db_path)) == 1

        created = client.post(
            "/api/suggestions",
            json={"question": "Approve validation?", "resolution_source_hint": "src"},
            headers=headers,
        )
        sid = created.json()["id"]
        bad_overrides = [
            {"question": "   "},
            {"question": "Q" * 201},
            {"resolution_source": "   "},
            {"fallback_source": "   "},
            {"resolve_at": "2020-01-01T00:00:00Z"},
            {"resolve_at": "tomorrow"},
            {"extra_field": "no"},
        ]
        for override in bad_overrides:
            r = client.post(
                f"/api/admin/suggestions/{sid}/approve",
                json=override,
                headers=_admin(),
            )
            assert r.status_code == 422, (override, r.text)
        assert _market_count(db_path) == 0
        row = [r for r in _rows(db_path) if r["id"] == sid][0]
        assert row["status"] == "PENDING"

        # Suggestion with neither a hint nor an override cannot create a market.
        no_hint = client.post(
            "/api/suggestions",
            json={"question": "Needs source?"},
            headers=headers,
        )
        missing_source = client.post(
            f"/api/admin/suggestions/{no_hint.json()['id']}/approve",
            json={},
            headers=_admin(),
        )
        assert missing_source.status_code == 422, missing_source.text
        assert _market_count(db_path) == 0


def test_suggestions_schema_migration_is_idempotent(tmp_path) -> None:
    db_path = _db(tmp_path)
    init_markets_schema(db_path)
    init_markets_schema(db_path)
    conn = connect(db_path)
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
    finally:
        conn.close()
    assert "suggestions" in tables
    assert "idx_suggestions_status_created" in indexes
    assert "idx_suggestions_account_status" in indexes

    # DB constraint mirrors server validation (blank and over-length rejected).
    import sqlite3

    import pytest

    raw = sqlite3.connect(db_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            raw.execute(
                "INSERT INTO suggestions(account_id, question) VALUES (?, ?)",
                (1, "   "),
            )
        raw.execute("ROLLBACK")
        with pytest.raises(sqlite3.IntegrityError):
            raw.execute(
                "INSERT INTO suggestions(account_id, question) VALUES (?, ?)",
                (1, "Q" * 201),
            )
        raw.execute("ROLLBACK")
    finally:
        raw.close()
