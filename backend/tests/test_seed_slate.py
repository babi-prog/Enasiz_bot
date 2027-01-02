from __future__ import annotations

import time
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app import db, seed
from app.config import Settings
from app.db import init_schema
from app.main import create_app
from app.markets import init_markets_schema, market_bucket

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"
DESCRIPTOR = "unused.db"

# Verbatim slate fields with Addis (UTC+3) resolve dates converted to UTC storage.
EXPECTED_SLATE: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "Will Arsenal beat Ipswich Town by 3 or more goals on Saturday 2 January?",
        "Premier League official result (kick-off 18:00 Addis)",
        "manual review by demo operator",
        "sports",
        "2027-01-02 18:00:00",
    ),
    (
        "Will Manchester City beat Tottenham Hotspur on Sunday 3 January?",
        "Premier League official result (kick-off 19:30 Addis)",
        "manual review by demo operator",
        "sports",
        "2027-01-03 19:00:00",
    ),
    (
        "Will the enasiz demo group reach 10 forecasters by Friday 8 January?",
        "enasiz admin account count",
        "manual count by demo operator",
        "tech",
        "2027-01-08 18:00:00",
    ),
    (
        "Will total forecasts placed on enasiz pass 50 by Friday 8 January?",
        "enasiz admin forecast count",
        "manual count by demo operator",
        "tech",
        "2027-01-08 18:00:00",
    ),
    (
        "Will Addis Ababa get rain on Sunday 10 January?",
        "National Meteorology Agency daily report",
        "manual review by demo operator",
        "weather",
        "2027-01-11 06:00:00",
    ),
    (
        "Will Chelsea beat Newcastle United on Sunday 3 January?",
        "Premier League official result (kick-off 17:00 Addis)",
        "manual review by demo operator",
        "sports",
        "2027-01-03 17:00:00",
    ),
    (
        "Will an Ethiopian athlete win a 2027 Boston Marathon title?",
        "Boston Marathon official results",
        "manual review by demo operator",
        "sports",
        "2027-04-20 18:00:00",
    ),
    (
        "Will the 2027 Grade 12 national exam pass rate exceed 10%?",
        "Ministry of Education official announcement",
        "manual review by demo operator",
        "exams",
        "2027-09-30 18:00:00",
    ),
)


def _settings(db_path: str = DESCRIPTOR) -> Settings:
    return Settings(
        db_path=db_path,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret=JWT_SECRET,
        admin_key=ADMIN,
        debug_metrics=False,
    )


def _sqlite_db(tmp_path) -> str:
    path = str(tmp_path / "seed-slate.db")
    init_schema(path)
    init_markets_schema(path)
    return path


def _all(sql: str, params: tuple[object, ...] = (), db_path: str | None = None):
    return db.run_read(
        lambda conn: [tuple(row) for row in conn.execute(sql, params).fetchall()],
        db_path=db_path,
    )


def _wait_all_bot_quoted(client: TestClient, market_ids: list[int]):
    def check():
        books = []
        for market_id in market_ids:
            response = client.get(f"/api/markets/{market_id}/book")
            if response.status_code != 200:
                return None
            book = response.json()
            if book["last_trade_yes_price_mu"] is not None:
                return None
            bid_bot = any(
                order["is_bot"]
                for level in book["bids"]
                for order in level["orders"]
            )
            ask_bot = any(
                order["is_bot"]
                for level in book["asks"]
                for order in level["orders"]
            )
            if not (bid_bot and ask_bot):
                return None
            books.append(book)
        return books

    deadline = time.time() + 5.0
    last = None
    while time.time() < deadline:
        last = check()
        if last:
            return last
        time.sleep(0.02)
    return last


