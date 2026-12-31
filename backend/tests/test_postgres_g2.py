"""Postgres mode coverage for G2: ledger, matcher, auth, markets, mm_bot, demo, invariants.

Every test uses the isolated-schema ``pg_schema`` fixture from conftest. When
TEST_DATABASE_URL is not set, these tests skip with the shared exact message.
Crash/HA tests start real uvicorn processes against the same test schema and
never print DATABASE_URL.
"""

from __future__ import annotations

import glob
import hashlib
import hmac
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from app import db, invariants, mm_bot
from app.auth import issue_token
from app.config import Settings
from app.db import init_schema
from app.demo import service as demo_service
from app.demo.gateway import MockGateway
from app.errors import ApiError
from app.ledger import (
    WELCOME_GRANT_MU,
    OverdraftError,
    RefConflict,
    ValidationError,
    create_account_tx,
    post_entry,
)
from app.main import create_app
from app.markets import create_market_tx, get_book, init_markets_schema
from app.matcher import cancel_order_tx, place_order_tx, resolve_market_tx

BACKEND_DIR = Path(__file__).resolve().parents[1]
LOAD_DIR = BACKEND_DIR / "load"
if str(LOAD_DIR) not in sys.path:
    sys.path.insert(0, str(LOAD_DIR))

import run_load  # noqa: E402

BOT_TOKEN = "123456:G2_FAKE_BOT_TOKEN_FOR_TESTS_ONLY"
JWT_SECRET = "g2-jwt-secret-0123456789abcdef012345"
ADMIN_KEY = "g2-admin-key-0123456789abcdef"
DESCRIPTOR = "unused.db"


def _init_all() -> None:
    db.init_schema()
    db.init_markets_schema()
    db.init_demo_schema()
    db.run_tx(db.ensure_seed_schema_tx)


def _all(sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    return db.run_read(lambda conn: [tuple(row) for row in conn.execute(sql, params).fetchall()])


def _one(sql: str, params: tuple[object, ...] = ()) -> tuple[object, ...]:
    rows = _all(sql, params)
    assert rows
    return rows[0]


def _account(tid: int) -> int:
    return create_account_tx(tid).id


def _market(question: str = "G2 market?") -> int:
    market = db.run_tx(lambda conn: create_market_tx(conn, question, "source A", "source B"))
    return int(market["id"])


def _place(
    aid: int,
    mid: int,
    cid: str,
    outcome: str,
    action: str,
    price: int,
    qty: int,
    *,
    retry_safe: bool = False,
) -> dict[str, object]:
    return db.run_tx(
        lambda conn: place_order_tx(conn, aid, mid, cid, outcome, action, price, qty),
        retry_safe=retry_safe,
    )


def _cancel(aid: int, oid: int, mid: int | None = None) -> dict[str, object]:
    return db.run_tx(lambda conn: cancel_order_tx(conn, aid, oid, mid))


def _resolve(mid: int, resolution: str) -> dict[str, object]:
    return db.run_tx(lambda conn: resolve_market_tx(conn, mid, resolution))


def _balance(aid: int) -> int:
    row = _one("SELECT balance_mu FROM accounts WHERE id = ?", (aid,))
    return int(row[0])


def _pos(aid: int, mid: int) -> tuple[int, int, int, int]:
    rows = _all(
        "SELECT yes_qty, no_qty, reserved_yes, reserved_no FROM positions "
        "WHERE account_id = ? AND market_id = ?",
        (aid, mid),
    )
    if not rows:
        return (0, 0, 0, 0)
    return tuple(int(v) for v in rows[0])  # type: ignore[return-value]


def _duplicate_ledger_refs() -> list[tuple[object, ...]]:
    return _all(
        "SELECT ref, COUNT(*) FROM ledger_entries GROUP BY ref HAVING COUNT(*) > 1"
    )


# --------------------------------------------------------------------------- ledger


def test_postgres_ledger_grants_replay_overdraft_and_triggers(pg_schema: str) -> None:
    _init_all()
    assert db.db_mode() == "postgres"

    with ThreadPoolExecutor(max_workers=20) as pool:
        accounts = list(pool.map(lambda _: create_account_tx(5150), range(20)))
    ids = {a.id for a in accounts}
    assert len(ids) == 1
    account_id = ids.pop()
    assert all(a.balance_mu == WELCOME_GRANT_MU for a in accounts)
    assert _one("SELECT COUNT(*) FROM accounts") == (1,)
    assert _one("SELECT COUNT(*) FROM ledger_entries WHERE kind = 'GRANT'") == (1,)

    def _post(delta: int, kind: str, ref: str) -> int:
        return db.run_tx(
            lambda conn: post_entry(conn, account_id, delta, kind, ref), retry_safe=True
        )

    first = _post(250_000, "DEMO_DEPOSIT", "manual:x")
    again = _post(250_000, "DEMO_DEPOSIT", "manual:x")
    assert first == again
    assert _one("SELECT COUNT(*) FROM ledger_entries WHERE ref = 'manual:x'") == (1,)
    with pytest.raises(RefConflict):
        db.run_tx(lambda conn: post_entry(conn, account_id, 250_001, "DEMO_DEPOSIT", "manual:x"))
    assert _balance(account_id) == WELCOME_GRANT_MU + 250_000

    # Overdraft inside a savepoint leaves earlier writes in the caller tx intact.
    def catch_inside(conn) -> None:
        post_entry(conn, account_id, 100, "DRIP", "drip:ok")
        with pytest.raises(OverdraftError):
            post_entry(conn, account_id, -10_000_000, "DRIP", "drip:bad")
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM ledger_entries WHERE ref = 'drip:bad'"
            ).fetchone()[0]
            == 0
        )

    db.run_tx(catch_inside)
    assert _balance(account_id) == WELCOME_GRANT_MU + 250_000 + 100
    assert _one("SELECT COUNT(*) FROM ledger_entries WHERE ref = 'drip:bad'") == (0,)

    # Strict integer validation does not abort the Postgres transaction.
    def bad_values(conn) -> None:
        for bad in (1.5, True, "100"):
            with pytest.raises(ValidationError):
                post_entry(conn, account_id, bad, "DEMO_DEPOSIT", f"bad:{bad!r}")
        conn.execute("SELECT 1")

    db.run_tx(bad_values)

    for statement in (
        "UPDATE ledger_entries SET delta_mu = delta_mu + 1",
        "DELETE FROM ledger_entries",
        "TRUNCATE ledger_entries",
    ):
        with pytest.raises(psycopg.Error) as excinfo:
            db.run_tx(lambda conn, stmt=statement: conn.execute(stmt))
        assert "append-only" in str(excinfo.value)
        assert excinfo.value.sqlstate == "P0001"
    assert _one("SELECT COUNT(*) FROM ledger_entries") == (3,)
    assert invariants.check() == []


