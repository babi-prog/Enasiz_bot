from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

from app import db, seed
from app.auth import issue_token
from app.config import Settings
from app.db import connect, init_schema
from app.ledger import create_account_tx
from app.main import create_app
from app.markets import (
    backfill_categories,
    create_market,
    infer_category,
    init_markets_schema,
)

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"
DESCRIPTOR = "unused.db"

LIVE_QUESTIONS_WITH_CATEGORY: tuple[tuple[str, str], ...] = (
    ("Will Addis Ababa get rain in the first week of April 2027?", "weather"),
    ("Will an Ethiopian athlete win the 2027 Boston Marathon title?", "sports"),
    ("Will the 2027 Grade 12 national exam pass rate exceed 10%?", "exams"),
    ("Will people land on the Moon before 31 December 2027?", "tech"),
    ("Demo test: will this market resolve YES today?", "tech"),
    ("Will the demo group reach 10 forecasters by 7 January 2027?", "community"),
    ("Will 50 total forecasts be placed by 7 January 2027?", "community"),
    ("Will market 1 YES price end this week above 50%?", "tech"),
    ("Will it rain in Addis Ababa on 3 January 2027?", "weather"),
    ("Will enasiz reach 100 forecasters in 2027?", "community"),
    ("Will the Addis Night theme be live before 1 January 2027?", "culture"),
    ("Will user-created markets ship in January 2027?", "tech"),
    ("Will the colleague reply this week?", "community"),
    ("Will OpenCode quota last through the next build gate?", "tech"),
    ("Will the demo group place a forecast every day this week?", "community"),
    ("Will any demo user run out of points this week?", "community"),
    ("Will the group calibration score pass 50% by 31 January 2027?", "community"),
    ("Will 5 markets resolve in January 2027?", "community"),
    ("Will a new market be created every day this week?", "tech"),
    ("Will the bot send its first notification this week?", "tech"),
    ("Will enasiz have zero downtime days this week?", "tech"),
    ("Will the enasiz trademark application be filed in January 2027?", "culture"),
    ("Will the pricing discussion with the colleague happen in January 2027?", "culture"),
    ("Will 20 markets be open at once by 7 January 2027?", "tech"),
    ("Will the first VOID resolution happen in January 2027?", "tech"),
)


def _settings(db_path: str = DESCRIPTOR, admin_key: str = ADMIN) -> Settings:
    return Settings(
        db_path=db_path,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret=JWT_SECRET,
        admin_key=admin_key,
        debug_metrics=False,
    )


def _sqlite_db(tmp_path, name: str = "categories.db") -> str:
    path = str(tmp_path / name)
    init_schema(path)
    init_markets_schema(path)
    return path


def _insert_market(db_path: str, question: str, category: str | None = None) -> int:
    row = db.run_tx(
        lambda conn: conn.execute(
            "INSERT INTO markets(question, resolution_source, fallback_source, category) "
            "VALUES (?, 'src', 'fallback', ?) RETURNING id",
            (question, category),
        ).fetchone(),
        db_path=db_path,
    )
    return int(row[0])


def _category_map(db_path: str) -> dict[str, str | None]:
    rows = db.run_read(
        lambda conn: conn.execute("SELECT question, category FROM markets").fetchall(),
        db_path=db_path,
    )
    return {str(row[0]): row[1] for row in rows}


def test_infer_category_covers_all_live_questions() -> None:
    for question, expected in LIVE_QUESTIONS_WITH_CATEGORY:
        assert infer_category(question) == expected, question
    assert infer_category("An unrelated custom question?") is None
    assert infer_category(None) is None


def test_sqlite_migration_adds_nullable_category_idempotently(tmp_path) -> None:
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
        info = conn.execute("PRAGMA table_info(markets)").fetchall()
        columns = {row[1]: row for row in info}
        assert "category" in columns
        assert columns["category"][3] == 0  # nullable
        rows = conn.execute("SELECT question, category FROM markets").fetchall()
        assert [(row[0], row[1]) for row in rows] == [("Legacy market?", None)]
    finally:
        conn.close()


