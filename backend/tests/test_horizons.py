from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import db
from app.config import Settings
from app.db import connect, init_schema
from app.errors import ApiError
from app.main import create_app
from app.markets import (
    backfill_resolve_at,
    create_market,
    create_market_tx,
    init_markets_schema,
    list_markets,
    market_bucket,
    normalize_resolve_at,
)

ADMIN = "test-admin-key"
DESCRIPTOR = "unused.db"

LIVE_QUESTIONS: tuple[tuple[str, str], ...] = (
    ("Will Addis Ababa get rain in the first week of April 2027?", "2027-04-07 00:00:00"),
    ("Will an Ethiopian athlete win the 2027 Boston Marathon title?", "2027-04-20 00:00:00"),
    (
        "Will the 2027 Grade 12 national exam pass rate exceed 10%?",
        "2027-09-30 00:00:00",
    ),
    ("Will people land on the Moon before 31 December 2027?", "2027-12-31 00:00:00"),
    ("Demo test: will this market resolve YES today?", ""),
    ("Will the demo group reach 10 forecasters by 7 January 2027?", "2027-01-07 00:00:00"),
    ("Will 50 total forecasts be placed by 7 January 2027?", "2027-01-07 00:00:00"),
    ("Will market 1 YES price end this week above 50%?", "2027-01-07 00:00:00"),
    ("Will it rain in Addis Ababa on 3 January 2027?", "2027-01-03 00:00:00"),
    ("Will enasiz reach 100 forecasters in 2027?", "2027-12-31 00:00:00"),
    ("Will the Addis Night theme be live before 1 January 2027?", "2027-01-01 00:00:00"),
    ("Will user-created markets ship in January 2027?", "2027-01-31 00:00:00"),
    ("Will the colleague reply this week?", "2027-01-07 00:00:00"),
    ("Will OpenCode quota last through the next build gate?", "2027-01-07 00:00:00"),
    (
        "Will the demo group place a forecast every day this week?",
        "2027-01-07 00:00:00",
    ),
    ("Will any demo user run out of points this week?", "2027-01-07 00:00:00"),
    (
        "Will the group calibration score pass 50% by 31 January 2027?",
        "2027-01-31 00:00:00",
    ),
    ("Will 5 markets resolve in January 2027?", "2027-01-31 00:00:00"),
    ("Will a new market be created every day this week?", "2027-01-07 00:00:00"),
    ("Will the bot send its first notification this week?", "2027-01-07 00:00:00"),
    ("Will enasiz have zero downtime days this week?", "2027-01-07 00:00:00"),
    ("Will the enasiz trademark application be filed in January 2027?", "2027-01-31 00:00:00"),
    (
        "Will the pricing discussion with the colleague happen in January 2027?",
        "2027-01-31 00:00:00",
    ),
    ("Will 20 markets be open at once by 7 January 2027?", "2027-01-07 00:00:00"),
    ("Will the first VOID resolution happen in January 2027?", "2027-01-31 00:00:00"),
)


def _settings(db_path: str = DESCRIPTOR) -> Settings:
    return Settings(
        db_path=db_path,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret="test-jwt-secret-0123456789abcdef",
        admin_key=ADMIN,
        debug_metrics=False,
    )


def _sqlite_db(tmp_path) -> str:
    path = str(tmp_path / "horizons.db")
    init_schema(path)
    init_markets_schema(path)
    return path


def _insert_market_raw(db_path: str, question: str, resolve_at: str | None = None) -> int:
    def _do(conn) -> int:
        row = conn.execute(
            "INSERT INTO markets(question, resolution_source, fallback_source, resolve_at) "
            "VALUES (?, 's', 'f', ?) RETURNING id",
            (question, resolve_at),
        ).fetchone()
        return int(row["id"])

    return db.run_tx(_do, db_path=db_path)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- SQLite


def test_market_bucket_boundary_14_days_and_null() -> None:
    now = datetime(2027, 1, 1, 12, 0, 0, tzinfo=UTC)
    assert market_bucket("2027-01-15 12:00:00", now=now) == "short"
    assert market_bucket("2027-01-15 12:00:01", now=now) == "long"
    assert market_bucket("2027-01-15 11:59:59", now=now) == "short"
    assert market_bucket("2027-01-01 11:59:59", now=now) == "short"
    assert market_bucket(None, now=now) == "long"
    assert market_bucket("", now=now) == "long"