# --------------------------------------------------------------------------- matcher / markets


def test_postgres_matcher_trading_flows_and_timestamps(pg_schema: str) -> None:
    _init_all()
    mid = _market()
    a = _account(4001)
    b = _account(4002)
    c = _account(4003)
    timestamps: list[str] = []

    # MINT at 400: A bids YES 400 qty 10; B buys NO at 600 (ask yes 400).
    r_a = _place(a, mid, "a-yes", "YES", "BUY", 400, 10)
    assert r_a["order"]["status"] == "OPEN"
    assert r_a["order"]["reserved_mu"] == 4000
    r_b = _place(b, mid, "b-no", "NO", "BUY", 600, 10)
    assert [f["type"] for f in r_b["fills"]] == ["MINT"]
    assert r_b["fills"][0]["yes_price_mu"] == 400
    assert _balance(a) == 1_000_000 - 4000
    assert _balance(b) == 1_000_000 - 6000
    assert _pos(a, mid) == (10, 0, 0, 0)
    assert _pos(b, mid) == (0, 10, 0, 0)
    assert _one("SELECT collateral_mu FROM markets WHERE id = ?", (mid,)) == (10_000,)

    # Partial fill + cancel remainder.
    r_c1 = _place(c, mid, "c-yes", "YES", "BUY", 500, 10)
    assert r_c1["order"]["remaining"] == 10
    r_a2 = _place(a, mid, "a-sell", "YES", "SELL", 500, 4)
    assert r_a2["order"]["status"] == "FILLED"
    row_c1 = _one(
        "SELECT status, remaining, reserved_mu FROM orders WHERE id = ?",
        (r_c1["order"]["id"],),
    )
    assert row_c1 == ("OPEN", 6, 3000)
    assert _pos(a, mid) == (6, 0, 0, 0)
    assert _pos(c, mid) == (4, 0, 0, 0)
    cancel_c1 = _cancel(c, int(r_c1["order"]["id"]), mid)
    assert cancel_c1["cancelled"] is True
    assert cancel_c1["order"]["reserved_mu"] == 0
    r_c2 = _place(c, mid, "c-bid", "YES", "BUY", 300, 5)
    cancel = _cancel(c, int(r_c2["order"]["id"]), mid)
    assert cancel["cancelled"] is True
    assert _balance(c) == 1_000_000 - 2000

    # Price-time priority with id tie-breaker and self-trade cancellation.
    mid2 = _market("Priority?")
    holders = [_account(4100 + i) for i in range(3)]
    for i, holder in enumerate(holders):
        _place(holder, mid2, f"m-y{i}", "YES", "BUY", 400, 5)
        cp = _account(4200 + i)
        _place(cp, mid2, f"m-n{i}", "NO", "BUY", 600, 5)
        assert _pos(holder, mid2) == (5, 0, 0, 0)
    o1 = _place(holders[0], mid2, "s1", "YES", "SELL", 520, 5)
    o2 = _place(holders[1], mid2, "s2", "YES", "SELL", 500, 5)
    o3 = _place(holders[2], mid2, "s3", "YES", "SELL", 500, 5)
    buyer = _account(4300)
    rb = _place(buyer, mid2, "buy", "YES", "BUY", 550, 12)
    assert [
        (f["maker_order_id"], f["yes_price_mu"], f["qty"]) for f in rb["fills"]
    ] == [
        (o2["order"]["id"], 500, 5),
        (o3["order"]["id"], 500, 5),
        (o1["order"]["id"], 520, 2),
    ]
    assert _pos(buyer, mid2) == (12, 0, 0, 0)

    # Self-trade: A's own oldest matching ask is cancelled, not matched.
    mid3 = _market("Self?")
    seller = _account(4400)
    cp = _account(4401)
    _place(seller, mid3, "sy", "YES", "BUY", 400, 20)
    _place(cp, mid3, "sn", "NO", "BUY", 600, 20)
    ask1 = _place(seller, mid3, "sa1", "YES", "SELL", 480, 5)
    ask2 = _place(seller, mid3, "sa2", "YES", "SELL", 500, 5)
    other_seller = _account(4402)
    _place(other_seller, mid3, "oy", "YES", "BUY", 400, 3)
    _place(cp, mid3, "on", "NO", "BUY", 600, 3)
    ask3 = _place(other_seller, mid3, "oa", "YES", "SELL", 510, 3)
    self_buy = _place(seller, mid3, "sb", "YES", "BUY", 520, 7)
    assert self_buy["cancelled_self_order_ids"] == [
        ask1["order"]["id"],
        ask2["order"]["id"],
    ]
    assert len(self_buy["fills"]) == 1
    assert self_buy["fills"][0]["maker_order_id"] == ask3["order"]["id"]
    assert self_buy["fills"][0]["yes_price_mu"] == 510

    # Resolve YES: open orders cancelled, holder paid, timestamp is portable UTC text.
    resolved = _resolve(mid3, "YES")
    assert resolved["resolved"] is True
    assert resolved["market"]["status"] == "RESOLVED"
    resolved_at = resolved["market"]["resolved_at"]
    assert isinstance(resolved_at, str)
    timestamps.append(resolved_at)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", resolved_at)
    assert _pos(seller, mid3) == (0, 0, 0, 0)
    assert invariants.check() == []

    # VOID resolution conserves mu and clears collateral.
    mid4 = _market("Void?")
    x = _account(4500)
    y = _account(4501)
    _place(x, mid4, "xy", "YES", "BUY", 300, 4)
    _place(y, mid4, "yn", "NO", "BUY", 700, 4)
    void = _resolve(mid4, "VOID")
    assert void["resolved"] is True
    assert void["total_settled_mu"] == 4000
    assert _resolve(mid4, "VOID")["resolved"] is False
    assert _one("SELECT collateral_mu FROM markets WHERE id = ?", (mid4,)) == (0,)
    assert invariants.check() == []


