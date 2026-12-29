from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import stats
from app.auth import issue_token
from app.config import Settings
from app.db import init_schema, run_tx
from app.ledger import create_account_tx
from app.main import create_app
from app.markets import create_market_tx, init_markets_schema
from app.matcher import cancel_order_tx, place_order_tx, resolve_market_tx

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
    )


def _headers(account_id: int) -> dict[str, str]:
    token = issue_token(account_id, _settings("unused"))
    return {"Authorization": f"Bearer {token}"}


def _db(tmp_path) -> str:
    path = str(tmp_path / "dashboard.db")
    init_schema(path)
    init_markets_schema(path)
    return path


def _app(db_path: str):
    return create_app(_settings(db_path), mm_enabled=False)


def _acct(db_path: str, tid: int) -> int:
    return create_account_tx(tid, db_path=db_path).id


def _market(db_path: str, question: str = "Will it happen?") -> int:
    market = run_tx(
        lambda c: create_market_tx(c, question, "source data", "manual fallback"),
        db_path=db_path,
    )
    return int(market["id"])


def _place(
    db_path: str,
    aid: int,
    mid: int,
    cid: str,
    outcome: str,
    action: str,
    price: int,
    qty: int,
):
    return run_tx(
        lambda c: place_order_tx(c, aid, mid, cid, outcome, action, price, qty),
        db_path=db_path,
    )


def _cancel(db_path: str, aid: int, oid: int, mid: int):
    return run_tx(lambda c: cancel_order_tx(c, aid, oid, mid), db_path=db_path)


def _resolve(db_path: str, mid: int, resolution: str):
    return run_tx(lambda c: resolve_market_tx(c, mid, resolution), db_path=db_path)


def _set_resolved_at(db_path: str, mid: int, timestamp: str) -> None:
    def _do(conn: sqlite3.Connection) -> None:
        conn.execute(
            "UPDATE markets SET resolved_at = ? WHERE id = ?", (timestamp, mid)
        )

    run_tx(_do, db_path=db_path)


def _yes_buy(
    db_path: str,
    mid: int,
    aid: int,
    cp_aid: int,
    price_mu: int,
    qty: int,
    tag: str,
) -> None:
    _place(db_path, aid, mid, f"{tag}-a", "YES", "BUY", price_mu, qty)
    _place(db_path, cp_aid, mid, f"{tag}-b", "NO", "BUY", 1000 - price_mu, qty)


def _no_buy(
    db_path: str,
    mid: int,
    aid: int,
    cp_aid: int,
    own_price_mu: int,
    qty: int,
    tag: str,
) -> None:
    _place(db_path, aid, mid, f"{tag}-a", "NO", "BUY", own_price_mu, qty)
    _place(db_path, cp_aid, mid, f"{tag}-b", "YES", "BUY", 1000 - own_price_mu, qty)


def _snapshot(db_path: str) -> dict[str, list[tuple]]:
    conn = sqlite3.connect(db_path)
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        return {
            table: sorted(
                tuple(row)
                for row in conn.execute(f"SELECT * FROM {table}").fetchall()
            )
            for table in tables
        }
    finally:
        conn.close()


def _get(client: TestClient, path: str, aid: int) -> dict:
    response = client.get(path, headers=_headers(aid))
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------------- auth / access


def test_endpoints_require_jwt_and_reject_other_or_nonexistent_account(tmp_path) -> None:
    db = _db(tmp_path)
    a = _acct(db, 101)
    b = _acct(db, 102)
    paths = ["/api/me/dashboard", "/api/me/history", "/api/me/ledger"]
    with TestClient(_app(db)) as client:
        for path in paths:
            assert client.get(path).status_code == 401
            bad = client.get(path, headers={"Authorization": "Bearer not-a-jwt"})
            assert bad.status_code == 401
            # Token for account A, query account_id for account B -> 403.
            assert (
                client.get(f"{path}?account_id={b}", headers=_headers(a)).status_code
                == 403
            )
            # Matching account_id query is accepted.
            assert (
                client.get(f"{path}?account_id={a}", headers=_headers(a)).status_code
                == 200
            )
            # Nonexistent account_id still 403 before any lookup.
            r = client.get(f"{path}?account_id=999999", headers=_headers(a))
            assert r.status_code == 403
            assert r.json()["detail"] == "account_id does not match token"


# --------------------------------------------------------------------- empty state