def test_resolve_at_normalization_rejects_past_and_invalid() -> None:
    now = datetime(2027, 1, 1, 12, 0, 0, tzinfo=UTC)
    assert normalize_resolve_at(None, now=now) is None
    assert (
        normalize_resolve_at("2027-01-02T03:00:00+03:00", now=now)
        == "2027-01-02 00:00:00"
    )
    with pytest.raises(ApiError) as past:
        normalize_resolve_at("2027-01-01 11:59:59", now=now)
    assert past.value.status_code == 422
    with pytest.raises(ApiError) as invalid:
        normalize_resolve_at("not-a-date", now=now)
    assert invalid.value.status_code == 422


def test_api_resolve_at_create_filter_and_validation(tmp_path) -> None:
    db_path = _sqlite_db(tmp_path)
    app = create_app(_settings(db_path), mm_enabled=False)
    now = datetime.now(UTC)
    with TestClient(app) as client:
        body = {
            "question": "Short horizon?",
            "resolution_source": "source A",
            "fallback_source": "source B",
        }
        short = client.post(
            "/api/admin/markets",
            json={**body, "resolve_at": _iso(now + timedelta(days=3))},
            headers={"X-Admin-Key": ADMIN},
        )
        assert short.status_code == 200, short.text
        assert short.json()["bucket"] == "short"
        assert short.json()["resolve_at"] is not None

        long = client.post(
            "/api/admin/markets",
            json={
                **body,
                "question": "Long horizon?",
                "resolve_at": _iso(now + timedelta(days=30)),
            },
            headers={"X-Admin-Key": ADMIN},
        )
        assert long.status_code == 200, long.text
        assert long.json()["bucket"] == "long"

        no_date = client.post(
            "/api/admin/markets",
            json={**body, "question": "No horizon?"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert no_date.status_code == 200, no_date.text
        assert no_date.json()["resolve_at"] is None
        assert no_date.json()["bucket"] == "long"

        listed = client.get("/api/markets")
        assert listed.status_code == 200
        items = listed.json()
        assert len(items) == 3
        assert all("resolve_at" in item and "bucket" in item for item in items)
        assert {item["question"]: item["bucket"] for item in items} == {
            "Short horizon?": "short",
            "Long horizon?": "long",
            "No horizon?": "long",
        }

        only_short = client.get("/api/markets", params={"bucket": "short"})
        assert only_short.status_code == 200
        assert [m["question"] for m in only_short.json()] == ["Short horizon?"]

        only_long = client.get("/api/markets", params={"bucket": "long"})
        assert only_long.status_code == 200
        assert {m["question"] for m in only_long.json()} == {
            "Long horizon?",
            "No horizon?",
        }

        for bad in ("invalid", "Short", ""):
            invalid_bucket = client.get("/api/markets", params={"bucket": bad})
            assert invalid_bucket.status_code == 422, (bad, invalid_bucket.text)

        past = client.post(
            "/api/admin/markets",
            json={**body, "question": "Past?", "resolve_at": "2020-01-01T00:00:00Z"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert past.status_code == 422, past.text

        invalid = client.post(
            "/api/admin/markets",
            json={**body, "question": "Bad date?", "resolve_at": "tomorrow"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert invalid.status_code == 422, invalid.text

        empty = client.post(
            "/api/admin/markets",
            json={**body, "question": "Empty date?", "resolve_at": ""},
            headers={"X-Admin-Key": ADMIN},
        )
        assert empty.status_code == 422, empty.text


def test_sqlite_migration_idempotent_on_existing_db(tmp_path) -> None:
    path = str(tmp_path / "legacy.db")
    raw = sqlite3.connect(path)
    try:
        raw.execute(
            """
            CREATE TABLE accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL UNIQUE,
                balance_mu INTEGER NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        raw.execute(
            """
            CREATE TABLE markets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question TEXT NOT NULL,
                resolution_source TEXT NOT NULL,
                fallback_source TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN',
                resolution TEXT,
                collateral_mu INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                resolved_at TEXT
            )
            """
        )
        raw.execute(
            "INSERT INTO markets(question, resolution_source, fallback_source) "
            "VALUES ('Legacy market?', 's', 'f')"
        )
        raw.commit()
    finally:
        raw.close()

    init_schema(path)
    init_markets_schema(path)
    init_markets_schema(path)

    conn = connect(path)
    try:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(markets)").fetchall()}
        assert "resolve_at" in cols
        rows = conn.execute("SELECT question, resolve_at FROM markets").fetchall()
        assert [(row[0], row[1]) for row in rows] == [("Legacy market?", None)]
    finally:
        conn.close()


def _sqlite_market_rows(db_path: str) -> dict[int, tuple[str, str | None]]:
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT id, question, resolve_at FROM markets ORDER BY id"
        ).fetchall()
        return {int(row[0]): (row[1], row[2]) for row in rows}
    finally:
        conn.close()


def test_backfill_only_fills_nulls_and_leaves_unmatched_market(tmp_path) -> None:
    db_path = _sqlite_db(tmp_path)
    # Shift IDs away from live IDs to prove substring matching, not ID matching.
    _insert_market_raw(db_path, "Unrelated extra market?")
    ids: list[int] = []
    for question, _ in LIVE_QUESTIONS:
        ids.append(_insert_market_raw(db_path, question))
    custom_id = ids[7]  # market 8 question has a pre-existing user value
    db.run_tx(
        lambda conn: conn.execute(
            "UPDATE markets SET resolve_at = '2030-06-01 00:00:00' WHERE id = ?",
            (custom_id,),
        ),
        db_path=db_path,
    )

    first = backfill_resolve_at(db_path)
    assert first == 23

    rows = _sqlite_market_rows(db_path)
    assert rows[1] == ("Unrelated extra market?", None)
    for index, (question, expected) in enumerate(LIVE_QUESTIONS):
        mid = ids[index]
        actual_question, resolve_at = rows[mid]
        assert actual_question == question
        if index == 7:
            assert resolve_at == "2030-06-01 00:00:00"
        else:
            assert resolve_at == (expected or None), (index + 1, question, resolve_at)

    snapshot = rows
    second = backfill_resolve_at(db_path)
    assert second == 0
    after = _sqlite_market_rows(db_path)
    assert after == snapshot


def test_startup_backfill_applies_to_pre_existing_markets(tmp_path) -> None:
    db_path = _sqlite_db(tmp_path)
    _insert_market_raw(db_path, "Old: Will it rain in Addis Ababa on 3 January 2027?")
    _insert_market_raw(db_path, "Demo test: will this market resolve YES today?")
    app = create_app(_settings(db_path), mm_enabled=False)
    with TestClient(app) as client:
        markets = client.get("/api/markets").json()
    assert [m["question"] for m in markets] == [
        "Old: Will it rain in Addis Ababa on 3 January 2027?",
        "Demo test: will this market resolve YES today?",
    ]
    assert markets[0]["resolve_at"] == "2027-01-03 00:00:00"
    assert markets[1]["resolve_at"] is None


# --------------------------------------------------------------------------- Postgres


def test_postgres_migration_idempotent_on_existing_db(pg_schema: str) -> None:
    db.init_schema()
    db.init_markets_schema()
    assert db.db_mode() == "postgres"

    def _drop_column(conn) -> None:
        conn.execute("ALTER TABLE markets DROP COLUMN resolve_at")

    db.run_tx(_drop_column)
    db.run_tx(
        lambda conn: conn.execute(
            "INSERT INTO markets(question, resolution_source, fallback_source) "
            "VALUES ('Legacy PG market?', 's', 'f')"
        )
    )

    db.init_markets_schema()
    db.init_markets_schema()

    cols = db.run_read(
        lambda conn: [
            tuple(row)
            for row in conn.execute(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'markets' "
                "AND column_name = 'resolve_at'"
            ).fetchall()
        ]
    )
    assert cols == [("resolve_at", "timestamp with time zone")]
    rows = db.run_read(
        lambda conn: [
            tuple(row)
            for row in conn.execute(
                "SELECT question, resolve_at FROM markets ORDER BY id"
            ).fetchall()
        ]
    )
    assert rows == [("Legacy PG market?", None)]


def test_postgres_horizon_api_filter_startup_backfill_and_validation(
    pg_schema: str,
) -> None:
    db.init_schema()
    db.init_markets_schema()
    assert db.db_mode() == "postgres"

    questions = (
        ("Unrelated extra market?", None),
        ("Copy: Will enasiz reach 100 forecasters in 2027?", None),
        ("Demo test: will this market resolve YES today?", None),
        ("Will the demo group reach 10 forecasters by 7 January 2027?", "2030-06-01 00:00:00"),
    )
    db.run_tx(
        lambda conn: [
            conn.execute(
                "INSERT INTO markets(question, resolution_source, fallback_source, resolve_at) "
                "VALUES (?, 's', 'f', ?)",
                (question, resolve_at),
            )
            for question, resolve_at in questions
        ]
    )

    app = create_app(_settings(), mm_enabled=False)
    now = datetime.now(UTC)
    body = {
        "question": "PG short?",
        "resolution_source": "source A",
        "fallback_source": "source B",
    }
    with TestClient(app) as client:
        listed = client.get("/api/markets")
        assert listed.status_code == 200, listed.text
        by_question = {m["question"]: m for m in listed.json()}
        assert by_question["Unrelated extra market?"]["resolve_at"] is None
        assert by_question["Unrelated extra market?"]["bucket"] == "long"
        assert (
            by_question["Copy: Will enasiz reach 100 forecasters in 2027?"]["resolve_at"]
            == "2027-12-31 00:00:00"
        )
        assert (
            by_question["Demo test: will this market resolve YES today?"]["resolve_at"]
            is None
        )
        assert (
            by_question[
                "Will the demo group reach 10 forecasters by 7 January 2027?"
            ]["resolve_at"]
            == "2030-06-01 00:00:00"
        )

        short = client.post(
            "/api/admin/markets",
            json={**body, "resolve_at": _iso(now + timedelta(days=3))},
            headers={"X-Admin-Key": ADMIN},
        )
        assert short.status_code == 200, short.text
        assert short.json()["bucket"] == "short"

        long = client.post(
            "/api/admin/markets",
            json={
                **body,
                "question": "PG long?",
                "resolve_at": _iso(now + timedelta(days=30)),
            },
            headers={"X-Admin-Key": ADMIN},
        )
        assert long.status_code == 200, long.text
        assert long.json()["bucket"] == "long"

        no_date = client.post(
            "/api/admin/markets",
            json={**body, "question": "PG no date?"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert no_date.status_code == 200, no_date.text
        assert no_date.json()["resolve_at"] is None
        assert no_date.json()["bucket"] == "long"

        short_filter = client.get("/api/markets", params={"bucket": "short"})
        assert short_filter.status_code == 200
        assert {m["question"] for m in short_filter.json()} == {"PG short?"}

        long_filter = client.get("/api/markets", params={"bucket": "long"})
        assert long_filter.status_code == 200
        long_questions = {m["question"] for m in long_filter.json()}
        assert {"PG long?", "PG no date?", "Unrelated extra market?"} <= long_questions
        assert "PG short?" not in long_questions
        assert all(m["bucket"] == "long" for m in long_filter.json())

        invalid_bucket = client.get("/api/markets", params={"bucket": "medium"})
        assert invalid_bucket.status_code == 422

        past = client.post(
            "/api/admin/markets",
            json={**body, "question": "PG past?", "resolve_at": "2020-01-01T00:00:00Z"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert past.status_code == 422

    # Re-running startup backfill is idempotent and does not overwrite existing values.
    assert backfill_resolve_at(DESCRIPTOR) == 0

    # Direct list helper validation also rejects an unknown bucket.
    with pytest.raises(ApiError) as direct_invalid:
        list_markets(DESCRIPTOR, bucket="medium")
    assert direct_invalid.value.status_code == 422

    # Future create direct helper returns the same payload shape in Postgres.
    created = create_market(
        DESCRIPTOR,
        "PG direct?",
        "s",
        "f",
        _iso(now + timedelta(days=2)),
    )
    assert created["bucket"] == "short"
    assert created["resolve_at"] is not None

    # Unused helpers remain covered for typing/import sanity.
    db.run_tx(
        lambda conn: create_market_tx(conn, "PG tx helper?", "s", "f", None)
    )