# --------------------------------------------------------------------------- idempotency both modes


def _idempotency_scenario(db_path: str | None) -> dict[str, object]:
    if db_path:
        init_schema(db_path)
        init_markets_schema(db_path)
    else:
        db.init_schema()
        db.init_markets_schema()

    def tx(fn, *, retry_safe: bool = False):
        return db.run_tx(fn, db_path=db_path, retry_safe=retry_safe)

    a = create_account_tx(101, db_path=db_path).id
    b = create_account_tx(102, db_path=db_path).id
    mid = int(tx(lambda c: create_market_tx(c, "Idem 1?", "src", "fb"))["id"])
    maker = tx(lambda c: place_order_tx(c, a, mid, "maker-1", "YES", "BUY", 400, 5))
    taker = tx(
        lambda c: place_order_tx(c, b, mid, "taker-1", "NO", "BUY", 600, 5),
        retry_safe=True,
    )
    replay = tx(
        lambda c: place_order_tx(c, b, mid, "taker-1", "NO", "BUY", 600, 5),
        retry_safe=True,
    )
    maker_replay = tx(
        lambda c: place_order_tx(c, a, mid, "maker-1", "YES", "BUY", 400, 5),
        retry_safe=True,
    )
    with pytest.raises(ApiError) as conflict:
        tx(lambda c: place_order_tx(c, b, mid, "taker-1", "NO", "BUY", 600, 6))
    assert conflict.value.status_code == 409

    mid2 = int(tx(lambda c: create_market_tx(c, "Idem 2?", "src", "fb"))["id"])
    tx(lambda c: place_order_tx(c, a, mid2, "c-maker", "YES", "BUY", 300, 4))
    payload = (b, mid2, "c-replay", "NO", "BUY", 700, 4)

    def concurrent_call(_: int) -> dict[str, object]:
        return tx(lambda c: place_order_tx(c, *payload), retry_safe=True)

    with ThreadPoolExecutor(max_workers=8) as pool:
        concurrent = list(pool.map(concurrent_call, range(8)))
    serialized = {json.dumps(r, sort_keys=True) for r in concurrent}
    assert len(serialized) == 1

    def read(fn):
        return db.run_tx(fn, db_path=db_path, immediate=False)

    duplicate_refs = read(
        lambda c: [
            tuple(row)
            for row in c.execute(
                "SELECT ref, COUNT(*) FROM ledger_entries GROUP BY ref HAVING COUNT(*) > 1"
            ).fetchall()
        ]
    )
    return {
        "maker": maker,
        "taker": taker,
        "replay": replay,
        "maker_replay": maker_replay,
        "conflict_status": conflict.value.status_code,
        "concurrent": concurrent,
        "balance_a": read(lambda c: int(c.execute(
            "SELECT balance_mu FROM accounts WHERE id = ?", (a,)
        ).fetchone()[0])),
        "balance_b": read(lambda c: int(c.execute(
            "SELECT balance_mu FROM accounts WHERE id = ?", (b,)
        ).fetchone()[0])),
        "positions": read(
            lambda c: sorted(
                tuple(row)
                for row in c.execute(
                    "SELECT account_id, market_id, yes_qty, no_qty, reserved_yes, reserved_no "
                    "FROM positions ORDER BY account_id, market_id"
                ).fetchall()
            )
        ),
        "trades": read(
            lambda c: [
                tuple(row)
                for row in c.execute(
                    "SELECT id, market_id, maker_order_id, taker_order_id, qty, "
                    "yes_price_mu, type FROM trades ORDER BY id"
                ).fetchall()
            ]
        ),
        "orders": read(
            lambda c: [
                tuple(row)
                for row in c.execute(
                    "SELECT id, account_id, market_id, client_order_id, outcome, action, "
                    "price_mu, qty, remaining, reserved_mu, status, seq "
                    "FROM orders ORDER BY id"
                ).fetchall()
            ]
        ),
        "ledger_refs": read(
            lambda c: sorted(
                tuple(row)
                for row in c.execute(
                    "SELECT ref, account_id, delta_mu, kind FROM ledger_entries ORDER BY id"
                ).fetchall()
            )
        ),
        "duplicate_refs": duplicate_refs,
    }


