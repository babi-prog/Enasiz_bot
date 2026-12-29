"""Read-only user statistics, history and ledger views.

All money/statistics math is integer mu (1000 mu = 1 point). Ratios are integer
basis points using floor division. Queries run in one read transaction on a
connection opened with PRAGMA query_only=ON; nothing here writes or enqueues work.
"""

from __future__ import annotations

import base64
import binascii
import json
import sqlite3
from dataclasses import dataclass

from .db import resolve_db_path
from .errors import ApiError

MU_PER_POINT = 1000
MU_PER_SHARE = 1000
SHARE_PRICE_UNIT_MU = 1000

LEDGER_KIND_LABELS: dict[str, str] = {
    "GRANT": "welcome_grant",
    "DEMO_DEPOSIT": "demo_deposit",
    "ORDER_RESERVE": "order_reserved",
    "ORDER_RELEASE": "order_released",
    "SETTLEMENT": "result_payment",
    "DRIP": "adjustment",
}

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def _require_int(value: object, name: str) -> int:
    if type(value) is not int:
        raise ValueError(f"{name} must be a strict integer")
    return value


def split_balance(mu: int) -> dict[str, int]:
    total = _require_int(mu, "mu")
    remainder = total % MU_PER_POINT
    points = (total - remainder) // MU_PER_POINT
    return {"balance_mu": total, "points": points, "remainder_mu": remainder}


def _open_read_connection(db_path: str | None) -> sqlite3.Connection:
    conn = sqlite3.connect(
        resolve_db_path(db_path), timeout=5.0, isolation_level=None
    )
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA busy_timeout=5000")
    except BaseException:
        conn.close()
        raise
    return conn


def run_read(fn, db_path: str | None = None):
    """Run a read-only callback inside one BEGIN transaction, then roll back."""
    conn = _open_read_connection(db_path)
    try:
        conn.execute("BEGIN")
        try:
            result = fn(conn)
        finally:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        return result
    finally:
        conn.close()


@dataclass(frozen=True)
class Forecast:
    market_id: int
    question: str
    side: str  # "yes" or "no"
    qty: int
    cost_mu: int
    entry_price_mu: int
    entry_bps: int
    bucket: int
    result: str  # "yes", "no" or "void"
    correct: bool | None
    resolved_at: str


@dataclass
class _ReplaySide:
    qty: int = 0
    cost_mu: int = 0


def _replay_market_fills(
    fills: list[sqlite3.Row],
) -> dict[int, dict[str, _ReplaySide]]:
    positions: dict[int, dict[str, _ReplaySide]] = {}
    for fill in fills:
        market_id = int(fill["market_id"])
        outcome = str(fill["outcome"])
        action = str(fill["action"])
        qty = int(fill["qty"])
        yes_price = int(fill["yes_price_mu"])
        own_price = yes_price if outcome == "YES" else SHARE_PRICE_UNIT_MU - yes_price
        sides = positions.setdefault(market_id, {"YES": _ReplaySide(), "NO": _ReplaySide()})
        side = sides[outcome]
        if action == "BUY":
            side.qty += qty
            side.cost_mu += qty * own_price
        else:
            if side.qty <= 0:  # pragma: no cover - defensive against bad data
                continue
            removed = side.cost_mu * qty // side.qty
            side.cost_mu -= removed
            side.qty -= qty
    return positions


def _fills_for_account(conn: sqlite3.Connection, account_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT t.id AS trade_id, t.market_id, t.qty, t.yes_price_mu, t.created_at, "
        "o.outcome AS outcome, o.action AS action "
        "FROM trades t JOIN orders o ON o.id = t.maker_order_id "
        "WHERE o.account_id = ? "
        "UNION ALL "
        "SELECT t.id AS trade_id, t.market_id, t.qty, t.yes_price_mu, t.created_at, "
        "o.outcome AS outcome, o.action AS action "
        "FROM trades t JOIN orders o ON o.id = t.taker_order_id "
        "WHERE o.account_id = ? "
        "ORDER BY trade_id ASC",
        (account_id, account_id),
    ).fetchall()


