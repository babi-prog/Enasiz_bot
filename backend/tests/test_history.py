from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.auth import issue_token
from app.config import Settings
from app.db import init_schema, run_tx
from app.history import get_market_history
from app.ledger import create_account_tx
from app.main import create_app
from app.markets import create_market, init_markets_schema
from app.sql_tables import FILLS_TABLE

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"


def _settings(db_path: str) -> Settings:
    return Settings(
        db_path=db_path,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret=JWT_SECRET,
        admin_key=ADMIN,
        debug_metrics=False,
        daily_markets_enabled=False,
    )


def _db(tmp_path, name: str = "history.db") -> str:
    path = str(tmp_path / name)
    init_schema(path)
    init_markets_schema(path)
    return path


def _market(db_path: str, question: str = "Will history work?") -> int:
    market = create_market(db_path, question, "source", "fallback")
    return int(market["id"])


def _seed_fills(
    db_path: str, market_id: int, fills: list[tuple[str, int]]
) -> None:
    maker = create_account_tx(501, db_path=db_path).id
    taker = create_account_tx(502, db_path=db_path).id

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

    run_tx(_do, db_path=db_path)


def _bot_quoted(client: TestClient, market_id: int):
    book = client.get(f"/api/markets/{market_id}/book").json()
    orders = [
        order
        for side in ("bids", "asks")
        for level in book[side]
        for order in level["orders"]
    ]
    return book if len([order for order in orders if order["is_bot"]]) == 2 else None


def _wait_until(fn, timeout: float = 5.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(0.02)
    return last


def test_history_ordering_and_range_filter(tmp_path) -> None:
    db_path = _db(tmp_path)
    market_id = _market(db_path)
    # Insert out of order to prove SQL timestamp ordering, not insertion id.
    _seed_fills(
        db_path,
        market_id,
        [
            ("2027-01-10 11:30:00", 540),
            ("2026-12-20 10:00:00", 610),
            ("2027-01-09 13:00:00", 460),
            ("2027-01-09 11:00:00", 500),
        ],
    )
    now = datetime(2027, 1, 10, 12, 0, 0, tzinfo=UTC)

    all_points = get_market_history(db_path, market_id, "all", now=now)
    assert all_points == {
        "market_id": market_id,
        "range": "all",
        "points": [
            {"timestamp": "2026-12-20T10:00:00Z", "yes_percent": 61},
            {"timestamp": "2027-01-09T11:00:00Z", "yes_percent": 50},
            {"timestamp": "2027-01-09T13:00:00Z", "yes_percent": 46},
            {"timestamp": "2027-01-10T11:30:00Z", "yes_percent": 54},
        ],
    }

    week_points = get_market_history(db_path, market_id, "1w", now=now)
    assert [point["timestamp"] for point in week_points["points"]] == [
        "2027-01-09T11:00:00Z",
        "2027-01-09T13:00:00Z",
        "2027-01-10T11:30:00Z",
    ]

    day_points = get_market_history(db_path, market_id, "1d", now=now)
    assert [point["yes_percent"] for point in day_points["points"]] == [46, 54]
    assert day_points["range"] == "1d"


def test_history_downsample_cap_preserves_endpoints(tmp_path) -> None:
    db_path = _db(tmp_path)
    market_id = _market(db_path)
    base = datetime(2027, 1, 1, 0, 0, 0, tzinfo=UTC)
    fills = [
        (
            (base + timedelta(seconds=index * 10)).strftime("%Y-%m-%d %H:%M:%S"),
            10 + (index % 98) * 10,
        )
        for index in range(260)
    ]
    _seed_fills(db_path, market_id, fills)

    result = get_market_history(
        db_path, market_id, "all", now=base + timedelta(days=1)
    )
    points = result["points"]
    assert len(points) == 200
    assert points[0] == {
        "timestamp": "2027-01-01T00:00:00Z",
        "yes_percent": 1,
    }
    assert points[-1] == {
        "timestamp": "2027-01-01T00:43:10Z",
        "yes_percent": (10 + (259 % 98) * 10) // 10,
    }
    timestamps = [point["timestamp"] for point in points]
    assert timestamps == sorted(set(timestamps))


def test_history_empty_market_and_api_validation(tmp_path) -> None:
    db_path = _db(tmp_path)
    empty_id = _market(db_path, "Will an empty market stay empty?")
    assert get_market_history(db_path, empty_id, "all") == {
        "market_id": empty_id,
        "range": "all",
        "points": [],
    }

    app = create_app(_settings(db_path), mm_enabled=False)
    with TestClient(app) as client:
        empty = client.get(f"/api/markets/{empty_id}/history")
        assert empty.status_code == 200, empty.text
        assert empty.headers["Cache-Control"] == "public, max-age=5"
        assert empty.json() == {
            "market_id": empty_id,
            "range": "1d",
            "points": [],
        }

        week = client.get(f"/api/markets/{empty_id}/history?range=1w")
        assert week.status_code == 200
        assert week.json()["range"] == "1w"
        assert week.json()["points"] == []

        bad_range = client.get(f"/api/markets/{empty_id}/history?range=2d")
        assert bad_range.status_code == 422, bad_range.text
        missing = client.get("/api/markets/999999/history")
        assert missing.status_code == 404, missing.text


def test_history_records_live_fill_point(tmp_path) -> None:
    db_path = _db(tmp_path)
    settings = _settings(db_path)
    account_id = create_account_tx(8802, db_path=db_path).id
    token = issue_token(account_id, settings)
    app = create_app(settings, mm_enabled=True)
    with TestClient(app) as client:
        created = client.post(
            "/api/admin/markets",
            headers={"X-Admin-Key": ADMIN},
            json={
                "question": "Will a live fill appear in probability history?",
                "resolution_source": "source",
                "fallback_source": "fallback",
                "category": "tech",
            },
        )
        assert created.status_code == 200, created.text
        market_id = int(created.json()["id"])
        assert _wait_until(lambda: _bot_quoted(client, market_id)) is not None

        order = client.post(
            f"/api/markets/{market_id}/orders",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "account_id": account_id,
                "client_order_id": "history-live-fill",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 990,
                "qty": 10,
            },
        )
        assert order.status_code == 200, order.text
        assert sum(int(fill["qty"]) for fill in order.json()["fills"]) == 10

        history = client.get(f"/api/markets/{market_id}/history?range=1d")
        assert history.status_code == 200, history.text
        assert history.headers["Cache-Control"] == "public, max-age=5"
        body = history.json()
        assert body["market_id"] == market_id
        assert body["range"] == "1d"
        assert len(body["points"]) == 1
        point = body["points"][0]
        assert point["yes_percent"] == 54
        assert point["timestamp"].endswith("Z")