def test_backfill_categories_fills_nulls_only_and_is_idempotent(tmp_path) -> None:
    db_path = _sqlite_db(tmp_path)
    _insert_market(db_path, "Unrelated extra market?")
    for question, _ in LIVE_QUESTIONS_WITH_CATEGORY:
        _insert_market(db_path, question)
    preserved_id = _insert_market(
        db_path, "Will Addis Ababa get rain in the first week of April 2027?", "culture"
    )
    assert backfill_categories(db_path) == 25

    categories = _category_map(db_path)
    assert categories["Unrelated extra market?"] is None
    assert categories[
        "Will Addis Ababa get rain in the first week of April 2027?"
    ] == "culture"
    for question, expected in LIVE_QUESTIONS_WITH_CATEGORY:
        if question == "Will Addis Ababa get rain in the first week of April 2027?":
            continue
        assert categories[question] == expected, question
    assert db.run_read(
        lambda conn: conn.execute(
            "SELECT category FROM markets WHERE id = ?", (preserved_id,)
        ).fetchone()[0],
        db_path=db_path,
    ) == "culture"

    snapshot = categories
    assert backfill_categories(db_path) == 0
    assert _category_map(db_path) == snapshot


def test_api_category_create_validation_and_startup_backfill(tmp_path) -> None:
    db_path = _sqlite_db(tmp_path)
    _insert_market(db_path, "Old: Will it rain in Addis Ababa on 3 January 2027?")
    _insert_market(db_path, "Old: Will this custom stay uncategorized?")
    app = create_app(_settings(db_path), mm_enabled=False)
    with TestClient(app) as client:
        headers = {"X-Admin-Key": ADMIN}
        listed = client.get("/api/markets")
        assert listed.status_code == 200
        by_question = {item["question"]: item for item in listed.json()}
        assert by_question["Old: Will it rain in Addis Ababa on 3 January 2027?"][
            "category"
        ] == "weather"
        assert by_question["Old: Will this custom stay uncategorized?"][
            "category"
        ] is None

        base = {
            "question": "Admin categorized market?",
            "resolution_source": "source A",
            "fallback_source": "source B",
        }
        created = client.post(
            "/api/admin/markets",
            headers=headers,
            json={**base, "category": "sports"},
        )
        assert created.status_code == 200, created.text
        assert created.json()["category"] == "sports"

        uncategorized = client.post(
            "/api/admin/markets",
            headers=headers,
            json={**base, "question": "Admin nullable market?"},
        )
        assert uncategorized.status_code == 200, uncategorized.text
        assert uncategorized.json()["category"] is None

        invalid = client.post(
            "/api/admin/markets",
            headers=headers,
            json={**base, "question": "Admin bad category?", "category": "astrology"},
        )
        assert invalid.status_code == 422, invalid.text

        listed_after = client.get("/api/markets").json()
        assert [m["category"] for m in listed_after if m["question"] == "Admin bad category?"] == []
        assert {
            m["question"]: m["category"] for m in listed_after
        }["Admin categorized market?"] == "sports"


