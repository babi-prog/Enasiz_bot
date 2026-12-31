from __future__ import annotations

import asyncio
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app import invariants, mm_bot
from app.auth import issue_token
from app.config import Settings
from app.db import connect, init_schema, run_tx
from app.errors import ApiError, QueueFullError
from app.ledger import create_account_tx, get_balance
from app.main import create_app
from app.markets import (
    create_market_tx,
    get_book,
    init_markets_schema,
    list_open_market_ids,
)
from app.matcher import (
    Matcher,
    cancel_order_tx,
    place_order_tx,
    resolve_market_tx,
)

ADMIN = "test-admin-key"


def _settings(db_path: str, admin_key: str = ADMIN) -> Settings:
    return Settings(
        db_path=db_path,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret="test-jwt-secret-0123456789abcdef",
        admin_key=admin_key,
        debug_metrics=False,
    )


def _auth(account_id: int) -> dict[str, str]:
    token = issue_token(account_id, _settings("unused"))
    return {"Authorization": f"Bearer {token}"}


def _db(tmp_path, name: str = "m.db") -> str:
    path = str(tmp_path / name)
    init_schema(path)
    init_markets_schema(path)
    return path


def _acct(db_path: str, tid: int) -> int:
    return create_account_tx(tid, db_path=db_path).id


