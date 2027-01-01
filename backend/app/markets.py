"""Market schema and read/query helpers (no matching logic here)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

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
SHORT_HORIZON_DAYS = 14
HORIZON_BUCKETS = ("short", "long")
CATEGORIES = ("tech", "sports", "weather", "culture", "exams", "community")

# Existing deployed demo markets, matched case-insensitively by question substring.
# Category backfill only fills NULL values, never overwrites an explicit category.
CATEGORY_RULES: tuple[tuple[str, str], ...] = (
    ("addis ababa get rain", "weather"),
    ("rain in addis ababa on 3 january", "weather"),
    ("boston marathon", "sports"),
    ("grade 12 national exam", "exams"),
    ("land on the moon", "tech"),
    ("demo test", "tech"),
    ("demo group reach 10 forecasters", "community"),
    ("50 total forecasts", "community"),
    ("market 1 yes price", "tech"),
    ("reach 100 forecasters", "community"),
    ("addis night theme", "culture"),
    ("user-created markets", "tech"),
    ("colleague reply this week", "community"),
    ("opencode quota", "tech"),
    ("forecast every day this week", "community"),
    ("run out of points this week", "community"),
    ("new market be created every day", "tech"),
    ("first notification this week", "tech"),
    ("zero downtime days this week", "tech"),
    ("20 markets be open at once", "tech"),
    ("group calibration score", "community"),
    ("5 markets resolve in january", "community"),
    ("trademark application", "culture"),
    ("pricing discussion", "culture"),
    ("first void resolution", "tech"),
)

# Existing deployed demo markets, matched case-insensitively by question substring.
# Only markets with resolve_at IS NULL are ever touched; market 5 (resolved demo test)
# intentionally has no matching rule and stays NULL.
BACKFILL_RULES: tuple[tuple[str, str], ...] = (
    ("addis ababa get rain", "2027-04-07 00:00:00"),
    ("boston marathon", "2027-04-20 00:00:00"),
    ("grade 12 national exam", "2027-09-30 00:00:00"),
    ("land on the moon", "2027-12-31 00:00:00"),
    ("reach 100 forecasters", "2027-12-31 00:00:00"),
    ("rain in addis ababa on 3 january", "2027-01-03 00:00:00"),
    ("addis night theme", "2027-01-01 00:00:00"),
    ("demo group reach 10 forecasters", "2027-01-07 00:00:00"),
    ("50 total forecasts", "2027-01-07 00:00:00"),
    ("market 1 yes price", "2027-01-07 00:00:00"),
    ("colleague reply this week", "2027-01-07 00:00:00"),
    ("opencode quota", "2027-01-07 00:00:00"),
    ("forecast every day this week", "2027-01-07 00:00:00"),
    ("run out of points this week", "2027-01-07 00:00:00"),
    ("new market be created every day", "2027-01-07 00:00:00"),
    ("first notification this week", "2027-01-07 00:00:00"),
    ("zero downtime days this week", "2027-01-07 00:00:00"),
    ("20 markets be open at once", "2027-01-07 00:00:00"),
    ("user-created markets ship", "2027-01-31 00:00:00"),
    ("group calibration score", "2027-01-31 00:00:00"),
    ("5 markets resolve in january", "2027-01-31 00:00:00"),
    ("trademark application", "2027-01-31 00:00:00"),
    ("pricing discussion", "2027-01-31 00:00:00"),
    ("first void resolution", "2027-01-31 00:00:00"),
)


def _parse_utc_timestamp(value: object) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def normalize_resolve_at(value: object, *, now: datetime | None = None) -> str | None:
    """Validate optional ISO 8601 input as a future UTC timestamp."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ApiError(422, "resolve_at must be an ISO 8601 timestamp")
    parsed = _parse_utc_timestamp(value)
    if parsed is None:
        raise ApiError(422, "resolve_at must be an ISO 8601 timestamp")
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    if parsed <= current:
        raise ApiError(422, "resolve_at must be in the future")
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def normalize_category(value: object) -> str | None:
    """Validate optional category against the shared vocabulary."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ApiError(422, "category must be a string")
    category = value.strip().lower()
    if not category:
        return None
    if category not in CATEGORIES:
        raise ApiError(422, f"category must be one of: {', '.join(CATEGORIES)}")
    return category


def infer_category(question: object) -> str | None:
    """Best-effort category from question keywords for known/seed-style markets."""
    if not isinstance(question, str):
        return None
    lowered = question.lower()
    for needle, category in CATEGORY_RULES:
        if needle in lowered:
            return category
    return None


def market_bucket(resolve_at: object, *, now: datetime | None = None) -> str:
    """Derive short/long from resolve_at at read time; NULL defaults to long."""
    parsed = _parse_utc_timestamp(resolve_at)
    if parsed is None:
        return "long"
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    return "short" if parsed <= current + timedelta(days=SHORT_HORIZON_DAYS) else "long"


def init_markets_schema(db_path: str | None = None) -> None:
    _init_markets_schema(db_path)


def market_to_dict(row: DbRow, *, now: datetime | None = None) -> dict[str, object]:
    resolve_at = row["resolve_at"]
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
        "resolve_at": resolve_at,
        "bucket": market_bucket(resolve_at, now=now),
        "category": row["category"],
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
    conn: DbConnection,
    question: str,
    resolution_source: str,
    fallback_source: str,
    resolve_at: str | None = None,
    category: object = None,
) -> dict[str, object]:
    for name, value in (
        ("question", question),
        ("resolution_source", resolution_source),
        ("fallback_source", fallback_source),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ApiError(422, f"{name} must be a non-empty string")
    normalized_resolve_at = normalize_resolve_at(resolve_at)
    normalized_category = normalize_category(category)
    row = conn.execute(
        "INSERT INTO markets(question, resolution_source, fallback_source, resolve_at, category) "
        "VALUES (?, ?, ?, ?, ?) RETURNING *",
        (
            question.strip(),
            resolution_source.strip(),
            fallback_source.strip(),
            normalized_resolve_at,
            normalized_category,
        ),
    ).fetchone()
    return market_to_dict(row)


def create_market(
    db_path: str,
    question: str,
    resolution_source: str,
    fallback_source: str,
    resolve_at: str | None = None,
    category: object = None,
) -> dict[str, object]:
    return run_tx(
        lambda conn: create_market_tx(
            conn, question, resolution_source, fallback_source, resolve_at, category
        ),
        db_path=db_path,
    )


def get_market_tx(conn: DbConnection, market_id: int) -> dict[str, object]:
    row = conn.execute("SELECT * FROM markets WHERE id = ?", (market_id,)).fetchone()
    if row is None:
        raise ApiError(404, "market not found")
    return market_to_dict(row)


def get_market(db_path: str, market_id: int) -> dict[str, object]:
    return run_tx(lambda conn: get_market_tx(conn, market_id), db_path=db_path, immediate=False)


def list_markets(db_path: str, bucket: str | None = None) -> list[dict[str, object]]:
    if bucket is not None and bucket not in HORIZON_BUCKETS:
        raise ApiError(422, "bucket must be 'short' or 'long'")

    def _do(conn: DbConnection) -> list[dict[str, object]]:
        now = datetime.now(UTC)
        rows = conn.execute("SELECT * FROM markets ORDER BY id").fetchall()
        items = [market_to_dict(r, now=now) for r in rows]
        if bucket is not None:
            items = [item for item in items if item["bucket"] == bucket]
        return items

    return run_tx(_do, db_path=db_path, immediate=False)


def backfill_resolve_at(db_path: str | None = None) -> int:
    """Idempotently fill resolve_at for known demo markets where it is still NULL."""

    def _do(conn: DbConnection) -> int:
        rows = conn.execute(
            "SELECT id, question FROM markets WHERE resolve_at IS NULL ORDER BY id"
        ).fetchall()
        updated = 0
        for row in rows:
            question = str(row["question"]).lower()
            for needle, value in BACKFILL_RULES:
                if needle in question:
                    conn.execute(
                        "UPDATE markets SET resolve_at = ? "
                        "WHERE id = ? AND resolve_at IS NULL",
                        (value, row["id"]),
                    )
                    updated += 1
                    break
        return updated

    return run_tx(_do, db_path=db_path)


def backfill_categories(db_path: str | None = None) -> int:
    """Idempotently infer categories for known demo markets where category is NULL."""

    def _do(conn: DbConnection) -> int:
        rows = conn.execute(
            "SELECT id, question FROM markets WHERE category IS NULL ORDER BY id"
        ).fetchall()
        updated = 0
        for row in rows:
            category = infer_category(row["question"])
            if category is None:
                continue
            conn.execute(
                "UPDATE markets SET category = ? WHERE id = ? AND category IS NULL",
                (category, row["id"]),
            )
            updated += 1
        return updated

    return run_tx(_do, db_path=db_path)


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
