"""Market schema and read/query helpers (no matching logic here)."""

from __future__ import annotations

from .db import DbConnection, DbRow, run_tx
from .db import init_markets_schema as _init_markets_schema
from .errors import ApiError

TICK_MIN = 10
TICK_MAX = 990
TICK_STEP = 10
QTY_MIN = 1
QTY_MAX = 10_000
COLLATERAL_PER_PAIR = 1000
VOID_PAYOUT_PER_SHARE = 500


def init_markets_schema(db_path: str | None = None) -> None:
    _init_markets_schema(db_path)


def market_to_dict(row: DbRow) -> dict[str, object]:
    return {
        "id": row["id"],
        "question": row["question"],
        "resolution_source": row["resolution_source"],
        "fallback_source": row["fallback_source"],
        "status": row["status"],
        "resolution": row["resolution"],
        "collateral_mu": row["collateral_mu"],
        "created_at": row["created_at"],
        "resolved_at": row["resolved_at"],
    }


def order_to_dict(row: DbRow) -> dict[str, object]:
    return {
        "id": row["id"],
        "account_id": row["account_id"],
        "market_id": row["market_id"],
        "client_order_id": row["client_order_id"],
        "outcome": row["outcome"],
        "action": row["action"],
        "price_mu": row["price_mu"],
        "qty": row["qty"],
        "remaining": row["remaining"],
        "reserved_mu": row["reserved_mu"],
        "status": row["status"],
        "seq": row["seq"],
    }