def test_idempotency_replay_identical_in_both_modes(
    pg_schema: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pg_url = os.environ["DATABASE_URL"]
    sqlite_path = str(tmp_path / "both_modes.db")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db.reset_pg_pool()
    assert db.db_mode() == "sqlite"
    sqlite_result = _idempotency_scenario(sqlite_path)

    monkeypatch.setenv("DATABASE_URL", pg_url)
    db.reset_pg_pool()
    assert db.db_mode() == "postgres"
    pg_result = _idempotency_scenario(None)

    assert sqlite_result == pg_result
    assert sqlite_result["replay"] == sqlite_result["taker"]
    assert sqlite_result["maker_replay"] == sqlite_result["maker"]
    assert sqlite_result["conflict_status"] == 409
    assert sqlite_result["duplicate_refs"] == []
    assert pg_result["duplicate_refs"] == []
    assert len(pg_result["concurrent"]) == 8
    assert all(r == pg_result["concurrent"][0] for r in pg_result["concurrent"])
    assert invariants.check() == []


# --------------------------------------------------------------------------- mm_bot


def test_postgres_mm_bot_quotes_requote_resolve(pg_schema: str) -> None:
    _init_all()
    bot_id = mm_bot.ensure_bot_account(DESCRIPTOR)
    assert _one("SELECT is_bot FROM accounts WHERE id = ?", (bot_id,)) == (1,)
    user = _account(7001)
    mid = _market("MM market?")

    first = db.run_tx(lambda conn: mm_bot.mm_requote_tx(conn, bot_id, mid))
    assert len(first["quotes"]) == 2
    assert first["exposure_mu"] == 92_000
    book = get_book(DESCRIPTOR, mid)
    assert [lvl["price_mu"] for lvl in book["bids"]] == [460]
    assert [lvl["price_mu"] for lvl in book["asks"]] == [540]
    assert all(o["is_bot"] for lvl in book["bids"] + book["asks"] for o in lvl["orders"])

    trade = _place(user, mid, "u1", "YES", "BUY", 540, 1)
    assert trade["fills"][0]["type"] == "MINT"
    assert trade["fills"][0]["yes_price_mu"] == 540

    second = db.run_tx(lambda conn: mm_bot.mm_requote_tx(conn, bot_id, mid))
    assert second["exposure_mu"] == 93_000
    assert isinstance(second["exposure_mu"], int)
    book2 = get_book(DESCRIPTOR, mid)
    assert [lvl["price_mu"] for lvl in book2["bids"]] == [500]
    assert [lvl["price_mu"] for lvl in book2["asks"]] == [580]

    resolved = _resolve(mid, "NO")
    assert resolved["resolved"] is True
    after = db.run_tx(lambda conn: mm_bot.mm_requote_tx(conn, bot_id, mid))
    assert after["skipped"] == "not_open"
    assert after["quotes"] == []
    assert invariants.check() == []


def test_postgres_mm_bot_quotes_markets_beyond_old_cap(pg_schema: str) -> None:
    _init_all()
    bot_id = mm_bot.ensure_bot_account(DESCRIPTOR)
    mids = [_market(f"Cap PG market {i}?") for i in range(15)]
    for mid in mids:
        result = db.run_tx(
            lambda conn, mid=mid: mm_bot.mm_requote_tx(conn, bot_id, mid)
        )
        assert len(result["quotes"]) == 2
    for mid in mids:
        book = get_book(DESCRIPTOR, mid)
        assert book["bids"] and book["asks"]
        assert all(
            o["is_bot"] for lvl in book["bids"] + book["asks"] for o in lvl["orders"]
        )
    assert invariants.check() == []


def test_postgres_mm_bot_backfill_empty_open_market_idempotent(
    pg_schema: str,
) -> None:
    _init_all()
    bot_id = mm_bot.ensure_bot_account(DESCRIPTOR)
    assert mm_bot.ensure_bot_account(DESCRIPTOR) == bot_id
    assert (
        _one(
            "SELECT COUNT(*) FROM ledger_entries WHERE ref = ?",
            (mm_bot.BOT_FUNDING_REF,),
        )
        == (1,)
    )
    mid = _market("Backfill PG market?")
    assert get_book(DESCRIPTOR, mid)["bids"] == []

    first = mm_bot.backfill_open_markets(DESCRIPTOR, bot_id)
    assert first["requoted_market_ids"] == [mid]
    book = get_book(DESCRIPTOR, mid)
    assert book["bids"] and book["asks"]
    open_sql = "SELECT COUNT(*) FROM orders WHERE account_id = ? AND status = 'OPEN'"
    total_sql = "SELECT COUNT(*) FROM orders WHERE account_id = ?"
    assert _one(open_sql, (bot_id,)) == (2,)
    assert _one(total_sql, (bot_id,)) == (2,)

    second = mm_bot.backfill_open_markets(DESCRIPTOR, bot_id)
    assert second["requoted_market_ids"] == []
    assert _one(open_sql, (bot_id,)) == (2,)
    assert _one(total_sql, (bot_id,)) == (2,)
    assert invariants.check() == []


# --------------------------------------------------------------------------- auth / markets HTTP


def _sign_init_data(telegram_id: int, bot_token: str = BOT_TOKEN) -> str:
    fields = {
        "auth_date": str(int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(
            {"id": telegram_id, "first_name": "G2", "username": f"g2{telegram_id}"},
            separators=(",", ":"),
        ),
    }
    check = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    signature = hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest()
    return urlencode({**fields, "hash": signature})


def _settings() -> Settings:
    return Settings(
        db_path=DESCRIPTOR,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token=BOT_TOKEN,
        jwt_secret=JWT_SECRET,
        admin_key=ADMIN_KEY,
        debug_metrics=False,
    )


def _auth_headers(account_id: int) -> dict[str, str]:
    token = issue_token(account_id, _settings())
    return {"Authorization": f"Bearer {token}"}


def test_postgres_http_auth_markets_seed_and_portfolio(pg_schema: str) -> None:
    app = create_app(_settings(), mm_enabled=False)
    with TestClient(app) as client:
        def login(telegram_id: int) -> dict[str, object]:
            r = client.post(
                "/api/auth/telegram",
                json={"init_data": _sign_init_data(telegram_id)},
            )
            assert r.status_code == 200, r.text
            return r.json()

        first = login(8101)
        second = login(8101)
        assert first["account_id"] == second["account_id"]
        other = login(8102)
        aid = int(first["account_id"])
        bid = int(other["account_id"])
        token = str(first["token"])
        assert _one(
            "SELECT COUNT(*) FROM ledger_entries WHERE account_id = ? AND kind = 'GRANT'",
            (aid,),
        ) == (1,)

        renewed = client.post(
            "/api/auth/renew", headers={"Authorization": f"Bearer {token}"}
        )
        assert renewed.status_code == 200

        created = client.post(
            "/api/admin/markets",
            json={"question": "API market?", "resolution_source": "s1", "fallback_source": "s2"},
            headers={"X-Admin-Key": ADMIN_KEY},
        )
        assert created.status_code == 200, created.text
        mid = int(created.json()["id"])

        order = {
            "account_id": aid,
            "client_order_id": "api-1",
            "outcome": "YES",
            "action": "BUY",
            "price_mu": 400,
            "qty": 5,
        }
        r1 = client.post(
            f"/api/markets/{mid}/orders", json=order, headers=_auth_headers(aid)
        )
        assert r1.status_code == 200, r1.text
        r2 = client.post(
            f"/api/markets/{mid}/orders", json=order, headers=_auth_headers(aid)
        )
        assert r2.status_code == 200 and r1.json() == r2.json()
        conflict = client.post(
            f"/api/markets/{mid}/orders",
            json={**order, "qty": 6},
            headers=_auth_headers(aid),
        )
        assert conflict.status_code == 409

        r3 = client.post(
            f"/api/markets/{mid}/orders",
            json={
                "account_id": bid,
                "client_order_id": "api-2",
                "outcome": "NO",
                "action": "BUY",
                "price_mu": 600,
                "qty": 5,
            },
            headers=_auth_headers(bid),
        )
        assert r3.status_code == 200, r3.text
        assert r3.json()["fills"][0]["type"] == "MINT"
        assert r3.json()["fills"][0]["yes_price_mu"] == 400

        book = client.get(f"/api/markets/{mid}/book").json()
        assert book["last_trade_yes_price_mu"] == 400
        portfolio = client.get("/api/me/portfolio", headers=_auth_headers(aid))
        assert portfolio.status_code == 200
        assert portfolio.json()["balance_mu"] == 1_000_000 - 2000
        assert client.get("/api/me/balance", headers=_auth_headers(aid)).json()[
            "balance_mu"
        ] == 1_000_000 - 2000

        seeded = client.post("/api/admin/seed", headers={"X-Admin-Key": ADMIN_KEY})
        assert seeded.status_code == 200, seeded.text
        assert len(seeded.json()["created_market_ids"]) == 4
        seeded_again = client.post("/api/admin/seed", headers={"X-Admin-Key": ADMIN_KEY})
        assert seeded_again.json()["created_market_ids"] == []
        assert len(seeded_again.json()["existing_market_ids"]) == 4

        resolved = client.post(
            f"/api/admin/markets/{mid}/resolve",
            json={"resolution": "YES"},
            headers={"X-Admin-Key": ADMIN_KEY},
        )
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["resolved"] is True
        assert invariants.check() == []
    assert invariants.check() == []


# --------------------------------------------------------------------------- demo service


def test_postgres_demo_service_idempotency_and_recovery(pg_schema: str) -> None:
    _init_all()
    aid = _account(6001)
    gateway = MockGateway(delay_ms=60_000, ttl_ms=120_000)
    record, created = demo_service.create_deposit(DESCRIPTOR, aid, 5000, "k1", gateway)
    assert created is True
    same, created_again = demo_service.create_deposit(DESCRIPTOR, aid, 5000, "k1", gateway)
    assert created_again is False and same["ref"] == record["ref"]
    with pytest.raises(demo_service.DemoConflict):
        demo_service.create_deposit(DESCRIPTOR, aid, 5001, "k1", gateway)

    def confirm(_: int) -> dict[str, object]:
        return demo_service.handle_webhook(DESCRIPTOR, str(record["ref"]), "confirmed")

    with ThreadPoolExecutor(max_workers=10) as pool:
        confirms = list(pool.map(confirm, range(10)))
    assert all(r["state"] == "confirmed" for r in confirms)
    assert _balance(aid) == 1_000_000 + 5000
    assert _one(
        "SELECT COUNT(*) FROM ledger_entries WHERE ref = ?",
        (f"demo:{record['ref']}",),
    ) == (1,)

    def create_race(_: int) -> tuple[dict[str, object], bool]:
        return demo_service.create_deposit(DESCRIPTOR, aid, 12345, "race-key", gateway)

    with ThreadPoolExecutor(max_workers=10) as pool:
        raced = list(pool.map(create_race, range(10)))
    assert len({r[0]["ref"] for r in raced}) == 1
    assert sum(1 for r in raced if r[1]) == 1
    assert _one("SELECT COUNT(*) FROM demo_deposits WHERE idempotency_key = 'race-key'") == (
        1,
    )

    fast_gw = MockGateway(delay_ms=50, ttl_ms=5000)
    due, _ = demo_service.create_deposit(
        DESCRIPTOR, aid, 40_000, "due-key", fast_gw, at_ms=1000
    )
    demo_service.process_due(DESCRIPTOR, at_ms=1050)
    assert demo_service.get_deposit(DESCRIPTOR, str(due["ref"]))["state"] == "confirmed"
    demo_service.process_due(DESCRIPTOR, at_ms=1100)
    assert demo_service.get_deposit(DESCRIPTOR, str(due["ref"]))["state"] == "confirmed"
    assert _balance(aid) == 1_000_000 + 5000 + 40_000
    assert invariants.check() == []


# --------------------------------------------------------------------------- concurrent load


def test_postgres_invariants_under_concurrent_load(pg_schema: str) -> None:
    _init_all()
    accounts = [_account(8000 + i) for i in range(4)]
    markets = [_market(f"Load {i}?") for i in range(2)]
    failures: list[str] = []
    totals = {"place_ok": 0, "fills": 0, "cancel_ok": 0, "rejected": 0}

    def worker(idx: int) -> None:
        rng = random.Random(100 + idx)
        local = {"place_ok": 0, "fills": 0, "cancel_ok": 0, "rejected": 0}
        owned: list[tuple[int, int, int]] = []
        for n in range(70):
            aid = accounts[idx]
            mid = markets[rng.randrange(len(markets))]
            roll = rng.random()
            try:
                if roll < 0.8 or not owned:
                    outcome = rng.choice(["YES", "NO"])
                    action = "BUY" if rng.random() < 0.7 else "SELL"
                    yes_price = rng.choice([480, 500, 520])
                    if action == "SELL":
                        price = yes_price if outcome == "YES" else 1000 - yes_price
                    else:
                        price = yes_price if outcome == "YES" else 1000 - yes_price
                    res = _place(
                        aid,
                        mid,
                        f"w{idx}-{n}",
                        outcome,
                        action,
                        price,
                        rng.randint(1, 5),
                        retry_safe=True,
                    )
                    local["place_ok"] += 1
                    local["fills"] += len(res.get("fills", []))
                    order = res["order"]
                    if order["status"] == "OPEN":
                        owned.append((int(order["id"]), aid, mid))
                else:
                    oid, owner, omid = owned.pop(rng.randrange(len(owned)))
                    try:
                        res = _cancel(owner, oid, omid)
                        if res.get("cancelled"):
                            local["cancel_ok"] += 1
                    except ApiError:
                        local["rejected"] += 1
            except ApiError:
                local["rejected"] += 1
        with threading.Lock():
            for key in totals:
                totals[key] += local[key]

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    checks = 0
    while any(t.is_alive() for t in threads):
        problems = invariants.check()
        if problems:
            failures.extend(problems)
            break
        checks += 1
        time.sleep(0.02)
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads)
    assert failures == []
    assert checks >= 1
    assert totals["place_ok"] > 100
    assert totals["fills"] > 20
    assert totals["cancel_ok"] > 0
    assert _one("SELECT COUNT(*) FROM trades")[0] > 0

    for mid in markets:
        assert _resolve(mid, "YES")["resolved"] is True
    assert invariants.check() == []


# --------------------------------------------------------------------------- crash / HA


def _start_app(tmp_path: Path, name: str) -> tuple[subprocess.Popen, str]:
    port = run_load.free_port()
    log_path = str(tmp_path / f"{name}.log")
    proc = run_load.start_server(str(tmp_path / f"{name}.db"), port, log_path)
    base = f"http://127.0.0.1:{port}"
    run_load.wait_health(base, proc)
    return proc, base


def _hard_kill(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
        proc.wait(timeout=10)
    log_file = getattr(proc, "_load_log", None)
    if log_file is not None:
        log_file.close()


def _create_http_market(base: str, question: str = "Crash market?") -> int:
    with httpx.Client(base_url=base, timeout=10.0) as client:
        r = client.post(
            "/api/admin/markets",
            json={
                "question": question,
                "resolution_source": "source A",
                "fallback_source": "source B",
            },
            headers={"X-Admin-Key": run_load.ADMIN_KEY},
        )
        r.raise_for_status()
        return int(r.json()["id"])


def _acked_db_state(
    acked: dict[str, dict[str, object]],
) -> dict[str, object]:
    present = 0
    missing: list[str] = []
    mismatched: list[str] = []
    for cid in sorted(acked):
        rec = acked[cid]
        payload = rec["payload"]
        response = rec["response"]
        assert isinstance(payload, dict) and isinstance(response, dict)
        rows = _all(
            "SELECT id, account_id, market_id, client_order_id, outcome, action, "
            "price_mu, qty, seq, result_json FROM orders "
            "WHERE account_id = ? AND client_order_id = ?",
            (payload["account_id"], cid),
        )
        if len(rows) != 1:
            missing.append(cid)
            continue
        (
            oid,
            account_id,
            market_id,
            client_order_id,
            outcome,
            action,
            price_mu,
            qty,
            seq,
            result_json,
        ) = rows[0]
        expected_order = response.get("order", {})
        assert isinstance(expected_order, dict)
        ok = (
            oid == expected_order.get("id")
            and account_id == expected_order.get("account_id")
            and market_id == expected_order.get("market_id")
            and client_order_id == expected_order.get("client_order_id")
            and outcome == expected_order.get("outcome")
            and action == expected_order.get("action")
            and price_mu == expected_order.get("price_mu")
            and qty == expected_order.get("qty")
            and seq == expected_order.get("seq")
        )
        try:
            stored_result = json.loads(result_json)
        except (TypeError, ValueError):
            stored_result = None
        if stored_result != response:
            ok = False
        reserve = _all(
            "SELECT account_id, delta_mu, kind FROM ledger_entries WHERE ref = ?",
            (f"reserve:{oid}",),
        )
        expected_reserve = (
            int(payload["account_id"]),
            -int(payload["price_mu"]) * int(payload["qty"]),
            "ORDER_RESERVE",
        )
        if reserve != [expected_reserve]:
            ok = False
        if ok:
            present += 1
        else:
            mismatched.append(cid)
    return {
        "checked": len(acked),
        "present": present,
        "missing": missing,
        "mismatched": mismatched,
    }


def _http_place(
    client: httpx.Client,
    base: str,
    mid: int,
    payload: dict[str, object],
    token: str,
) -> httpx.Response:
    return client.post(
        f"{base}/api/markets/{mid}/orders",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
        timeout=3.0,
    )


def _post_with_retry(
    client: httpx.Client,
    base: str,
    mid: int,
    payload: dict[str, object],
    token: str,
) -> httpx.Response:
    last: httpx.Response | None = None
    for _ in range(40):
        try:
            r = _http_place(client, base, mid, payload, token)
        except httpx.HTTPError:
            time.sleep(0.1)
            continue
        last = r
        if r.status_code == 200:
            return r
        if r.status_code != 503:
            return r
        time.sleep(0.1)
    raise AssertionError(f"retry did not succeed: {last.status_code if last else 'none'}")


def _load_loop(
    bases: list[str],
    mid: int,
    users: list[tuple[int, str]],
    stop: threading.Event,
    acked: dict[str, dict[str, object]],
    attempted: dict[str, tuple[dict[str, object], int]],
    lock: threading.Lock,
    idx: int,
    target: dict[str, int],
) -> None:
    rng = random.Random(500 + idx)
    seq = 0
    errors: Counter[str] = Counter()
    with httpx.Client(timeout=3.0) as client:
        while not stop.is_set():
            seq += 1
            base = bases[(idx + seq) % len(bases)]
            account_id, token = users[idx % len(users)]
            outcome = rng.choice(["YES", "NO"])
            yes_price = rng.choice([460, 480, 500, 520, 540])
            price = yes_price if outcome == "YES" else 1000 - yes_price
            cid = f"load-{target['run']}-{idx}-{seq}"
            payload: dict[str, object] = {
                "account_id": account_id,
                "client_order_id": cid,
                "outcome": outcome,
                "action": "BUY",
                "price_mu": price,
                "qty": rng.randint(1, 4),
            }
            with lock:
                attempted[cid] = (payload, idx % len(users))
            try:
                r = _http_place(client, base, mid, payload, token)
            except httpx.HTTPError as exc:
                errors[type(exc).__name__] += 1
                time.sleep(0.02)
                continue
            if r.status_code == 200:
                with lock:
                    acked[cid] = {
                        "payload": payload,
                        "response": r.json(),
                        "user_index": idx % len(users),
                        "base": base,
                    }
            else:
                errors[f"HTTP {r.status_code}"] += 1
                time.sleep(0.02)
    with lock:
        target["errors"] = dict(errors)


def test_postgres_crash_kill_app_mid_load_and_restart(pg_schema: str, tmp_path: Path) -> None:
    proc1, base1 = _start_app(tmp_path, "kill1")
    stop = threading.Event()
    try:
        mid = _create_http_market(base1)
        users = [run_load.login(base1, 910_000 + i) for i in range(4)]
        acked: dict[str, dict[str, object]] = {}
        attempted: dict[str, tuple[dict[str, object], int]] = {}
        lock = threading.Lock()
        target = {"run": 1, "errors": {}}
        threads = [
            threading.Thread(
                target=_load_loop,
                args=([base1], mid, users, stop, acked, attempted, lock, i, target),
            )
            for i in range(4)
        ]
        for t in threads:
            t.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with lock:
                if len(acked) >= 25:
                    break
            time.sleep(0.02)
        with lock:
            assert len(acked) > 0, "no order was acknowledged before kill"
        _hard_kill(proc1)
        stop.set()
        for t in threads:
            t.join(timeout=15)
        assert not any(t.is_alive() for t in threads)

        with lock:
            acked_snapshot = dict(acked)
            attempted_snapshot = dict(attempted)
        state = _acked_db_state(acked_snapshot)
        assert state["missing"] == [], state
        assert state["mismatched"] == [], state
        assert state["present"] == state["checked"] and state["checked"] > 0
        assert _duplicate_ledger_refs() == []

        proc2, base2 = _start_app(tmp_path, "kill2")
        try:
            with httpx.Client(timeout=5.0) as client:
                for cid, (payload, user_index) in sorted(attempted_snapshot.items()):
                    token = users[user_index][1]
                    r = _post_with_retry(client, base2, mid, payload, token)
                    assert r.status_code == 200, (cid, r.status_code, r.text)
                    if cid in acked_snapshot:
                        assert r.json() == acked_snapshot[cid]["response"]
                new_cid = "after-restart-1"
                new_payload = {
                    "account_id": users[0][0],
                    "client_order_id": new_cid,
                    "outcome": "YES",
                    "action": "BUY",
                    "price_mu": 400,
                    "qty": 2,
                }
                rnew = _post_with_retry(client, base2, mid, new_payload, users[0][1])
                assert rnew.status_code == 200, rnew.text
        finally:
            run_load.stop_server(proc2)

        for cid, (payload, _user_index) in attempted_snapshot.items():
            rows = _all(
                "SELECT COUNT(*) FROM orders WHERE account_id = ? AND client_order_id = ?",
                (payload["account_id"], cid),
            )
            assert rows == [(1,)], (cid, rows)
        assert _duplicate_ledger_refs() == []
        assert invariants.check() == []
    finally:
        stop.set()
        _hard_kill(proc1)


def test_postgres_terminate_pooled_connection_mid_load(pg_schema: str) -> None:
    _init_all()
    accounts = [_account(9200 + i) for i in range(4)]
    mid = _market("Terminate?")
    writer_pid = db.run_tx(
        lambda conn: int(conn.execute("SELECT pg_backend_pid()").fetchone()[0])
    )
    assert db.pool_stats()["writer_opens"] == 1

    lock = threading.Lock()
    ok: dict[str, tuple[dict[str, object], dict[str, object]]] = {}
    errors: list[str] = []
    first_success = threading.Event()

    def worker(idx: int) -> None:
        for n in range(20):
            cid = f"term-{idx}-{n}"
            try:
                res = db.run_tx(
                    lambda conn, cid=cid: place_order_tx(
                        conn, accounts[idx], mid, cid, "YES", "BUY", 400, 1
                    ),
                    retry_safe=True,
                )
                with lock:
                    ok[cid] = (accounts[idx], res)
                first_success.set()
            except db.DatabaseUnavailable:
                with lock:
                    errors.append("DatabaseUnavailable")
            except Exception as exc:  # pragma: no cover - asserted below
                with lock:
                    errors.append(type(exc).__name__)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    assert first_success.wait(timeout=5)
    admin = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
    try:
        admin.execute("SELECT pg_terminate_backend(%s)", (writer_pid,))
        for _ in range(100):
            row = admin.execute(
                "SELECT 1 FROM pg_stat_activity WHERE pid = %s", (writer_pid,)
            ).fetchone()
            if row is None:
                break
            time.sleep(0.02)
        assert admin.execute(
            "SELECT 1 FROM pg_stat_activity WHERE pid = %s", (writer_pid,)
        ).fetchone() is None
    finally:
        admin.close()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads)

    assert set(errors) <= {"DatabaseUnavailable"}, errors
    assert ok, "no order succeeded around connection termination"
    stats = db.pool_stats()
    assert stats["writer_reopens"] >= 1
    assert stats["writer_closes"] >= 1

    for cid, (aid, res) in ok.items():
        rows = _all(
            "SELECT id, result_json FROM orders WHERE account_id = ? AND client_order_id = ?",
            (aid, cid),
        )
        assert len(rows) == 1, (cid, rows)
        assert json.loads(rows[0][1]) == res
        reserve = _all(
            "SELECT account_id, delta_mu, kind FROM ledger_entries WHERE ref = ?",
            (f"reserve:{rows[0][0]}",),
        )
        assert reserve == [(aid, -400, "ORDER_RESERVE")]
    assert _duplicate_ledger_refs() == []
    follow_up = _place(accounts[0], mid, "after-terminate", "YES", "BUY", 400, 1)
    assert follow_up["order"]["status"] in {"OPEN", "FILLED"}
    assert invariants.check() == []


def _find_pg_ctl(data_dir: str) -> str:
    which = shutil.which("pg_ctl")
    if which:
        return which
    data = Path(data_dir)
    candidates = [
        data.parent / "pgsql" / "bin" / "pg_ctl.exe",
        data.parent / "pgsql" / "bin" / "pg_ctl",
        data.parent / "bin" / "pg_ctl.exe",
        data.parent / "bin" / "pg_ctl",
    ]
    candidates.extend(Path(p) for p in glob.glob("C:/Program Files/PostgreSQL/*/bin/pg_ctl.exe"))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    raise AssertionError("pg_ctl executable not found for the local test Postgres")


def _restart_server(admin_url: str, data_dir: str, log_path: Path) -> None:
    pg_ctl = _find_pg_ctl(data_dir)
    with open(log_path, "wb") as log_file:
        subprocess.run(
            [
                pg_ctl,
                "-D",
                data_dir,
                "restart",
                "-m",
                "fast",
                "-w",
                "-t",
                "30",
                "-l",
                str(log_path) + ".server",
            ],
            stdout=log_file,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=60,
        )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            probe = psycopg.connect(admin_url, connect_timeout=2)
            try:
                probe.execute("SELECT 1").fetchone()
                return
            finally:
                probe.close()
        except psycopg.Error:
            time.sleep(0.1)
    raise AssertionError("Postgres did not accept connections after restart")


def test_postgres_restart_server_during_load(pg_schema: str, tmp_path: Path) -> None:
    admin = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
    try:
        data_dir = str(admin.execute("SHOW data_directory").fetchone()[0])
        start_before = admin.execute("SELECT pg_postmaster_start_time()").fetchone()[0]
    finally:
        admin.close()

    proc, base = _start_app(tmp_path, "pgrestart")
    stop = threading.Event()
    try:
        mid = _create_http_market(base, "Restart?")
        users = [run_load.login(base, 940_000 + i) for i in range(3)]
        acked: dict[str, dict[str, object]] = {}
        attempted: dict[str, tuple[dict[str, object], int]] = {}
        lock = threading.Lock()
        target = {"run": 2, "errors": {}}
        threads = [
            threading.Thread(
                target=_load_loop,
                args=([base], mid, users, stop, acked, attempted, lock, i, target),
            )
            for i in range(3)
        ]
        for t in threads:
            t.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with lock:
                if len(acked) >= 10:
                    break
            time.sleep(0.02)
        with lock:
            assert len(acked) > 0

        _restart_server(os.environ["DATABASE_URL"], data_dir, tmp_path / "restart")
        db.reset_pg_pool()
        with lock:
            acked_before = len(acked)
        # Give the app time to reconnect its pool and accept new orders.
        wait_deadline = time.monotonic() + 15
        while time.monotonic() < wait_deadline:
            with lock:
                if len(acked) > acked_before:
                    break
            time.sleep(0.05)
        with lock:
            assert len(acked) > acked_before, "no order succeeded after Postgres restart"
        stop.set()
        for t in threads:
            t.join(timeout=20)
        assert not any(t.is_alive() for t in threads)

        with lock:
            acked_snapshot = dict(acked)
            attempted_snapshot = dict(attempted)
        probe = psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=5)
        try:
            start_after = probe.execute("SELECT pg_postmaster_start_time()").fetchone()[0]
        finally:
            probe.close()
        assert start_after > start_before

        state = _acked_db_state(acked_snapshot)
        assert state["missing"] == [], state
        assert state["mismatched"] == [], state
        assert state["present"] == state["checked"] and state["checked"] > 0
        assert _duplicate_ledger_refs() == []

        with httpx.Client(timeout=5.0) as client:
            for cid, (payload, user_index) in sorted(attempted_snapshot.items()):
                token = users[user_index][1]
                r = _post_with_retry(client, base, mid, payload, token)
                assert r.status_code == 200, (cid, r.status_code, r.text)
                if cid in acked_snapshot:
                    assert r.json() == acked_snapshot[cid]["response"]
            new_payload = {
                "account_id": users[0][0],
                "client_order_id": "after-pg-restart",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 400,
                "qty": 1,
            }
            rnew = _post_with_retry(client, base, mid, new_payload, users[0][1])
            assert rnew.status_code == 200, rnew.text

        for cid, (payload, _user_index) in attempted_snapshot.items():
            rows = _all(
                "SELECT COUNT(*) FROM orders WHERE account_id = ? AND client_order_id = ?",
                (payload["account_id"], cid),
            )
            assert rows == [(1,)], (cid, rows)
        assert _duplicate_ledger_refs() == []
        assert invariants.check() == []
    finally:
        stop.set()
        run_load.stop_server(proc)