def _market(db_path: str) -> int:
    market = run_tx(
        lambda c: create_market_tx(c, "Will it rain?", "station data", "manual fallback"),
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


def _cancel(db_path: str, aid: int, oid: int, mid: int | None = None):
    return run_tx(lambda c: cancel_order_tx(c, aid, oid, mid), db_path=db_path)


def _resolve(db_path: str, mid: int, resolution: str):
    return run_tx(lambda c: resolve_market_tx(c, mid, resolution), db_path=db_path)


def _bal(db_path: str, aid: int) -> int:
    conn = connect(db_path)
    try:
        return get_balance(conn, aid)
    finally:
        conn.close()


def _pos(db_path: str, aid: int, mid: int) -> tuple[int, int, int, int]:
    conn = connect(db_path)
    try:
        row = conn.execute(
            "SELECT yes_qty, no_qty, reserved_yes, reserved_no FROM positions "
            "WHERE account_id = ? AND market_id = ?",
            (aid, mid),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return (0, 0, 0, 0)
    return (row[0], row[1], row[2], row[3])


def _mint_yes(db_path: str, mid: int, tid_holder: int, tid_cp: int, qty: int, price: int = 400):
    """Holder buys YES at `price` against counterparty buying NO at 1000-price."""
    holder = _acct(db_path, tid_holder) if tid_holder else None
    cp = _acct(db_path, tid_cp) if tid_cp else None
    _place(db_path, holder, mid, f"mint-h-{tid_holder}-{qty}-{price}", "YES", "BUY", price, qty)
    _place(
        db_path, cp, mid, f"mint-c-{tid_cp}-{qty}-{price}", "NO", "BUY", 1000 - price, qty
    )
    return holder, cp


def _trade_rows(db_path: str) -> list[sqlite3.Row]:
    conn = connect(db_path)
    try:
        return conn.execute("SELECT * FROM trades ORDER BY id").fetchall()
    finally:
        conn.close()


def _ledger_rows(db_path: str) -> list[sqlite3.Row]:
    conn = connect(db_path)
    try:
        return conn.execute("SELECT * FROM ledger_entries ORDER BY id").fetchall()
    finally:
        conn.close()


# --------------------------------------------------------------------------- scenarios


def test_mint(tmp_path) -> None:
    db = _db(tmp_path)
    mid = _market(db)
    a = _acct(db, 101)
    b = _acct(db, 102)

    r1 = _place(db, a, mid, "a-buy-yes", "YES", "BUY", 600, 10)
    assert r1["fills"] == []
    assert r1["order"]["status"] == "OPEN"
    assert r1["order"]["reserved_mu"] == 6000
    assert _bal(db, a) == 994_000

    r2 = _place(db, b, mid, "b-buy-no", "NO", "BUY", 400, 10)
    assert len(r2["fills"]) == 1
    fill = r2["fills"][0]
    assert fill["type"] == "MINT"
    assert fill["yes_price_mu"] == 600
    assert fill["qty"] == 10
    assert fill["maker_order_id"] == r1["order"]["id"]
    assert r2["order"]["status"] == "FILLED"
    assert r2["order"]["reserved_mu"] == 0
    assert _bal(db, a) == 994_000
    assert _bal(db, b) == 996_000
    assert _pos(db, a, mid) == (10, 0, 0, 0)
    assert _pos(db, b, mid) == (0, 10, 0, 0)
    trades = _trade_rows(db)
    assert len(trades) == 1 and trades[0]["type"] == "MINT"
    assert trades[0]["yes_price_mu"] == 600 and trades[0]["qty"] == 10
    conn = connect(db)
    try:
        collateral = conn.execute(
            "SELECT collateral_mu FROM markets WHERE id = ?", (mid,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert collateral == 10_000
    assert invariants.check(db) == []


def test_mint_resell_void_conserves_mu_no_negative_system_accounts(tmp_path) -> None:
    """Mint YES/NO at 600/400, resell YES at 900, VOID: conserve mu, no negative accounts."""
    db = _db(tmp_path)
    mid = _market(db)
    # Disclosed system/bot account: exists but never trades in this scenario.
    bot_id = mm_bot.ensure_bot_account(db)
    a = _acct(db, 3101)
    b = _acct(db, 3102)
    c = _acct(db, 3103)
    bot_balance_expected = 1_000_000 + mm_bot.BOT_FUNDING_MU
    total_deposits = 3 * 1_000_000 + bot_balance_expected

    def _collateral() -> int:
        conn = connect(db)
        try:
            return int(
                conn.execute(
                    "SELECT collateral_mu FROM markets WHERE id = ?", (mid,)
                ).fetchone()[0]
            )
        finally:
            conn.close()

    def _assert_no_negative_accounts() -> tuple[int, int]:
        conn = connect(db)
        try:
            negative = int(
                conn.execute(
                    "SELECT COUNT(*) FROM accounts WHERE balance_mu < 0"
                ).fetchone()[0]
            )
            bot_negative = int(
                conn.execute(
                    "SELECT COUNT(*) FROM accounts WHERE is_bot = 1 AND balance_mu < 0"
                ).fetchone()[0]
            )
            total = int(
                conn.execute("SELECT COALESCE(SUM(balance_mu), 0) FROM accounts").fetchone()[0]
            )
            bot_balance = int(
                conn.execute(
                    "SELECT balance_mu FROM accounts WHERE id = ?", (bot_id,)
                ).fetchone()[0]
            )
        finally:
            conn.close()
        assert negative == 0
        assert bot_negative == 0
        assert bot_balance >= 0
        return total, bot_balance

    assert _assert_no_negative_accounts() == (total_deposits, bot_balance_expected)

    # Maker A bids YES at 600 (reserves 6,000); B buys NO at 400 -> MINT at yes 600.
    r_yes = _place(db, a, mid, "a-buy-yes-600", "YES", "BUY", 600, 10)
    assert r_yes["order"]["status"] == "OPEN"
    r_no = _place(db, b, mid, "b-buy-no-400", "NO", "BUY", 400, 10)
    assert [f["type"] for f in r_no["fills"]] == ["MINT"]
    assert r_no["fills"][0]["yes_price_mu"] == 600
    assert _bal(db, a) == 994_000  # paid 6,000
    assert _bal(db, b) == 996_000  # paid 4,000
    assert _bal(db, c) == 1_000_000
    assert _pos(db, a, mid) == (10, 0, 0, 0)
    assert _pos(db, b, mid) == (0, 10, 0, 0)
    assert _collateral() == 10_000
    total, bot_balance = _assert_no_negative_accounts()
    assert total + _collateral() == total_deposits
    assert bot_balance == bot_balance_expected

    # A resells all 10 YES at 900 to C -> TRANSFER at 900 (collateral stays 10,000).
    r_sell = _place(db, a, mid, "a-sell-yes-900", "YES", "SELL", 900, 10)
    assert r_sell["order"]["status"] == "OPEN"
    r_buy = _place(db, c, mid, "c-buy-yes-900", "YES", "BUY", 900, 10)
    assert [f["type"] for f in r_buy["fills"]] == ["TRANSFER"]
    assert r_buy["fills"][0]["yes_price_mu"] == 900
    assert _bal(db, a) == 1_003_000  # 994,000 + 9,000 proceeds
    assert _bal(db, b) == 996_000
    assert _bal(db, c) == 991_000  # 1,000,000 - 9,000
    assert _pos(db, a, mid) == (0, 0, 0, 0)
    assert _pos(db, b, mid) == (0, 10, 0, 0)
    assert _pos(db, c, mid) == (10, 0, 0, 0)
    assert _collateral() == 10_000
    total, bot_balance = _assert_no_negative_accounts()
    assert total + _collateral() == total_deposits
    assert bot_balance == bot_balance_expected

    # VOID pays 500 per share to the current YES holder (C) and NO holder (B).
    resolved = _resolve(db, mid, "VOID")
    assert resolved["resolved"] is True
    assert resolved["total_settled_mu"] == 10_000
    settlements = sorted(
        (s["account_id"], s["amount_mu"]) for s in resolved["settlements"]
    )
    assert settlements == sorted([(b, 5_000), (c, 5_000)])
    assert _bal(db, a) == 1_003_000
    assert _bal(db, b) == 1_001_000  # 996,000 + 5,000
    assert _bal(db, c) == 996_000  # 991,000 + 5,000
    assert _pos(db, a, mid) == (0, 0, 0, 0)
    assert _pos(db, b, mid) == (0, 0, 0, 0)
    assert _pos(db, c, mid) == (0, 0, 0, 0)
    assert _collateral() == 0

    total, bot_balance = _assert_no_negative_accounts()
    assert total == total_deposits  # all granted mu conserved across accounts
    assert bot_balance == bot_balance_expected  # system account untouched, never negative

    conn = connect(db)
    try:
        market_row = conn.execute(
            "SELECT status, resolution, collateral_mu FROM markets WHERE id = ?", (mid,)
        ).fetchone()
        assert tuple(market_row) == ("VOID", "VOID", 0)
        assert (
            conn.execute(
                "SELECT COALESCE(SUM(delta_mu), 0) FROM ledger_entries"
            ).fetchone()[0]
            == total_deposits
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM ledger_entries WHERE kind IN "
                "('GRANT','DEMO_DEPOSIT','DRIP')"
            ).fetchone()[0]
            == 5
        )
    finally:
        conn.close()
    assert invariants.check(db) == []


def test_transfer_with_price_improvement(tmp_path) -> None:
    db = _db(tmp_path)
    mid = _market(db)
    s, cp = _mint_yes(db, mid, 201, 202, 10, 400)  # s pays 4000, cp pays 6000
    assert _bal(db, s) == 996_000
    r_sell = _place(db, s, mid, "s-sell", "YES", "SELL", 500, 4)
    assert r_sell["fills"] == []
    assert _pos(db, s, mid) == (10, 0, 4, 0)

    t = _acct(db, 203)
    r_buy = _place(db, t, mid, "t-buy", "YES", "BUY", 600, 4)
    assert len(r_buy["fills"]) == 1
    fill = r_buy["fills"][0]
    assert fill["type"] == "TRANSFER"
    assert fill["yes_price_mu"] == 500
    assert fill["price_improvement_mu"] == 400
    assert _bal(db, t) == 998_000  # 1,000,000 - 2,400 reserve + 400 release
    assert _bal(db, s) == 998_000  # 996,000 + 2,000 settlement
    assert _pos(db, s, mid) == (6, 0, 0, 0)
    assert _pos(db, t, mid) == (4, 0, 0, 0)
    conn = connect(db)
    try:
        collateral = conn.execute(
            "SELECT collateral_mu FROM markets WHERE id = ?", (mid,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert collateral == 10_000
    entries = _ledger_rows(db)
    kinds = [e["kind"] for e in entries]
    assert "SETTLEMENT" in kinds and "ORDER_RELEASE" in kinds
    release = [e for e in entries if e["kind"] == "ORDER_RELEASE"][0]
    assert release["delta_mu"] == 400
    assert release["ref"] == f"improve:{r_buy['order']['id']}:{fill['trade_id']}"
    assert invariants.check(db) == []


def test_merge_with_seller_price_improvement(tmp_path) -> None:
    db = _db(tmp_path)
    mid = _market(db)
    s, m = _mint_yes(db, mid, 301, 302, 10, 400)  # s: +10 YES, m: +10 NO
    assert _pos(db, s, mid) == (10, 0, 0, 0)
    assert _pos(db, m, mid) == (0, 10, 0, 0)

    r_maker = _place(db, m, mid, "m-sell-no", "NO", "SELL", 600, 6)  # bid yes 400
    assert r_maker["order"]["reserved_mu"] == 0
    assert _pos(db, m, mid) == (0, 10, 0, 6)
    r_taker = _place(db, s, mid, "s-sell-yes", "YES", "SELL", 350, 6)  # ask yes 350
    assert len(r_taker["fills"]) == 1
    fill = r_taker["fills"][0]
    assert fill["type"] == "MERGE"
    assert fill["yes_price_mu"] == 400
    # Seller credited full execution proceeds (limit was 350 -> 300 mu improvement).
    assert _bal(db, s) == 1_000_000 - 4_000 + 2_400
    assert _bal(db, m) == 1_000_000 - 6_000 + 3_600
    assert _pos(db, s, mid) == (4, 0, 0, 0)
    assert _pos(db, m, mid) == (0, 4, 0, 0)
    conn = connect(db)
    try:
        collateral = conn.execute(
            "SELECT collateral_mu FROM markets WHERE id = ?", (mid,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert collateral == 4_000
    settles = [e for e in _ledger_rows(db) if e["kind"] == "SETTLEMENT"]
    assert sorted(e["delta_mu"] for e in settles) == [2_400, 3_600]
    assert invariants.check(db) == []


def test_partial_fill_and_cancel_remainder(tmp_path) -> None:
    db = _db(tmp_path)
    mid = _market(db)
    a = _acct(db, 401)
    b = _acct(db, 402)
    c = _acct(db, 403)

    r_a = _place(db, a, mid, "a1", "YES", "BUY", 500, 10)
    assert _bal(db, a) == 995_000
    r_b = _place(db, b, mid, "b1", "NO", "BUY", 500, 4)  # ask yes 500
    assert r_b["order"]["status"] == "FILLED"
    conn = connect(db)
    try:
        a_row = conn.execute(
            "SELECT remaining, reserved_mu, status FROM orders WHERE id = ?",
            (r_a["order"]["id"],),
        ).fetchone()
    finally:
        conn.close()
    assert tuple(a_row) == (6, 3000, "OPEN")
    assert _pos(db, a, mid) == (4, 0, 0, 0)
    assert _pos(db, b, mid) == (0, 4, 0, 0)

    r_c = _place(db, c, mid, "c1", "NO", "BUY", 500, 10)
    assert len(r_c["fills"]) == 1
    assert r_c["fills"][0]["qty"] == 6
    assert r_c["order"]["status"] == "OPEN"
    assert r_c["order"]["remaining"] == 4
    assert r_c["order"]["reserved_mu"] == 2000
    assert _bal(db, c) == 995_000
    assert _pos(db, c, mid) == (0, 6, 0, 0)
    assert _pos(db, a, mid) == (10, 0, 0, 0)

    cancel = _cancel(db, c, r_c["order"]["id"], mid)
    assert cancel["cancelled"] is True
    assert cancel["order"]["status"] == "CANCELLED"
    assert cancel["order"]["remaining"] == 0
    assert cancel["order"]["reserved_mu"] == 0
    assert _bal(db, c) == 997_000
    assert invariants.check(db) == []


def test_price_time_priority(tmp_path) -> None:
    db = _db(tmp_path)
    mid = _market(db)
    s1, _ = _mint_yes(db, mid, 501, 511, 5, 400)
    s2, _ = _mint_yes(db, mid, 502, 512, 5, 400)
    s3, _ = _mint_yes(db, mid, 503, 513, 5, 400)

    o1 = _place(db, s1, mid, "s1", "YES", "SELL", 520, 5)
    o2 = _place(db, s2, mid, "s2", "YES", "SELL", 500, 5)
    o3 = _place(db, s3, mid, "s3", "YES", "SELL", 500, 5)
    buyer = _acct(db, 520)
    rb = _place(db, buyer, mid, "buy", "YES", "BUY", 550, 12)
    fills = rb["fills"]
    assert [(f["maker_order_id"], f["yes_price_mu"], f["qty"]) for f in fills] == [
        (o2["order"]["id"], 500, 5),
        (o3["order"]["id"], 500, 5),
        (o1["order"]["id"], 520, 2),
    ]
    assert rb["order"]["status"] == "FILLED"
    assert sum(f["price_improvement_mu"] for f in fills) == 5 * 50 + 5 * 50 + 2 * 30
    assert _pos(db, buyer, mid) == (12, 0, 0, 0)
    assert _pos(db, s1, mid) == (3, 0, 3, 0)
    assert _pos(db, s2, mid) == (0, 0, 0, 0)
    assert _pos(db, s3, mid) == (0, 0, 0, 0)
    assert invariants.check(db) == []


def test_self_trade_cancels_own_oldest_matching_order(tmp_path) -> None:
    db = _db(tmp_path)
    mid = _market(db)
    a, _ = _mint_yes(db, mid, 601, 611, 20, 400)
    c, _ = _mint_yes(db, mid, 602, 612, 3, 400)

    ask_a1 = _place(db, a, mid, "a1", "YES", "SELL", 480, 5)
    ask_a2 = _place(db, a, mid, "a2", "YES", "SELL", 500, 5)
    ask_c = _place(db, c, mid, "c1", "YES", "SELL", 510, 3)
    assert _pos(db, a, mid) == (20, 0, 10, 0)

    rb = _place(db, a, mid, "a-buy", "YES", "BUY", 520, 7)
    assert rb["cancelled_self_order_ids"] == [ask_a1["order"]["id"], ask_a2["order"]["id"]]
    assert len(rb["fills"]) == 1
    fill = rb["fills"][0]
    assert fill["maker_order_id"] == ask_c["order"]["id"]
    assert fill["yes_price_mu"] == 510
    assert fill["qty"] == 3
    assert fill["type"] == "TRANSFER"
    assert rb["order"]["status"] == "OPEN"
    assert rb["order"]["remaining"] == 4
    assert rb["order"]["reserved_mu"] == 520 * 4
    assert _pos(db, a, mid) == (23, 0, 0, 0)
    assert _pos(db, c, mid) == (0, 0, 0, 0)
    # 1M - 8000 (mint) - 520*7 (reserve) + 30 (improvement on 3 shares)
    assert _bal(db, a) == 1_000_000 - 8_000 - 3_640 + 30
    assert _bal(db, c) == 1_000_000 - 1_200 + 1_530
    assert invariants.check(db) == []


def test_underfunded_rejects_whole_order(tmp_path) -> None:
    db = _db(tmp_path)
    mid = _market(db)
    a = _acct(db, 701)
    other = _acct(db, 702)
    entries_before = len(_ledger_rows(db))
    orders_before = 0

    with pytest.raises(ApiError) as exc:
        _place(db, a, mid, "too-big", "YES", "BUY", 990, 10_000)
    assert exc.value.status_code == 400 and "insufficient balance" in exc.value.detail
    assert _bal(db, a) == 1_000_000
    assert len(_ledger_rows(db)) == entries_before
    assert invariants.check(db) == []

    with pytest.raises(ApiError) as exc2:
        _place(db, a, mid, "no-shares", "YES", "SELL", 500, 1)
    assert exc2.value.status_code == 400 and "insufficient shares" in exc2.value.detail
    assert _pos(db, a, mid) == (0, 0, 0, 0)
    assert invariants.check(db) == []

    conn = connect(db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == orders_before
        assert conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 0
    finally:
        conn.close()

    # Reserved shares cannot be double-sold.
    s, _ = _mint_yes(db, mid, 703, 704, 5, 400)
    _place(db, s, mid, "s-rest", "YES", "SELL", 500, 5)
    with pytest.raises(ApiError):
        _place(db, s, mid, "s-over", "YES", "SELL", 500, 1)
    assert _pos(db, s, mid) == (5, 0, 5, 0)
    # The rejected client_order_id was never persisted (nothing written) and can be reused.
    _cancel(db, s, _last_order_id(db), mid)
    _place(db, s, mid, "s-over", "YES", "SELL", 500, 1)
    assert _pos(db, s, mid) == (5, 0, 1, 0)
    assert _bal(db, other) == 1_000_000
    assert invariants.check(db) == []


def _last_order_id(db_path: str) -> int:
    conn = connect(db_path)
    try:
        return int(conn.execute("SELECT MAX(id) FROM orders").fetchone()[0])
    finally:
        conn.close()


def test_idempotent_place_and_conflict(tmp_path) -> None:
    db = _db(tmp_path)
    mid = _market(db)
    mid2 = _market(db)
    a = _acct(db, 801)
    b = _acct(db, 802)
    _place(db, a, mid, "a1", "YES", "BUY", 400, 5)

    r1 = _place(db, a, mid, "replay", "YES", "BUY", 300, 7)
    bal_after_first = _bal(db, a)
    r2 = _place(db, a, mid, "replay", "YES", "BUY", 300, 7)
    assert r1 == r2
    assert _bal(db, a) == bal_after_first
    conn = connect(db)
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE account_id = ? AND client_order_id = 'replay'",
            (a,),
        ).fetchone()[0]
    finally:
        conn.close()
    assert count == 1

    for bad in (
        (mid, "YES", "BUY", 300, 8),
        (mid, "YES", "BUY", 310, 7),
        (mid, "NO", "BUY", 300, 7),
        (mid, "YES", "SELL", 300, 7),
        (mid2, "YES", "BUY", 300, 7),
    ):
        with pytest.raises(ApiError) as exc:
            _place(db, a, bad[0], "replay", bad[1], bad[2], bad[3], bad[4])
        assert exc.value.status_code == 409, bad
    assert _bal(db, a) == bal_after_first

    # Replay of a filled taker order returns its original fills.
    seller, _ = _mint_yes(db, mid, 803, 813, 2, 900)
    _place(db, seller, mid, "s-ask", "YES", "SELL", 950, 2)
    r_fill = _place(db, b, mid, "b-fill", "YES", "BUY", 980, 2)
    assert len(r_fill["fills"]) == 1 and r_fill["fills"][0]["yes_price_mu"] == 950
    replay = _place(db, b, mid, "b-fill", "YES", "BUY", 980, 2)
    assert replay == r_fill and len(replay["fills"]) == 1
    assert invariants.check(db) == []


def test_cancel_twice_and_ownership(tmp_path) -> None:
    db = _db(tmp_path)
    mid = _market(db)
    a = _acct(db, 901)
    b = _acct(db, 902)
    r = _place(db, a, mid, "a1", "YES", "BUY", 200, 10)
    oid = r["order"]["id"]
    assert _bal(db, a) == 998_000
    entries_before = len(_ledger_rows(db))

    with pytest.raises(ApiError) as exc:
        _cancel(db, b, oid, mid)
    assert exc.value.status_code == 403
    with pytest.raises(ApiError) as exc2:
        _cancel(db, a, 999_999, mid)
    assert exc2.value.status_code == 404

    c1 = _cancel(db, a, oid, mid)
    assert c1["cancelled"] is True
    assert c1["order"]["status"] == "CANCELLED"
    assert _bal(db, a) == 1_000_000
    assert len(_ledger_rows(db)) == entries_before + 1
    c2 = _cancel(db, a, oid, mid)
    assert c2["cancelled"] is False
    assert c2["order"]["status"] == "CANCELLED"
    assert _bal(db, a) == 1_000_000
    assert len(_ledger_rows(db)) == entries_before + 1
    assert invariants.check(db) == []


def test_resolve_yes_no_void_and_repeat(tmp_path) -> None:
    db = _db(tmp_path)
    # --- YES resolution ---
    mid = _market(db)
    a, b = _mint_yes(db, mid, 1001, 1002, 10, 600)  # a paid 6000, b paid 4000
    c = _acct(db, 1003)
    open_c = _place(db, c, mid, "c-open", "YES", "BUY", 100, 5)
    open_a = _place(db, a, mid, "a-open-sell", "YES", "SELL", 900, 4)
    assert _pos(db, a, mid) == (10, 0, 4, 0)
    assert _bal(db, c) == 999_500
    assert _bal(db, a) == 994_000

    res = _resolve(db, mid, "YES")
    assert res["resolved"] is True
    assert set(res["cancelled_orders"]) == {open_c["order"]["id"], open_a["order"]["id"]}
    assert res["settlements"] == [{"account_id": a, "amount_mu": 10_000}]
    assert res["market"]["status"] == "RESOLVED"
    assert res["market"]["resolution"] == "YES"
    assert res["market"]["collateral_mu"] == 0
    assert _bal(db, a) == 994_000 + 10_000
    assert _bal(db, b) == 996_000
    assert _bal(db, c) == 1_000_000
    assert _pos(db, a, mid) == (0, 0, 0, 0)
    assert _pos(db, b, mid) == (0, 0, 0, 0)
    assert invariants.check(db) == []

    again = _resolve(db, mid, "NO")
    assert again["resolved"] is False
    assert again["settlements"] == []
    assert _bal(db, a) == 1_004_000
    with pytest.raises(ApiError) as exc:
        _place(db, b, mid, "late", "YES", "BUY", 100, 1)
    assert exc.value.status_code == 409
    assert invariants.check(db) == []

    # --- NO resolution ---
    mid_no = _market(db)
    a2, b2 = _mint_yes(db, mid_no, 1011, 1012, 10, 300)
    res_no = _resolve(db, mid_no, "NO")
    assert res_no["resolved"] is True
    assert res_no["settlements"] == [{"account_id": b2, "amount_mu": 10_000}]
    assert res_no["market"]["status"] == "RESOLVED"
    assert res_no["market"]["resolution"] == "NO"
    assert _pos(db, a2, mid_no) == (0, 0, 0, 0)
    assert _pos(db, b2, mid_no) == (0, 0, 0, 0)
    assert invariants.check(db) == []

    # --- VOID resolution ---
    mid_void = _market(db)
    a3, b3 = _mint_yes(db, mid_void, 1021, 1022, 10, 300)
    res_void = _resolve(db, mid_void, "VOID")
    assert res_void["resolved"] is True
    assert res_void["market"]["status"] == "VOID"
    assert res_void["market"]["resolution"] == "VOID"
    payouts = {s["account_id"]: s["amount_mu"] for s in res_void["settlements"]}
    assert payouts == {a3: 5_000, b3: 5_000}
    assert res_void["total_settled_mu"] == 10_000
    assert _resolve(db, mid_void, "VOID")["resolved"] is False
    assert invariants.check(db) == []


# --------------------------------------------------------------------------- API / queue


def _wait_until(fn, timeout: float = 5.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(0.02)
    return last


def test_admin_market_validation_and_api_flow(tmp_path) -> None:
    db = _db(tmp_path)
    app = create_app(_settings(db), mm_enabled=False)
    with TestClient(app) as client:
        body = {
            "question": "Q?",
            "resolution_source": "source A",
            "fallback_source": "source B",
        }
        assert client.post("/api/admin/markets", json=body).status_code == 403
        assert (
            client.post(
                "/api/admin/markets", json=body, headers={"X-Admin-Key": "wrong"}
            ).status_code
            == 403
        )
        for bad in (
            {**body, "resolution_source": ""},
            {**body, "resolution_source": "   "},
            {**body, "fallback_source": ""},
            {**body, "fallback_source": "  "},
            {**body, "question": ""},
            {**body, "extra": 1},
        ):
            r = client.post("/api/admin/markets", json=bad, headers={"X-Admin-Key": ADMIN})
            assert r.status_code == 422, (bad, r.text)

        created = client.post("/api/admin/markets", json=body, headers={"X-Admin-Key": ADMIN})
        assert created.status_code == 200, created.text
        mid = created.json()["id"]
        assert created.json()["status"] == "OPEN"

        assert len(client.get("/api/markets").json()) == 1
        assert client.get(f"/api/markets/{mid}").json()["question"] == "Q?"
        assert client.get("/api/markets/99999").status_code == 404
        assert client.get("/api/markets/99999/book").status_code == 404

        # direct DB constraint: empty source strings rejected at schema level too
        raw = sqlite3.connect(db)
        try:
            with pytest.raises(sqlite3.IntegrityError):
                raw.execute(
                    "INSERT INTO markets(question, resolution_source, fallback_source) "
                    "VALUES ('q', '', 'f')"
                )
            raw.execute("ROLLBACK")
        finally:
            raw.close()

        aid = _acct(db, 1101)
        other = _acct(db, 1102)
        bad_orders = [
            {"outcome": "YES", "action": "BUY", "price_mu": 15, "qty": 1},
            {"outcome": "YES", "action": "BUY", "price_mu": 1000, "qty": 1},
            {"outcome": "YES", "action": "BUY", "price_mu": 0, "qty": 1},
            {"outcome": "YES", "action": "BUY", "price_mu": 100, "qty": 0},
            {"outcome": "YES", "action": "BUY", "price_mu": 100, "qty": 10_001},
            {"outcome": "MAYBE", "action": "BUY", "price_mu": 100, "qty": 1},
            {"outcome": "YES", "action": "HOLD", "price_mu": 100, "qty": 1},
            {"outcome": "YES", "action": "BUY", "price_mu": 100.0, "qty": 1},
            {"outcome": "YES", "action": "BUY", "price_mu": 100, "qty": "5"},
            {"outcome": "YES", "action": "BUY", "price_mu": 100, "qty": 1, "extra": True},
        ]
        for item in bad_orders:
            payload = {
                "account_id": aid,
                "client_order_id": "bad",
                **item,
            }
            r = client.post(f"/api/markets/{mid}/orders", json=payload, headers=_auth(aid))
            assert r.status_code == 422, (item, r.status_code, r.text)

        # unknown market
        r = client.post(
            "/api/markets/99999/orders",
            json={
                "account_id": aid,
                "client_order_id": "x",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 100,
                "qty": 1,
            },
            headers=_auth(aid),
        )
        assert r.status_code == 404

        order = {
            "account_id": aid,
            "client_order_id": "api-1",
            "outcome": "YES",
            "action": "BUY",
            "price_mu": 400,
            "qty": 5,
        }
        r1 = client.post(f"/api/markets/{mid}/orders", json=order, headers=_auth(aid))
        assert r1.status_code == 200, r1.text
        r2 = client.post(f"/api/markets/{mid}/orders", json=order, headers=_auth(aid))
        assert r2.status_code == 200
        assert r1.json() == r2.json()
        conflict = client.post(
            f"/api/markets/{mid}/orders", json={**order, "qty": 6}, headers=_auth(aid)
        )
        assert conflict.status_code == 409

        underfunded = client.post(
            f"/api/markets/{mid}/orders",
            json={
                "account_id": aid,
                "client_order_id": "api-too-big",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 990,
                "qty": 10_000,
            },
            headers=_auth(aid),
        )
        assert underfunded.status_code == 400

        # Worker survives the failed command and serves the next one.
        fill_order = {
            "account_id": other,
            "client_order_id": "api-2",
            "outcome": "NO",
            "action": "BUY",
            "price_mu": 600,
            "qty": 5,
        }
        r3 = client.post(f"/api/markets/{mid}/orders", json=fill_order, headers=_auth(other))
        assert r3.status_code == 200, r3.text
        assert r3.json()["fills"][0]["type"] == "MINT"
        assert r3.json()["fills"][0]["yes_price_mu"] == 400

        book = client.get(f"/api/markets/{mid}/book").json()
        assert book["bids"] == [] and book["asks"] == []
        assert book["last_trade_yes_price_mu"] == 400

        # Cancel via API + ownership check
        rest = client.post(
            f"/api/markets/{mid}/orders",
            json={
                "account_id": aid,
                "client_order_id": "api-rest",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 100,
                "qty": 2,
            },
            headers=_auth(aid),
        )
        assert rest.status_code == 200
        oid = rest.json()["order"]["id"]
        wrong = client.post(
            f"/api/markets/{mid}/orders/{oid}/cancel",
            json={"account_id": other},
            headers=_auth(other),
        )
        assert wrong.status_code == 403
        c1 = client.post(
            f"/api/markets/{mid}/orders/{oid}/cancel", json={"account_id": aid}, headers=_auth(aid)
        )
        assert c1.status_code == 200 and c1.json()["cancelled"] is True
        c2 = client.post(
            f"/api/markets/{mid}/orders/{oid}/cancel", json={"account_id": aid}, headers=_auth(aid)
        )
        assert c2.status_code == 200 and c2.json()["cancelled"] is False

        # Admin resolve
        assert (
            client.post(
                f"/api/admin/markets/{mid}/resolve", json={"resolution": "YES"}
            ).status_code
            == 403
        )
        resolved = client.post(
            f"/api/admin/markets/{mid}/resolve",
            json={"resolution": "YES"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["resolved"] is True
        again = client.post(
            f"/api/admin/markets/{mid}/resolve",
            json={"resolution": "YES"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert again.status_code == 200 and again.json()["resolved"] is False
    assert invariants.check(db) == []


def test_admin_unconfigured_key_returns_503(tmp_path) -> None:
    db = _db(tmp_path)
    app = create_app(_settings(db, admin_key=""), mm_enabled=False)
    with TestClient(app) as client:
        r = client.post(
            "/api/admin/markets",
            json={"question": "q", "resolution_source": "a", "fallback_source": "b"},
        )
        assert r.status_code == 503


def test_queue_full_raises_503(tmp_path) -> None:
    db = _db(tmp_path)
    m = Matcher(db)
    m.queue = asyncio.Queue(maxsize=1)
    m.queue.put_nowait({"type": "DUMMY"})
    with pytest.raises(QueueFullError):
        asyncio.run(m.submit("PLACE", account_id=1))

    app = create_app(_settings(db), mm_enabled=False)

    class FullMatcher:
        async def submit(self, cmd_type, **payload):
            raise QueueFullError("order queue is full")

        def schedule_requote(self, market_id):
            pass

    with TestClient(app) as client:
        app.state.matcher = FullMatcher()
        r = client.post(
            "/api/markets/1/orders",
            json={
                "account_id": 1,
                "client_order_id": "x",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 100,
                "qty": 1,
            },
            headers=_auth(1),
        )
        assert r.status_code == 503
        assert r.json()["detail"] == "order queue is full"
        r2 = client.post(
            "/api/admin/markets/1/resolve",
            json={"resolution": "YES"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert r2.status_code == 503


def test_mm_bot_quotes_cap_requote_and_resolve(tmp_path) -> None:
    db = _db(tmp_path)
    app = create_app(_settings(db), mm_enabled=True)
    user = _acct(db, 2001)
    with TestClient(app) as client:
        created = client.post(
            "/api/admin/markets",
            json={"question": "Bot market?", "resolution_source": "s1", "fallback_source": "s2"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert created.status_code == 200
        mid = created.json()["id"]

        def book_has_bot():
            book = client.get(f"/api/markets/{mid}/book").json()
            orders = [o for side in ("bids", "asks") for lvl in book[side] for o in lvl["orders"]]
            bot_orders = [o for o in orders if o["is_bot"]]
            return book if len(bot_orders) == 2 else None

        book = _wait_until(book_has_bot)
        assert book, "bot did not post initial quotes"
        assert len(book["bids"]) == 1 and book["bids"][0]["price_mu"] == 460
        assert book["bids"][0]["qty"] == 100
        ask = book["asks"][0]
        assert ask["price_mu"] == 540 and ask["qty"] == 100
        assert all(o["is_bot"] for lvl in book["bids"] + book["asks"] for o in lvl["orders"])
        assert book["last_trade_yes_price_mu"] is None

        conn = connect(db)
        try:
            bot_row = conn.execute(
                "SELECT a.id, a.is_bot FROM accounts a JOIN orders o ON o.account_id = a.id "
                "WHERE o.market_id = ? LIMIT 1",
                (mid,),
            ).fetchone()
            assert bot_row["is_bot"] == 1
            bot_id = int(bot_row["id"])
            assert mm_bot.compute_exposure(conn, bot_id, mid) == 92_000
        finally:
            conn.close()

        # Trade 1: user buys 1 YES at 540 from bot's BUY NO quote -> MINT at yes 540.
        r = client.post(
            f"/api/markets/{mid}/orders",
            json={
                "account_id": user,
                "client_order_id": "u1",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 540,
                "qty": 1,
            },
            headers=_auth(user),
        )
        assert r.status_code == 200, r.text
        assert r.json()["fills"][0]["type"] == "MINT"
        assert r.json()["fills"][0]["yes_price_mu"] == 540

        def requoted():
            b = client.get(f"/api/markets/{mid}/book").json()
            bid_prices = [lvl["price_mu"] for lvl in b["bids"] if any(
                o["is_bot"] for o in lvl["orders"])]
            ask_prices = [lvl["price_mu"] for lvl in b["asks"] if any(
                o["is_bot"] for o in lvl["orders"])]
            if bid_prices == [500] and ask_prices == [580]:
                return b
            return None

        book2 = _wait_until(requoted)
        assert book2, "bot did not requote after trade"
        # mid=540 -> BUY YES at 500, BUY NO at 1000-580=420 (ask yes 580)
        assert [lvl["price_mu"] for lvl in book2["bids"]] == [500]
        assert [lvl["price_mu"] for lvl in book2["asks"]] == [580]
        conn = connect(db)
        try:
            exposure = mm_bot.compute_exposure(conn, bot_id, mid)
        finally:
            conn.close()
        # position cost 1*1000 + reserved 500*100 + 420*100 = 93,000 <= 100,000
        assert exposure == 93_000

        # Trade 2: user buys 100 YES at 990, sweeping bot's ask at 580 -> bot at cap.
        r2 = client.post(
            f"/api/markets/{mid}/orders",
            json={
                "account_id": user,
                "client_order_id": "u2",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 990,
                "qty": 100,
            },
            headers=_auth(user),
        )
        assert r2.status_code == 200, r2.text
        assert r2.json()["fills"][0]["qty"] == 100
        assert r2.json()["fills"][0]["yes_price_mu"] == 580
        assert r2.json()["fills"][0]["price_improvement_mu"] == 100 * (990 - 580)

        def bot_stopped():
            b = client.get(f"/api/markets/{mid}/book").json()
            orders = [o for side in ("bids", "asks") for lvl in b[side] for o in lvl["orders"]]
            c = connect(db)
            try:
                exp = mm_bot.compute_exposure(c, bot_id, mid)
            finally:
                c.close()
            if not any(o["is_bot"] for o in orders) and exp >= mm_bot.EXPOSURE_CAP_MU:
                return True
            return False

        assert _wait_until(bot_stopped, timeout=5.0), "bot did not stop at cap"
        conn = connect(db)
        try:
            assert mm_bot.compute_exposure(conn, bot_id, mid) == 101_000
        finally:
            conn.close()
        conn = connect(db)
        try:
            bot_pos = conn.execute(
                "SELECT yes_qty, no_qty FROM positions WHERE account_id = ? AND market_id = ?",
                (bot_id, mid),
            ).fetchone()
        finally:
            conn.close()
        assert (bot_pos["yes_qty"], bot_pos["no_qty"]) == (0, 101)
        assert invariants.check(db) == []

        # Resolve: bot's open orders cancelled, no new quotes afterwards.
        resolved = client.post(
            f"/api/admin/markets/{mid}/resolve",
            json={"resolution": "NO"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert resolved.status_code == 200
        assert resolved.json()["resolved"] is True
        time.sleep(0.3)
        book3 = client.get(f"/api/markets/{mid}/book").json()
        assert all(not lvl["orders"] for lvl in book3["bids"] + book3["asks"])
        assert book3["status"] == "RESOLVED"
        settled = {s["account_id"]: s["amount_mu"] for s in resolved.json()["settlements"]}
        assert settled[bot_id] == 101 * 1000
        assert invariants.check(db) == []


def test_bot_not_requoted_after_resolve_and_open_market_ids(tmp_path) -> None:
    db = _db(tmp_path)
    app = create_app(_settings(db), mm_enabled=True)
    with TestClient(app) as client:
        mids = []
        for i in range(2):
            r = client.post(
                "/api/admin/markets",
                json={
                    "question": f"Q{i}",
                    "resolution_source": "s",
                    "fallback_source": "f",
                },
                headers={"X-Admin-Key": ADMIN},
            )
            mids.append(r.json()["id"])

        def both_quoted():
            for mid in mids:
                b = client.get(f"/api/markets/{mid}/book").json()
                n = sum(
                    1
                    for side in ("bids", "asks")
                    for lvl in b[side]
                    for o in lvl["orders"]
                    if o["is_bot"]
                )
                if n != 2:
                    return False
            return True

        assert _wait_until(both_quoted)
        assert invariants.check(db) == []
        assert sorted(list_open_market_ids(db)) == sorted(mids)

        r = client.post(
            f"/api/admin/markets/{mids[0]}/resolve",
            json={"resolution": "VOID"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert r.status_code == 200
        time.sleep(0.3)
        b0 = client.get(f"/api/markets/{mids[0]}/book").json()
        assert all(not lvl["orders"] for lvl in b0["bids"] + b0["asks"])
        assert list_open_market_ids(db) == [mids[1]]
        assert invariants.check(db) == []


def test_mm_bot_quotes_all_open_markets_beyond_old_cap(tmp_path) -> None:
    db = _db(tmp_path)
    app = create_app(_settings(db), mm_enabled=True)
    with TestClient(app) as client:
        mids = []
        for i in range(15):
            r = client.post(
                "/api/admin/markets",
                json={
                    "question": f"Cap test market {i}?",
                    "resolution_source": "s",
                    "fallback_source": "f",
                },
                headers={"X-Admin-Key": ADMIN},
            )
            assert r.status_code == 200, r.text
            mids.append(int(r.json()["id"]))

        def all_quoted():
            books = []
            for mid in mids:
                book = client.get(f"/api/markets/{mid}/book").json()
                bot_bid = any(
                    o["is_bot"] for lvl in book["bids"] for o in lvl["orders"]
                )
                bot_ask = any(
                    o["is_bot"] for lvl in book["asks"] for o in lvl["orders"]
                )
                if not (bot_bid and bot_ask):
                    return None
                books.append(book)
            return books

        books = _wait_until(all_quoted, timeout=15.0)
        assert books, "mm_bot did not quote all 15 open markets"
        assert len(books) == 15
        for book in books:
            assert book["bids"] and book["asks"]
    assert invariants.check(db) == []


def test_mm_bot_backfill_quotes_empty_open_market_idempotently(tmp_path) -> None:
    db = _db(tmp_path)
    bot_id = mm_bot.ensure_bot_account(db)
    mid = _market(db)
    resolved_mid = _market(db)
    _resolve(db, resolved_mid, "YES")

    before = get_book(db, mid)
    assert before["bids"] == [] and before["asks"] == []

    first = mm_bot.backfill_open_markets(db, bot_id)
    assert first["requoted_market_ids"] == [mid]
    book = get_book(db, mid)
    assert book["bids"] and book["asks"]
    assert all(
        o["is_bot"] for lvl in book["bids"] + book["asks"] for o in lvl["orders"]
    )
    assert get_book(db, resolved_mid)["bids"] == []

    def open_bot_order_count() -> tuple[int, int]:
        conn = connect(db)
        try:
            open_count = conn.execute(
                "SELECT COUNT(*) FROM orders WHERE account_id = ? AND status = 'OPEN'",
                (bot_id,),
            ).fetchone()[0]
            total_count = conn.execute(
                "SELECT COUNT(*) FROM orders WHERE account_id = ?", (bot_id,)
            ).fetchone()[0]
            return int(open_count), int(total_count)
        finally:
            conn.close()

    assert open_bot_order_count() == (2, 2)

    second = mm_bot.backfill_open_markets(db, bot_id)
    assert second["requoted_market_ids"] == []
    assert open_bot_order_count() == (2, 2)
    assert get_book(db, resolved_mid)["bids"] == []
    assert invariants.check(db) == []


def test_startup_backfills_pre_existing_open_market(tmp_path) -> None:
    db = _db(tmp_path)
    mid = _market(db)
    assert get_book(db, mid)["bids"] == []
    app = create_app(_settings(db), mm_enabled=True)
    with TestClient(app) as client:
        def quoted():
            book = client.get(f"/api/markets/{mid}/book").json()
            if book["bids"] and book["asks"]:
                return book
            return None

        book = _wait_until(quoted)
        assert book, "startup backfill did not quote pre-existing open market"
        assert all(
            o["is_bot"] for lvl in book["bids"] + book["asks"] for o in lvl["orders"]
        )
    assert invariants.check(db) == []