def test_empty_history_user_has_nulls_and_empty_lists(tmp_path) -> None:
    db = _db(tmp_path)
    aid = _acct(db, 201)
    m1 = _market(db, "First open market?")
    _market(db, "Second open market?")
    with TestClient(_app(db)) as client:
        dash = _get(client, "/api/me/dashboard", aid)
        assert dash["balance"] == {
            "balance_mu": 1_000_000,
            "points": 1000,
            "remainder_mu": 0,
        }
        assert dash["reserved_mu"] == 0
        assert dash["positions"] == []
        assert dash["open_orders"] == []
        st = dash["stats"]
        assert st["resolved"] == 0
        assert st["correct"] == 0
        assert st["accuracy_bps"] is None
        assert st["streak"] == 0
        assert st["best_streak"] == 0
        assert len(st["calibration"]) == 10
        for bucket in st["calibration"]:
            assert bucket["count"] == 0
            assert bucket["correct"] == 0
            assert bucket["avg_entry_bps"] is None
            assert bucket["observed_bps"] is None
        assert dash["latest_result"] is None
        assert dash["suggested_market"]["id"] == m1

        hist = _get(client, "/api/me/history", aid)
        assert hist == {"items": [], "next_cursor": None}

        ledger = _get(client, "/api/me/ledger", aid)
        assert len(ledger["items"]) == 1
        entry = ledger["items"][0]
        assert entry["kind"] == "welcome_grant"
        assert entry["delta_mu"] == 1_000_000
        assert entry["balance_after_mu"] == 1_000_000
        assert ledger["next_cursor"] is None


# ------------------------------------------------------------ results and entry price


def test_correct_not_correct_void_and_no_side_entry_price(tmp_path) -> None:
    db = _db(tmp_path)
    a = _acct(db, 301)
    b = _acct(db, 302)

    m_yes = _market(db, "YES market?")
    _yes_buy(db, m_yes, a, b, 400, 10, "yes")
    _resolve(db, m_yes, "YES")
    _set_resolved_at(db, m_yes, "2026-01-01 00:00:01")

    m_no = _market(db, "NO market?")
    _no_buy(db, m_no, a, b, 300, 5, "no")
    _resolve(db, m_no, "NO")
    _set_resolved_at(db, m_no, "2026-01-01 00:00:02")

    m_wrong = _market(db, "Wrong market?")
    _yes_buy(db, m_wrong, a, b, 600, 2, "wrong")
    _resolve(db, m_wrong, "NO")
    _set_resolved_at(db, m_wrong, "2026-01-01 00:00:03")

    m_void = _market(db, "Void market?")
    _yes_buy(db, m_void, a, b, 500, 4, "void")
    _resolve(db, m_void, "VOID")
    _set_resolved_at(db, m_void, "2026-01-01 00:00:04")

    with TestClient(_app(db)) as client:
        dash = _get(client, "/api/me/dashboard", a)
        st = dash["stats"]
        assert st["resolved"] == 3
        assert st["correct"] == 2
        assert st["accuracy_bps"] == 2 * 10000 // 3 == 6666
        assert st["streak"] == 0  # newest non-void forecast (m_wrong) is not correct
        assert st["best_streak"] == 2

        cal = {bucket["bucket"]: bucket for bucket in st["calibration"]}
        assert cal[4]["count"] == 1 and cal[4]["correct"] == 1
        assert cal[4]["avg_entry_bps"] == 4000
        assert cal[4]["observed_bps"] == 10000
        # NO-side entry price uses the NO price (300), not the YES price (700).
        assert cal[3]["count"] == 1 and cal[3]["correct"] == 1
        assert cal[3]["avg_entry_bps"] == 3000
        assert cal[3]["observed_bps"] == 10000
        assert cal[6]["count"] == 1 and cal[6]["correct"] == 0
        assert cal[6]["avg_entry_bps"] == 6000
        assert cal[6]["observed_bps"] == 0
        assert cal[5]["count"] == 0  # void excluded from calibration
        assert sum(b["count"] for b in st["calibration"]) == 3

        latest = dash["latest_result"]
        assert latest["market_id"] == m_void
        assert latest["side"] == "yes"
        assert latest["result"] == "void"
        assert latest["correct"] is None

        hist = _get(client, "/api/me/history?limit=200", a)
        results = [item for item in hist["items"] if item["kind"] == "result"]
        by_market = {item["market_id"]: item for item in results}
        assert by_market[m_no]["side"] == "no"
        assert by_market[m_no]["result"] == "no"
        assert by_market[m_no]["correct"] is True
        assert by_market[m_no]["entry_price_mu"] == 300
        assert by_market[m_void]["result"] == "void"
        assert by_market[m_void]["correct"] is None
        assert "NO" not in {str(item.get("side")) for item in hist["items"]}
        assert "TRANSFER" not in {str(item.get("action")) for item in hist["items"]}