def test_suggestion_approve_accepts_category_and_infers_when_omitted(tmp_path) -> None:
    db_path = _sqlite_db(tmp_path)
    account = create_account_tx(7001, db_path=db_path).id
    token = issue_token(account, _settings(db_path))
    bearer = {"Authorization": f"Bearer {token}"}
    admin = {"X-Admin-Key": ADMIN}
    app = create_app(_settings(db_path), mm_enabled=False)
    with TestClient(app) as client:
        first = client.post(
            "/api/suggestions",
            headers=bearer,
            json={
                "question": "Will it rain in Addis Ababa on 3 January 2027?",
                "resolution_source_hint": "weather source",
            },
        )
        assert first.status_code == 200, first.text
        approved = client.post(
            f"/api/admin/suggestions/{first.json()['id']}/approve",
            headers=admin,
            json={"category": "sports"},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["market"]["category"] == "sports"

        second = client.post(
            "/api/suggestions",
            headers=bearer,
            json={
                "question": "Will the demo group reach 10 forecasters by 7 January 2027?",
                "resolution_source_hint": "demo source",
            },
        )
        assert second.status_code == 200, second.text
        inferred = client.post(
            f"/api/admin/suggestions/{second.json()['id']}/approve",
            headers=admin,
            json={},
        )
        assert inferred.status_code == 200, inferred.text
        assert inferred.json()["market"]["category"] == "community"

        third = client.post(
            "/api/suggestions",
            headers=bearer,
            json={
                "question": "Will the first VOID resolution happen in January 2027?",
                "resolution_source_hint": "resolution log",
            },
        )
        assert third.status_code == 200, third.text
        invalid = client.post(
            f"/api/admin/suggestions/{third.json()['id']}/approve",
            headers=admin,
            json={"category": "astrology"},
        )
        assert invalid.status_code == 422, invalid.text
        pending = client.get("/api/admin/suggestions", headers=admin).json()
        assert [item["id"] for item in pending] == [third.json()["id"]]


def test_seed_categories_and_idempotent_upgrade(tmp_path) -> None:
    db_path = _sqlite_db(tmp_path)
    expected = {
        "addis-rain-apr-2027": "weather",
        "boston-marathon-2027": "sports",
        "grade-12-pass-2027": "exams",
        "moon-landing-2027": "tech",
    }
    first = seed.seed_demo_markets(db_path)
    assert {m["category"] for m in first["markets"] if m["id"] in first["created_market_ids"]} == {
        "weather",
        "sports",
        "exams",
        "tech",
    }
    db.run_tx(
        lambda conn: conn.execute(
            "UPDATE markets SET category = NULL WHERE id = ?",
            (first["created_market_ids"][0],),
        ),
        db_path=db_path,
    )
    second = seed.seed_demo_markets(db_path)
    by_key = {
        row["seed_key"]: row["category"]
        for row in db.run_read(
            lambda conn: conn.execute(
                "SELECT sm.seed_key, m.category FROM seed_markers sm "
                "JOIN markets m ON m.id = sm.market_id"
            ).fetchall(),
            db_path=db_path,
        )
    }
    assert by_key == expected
    assert second["created_market_ids"] == []
    assert all(m["category"] is not None for m in second["markets"])


def test_postgres_category_migration_backfill_api_and_suggestions(pg_schema: str) -> None:
    db.init_schema()
    db.init_markets_schema()
    assert db.db_mode() == "postgres"

    def _all(sql: str) -> list[tuple[object, ...]]:
        return db.run_read(lambda c: [tuple(row) for row in c.execute(sql).fetchall()])

    db.run_tx(lambda conn: conn.execute("ALTER TABLE markets DROP COLUMN category"))
    db.run_tx(
        lambda conn: conn.execute(
            "INSERT INTO markets(question, resolution_source, fallback_source) "
            "VALUES ('Legacy PG market?', 's', 'f')"
        )
    )
    db.init_markets_schema()
    db.init_markets_schema()
    assert _all(
        "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'markets' "
        "AND column_name = 'category'"
    ) == [("category", "text", "YES")]

    db.run_tx(
        lambda conn: [
            conn.execute(
                "INSERT INTO markets(question, resolution_source, fallback_source) "
                "VALUES (?, 's', 'f')",
                (question,),
            )
            for question, _ in LIVE_QUESTIONS_WITH_CATEGORY
        ]
    )
    assert backfill_categories(None) == 25
    rows = _all("SELECT question, category FROM markets ORDER BY id")
    categories = {row[0]: row[1] for row in rows}
    assert categories["Legacy PG market?"] is None
    for question, expected in LIVE_QUESTIONS_WITH_CATEGORY:
        assert categories[question] == expected, question
    assert backfill_categories(None) == 0

    account = create_account_tx(8001).id
    token = issue_token(account, _settings())
    bearer = {"Authorization": f"Bearer {token}"}
    admin = {"X-Admin-Key": ADMIN}
    app = create_app(_settings(), mm_enabled=False)
    with TestClient(app) as client:
        created = client.post(
            "/api/admin/markets",
            headers=admin,
            json={
                "question": "PG categorized market?",
                "resolution_source": "src",
                "fallback_source": "fb",
                "category": "culture",
            },
        )
        assert created.status_code == 200, created.text
        assert created.json()["category"] == "culture"
        bad = client.post(
            "/api/admin/markets",
            headers=admin,
            json={
                "question": "PG bad category?",
                "resolution_source": "src",
                "fallback_source": "fb",
                "category": "astrology",
            },
        )
        assert bad.status_code == 422, bad.text
        suggestion = client.post(
            "/api/suggestions",
            headers=bearer,
            json={
                "question": "Will the demo group reach 10 forecasters by 7 January 2027?",
                "resolution_source_hint": "demo source",
            },
        )
        assert suggestion.status_code == 200, suggestion.text
        approved = client.post(
            f"/api/admin/suggestions/{suggestion.json()['id']}/approve",
            headers=admin,
            json={"category": "sports"},
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["market"]["category"] == "sports"
        listed = client.get("/api/markets")
        assert listed.status_code == 200
        by_question = {m["question"]: m["category"] for m in listed.json()}
        assert by_question["PG categorized market?"] == "culture"
    helper = create_market(DESCRIPTOR, "Helper category?", "src", "fb", None, "tech")
    assert helper["category"] == "tech"
