from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app import db
from app.config import Settings
from app.history import get_market_history
from app.ledger import create_account_tx
from app.main import create_app
from app.markets import create_market
from app.sql_tables import FILLS_TABLE

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"
DESCRIPTOR = "unused.db"


def _settings() -> Settings:
    return Settings(
        db_path=DESCRIPTOR,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret=JWT_SECRET,
        admin_key=ADMIN,
        debug_metrics=False,
        daily_markets_enabled=False,
    )


def _all(sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    return db.run_read(
        lambda conn: [tuple(row) for row in conn.execute(sql, params).fetchall()]
    )


def _seed_fills(
    market_id: int, fills: list[tuple[str, int]], base_telegram: int = 601
) -> None:
    maker = create_account_tx(base_telegram).id
    taker = create_account_tx(base_telegram + 1).id

    def _do(conn) -> None:
        maker_order = int(
            conn.execute(
                "INSERT INTO orders(account_id, market_id, client_order_id, outcome, "
                "action, price_mu, qty, remaining, reserved_mu, status, seq) "
                "VALUES (?, ?, 'seed-maker', 'YES', 'BUY', 500, 1, 1, 0, 'OPEN', 1) "
                "RETURNING id",
                (maker, market_id),
            ).fetchone()[0]
        )
        taker_order = int(
            conn.execute(
                "INSERT INTO orders(account_id, market_id, client_order_id, outcome, "
                "action, price_mu, qty, remaining, reserved_mu, status, seq) "
                "VALUES (?, ?, 'seed-taker', 'YES', 'BUY', 500, 1, 1, 0, 'OPEN', 2) "
                "RETURNING id",
                (taker, market_id),
            ).fetchone()[0]
        )
        for created_at, price_mu in fills:
            conn.execute(
                f"INSERT INTO {FILLS_TABLE}(market_id, maker_order_id, "
                "taker_order_id, qty, yes_price_mu, type, created_at) "
                "VALUES (?, ?, ?, 1, ?, 'MINT', ?)",
                (market_id, maker_order, taker_order, price_mu, created_at),
            )

    db.run_tx(_do)


def test_postgres_history_schema_order_range_downsample_empty_and_api(
    pg_schema: str,
) -> None:
    assert pg_schema.startswith("enasiz_test_")
    db.init_schema()
    db.init_markets_schema()
    db.init_markets_schema()
    assert db.db_mode() == "postgres"

    indexes = {
        row[0]
        for row in _all(
            "SELECT indexname FROM pg_indexes "
            "WHERE schemaname = current_schema()"
        )
    }
    assert "idx_market_fills_time" in indexes

    market_id = int(create_market(DESCRIPTOR, "PG history?", "src", "fallback")["id"])
    now = datetime(2027, 1, 10, 12, 0, 0, tzinfo=UTC)
    _seed_fills(
        market_id,
        [
            ("2027-01-10 11:30:00", 540),
            ("2026-12-20 10:00:00", 610),
            ("2027-01-09 13:00:00", 460),
            ("2027-01-09 11:00:00", 500),
        ],
    )

    all_points = get_market_history(DESCRIPTOR, market_id, "all", now=now)
    assert all_points["points"] == [
        {"timestamp": "2026-12-20T10:00:00Z", "yes_percent": 61},
        {"timestamp": "2027-01-09T11:00:00Z", "yes_percent": 50},
        {"timestamp": "2027-01-09T13:00:00Z", "yes_percent": 46},
        {"timestamp": "2027-01-10T11:30:00Z", "yes_percent": 54},
    ]
    week_points = get_market_history(DESCRIPTOR, market_id, "1w", now=now)
    assert [point["yes_percent"] for point in week_points["points"]] == [50, 46, 54]
    day_points = get_market_history(DESCRIPTOR, market_id, "1d", now=now)
    assert [point["yes_percent"] for point in day_points["points"]] == [46, 54]

    base = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)
    bursts = [
        (
            (base + timedelta(seconds=index * 10)).strftime("%Y-%m-%d %H:%M:%S"),
            10 + (index % 98) * 10,
        )
        for index in range(260)
    ]
    burst_id = int(create_market(DESCRIPTOR, "PG burst?", "src", "fallback")["id"])
    _seed_fills(burst_id, bursts, base_telegram=701)
    capped = get_market_history(
        DESCRIPTOR, burst_id, "1w", now=base + timedelta(days=1)
    )
    assert len(capped["points"]) == 200
    assert capped["points"][0] == {
        "timestamp": "2027-01-01T00:00:00Z",
        "yes_percent": 1,
    }

    empty_id = int(create_market(DESCRIPTOR, "PG empty?", "src", "fallback")["id"])
    assert get_market_history(DESCRIPTOR, empty_id, "all")["points"] == []

    app = create_app(_settings(), mm_enabled=False)
    with TestClient(app) as client:
        empty = client.get(f"/api/markets/{empty_id}/history")
        assert empty.status_code == 200, empty.text
        assert empty.headers["Cache-Control"] == "public, max-age=5"
        assert empty.json()["points"] == []

        seeded = client.get(f"/api/markets/{burst_id}/history?range=all")
        assert seeded.status_code == 200, seeded.text
        assert len(seeded.json()["points"]) == 200
        assert "idx_market_fills_time" in indexes

        bad_range = client.get(f"/api/markets/{market_id}/history?range=2d")
        assert bad_range.status_code == 422, bad_range.text
        missing = client.get("/api/markets/999999/history")
        assert missing.status_code == 404, missing.text