# ---------------------------------------------------- replay: partial reduce, net zero


def test_partial_reduce_cost_basis_and_net_zero_not_counted(tmp_path) -> None:
    db = _db(tmp_path)
    a = _acct(db, 401)
    b = _acct(db, 402)
    c = _acct(db, 403)
    mid = _market(db, "Replay market?")
    # Buy 1 YES at 400 and 2 YES at 300 -> qty 3, cost 1000.
    _yes_buy(db, mid, a, b, 400, 1, "buy1")
    _yes_buy(db, mid, a, b, 300, 2, "buy2")
    # Sell 1 YES at 500 to C -> removed = 1000 * 1 // 3 = 333, cost 667, qty 2.
    _place(db, a, mid, "sell-a", "YES", "SELL", 500, 1)
    _place(db, c, mid, "buy-c", "YES", "BUY", 500, 1)
    _resolve(db, mid, "YES")
    _set_resolved_at(db, mid, "2026-02-01 00:00:01")

    # Net zero market: 5 YES and 5 NO held at resolution.
    mid_zero = _market(db, "Net zero market?")
    _yes_buy(db, mid_zero, a, b, 400, 5, "z-yes")
    _no_buy(db, mid_zero, a, b, 500, 5, "z-no")
    _resolve(db, mid_zero, "YES")
    _set_resolved_at(db, mid_zero, "2026-02-01 00:00:02")

    with TestClient(_app(db)) as client:
        dash = _get(client, "/api/me/dashboard", a)
        st = dash["stats"]
        assert st["resolved"] == 1
        assert st["correct"] == 1
        assert st["accuracy_bps"] == 10000
        cal = {bucket["bucket"]: bucket for bucket in st["calibration"]}
        # cost 667 / qty 2 -> entry_price 333, entry_bps 3335, bucket 3.
        assert cal[3]["count"] == 1
        assert cal[3]["avg_entry_bps"] == 3335
        assert cal[3]["observed_bps"] == 10000
        assert sum(b["count"] for b in st["calibration"]) == 1
        assert dash["latest_result"]["market_id"] == mid
        assert dash["latest_result"]["entry_price_mu"] == 333

        hist = _get(client, "/api/me/history?limit=200", a)
        fill_items = [item for item in hist["items"] if item["kind"] == "fill"]
        sells = [
            item
            for item in fill_items
            if item["market_id"] == mid and item["action"] == "sell"
        ]
        assert len(sells) == 1 and sells[0]["price_mu"] == 500
        assert sells[0]["amount_mu"] == 500
        result_ids = [
            item["market_id"] for item in hist["items"] if item["kind"] == "result"
        ]
        assert mid_zero not in result_ids
        assert mid in result_ids


def test_bucket_edges_10_90_100_990_mu(tmp_path) -> None:
    db = _db(tmp_path)
    a = _acct(db, 501)
    b = _acct(db, 502)
    mids = []
    for index, price in enumerate((10, 90, 100, 990), start=1):
        mid = _market(db, f"Edge {price}?")
        mids.append(mid)
        _yes_buy(db, mid, a, b, price, 1, f"edge-{price}")
        _resolve(db, mid, "YES")
        _set_resolved_at(db, mid, f"2026-03-01 00:00:0{index}")
    with TestClient(_app(db)) as client:
        dash = _get(client, "/api/me/dashboard", a)
        cal = {bucket["bucket"]: bucket for bucket in dash["stats"]["calibration"]}
        assert cal[0]["count"] == 2  # 10 mu (1%) and 90 mu (9%)
        assert cal[0]["correct"] == 2
        assert cal[0]["avg_entry_bps"] == (100 + 900) // 2 == 500
        assert cal[0]["observed_bps"] == 10000
        assert cal[1]["count"] == 1  # 100 mu = 10%
        assert cal[1]["avg_entry_bps"] == 1000
        assert cal[9]["count"] == 1  # 990 mu = 99%
        assert cal[9]["avg_entry_bps"] == 9900
        for bucket in range(10):
            if bucket not in (0, 1, 9):
                assert cal[bucket]["count"] == 0


# ------------------------------------------------------------- streak and best streak