def _forecasts_for_account(conn: sqlite3.Connection, account_id: int) -> list[Forecast]:
    fills = _fills_for_account(conn, account_id)
    positions = _replay_market_fills(fills)
    if not positions:
        return []
    markets = conn.execute(
        "SELECT id, question, status, resolution, resolved_at FROM markets "
        "WHERE status IN ('RESOLVED','VOID') ORDER BY resolved_at, id"
    ).fetchall()
    forecasts: list[Forecast] = []
    for market in markets:
        market_id = int(market["id"])
        sides = positions.get(market_id)
        if sides is None:
            continue
        yes = sides["YES"]
        no = sides["NO"]
        net = yes.qty - no.qty
        if net == 0:
            continue
        if net > 0:
            side_name = "yes"
            qty, cost_mu = yes.qty, yes.cost_mu
        else:
            side_name = "no"
            qty, cost_mu = no.qty, no.cost_mu
        if qty <= 0:  # pragma: no cover - defensive
            continue
        entry_price_mu = cost_mu // qty
        entry_bps = cost_mu * 10000 // (qty * MU_PER_SHARE)
        bucket = min(cost_mu * 10 // (qty * MU_PER_SHARE), 9)
        result = str(market["resolution"]).lower()
        correct = None if result == "void" else side_name == result
        forecasts.append(
            Forecast(
                market_id=market_id,
                question=str(market["question"]),
                side=side_name,
                qty=qty,
                cost_mu=cost_mu,
                entry_price_mu=entry_price_mu,
                entry_bps=entry_bps,
                bucket=bucket,
                result=result,
                correct=correct,
                resolved_at=str(market["resolved_at"] or ""),
            )
        )
    return forecasts


def _forecast_result_dict(forecast: Forecast) -> dict[str, object]:
    return {
        "market_id": forecast.market_id,
        "question": forecast.question,
        "side": forecast.side,
        "result": forecast.result,
        "correct": forecast.correct,
        "entry_price_mu": forecast.entry_price_mu,
        "resolved_at": forecast.resolved_at,
    }


def compute_stats(forecasts: list[Forecast]) -> dict[str, object]:
    counted = [f for f in forecasts if f.result != "void"]
    resolved = len(counted)
    correct_count = sum(1 for f in counted if f.correct)
    accuracy_bps = correct_count * 10000 // resolved if resolved else None

    calibration: list[dict[str, object]] = []
    for bucket in range(10):
        items = [f for f in counted if f.bucket == bucket]
        count = len(items)
        bucket_correct = sum(1 for f in items if f.correct)
        avg_entry_bps = sum(f.entry_bps for f in items) // count if count else None
        observed_bps = bucket_correct * 10000 // count if count else None
        calibration.append(
            {
                "bucket": bucket,
                "lower_bps": bucket * 1000,
                "upper_bps": (bucket + 1) * 1000,
                "count": count,
                "correct": bucket_correct,
                "avg_entry_bps": avg_entry_bps,
                "observed_bps": observed_bps,
            }
        )

    newest_first = sorted(
        counted, key=lambda f: (f.resolved_at, f.market_id), reverse=True
    )
    streak = 0
    for forecast in newest_first:
        if forecast.correct:
            streak += 1
        else:
            break

    best_streak = 0
    running = 0
    for forecast in sorted(counted, key=lambda f: (f.resolved_at, f.market_id)):
        if forecast.correct:
            running += 1
            if running > best_streak:
                best_streak = running
        else:
            running = 0

    return {
        "resolved": resolved,
        "correct": correct_count,
        "accuracy_bps": accuracy_bps,
        "streak": streak,
        "best_streak": best_streak,
        "calibration": calibration,
    }


def _current_yes_price(conn: sqlite3.Connection, market_id: int) -> int | None:
    last = conn.execute(
        "SELECT yes_price_mu FROM trades WHERE market_id = ? ORDER BY id DESC LIMIT 1",
        (market_id,),
    ).fetchone()
    if last is not None:
        return int(last["yes_price_mu"])
    rows = conn.execute(
        "SELECT outcome, action, price_mu FROM orders "
        "WHERE market_id = ? AND status = 'OPEN' AND remaining > 0",
        (market_id,),
    ).fetchall()
    best_bid: int | None = None
    best_ask: int | None = None
    for row in rows:
        outcome = str(row["outcome"])
        action = str(row["action"])
        price_mu = int(row["price_mu"])
        yes_price = price_mu if outcome == "YES" else SHARE_PRICE_UNIT_MU - price_mu
        is_bid = (action == "BUY") == (outcome == "YES")
        if is_bid:
            if best_bid is None or yes_price > best_bid:
                best_bid = yes_price
        else:
            if best_ask is None or yes_price < best_ask:
                best_ask = yes_price
    if best_bid is None or best_ask is None:
        return None
    return (best_bid + best_ask) // 2


def _open_positions(conn: sqlite3.Connection, account_id: int) -> list[dict[str, object]]:
    rows = conn.execute(
        "SELECT p.market_id, p.yes_qty, p.no_qty, p.reserved_yes, p.reserved_no, "
        "m.question "
        "FROM positions p JOIN markets m ON m.id = p.market_id "
        "WHERE p.account_id = ? AND (p.yes_qty > 0 OR p.no_qty > 0 "
        "OR p.reserved_yes > 0 OR p.reserved_no > 0) "
        "ORDER BY p.market_id",
        (account_id,),
    ).fetchall()
    price_cache: dict[int, int | None] = {}
    result: list[dict[str, object]] = []
    for row in rows:
        market_id = int(row["market_id"])
        if market_id not in price_cache:
            price_cache[market_id] = _current_yes_price(conn, market_id)
        yes_price = price_cache[market_id]
        yes_qty = int(row["yes_qty"])
        no_qty = int(row["no_qty"])
        if yes_price is None:
            yes_value = 0 if yes_qty == 0 else None
            no_value = 0 if no_qty == 0 else None
        else:
            yes_value = yes_qty * yes_price
            no_value = no_qty * (SHARE_PRICE_UNIT_MU - yes_price)
        estimated = (
            None if yes_value is None or no_value is None else yes_value + no_value
        )
        result.append(
            {
                "market_id": market_id,
                "question": str(row["question"]),
                "yes_qty": yes_qty,
                "no_qty": no_qty,
                "reserved_yes": int(row["reserved_yes"]),
                "reserved_no": int(row["reserved_no"]),
                "yes_price_mu": yes_price,
                "yes_estimated_value_mu": yes_value,
                "no_estimated_value_mu": no_value,
                "estimated_value_mu": estimated,
            }
        )
    return result


def get_dashboard(conn: sqlite3.Connection, account_id: int) -> dict[str, object]:
    account = conn.execute(
        "SELECT id, balance_mu FROM accounts WHERE id = ?", (account_id,)
    ).fetchone()
    if account is None:
        raise ApiError(404, "account not found")
    balance_mu = int(account["balance_mu"])

    reserved_row = conn.execute(
        "SELECT COALESCE(SUM(reserved_mu), 0) FROM orders "
        "WHERE account_id = ? AND status = 'OPEN' AND action = 'BUY'",
        (account_id,),
    ).fetchone()
    reserved_mu = int(reserved_row[0])

    orders = conn.execute(
        "SELECT o.id, o.market_id, o.outcome, o.action, o.price_mu, o.qty, "
        "o.remaining, o.reserved_mu, o.created_at, m.question "
        "FROM orders o JOIN markets m ON m.id = o.market_id "
        "WHERE o.account_id = ? AND o.status = 'OPEN' ORDER BY o.id DESC",
        (account_id,),
    ).fetchall()
    open_orders = [
        {
            "id": int(row["id"]),
            "market_id": int(row["market_id"]),
            "question": str(row["question"]),
            "side": str(row["outcome"]).lower(),
            "action": str(row["action"]).lower(),
            "price_mu": int(row["price_mu"]),
            "qty": int(row["qty"]),
            "remaining": int(row["remaining"]),
            "reserved_mu": int(row["reserved_mu"]),
            "status": "open",
            "created_at": str(row["created_at"]),
        }
        for row in orders
    ]

    forecasts = _forecasts_for_account(conn, account_id)
    stats = compute_stats(forecasts)
    latest_result = None
    if forecasts:
        latest = max(
            forecasts, key=lambda f: (f.resolved_at, f.market_id)
        )
        latest_result = _forecast_result_dict(latest)

    suggested_row = conn.execute(
        "SELECT m.id, m.question, m.resolution_source, m.fallback_source, "
        "m.created_at FROM markets m "
        "WHERE m.status = 'OPEN' "
        "AND NOT EXISTS (SELECT 1 FROM orders o "
        "WHERE o.account_id = ? AND o.market_id = m.id) "
        "AND NOT EXISTS (SELECT 1 FROM positions p "
        "WHERE p.account_id = ? AND p.market_id = m.id "
        "AND (p.yes_qty > 0 OR p.no_qty > 0 "
        "OR p.reserved_yes > 0 OR p.reserved_no > 0)) "
        "ORDER BY m.id ASC LIMIT 1",
        (account_id, account_id),
    ).fetchone()
    suggested_market = None
    if suggested_row is not None:
        suggested_market = {
            "id": int(suggested_row["id"]),
            "question": str(suggested_row["question"]),
            "resolution_source": str(suggested_row["resolution_source"]),
            "fallback_source": str(suggested_row["fallback_source"]),
            "status": "open",
            "created_at": str(suggested_row["created_at"]),
        }

    return {
        "account_id": int(account["id"]),
        "balance": split_balance(balance_mu),
        "reserved_mu": reserved_mu,
        "positions": _open_positions(conn, account_id),
        "open_orders": open_orders,
        "stats": stats,
        "latest_result": latest_result,
        "suggested_market": suggested_market,
    }


def _encode_cursor(parts: list[object]) -> str:
    raw = json.dumps(parts, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str | None) -> list[object] | None:
    if cursor is None or cursor == "":
        return None
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        parts = json.loads(decoded.decode("utf-8"))
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise ApiError(422, "invalid cursor") from exc
    if not isinstance(parts, list) or len(parts) != 3:
        raise ApiError(422, "invalid cursor")
    if (
        not isinstance(parts[0], str)
        or type(parts[1]) is not int
        or type(parts[2]) is not int
    ):
        raise ApiError(422, "invalid cursor")
    return parts


def _validate_limit(limit: int) -> int:
    if type(limit) is not int or limit < 1 or limit > MAX_LIMIT:
        raise ApiError(422, f"limit must be 1..{MAX_LIMIT}")
    return limit


def get_history(
    conn: sqlite3.Connection,
    account_id: int,
    cursor: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, object]:
    if (
        conn.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone()
        is None
    ):
        raise ApiError(404, "account not found")
    limit = _validate_limit(limit)
    cursor_parts = _decode_cursor(cursor)

    fills = _fills_for_account(conn, account_id)
    market_ids = {int(fill["market_id"]) for fill in fills}
    markets: dict[int, dict[str, object]] = {}
    for market_id in market_ids:
        row = conn.execute(
            "SELECT question, resolution, resolved_at FROM markets WHERE id = ?",
            (market_id,),
        ).fetchone()
        if row is not None:
            markets[market_id] = {
                "question": str(row["question"]),
                "resolution": row["resolution"],
                "resolved_at": row["resolved_at"],
            }

    entries: list[tuple[tuple[str, int, int], dict[str, object]]] = []
    for fill in fills:
        market_id = int(fill["market_id"])
        outcome = str(fill["outcome"])
        yes_price = int(fill["yes_price_mu"])
        own_price = yes_price if outcome == "YES" else SHARE_PRICE_UNIT_MU - yes_price
        qty = int(fill["qty"])
        timestamp = str(fill["created_at"])
        trade_id = int(fill["trade_id"])
        item = {
            "kind": "fill",
            "id": trade_id,
            "created_at": timestamp,
            "market_id": market_id,
            "question": markets.get(market_id, {}).get("question", f"#{market_id}"),
            "side": outcome.lower(),
            "action": str(fill["action"]).lower(),
            "qty": qty,
            "price_mu": own_price,
            "amount_mu": own_price * qty,
        }
        entries.append(((timestamp, 1, trade_id), item))

    for forecast in _forecasts_for_account(conn, account_id):
        item = {
            "kind": "result",
            "id": forecast.market_id,
            "created_at": forecast.resolved_at,
            "market_id": forecast.market_id,
            "question": forecast.question,
            "side": forecast.side,
            "result": forecast.result,
            "correct": forecast.correct,
            "entry_price_mu": forecast.entry_price_mu,
            "resolved_at": forecast.resolved_at,
        }
        entries.append(((forecast.resolved_at, 0, forecast.market_id), item))

    entries.sort(key=lambda pair: pair[0], reverse=True)
    if cursor_parts is not None:
        cursor_tuple = (
            str(cursor_parts[0]),
            int(cursor_parts[1]),  # type: ignore[arg-type]
            int(cursor_parts[2]),  # type: ignore[arg-type]
        )
        entries = [pair for pair in entries if pair[0] < cursor_tuple]

    page = entries[:limit]
    next_cursor = None
    if len(entries) > limit:
        next_cursor = _encode_cursor(list(page[-1][0]))
    return {"items": [item for _, item in page], "next_cursor": next_cursor}


def get_ledger(
    conn: sqlite3.Connection,
    account_id: int,
    cursor: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict[str, object]:
    if (
        conn.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone()
        is None
    ):
        raise ApiError(404, "account not found")
    limit = _validate_limit(limit)
    cursor_parts = _decode_cursor(cursor)

    rows = conn.execute(
        "SELECT id, delta_mu, kind, created_at FROM ledger_entries "
        "WHERE account_id = ? ORDER BY id ASC",
        (account_id,),
    ).fetchall()
    running = 0
    items: list[tuple[tuple[str, int], dict[str, object]]] = []
    for row in rows:
        running += int(row["delta_mu"])
        kind = str(row["kind"])
        timestamp = str(row["created_at"])
        entry_id = int(row["id"])
        item = {
            "id": entry_id,
            "delta_mu": int(row["delta_mu"]),
            "kind": LEDGER_KIND_LABELS.get(kind, "adjustment"),
            "created_at": timestamp,
            "balance_after_mu": running,
        }
        items.append(((timestamp, entry_id), item))

    items.sort(key=lambda pair: pair[0], reverse=True)
    if cursor_parts is not None:
        cursor_tuple = (
            str(cursor_parts[0]),
            int(cursor_parts[1]),  # type: ignore[arg-type]
            int(cursor_parts[2]),  # type: ignore[arg-type]
        )
        items = [pair for pair in items if pair[0] < (cursor_tuple[0], cursor_tuple[1])]

    page = items[:limit]
    next_cursor = None
    if len(items) > limit:
        last_key = page[-1][0]
        next_cursor = _encode_cursor([last_key[0], last_key[1], 0])
    return {"items": [item for _, item in page], "next_cursor": next_cursor}


def dashboard_for_account(
    db_path: str | None, account_id: int
) -> dict[str, object]:
    return run_read(lambda conn: get_dashboard(conn, account_id), db_path)


def history_for_account(
    db_path: str | None,
    account_id: int,
    cursor: str | None,
    limit: int,
) -> dict[str, object]:
    return run_read(
        lambda conn: get_history(conn, account_id, cursor, limit), db_path
    )


def ledger_for_account(
    db_path: str | None,
    account_id: int,
    cursor: str | None,
    limit: int,
) -> dict[str, object]:
    return run_read(
        lambda conn: get_ledger(conn, account_id, cursor, limit), db_path
    )
