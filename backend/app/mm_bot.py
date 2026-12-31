"""Disclosed market-maker bot. Fixed parameters: spread 40 each side, 100 shares per quote,
exposure cap 100,000 mu (open reserved mu + 1000 * (yes_qty + no_qty)). Goes through the
same matcher queue and the same place-order checks as users.
"""

from __future__ import annotations

import sqlite3

from .db import run_tx
from .errors import ApiError
from .ledger import create_account, post_entry
from .markets import (
    TICK_MAX,
    TICK_MIN,
    TICK_STEP,
    effective_yes_price,
)

BOT_TELEGRAM_ID = 10_000_000_001
SPREAD_MU = 40
QUOTE_QTY = 100
EXPOSURE_CAP_MU = 100_000
DEFAULT_MID_MU = 500
# Two-sided quotes reserve 92,000 mu per market at the default mid. This one-time
# grant covers more than 50 markets and leaves room for price moves and open positions.
BOT_FUNDING_MU = 10_000_000
BOT_FUNDING_REF = "mm_bot:funding:v1"


def snap_tick(value: int) -> int:
    snapped = ((value + TICK_STEP // 2) // TICK_STEP) * TICK_STEP
    return max(TICK_MIN, min(TICK_MAX, snapped))


def ensure_bot_account(db_path: str) -> int:
    def _do(conn: sqlite3.Connection) -> int:
        row = conn.execute(
            "SELECT id FROM accounts WHERE telegram_id = ?", (BOT_TELEGRAM_ID,)
        ).fetchone()
        if row is None:
            account = create_account(conn, BOT_TELEGRAM_ID)
            account_id = account.id
        else:
            account_id = int(row["id"])
        conn.execute("UPDATE accounts SET is_bot = 1 WHERE id = ?", (account_id,))
        # Idempotent top-up: same ref/delta/kind is a no-op on every restart.
        post_entry(conn, account_id, BOT_FUNDING_MU, "GRANT", BOT_FUNDING_REF)
        return account_id

    return run_tx(_do, db_path=db_path)


def compute_exposure(conn: sqlite3.Connection, account_id: int, market_id: int) -> int:
    reserved = int(
        conn.execute(
            "SELECT CAST(COALESCE(SUM(reserved_mu), 0) AS BIGINT) FROM orders "
            "WHERE account_id = ? AND market_id = ? AND status = 'OPEN'",
            (account_id, market_id),
        ).fetchone()[0]
    )
    pos = conn.execute(
        "SELECT yes_qty, no_qty FROM positions WHERE account_id = ? AND market_id = ?",
        (account_id, market_id),
    ).fetchone()
    position_cost = 0 if pos is None else 1000 * (int(pos["yes_qty"]) + int(pos["no_qty"]))
    return reserved + position_cost


def _last_trade_mid(conn: sqlite3.Connection, market_id: int) -> int:
    row = conn.execute(
        "SELECT yes_price_mu FROM trades WHERE market_id = ? ORDER BY id DESC LIMIT 1",
        (market_id,),
    ).fetchone()
    return int(row[0]) if row is not None else DEFAULT_MID_MU


def _bot_order_count(conn: sqlite3.Connection, bot_id: int, market_id: int) -> int:
    return int(
        conn.execute(
            "SELECT COUNT(*) FROM orders WHERE account_id = ? AND market_id = ?",
            (bot_id, market_id),
        ).fetchone()[0]
    )


def mm_requote_tx(conn: sqlite3.Connection, bot_id: int, market_id: int) -> dict:
    # Local import to avoid a circular import at module load time.
    from .matcher import _release_open_order, place_order_tx

    market = conn.execute("SELECT * FROM markets WHERE id = ?", (market_id,)).fetchone()
    if market is None:
        return {"skipped": "no_market", "market_id": market_id}

    cancelled: list[int] = []
    open_orders = conn.execute(
        "SELECT * FROM orders WHERE account_id = ? AND market_id = ? AND status = 'OPEN' "
        "ORDER BY id",
        (bot_id, market_id),
    ).fetchall()
    for order in open_orders:
        _release_open_order(conn, order)
        cancelled.append(int(order["id"]))

    if market["status"] != "OPEN":
        return {
            "market_id": market_id,
            "skipped": "not_open",
            "mid_yes_price_mu": None,
            "cancelled_order_ids": cancelled,
            "quotes": [],
            "trades": [],
            "exposure_mu": compute_exposure(conn, bot_id, market_id),
        }

    mid = _last_trade_mid(conn, market_id)
    bid_yes = snap_tick(mid - SPREAD_MU)
    ask_yes = snap_tick(mid + SPREAD_MU)
    buy_no_price = 1000 - ask_yes

    quotes: list[dict[str, object]] = []
    trades: list[dict[str, object]] = []
    errors: list[str] = []
    for outcome, price, tag in (("YES", bid_yes, "yes"), ("NO", buy_no_price, "no")):
        exposure = compute_exposure(conn, bot_id, market_id)
        # Never let a new quote push exposure above the cap; at/over cap it stops quoting.
        if exposure >= EXPOSURE_CAP_MU or exposure + price * QUOTE_QTY > EXPOSURE_CAP_MU:
            break
        seq_no = _bot_order_count(conn, bot_id, market_id) + 1
        client_order_id = f"mm:{market_id}:{seq_no}:{tag}"
        conn.execute("SAVEPOINT mm_quote")
        try:
            result = place_order_tx(
                conn,
                bot_id,
                market_id,
                client_order_id,
                outcome,
                "BUY",
                price,
                QUOTE_QTY,
            )
            conn.execute("RELEASE SAVEPOINT mm_quote")
        except ApiError as exc:
            conn.execute("ROLLBACK TO SAVEPOINT mm_quote")
            conn.execute("RELEASE SAVEPOINT mm_quote")
            errors.append(str(exc))
            continue
        order = result["order"]
        fills = result.get("fills", [])
        quotes.append(
            {
                "order_id": order["id"],
                "outcome": outcome,
                "price_mu": price,
                "yes_price_mu": effective_yes_price(outcome, price),
                "qty": QUOTE_QTY,
                "filled_qty": sum(int(f["qty"]) for f in fills),
            }
        )
        if fills:
            trades.extend(fills)

    exposure_after = compute_exposure(conn, bot_id, market_id)
    return {
        "market_id": market_id,
        "mid_yes_price_mu": mid,
        "cancelled_order_ids": cancelled,
        "quotes": quotes,
        "trades": trades,
        "exposure_mu": exposure_after,
        "errors": errors,
    }


def _open_markets_missing_bot_quotes(
    conn: sqlite3.Connection, bot_id: int
) -> list[int]:
    rows = conn.execute(
        "SELECT m.id FROM markets m WHERE m.status = 'OPEN' AND ("
        "NOT EXISTS (SELECT 1 FROM orders o WHERE o.market_id = m.id "
        "AND o.account_id = ? AND o.status = 'OPEN' "
        "AND ((o.action = 'BUY' AND o.outcome = 'YES') "
        "OR (o.action = 'SELL' AND o.outcome = 'NO'))) "
        "OR NOT EXISTS (SELECT 1 FROM orders o WHERE o.market_id = m.id "
        "AND o.account_id = ? AND o.status = 'OPEN' "
        "AND ((o.action = 'BUY' AND o.outcome = 'NO') "
        "OR (o.action = 'SELL' AND o.outcome = 'YES')))"
        ") ORDER BY m.id",
        (bot_id, bot_id),
    ).fetchall()
    return [int(row[0]) for row in rows]


def backfill_open_markets(db_path: str, bot_id: int) -> dict[str, object]:
    """Quote OPEN markets that are missing a bot bid or ask; safe to rerun."""

    def _do(conn: sqlite3.Connection) -> dict[str, object]:
        requoted: list[int] = []
        for market_id in _open_markets_missing_bot_quotes(conn, bot_id):
            result = mm_requote_tx(conn, bot_id, market_id)
            if result.get("quotes"):
                requoted.append(market_id)
        return {"requoted_market_ids": requoted}

    return run_tx(_do, db_path=db_path)