def test_streak_reset_best_streak_and_void_does_not_reset(tmp_path) -> None:
    db = _db(tmp_path)
    a = _acct(db, 601)
    b = _acct(db, 602)
    outcomes = ["YES", "YES", "YES", "NO", "YES", "VOID", "YES"]
    for index, resolution in enumerate(outcomes, start=1):
        mid = _market(db, f"Streak {index}?")
        _yes_buy(db, mid, a, b, 500, 1, f"streak-{index}")
        _resolve(db, mid, resolution)
        _set_resolved_at(db, mid, f"2026-04-01 00:00:{index:02d}")
    with TestClient(_app(db)) as client:
        dash = _get(client, "/api/me/dashboard", a)
        st = dash["stats"]
        assert st["resolved"] == 6  # void excluded
        assert st["correct"] == 5
        assert st["accuracy_bps"] == 5 * 10000 // 6 == 8333
        assert st["best_streak"] == 3
        # newest: YES, VOID(skipped), YES => 2; then NO resets.
        assert st["streak"] == 2


# ------------------------------------------- balance, reserved, open value, pagination


def test_balance_reserved_open_value_and_ledger_pagination(tmp_path) -> None:
    db = _db(tmp_path)
    a = _acct(db, 701)
    b = _acct(db, 702)
    open_mid = _market(db, "Open market?")
    order = _place(db, a, open_mid, "open-bid", "YES", "BUY", 300, 5)
    with TestClient(_app(db)) as client:
        dash = _get(client, "/api/me/dashboard", a)
        assert dash["balance"] == {
            "balance_mu": 998_500,
            "points": 998,
            "remainder_mu": 500,
        }
        assert dash["reserved_mu"] == 1500
        assert len(dash["open_orders"]) == 1
        o = dash["open_orders"][0]
        assert o["side"] == "yes"
        assert o["action"] == "buy"
        assert o["status"] == "open"
        assert o["price_mu"] == 300 and o["remaining"] == 5
        assert o["reserved_mu"] == 1500
        assert dash["positions"] == []
        # Earliest open market with an order is excluded; no other market -> null.
        assert dash["suggested_market"] is None
    _cancel(db, a, int(order["order"]["id"]), open_mid)

    trade_mid = _market(db, "Trade market?")
    _yes_buy(db, trade_mid, a, b, 400, 3, "trade")
    with TestClient(_app(db)) as client:
        dash = _get(client, "/api/me/dashboard", a)
        assert dash["reserved_mu"] == 0
        assert len(dash["positions"]) == 1
        pos = dash["positions"][0]
        assert pos["market_id"] == trade_mid
        assert pos["yes_qty"] == 3 and pos["no_qty"] == 0
        assert pos["yes_price_mu"] == 400
        assert pos["yes_estimated_value_mu"] == 1200
        assert pos["estimated_value_mu"] == 1200
        # Open position value is not part of the balance.
        assert dash["balance"]["balance_mu"] == 1_000_000 - 1200
        # Suggested market excludes markets with a position/order.
        assert dash["suggested_market"] is None

    _resolve(db, trade_mid, "YES")
    with TestClient(_app(db)) as client:
        dash = _get(client, "/api/me/dashboard", a)
        final_balance = dash["balance"]["balance_mu"]
        assert final_balance == 1_000_000 - 1200 + 3000 == 1_001_800
        assert dash["balance"]["points"] == 1001
        assert dash["balance"]["remainder_mu"] == 800
        assert dash["positions"] == []

        all_items = []
        cursor = None
        seen_cursors = set()
        while True:
            query = "/api/me/ledger?limit=2"
            if cursor is not None:
                query += f"&cursor={cursor}"
            page = _get(client, query, a)
            all_items.extend(page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
            assert cursor not in seen_cursors
            seen_cursors.add(cursor)
        ids = [item["id"] for item in all_items]
        assert len(ids) == 5
        assert len(set(ids)) == 5
        assert ids == sorted(ids, reverse=True)
        assert all_items[0]["balance_after_mu"] == final_balance
        kinds = [item["kind"] for item in all_items]
        assert kinds[0] == "result_payment"
        assert "order_released" in kinds
        assert "order_reserved" in kinds
        assert kinds[-1] == "welcome_grant"
        # balance_after_mu matches the running sum over the full ledger.
        running = 0
        for item in sorted(all_items, key=lambda x: x["id"]):
            running += item["delta_mu"]
            assert item["balance_after_mu"] == running
        assert running == final_balance

        # History pagination is stable too (no gaps or repeats).
        full_history = _get(client, "/api/me/history?limit=200", a)
        paged = []
        cursor = None
        while True:
            query = "/api/me/history?limit=1"
            if cursor is not None:
                query += f"&cursor={cursor}"
            page = _get(client, query, a)
            paged.extend(page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        assert paged == full_history["items"]
        assert len({(item["kind"], item["id"]) for item in paged}) == len(paged)

        assert (
            client.get(
                "/api/me/ledger?limit=201", headers=_headers(a)
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/api/me/ledger?cursor=bad", headers=_headers(a)
            ).status_code
            == 422
        )


def test_no_side_open_position_estimated_value_uses_no_price(tmp_path) -> None:
    db = _db(tmp_path)
    a = _acct(db, 801)
    b = _acct(db, 802)
    mid = _market(db, "NO position?")
    _no_buy(db, mid, a, b, 300, 4, "no-pos")
    with TestClient(_app(db)) as client:
        dash = _get(client, "/api/me/dashboard", a)
        pos = dash["positions"][0]
        assert pos["no_qty"] == 4
        assert pos["yes_price_mu"] == 700
        assert pos["no_estimated_value_mu"] == 1200
        assert pos["estimated_value_mu"] == 1200

    # Midpoint fallback when a market has no fills yet: BUY YES 400 (bid yes 400)
    # and BUY NO 300 (ask yes 700) do not cross.
    book_mid = _market(db, "Book midpoint?")
    _place(db, a, book_mid, "bid-yes", "YES", "BUY", 400, 1)
    _place(db, b, book_mid, "ask-no", "NO", "BUY", 300, 1)

    def _midpoint(conn: sqlite3.Connection) -> int | None:
        return stats._current_yes_price(conn, book_mid)

    assert stats.run_read(_midpoint, db) == (400 + 700) // 2 == 550
    one_sided = _market(db, "Single sided?")
    _place(db, a, one_sided, "one-bid", "YES", "BUY", 400, 1)

    def _single(conn: sqlite3.Connection) -> int | None:
        return stats._current_yes_price(conn, one_sided)

    assert stats.run_read(_single, db) is None


def test_database_content_unchanged_after_all_gets(tmp_path) -> None:
    db = _db(tmp_path)
    a = _acct(db, 901)
    b = _acct(db, 902)
    mid = _market(db, "Unchanged?")
    _yes_buy(db, mid, a, b, 420, 3, "unchanged")
    _place(db, a, mid, "resting", "YES", "BUY", 100, 2)
    _resolve(db, mid, "YES")
    before = _snapshot(db)
    with TestClient(_app(db)) as client:
        _get(client, "/api/me/dashboard", a)
        first_hist = _get(client, "/api/me/history?limit=1", a)
        if first_hist["next_cursor"]:
            _get(
                client,
                f"/api/me/history?limit=1&cursor={first_hist['next_cursor']}",
                a,
            )
        first_ledger = _get(client, "/api/me/ledger?limit=1", a)
        if first_ledger["next_cursor"]:
            _get(
                client,
                f"/api/me/ledger?limit=1&cursor={first_ledger['next_cursor']}",
                a,
            )
        assert (
            client.get(f"/api/me/dashboard?account_id={b}", headers=_headers(a)).status_code
            == 403
        )
        assert client.get("/api/me/dashboard").status_code == 401
    assert _snapshot(db) == before


# --------------------------------------------------------------------- unit checks


def test_split_balance_and_calibration_bucket_formula() -> None:
    assert stats.split_balance(0) == {
        "balance_mu": 0,
        "points": 0,
        "remainder_mu": 0,
    }
    assert stats.split_balance(1_234_567) == {
        "balance_mu": 1_234_567,
        "points": 1234,
        "remainder_mu": 567,
    }
    with pytest.raises(ValueError):
        stats.split_balance(1.5)  # type: ignore[arg-type]


def test_no_write_routes_registered(tmp_path) -> None:
    app = _app(_db(tmp_path))
    flattened = []
    for route in app.routes:
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            flattened.extend(original_router.routes)
        else:
            flattened.append(route)
    dashboard_paths = {"/api/me/dashboard", "/api/me/history", "/api/me/ledger"}
    dashboard_routes = [
        route
        for route in flattened
        if getattr(route, "path", "") in dashboard_paths
    ]
    assert len(dashboard_routes) == 3
    assert {route.path for route in dashboard_routes} == dashboard_paths
    for route in dashboard_routes:
        assert set(route.methods) == {"GET"}