def test_seed_slate_creates_verbatim_fields_and_is_idempotent(tmp_path) -> None:
    db_path = _sqlite_db(tmp_path)
    first = seed.seed_demo_markets(db_path)
    assert first["created_count"] == 11
    assert first["skipped_count"] == 1
    assert first["slate_created_count"] == 7
    assert first["slate_skipped_count"] == 1
    assert len(first["slate_markets"]) == len(EXPECTED_SLATE) == 8
    # The Grade 12 slate question already matches the legacy seed market.
    grade12_legacy_id = first["created_market_ids"][2]
    assert first["slate_skipped_ids"] == [grade12_legacy_id]

    rows = {
        row[0]: row
        for row in _all(
            "SELECT question, resolution_source, fallback_source, category, "
            "resolve_at FROM markets",
            db_path=db_path,
        )
    }
    assert len(rows) == 11
    for question, source, fallback, category, resolve_at in EXPECTED_SLATE[:7]:
        assert rows[question] == (question, source, fallback, category, resolve_at)
    # Existing legacy question is skipped and never modified.
    assert rows[EXPECTED_SLATE[7][0]] == (
        "Will the 2027 Grade 12 national exam pass rate exceed 10%?",
        "Education Ministry release (demo fixture)",
        "Manual review by demo operator",
        "exams",
        "2027-09-30 00:00:00",
    )

    fixed_now = datetime(2027, 1, 2, 12, 0, tzinfo=UTC)
    short_count = sum(
        1
        for spec in EXPECTED_SLATE[:7]
        if market_bucket(spec[4], now=fixed_now) == "short"
    )
    assert short_count == 6
    assert market_bucket(EXPECTED_SLATE[6][4], now=fixed_now) == "long"
    assert market_bucket(EXPECTED_SLATE[7][4], now=fixed_now) == "long"

    snapshot = _all(
        "SELECT id, question, resolution_source, fallback_source, category, "
        "resolve_at, status FROM markets ORDER BY id",
        db_path=db_path,
    )
    second = seed.seed_demo_markets(db_path)
    assert second["created_count"] == 0
    assert second["slate_created_count"] == 0
    assert second["slate_skipped_count"] == 8
    assert second["skipped_count"] == 12
    assert _all(
        "SELECT id, question, resolution_source, fallback_source, category, "
        "resolve_at, status FROM markets ORDER BY id",
        db_path=db_path,
    ) == snapshot
    assert len(snapshot) == 11


def test_seed_slate_skips_existing_question_without_modifying_it(tmp_path) -> None:
    db_path = _sqlite_db(tmp_path)
    existing_question = EXPECTED_SLATE[0][0]
    db.run_tx(
        lambda conn: conn.execute(
            "INSERT INTO markets(question, resolution_source, fallback_source) "
            "VALUES (?, 'custom source', 'custom fallback')",
            (existing_question,),
        ),
        db_path=db_path,
    )
    existing_id = int(
        _all(
            "SELECT id FROM markets WHERE question = ?",
            (existing_question,),
            db_path=db_path,
        )[0][0]
    )

    first = seed.seed_demo_markets(db_path)
    assert first["slate_created_count"] == 6
    assert existing_id in first["slate_skipped_ids"]
    assert first["created_count"] == 10
    assert first["skipped_count"] == 2
    row = _all(
        "SELECT question, resolution_source, fallback_source, category, resolve_at "
        "FROM markets WHERE id = ?",
        (existing_id,),
        db_path=db_path,
    )[0]
    assert row == (existing_question, "custom source", "custom fallback", None, None)
    assert (
        _all(
            "SELECT COUNT(*) FROM markets WHERE question = ?",
            (existing_question,),
            db_path=db_path,
        )[0][0]
        == 1
    )

    total = _all("SELECT COUNT(*) FROM markets", db_path=db_path)[0][0]
    second = seed.seed_demo_markets(db_path)
    assert second["created_count"] == 0
    assert second["skipped_count"] == 12
    assert _all("SELECT COUNT(*) FROM markets", db_path=db_path)[0][0] == total == 11