def create_market_tx(
    conn: DbConnection, question: str, resolution_source: str, fallback_source: str
) -> dict[str, object]:
    for name, value in (
        ("question", question),
        ("resolution_source", resolution_source),
        ("fallback_source", fallback_source),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ApiError(422, f"{name} must be a non-empty string")
    row = conn.execute(
        "INSERT INTO markets(question, resolution_source, fallback_source) "
        "VALUES (?, ?, ?) RETURNING *",
        (question.strip(), resolution_source.strip(), fallback_source.strip()),
    ).fetchone()
    return market_to_dict(row)


def create_market(
    db_path: str, question: str, resolution_source: str, fallback_source: str
) -> dict[str, object]:
    return run_tx(
        lambda conn: create_market_tx(conn, question, resolution_source, fallback_source),
        db_path=db_path,
    )


def get_market_tx(conn: DbConnection, market_id: int) -> dict[str, object]:
    row = conn.execute("SELECT * FROM markets WHERE id = ?", (market_id,)).fetchone()
    if row is None:
        raise ApiError(404, "market not found")
    return market_to_dict(row)


def get_market(db_path: str, market_id: int) -> dict[str, object]:
    return run_tx(lambda conn: get_market_tx(conn, market_id), db_path=db_path, immediate=False)


def list_markets(db_path: str) -> list[dict[str, object]]:
    def _do(conn: DbConnection) -> list[dict[str, object]]:
        rows = conn.execute("SELECT * FROM markets ORDER BY id").fetchall()
        return [market_to_dict(r) for r in rows]

    return run_tx(_do, db_path=db_path, immediate=False)


def list_open_market_ids(db_path: str) -> list[int]:
    def _do(conn: DbConnection) -> list[int]:
        rows = conn.execute(
            "SELECT id FROM markets WHERE status = 'OPEN' ORDER BY id"
        ).fetchall()
        return [int(r[0]) for r in rows]

    return run_tx(_do, db_path=db_path, immediate=False)


def last_trade_yes_price(conn: DbConnection, market_id: int) -> int | None:
    row = conn.execute(
        "SELECT yes_price_mu FROM trades WHERE market_id = ? ORDER BY id DESC LIMIT 1",
        (market_id,),
    ).fetchone()
    return int(row[0]) if row is not None else None


def book_side(action: str, outcome: str) -> str:
    """BUY YES and SELL NO are bids; SELL YES and BUY NO are asks (YES terms)."""
    return "BID" if (action == "BUY") == (outcome == "YES") else "ASK"


def effective_yes_price(outcome: str, price_mu: int) -> int:
    return price_mu if outcome == "YES" else COLLATERAL_PER_PAIR - price_mu


def get_book(db_path: str, market_id: int) -> dict[str, object]:
    def _do(conn: DbConnection) -> dict[str, object]:
        market = get_market_tx(conn, market_id)
        rows = conn.execute(
            "SELECT o.*, a.is_bot FROM orders o JOIN accounts a ON a.id = o.account_id "
            "WHERE o.market_id = ? AND o.status = 'OPEN' ORDER BY o.seq, o.id",
            (market_id,),
        ).fetchall()
        bids: dict[int, dict[str, object]] = {}
        asks: dict[int, dict[str, object]] = {}
        for row in rows:
            side = book_side(row["action"], row["outcome"])
            yes_price = effective_yes_price(row["outcome"], row["price_mu"])
            bucket_map = bids if side == "BID" else asks
            bucket = bucket_map.setdefault(
                yes_price, {"price_mu": yes_price, "qty": 0, "orders": []}
            )
            bucket["qty"] = int(bucket["qty"]) + int(row["remaining"])
            bucket["orders"].append(
                {
                    "order_id": row["id"],
                    "account_id": row["account_id"],
                    "is_bot": bool(row["is_bot"]),
                    "outcome": row["outcome"],
                    "action": row["action"],
                    "price_mu": row["price_mu"],
                    "yes_price_mu": yes_price,
                    "remaining": row["remaining"],
                    "seq": row["seq"],
                }
            )
        return {
            "market_id": market_id,
            "status": market["status"],
            "resolution": market["resolution"],
            "collateral_mu": market["collateral_mu"],
            "last_trade_yes_price_mu": last_trade_yes_price(conn, market_id),
            "bids": [bids[p] for p in sorted(bids, reverse=True)],
            "asks": [asks[p] for p in sorted(asks)],
        }

    return run_tx(_do, db_path=db_path, immediate=False)


def ensure_position(conn: DbConnection, account_id: int, market_id: int) -> None:
    conn.execute(
        "INSERT INTO positions(account_id, market_id) VALUES (?, ?) "
        "ON CONFLICT(account_id, market_id) DO NOTHING",
        (account_id, market_id),
    )


def adjust_position(
    conn: DbConnection,
    account_id: int,
    market_id: int,
    *,
    yes_delta: int = 0,
    no_delta: int = 0,
    reserved_yes_delta: int = 0,
    reserved_no_delta: int = 0,
) -> None:
    ensure_position(conn, account_id, market_id)
    conn.execute(
        "UPDATE positions SET yes_qty = yes_qty + ?, no_qty = no_qty + ?, "
        "reserved_yes = reserved_yes + ?, reserved_no = reserved_no + ? "
        "WHERE account_id = ? AND market_id = ?",
        (yes_delta, no_delta, reserved_yes_delta, reserved_no_delta, account_id, market_id),
    )


def get_portfolio(db_path: str, account_id: int) -> dict[str, object]:
    def _do(conn: DbConnection) -> dict[str, object]:
        account = conn.execute(
            "SELECT id, telegram_id, balance_mu, is_bot FROM accounts WHERE id = ?",
            (account_id,),
        ).fetchone()
        if account is None:
            raise ApiError(404, "account not found")
        positions = conn.execute(
            "SELECT market_id, yes_qty, no_qty, reserved_yes, reserved_no "
            "FROM positions WHERE account_id = ? AND market_id IN "
            "(SELECT id FROM markets) ORDER BY market_id",
            (account_id,),
        ).fetchall()
        orders = conn.execute(
            "SELECT id, account_id, market_id, client_order_id, outcome, action, price_mu, "
            "qty, remaining, reserved_mu, status, seq FROM orders WHERE account_id = ? "
            "ORDER BY id",
            (account_id,),
        ).fetchall()
        return {
            "account_id": account["id"],
            "telegram_id": account["telegram_id"],
            "balance_mu": account["balance_mu"],
            "is_bot": bool(account["is_bot"]),
            "positions": [
                {
                    "market_id": p["market_id"],
                    "yes_qty": p["yes_qty"],
                    "no_qty": p["no_qty"],
                    "reserved_yes": p["reserved_yes"],
                    "reserved_no": p["reserved_no"],
                }
                for p in positions
            ],
            "orders": [order_to_dict(o) for o in orders],
        }

    return run_tx(_do, db_path=db_path, immediate=False)