def test_postgres_two_app_processes_keep_invariants(pg_schema: str, tmp_path: Path) -> None:
    proc1, base1 = _start_app(tmp_path, "p1")
    proc2: subprocess.Popen | None = None
    try:
        proc2, base2 = _start_app(tmp_path, "p2")
        mid = _create_http_market(base1, "Two processes?")

        # LeaderGuard: exactly one app process holds the session leader lock.
        probe = db.LeaderGuard()
        try:
            assert probe.ensure_leader() is False
        finally:
            probe.close()

        user1 = run_load.login(base1, 930_000)
        user2 = run_load.login(base2, 930_001)
        # Same Telegram user on either process maps to the same account and grant.
        assert run_load.login(base2, 930_000)[0] == user1[0]
        users = [user1, user2]

        # Concurrent replay of the same client_order_id across two processes.
        cross_payload = {
            "account_id": user1[0],
            "client_order_id": "cross-proc-replay",
            "outcome": "YES",
            "action": "BUY",
            "price_mu": 400,
            "qty": 3,
        }
        cross_results: list[dict[str, object]] = []
        cross_lock = threading.Lock()

        def cross_call(base: str) -> None:
            with httpx.Client(timeout=5.0) as client:
                r = _http_place(client, base, mid, cross_payload, user1[1])
                assert r.status_code == 200, r.text
                with cross_lock:
                    cross_results.append(r.json())

        cross_threads = [
            threading.Thread(target=cross_call, args=(base,)) for base in (base1, base2)
        ]
        for t in cross_threads:
            t.start()
        for t in cross_threads:
            t.join(timeout=15)
        assert len(cross_results) == 2
        assert cross_results[0] == cross_results[1]

        stop = threading.Event()
        acked: dict[str, dict[str, object]] = {}
        attempted: dict[str, tuple[dict[str, object], int]] = {}
        lock = threading.Lock()
        target = {"run": 3, "errors": {}}
        threads = [
            threading.Thread(
                target=_load_loop,
                args=([base1, base2], mid, users, stop, acked, attempted, lock, i, target),
            )
            for i in range(4)
        ]
        for t in threads:
            t.start()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            with lock:
                if len(acked) >= 40:
                    break
            time.sleep(0.02)
        stop.set()
        for t in threads:
            t.join(timeout=20)
        assert not any(t.is_alive() for t in threads)
        with lock:
            assert len(acked) >= 20, len(acked)
        assert _duplicate_ledger_refs() == []

        rows = _all(
            "SELECT COUNT(*) FROM orders WHERE account_id = ? AND client_order_id = ?",
            (user1[0], cross_payload["client_order_id"]),
        )
        assert rows == [(1,)]

        with httpx.Client(timeout=5.0) as client:
            resolved = client.post(
                f"{base1}/api/admin/markets/{mid}/resolve",
                json={"resolution": "YES"},
                headers={"X-Admin-Key": run_load.ADMIN_KEY},
            )
            assert resolved.status_code == 200, resolved.text
            assert resolved.json()["resolved"] is True
            # Read paths work on the other process too.
            book = client.get(f"{base2}/api/markets/{mid}/book")
            assert book.status_code == 200
        assert invariants.check() == []
    finally:
        if proc2 is not None:
            run_load.stop_server(proc2)
        run_load.stop_server(proc1)

    next_leader = db.LeaderGuard()
    try:
        assert next_leader.ensure_leader() is True
    finally:
        next_leader.close()