def test_seed_slate_arsenal_is_not_future_validated(tmp_path, monkeypatch) -> None:
    import app.markets as markets_module

    def _fail(*args, **kwargs):
        raise AssertionError("seed slate must not future-validate fixed dates")

    monkeypatch.setattr(markets_module, "normalize_resolve_at", _fail)
    db_path = _sqlite_db(tmp_path)
    result = seed.seed_demo_markets(db_path)
    assert result["slate_created_count"] == 7
    for question, source, fallback, category, resolve_at in EXPECTED_SLATE[:7]:
        row = _all(
            "SELECT resolution_source, fallback_source, category, resolve_at "
            "FROM markets WHERE question = ?",
            (question,),
            db_path=db_path,
        )
        assert row == [(source, fallback, category, resolve_at)]


def test_seed_slate_http_twice_creates_zero_and_quotes_all_sides(tmp_path) -> None:
    db_path = str(tmp_path / "seed-slate-api.db")
    app = create_app(_settings(db_path), mm_enabled=True)
    with TestClient(app) as client:
        headers = {"X-Admin-Key": ADMIN}
        first = client.post("/api/admin/seed", headers=headers)
        assert first.status_code == 200, first.text
        body1 = first.json()
        assert body1["created_count"] == 11
        assert body1["skipped_count"] == 1
        assert body1["slate_created_count"] == 7
        assert body1["slate_skipped_count"] == 1
        market_ids = [int(m["id"]) for m in client.get("/api/markets").json()]
        assert len(market_ids) == 11

        second = client.post("/api/admin/seed", headers=headers)
        assert second.status_code == 200, second.text
        body2 = second.json()
        assert body2["created_count"] == 0
        assert body2["slate_created_count"] == 0
        assert body2["slate_skipped_count"] == 8
        assert body2["skipped_count"] == 12
        assert [int(m["id"]) for m in client.get("/api/markets").json()] == market_ids

        books = _wait_all_bot_quoted(client, market_ids)
        assert books, "mm_bot did not quote both sides of every seeded market"
        for book in books:
            assert book["bids"][0]["price_mu"] == 460
            assert book["asks"][0]["price_mu"] == 540


def test_postgres_seed_slate_idempotent_and_quoted(pg_schema: str) -> None:
    db.init_schema()
    db.init_markets_schema()
    assert db.db_mode() == "postgres"
    app = create_app(_settings(), mm_enabled=True)
    with TestClient(app) as client:
        headers = {"X-Admin-Key": ADMIN}
        first = client.post("/api/admin/seed", headers=headers)
        assert first.status_code == 200, first.text
        body1 = first.json()
        assert body1["created_count"] == 11
        assert body1["skipped_count"] == 1
        assert body1["slate_created_count"] == 7
        assert body1["slate_skipped_count"] == 1
        rows = {
            row[0]: row
            for row in _all(
                "SELECT question, resolution_source, fallback_source, category, "
                "resolve_at FROM markets"
            )
        }
        assert len(rows) == 11
        for question, source, fallback, category, resolve_at in EXPECTED_SLATE[:7]:
            assert rows[question] == (question, source, fallback, category, resolve_at)
        market_ids = [int(m["id"]) for m in client.get("/api/markets").json()]
        assert len(market_ids) == 11

        second = client.post("/api/admin/seed", headers=headers)
        assert second.status_code == 200, second.text
        body2 = second.json()
        assert body2["created_count"] == 0
        assert body2["slate_created_count"] == 0
        assert body2["slate_skipped_count"] == 8
        assert body2["skipped_count"] == 12
        assert int(_all("SELECT COUNT(*) FROM markets")[0][0]) == 11

        books = _wait_all_bot_quoted(client, market_ids)
        assert books, "mm_bot did not quote both sides of every PG seeded market"
        for book in books:
            assert book["bids"][0]["price_mu"] == 460
            assert book["asks"][0]["price_mu"] == 540
