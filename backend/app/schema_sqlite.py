"""SQLite schema DDL. Postgres equivalents live in ``schema_postgres``."""

from __future__ import annotations

from typing import Any

from .sql_tables import FILLS_TABLE

SCHEMA_VERSION = 1

CORE_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        telegram_id INTEGER NOT NULL CONSTRAINT uq_accounts_telegram_id UNIQUE,
        balance_mu INTEGER NOT NULL
            CONSTRAINT ck_accounts_balance_nonnegative CHECK(balance_mu >= 0),
        is_bot INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ledger_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER NOT NULL
            CONSTRAINT fk_ledger_entries_account REFERENCES accounts(id),
        delta_mu INTEGER NOT NULL
            CONSTRAINT ck_ledger_entries_delta_nonzero CHECK(delta_mu != 0),
        kind TEXT NOT NULL
            CONSTRAINT ck_ledger_entries_kind CHECK(kind IN
            ('GRANT','DEMO_DEPOSIT','ORDER_RESERVE','ORDER_RELEASE','SETTLEMENT','DRIP')),
        ref TEXT NOT NULL CONSTRAINT uq_ledger_entries_ref UNIQUE,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_ledger_account ON ledger_entries(account_id)",
    "CREATE INDEX IF NOT EXISTS idx_ledger_account_id ON ledger_entries(account_id, id)",
    """
    CREATE TABLE IF NOT EXISTS schema_version (
        version INTEGER PRIMARY KEY,
        applied_at TEXT NOT NULL DEFAULT (datetime('now'))
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS ledger_entries_no_update
    BEFORE UPDATE ON ledger_entries
    BEGIN
        SELECT RAISE(ABORT, 'ledger_entries is append-only');
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS ledger_entries_no_delete
    BEFORE DELETE ON ledger_entries
    BEGIN
        SELECT RAISE(ABORT, 'ledger_entries is append-only');
    END
    """,
)

MARKET_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS markets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        question TEXT NOT NULL
            CONSTRAINT ck_markets_question_nonempty CHECK(length(trim(question)) > 0),
        resolution_source TEXT NOT NULL
            CONSTRAINT ck_markets_resolution_source_nonempty
            CHECK(length(trim(resolution_source)) > 0),
        fallback_source TEXT NOT NULL
            CONSTRAINT ck_markets_fallback_source_nonempty
            CHECK(length(trim(fallback_source)) > 0),
        status TEXT NOT NULL DEFAULT 'OPEN'
            CONSTRAINT ck_markets_status CHECK(status IN ('OPEN','RESOLVED','VOID')),
        resolution TEXT
            CONSTRAINT ck_markets_resolution
            CHECK(resolution IS NULL OR resolution IN ('YES','NO','VOID')),
        collateral_mu INTEGER NOT NULL DEFAULT 0
            CONSTRAINT ck_markets_collateral_nonnegative CHECK(collateral_mu >= 0),
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        resolved_at TEXT,
        resolve_at TEXT,
        category TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS positions (
        account_id INTEGER NOT NULL
            CONSTRAINT fk_positions_account REFERENCES accounts(id),
        market_id INTEGER NOT NULL
            CONSTRAINT fk_positions_market REFERENCES markets(id),
        yes_qty INTEGER NOT NULL DEFAULT 0
            CONSTRAINT ck_positions_yes_qty_nonnegative CHECK(yes_qty >= 0),
        no_qty INTEGER NOT NULL DEFAULT 0
            CONSTRAINT ck_positions_no_qty_nonnegative CHECK(no_qty >= 0),
        reserved_yes INTEGER NOT NULL DEFAULT 0
            CONSTRAINT ck_positions_reserved_yes_nonnegative CHECK(reserved_yes >= 0),
        reserved_no INTEGER NOT NULL DEFAULT 0
            CONSTRAINT ck_positions_reserved_no_nonnegative CHECK(reserved_no >= 0),
        CONSTRAINT ck_positions_reserved_yes_le_yes CHECK(reserved_yes <= yes_qty),
        CONSTRAINT ck_positions_reserved_no_le_no CHECK(reserved_no <= no_qty),
        CONSTRAINT pk_positions PRIMARY KEY (account_id, market_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER NOT NULL
            CONSTRAINT fk_orders_account REFERENCES accounts(id),
        market_id INTEGER NOT NULL
            CONSTRAINT fk_orders_market REFERENCES markets(id),
        client_order_id TEXT NOT NULL,
        outcome TEXT NOT NULL
            CONSTRAINT ck_orders_outcome CHECK(outcome IN ('YES','NO')),
        action TEXT NOT NULL
            CONSTRAINT ck_orders_action CHECK(action IN ('BUY','SELL')),
        price_mu INTEGER NOT NULL
            CONSTRAINT ck_orders_price
            CHECK(price_mu BETWEEN 10 AND 990 AND price_mu % 10 = 0),
        qty INTEGER NOT NULL
            CONSTRAINT ck_orders_qty CHECK(qty BETWEEN 1 AND 10000),
        remaining INTEGER NOT NULL
            CONSTRAINT ck_orders_remaining CHECK(remaining >= 0 AND remaining <= qty),
        reserved_mu INTEGER NOT NULL DEFAULT 0
            CONSTRAINT ck_orders_reserved_nonnegative CHECK(reserved_mu >= 0),
        status TEXT NOT NULL
            CONSTRAINT ck_orders_status CHECK(status IN ('OPEN','FILLED','CANCELLED')),
        seq INTEGER NOT NULL,
        result_json TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        CONSTRAINT uq_orders_account_client_order_id UNIQUE(account_id, client_order_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        market_id INTEGER NOT NULL
            CONSTRAINT fk_trades_market REFERENCES markets(id),
        maker_order_id INTEGER NOT NULL
            CONSTRAINT fk_trades_maker_order REFERENCES orders(id),
        taker_order_id INTEGER NOT NULL
            CONSTRAINT fk_trades_taker_order REFERENCES orders(id),
        qty INTEGER NOT NULL CONSTRAINT ck_trades_qty CHECK(qty > 0),
        yes_price_mu INTEGER NOT NULL
            CONSTRAINT ck_trades_price
            CHECK(yes_price_mu BETWEEN 10 AND 990 AND yes_price_mu % 10 = 0),
        type TEXT NOT NULL
            CONSTRAINT ck_trades_type CHECK(type IN ('MINT','MERGE','TRANSFER')),
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_positions_market ON positions(market_id)",
    "CREATE INDEX IF NOT EXISTS idx_orders_book ON orders(market_id, status, seq)",
    "CREATE INDEX IF NOT EXISTS idx_orders_account ON orders(account_id, client_order_id)",
    "CREATE INDEX IF NOT EXISTS idx_trades_market ON trades(market_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_orders_account_status_id ON orders(account_id, status, id)",
    "CREATE INDEX IF NOT EXISTS idx_orders_account_market ON orders(account_id, market_id)",
    "CREATE INDEX IF NOT EXISTS idx_trades_maker_order_id ON trades(maker_order_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_trades_taker_order_id ON trades(taker_order_id, id)",
    f"CREATE INDEX IF NOT EXISTS idx_market_fills_time "
    f"ON {FILLS_TABLE}(market_id, created_at, id)",
    "CREATE INDEX IF NOT EXISTS idx_markets_status_resolved_at_id "
    "ON markets(status, resolved_at, id)",
    "CREATE INDEX IF NOT EXISTS idx_markets_status_id ON markets(status, id)",
    """
    CREATE TABLE IF NOT EXISTS notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER NOT NULL
            CONSTRAINT fk_notifications_account REFERENCES accounts(id),
        telegram_id INTEGER NOT NULL,
        market_id INTEGER NOT NULL
            CONSTRAINT fk_notifications_market REFERENCES markets(id),
        kind TEXT NOT NULL DEFAULT 'RESOLUTION'
            CONSTRAINT ck_notifications_kind CHECK(kind IN ('RESOLUTION')),
        payload_text TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'PENDING'
            CONSTRAINT ck_notifications_status CHECK(status IN ('PENDING','SENT','FAILED')),
        attempts INTEGER NOT NULL DEFAULT 0
            CONSTRAINT ck_notifications_attempts_nonnegative CHECK(attempts >= 0),
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        sent_at TEXT,
        CONSTRAINT uq_notifications_account_market_kind
            UNIQUE(account_id, market_id, kind)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_notifications_status_created "
    "ON notifications(status, created_at)",
    """
    CREATE TABLE IF NOT EXISTS suggestions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER NOT NULL
            CONSTRAINT fk_suggestions_account REFERENCES accounts(id),
        question TEXT NOT NULL
            CONSTRAINT ck_suggestions_question
            CHECK(length(trim(question)) > 0 AND length(question) <= 200),
        resolution_source_hint TEXT,
        resolve_at TEXT,
        status TEXT NOT NULL DEFAULT 'PENDING'
            CONSTRAINT ck_suggestions_status
            CHECK(status IN ('PENDING','APPROVED','REJECTED')),
        market_id INTEGER
            CONSTRAINT fk_suggestions_market REFERENCES markets(id),
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        decided_at TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_suggestions_status_created "
    "ON suggestions(status, created_at, id)",
    "CREATE INDEX IF NOT EXISTS idx_suggestions_account_status "
    "ON suggestions(account_id, status)",
    """
    CREATE TABLE IF NOT EXISTS daily_markets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        addis_day TEXT NOT NULL
            CONSTRAINT ck_daily_markets_addis_day CHECK(length(addis_day) = 10),
        market_id INTEGER NOT NULL
            CONSTRAINT fk_daily_markets_market REFERENCES markets(id),
        template_key TEXT NOT NULL
            CONSTRAINT ck_daily_markets_template_key
            CHECK(length(trim(template_key)) > 0),
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        CONSTRAINT uq_daily_markets_addis_day UNIQUE(addis_day),
        CONSTRAINT uq_daily_markets_market UNIQUE(market_id)
    )
    """,
)

DEMO_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS demo_deposits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER NOT NULL
            CONSTRAINT fk_demo_deposits_account REFERENCES accounts(id),
        ref TEXT NOT NULL CONSTRAINT uq_demo_deposits_ref UNIQUE,
        idempotency_key TEXT NOT NULL,
        amount_mu INTEGER NOT NULL
            CONSTRAINT ck_demo_deposits_amount CHECK(amount_mu >= 1 AND amount_mu <= 10000000),
        state TEXT NOT NULL
            CONSTRAINT ck_demo_deposits_state
            CHECK(state IN ('pending','confirmed','failed','expired')),
        confirm_after INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        CONSTRAINT uq_demo_deposits_account_idempotency
            UNIQUE(account_id, idempotency_key)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_demo_deposits_state ON demo_deposits(state)",
    "CREATE INDEX IF NOT EXISTS idx_demo_deposits_state_id ON demo_deposits(state, id)",
    """
    CREATE TRIGGER IF NOT EXISTS demo_deposits_terminal_immutable
    BEFORE UPDATE ON demo_deposits
    WHEN OLD.state IN ('confirmed','failed','expired')
    BEGIN
        SELECT RAISE(ABORT, 'demo deposit is in a terminal state');
    END
    """,
)

SEED_MARKER_STATEMENT = """
CREATE TABLE IF NOT EXISTS seed_markers (
    seed_key TEXT PRIMARY KEY,
    market_id INTEGER NOT NULL
        CONSTRAINT fk_seed_markers_market REFERENCES markets(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
)
"""


def init_core(conn: Any) -> None:
    for stmt in CORE_STATEMENTS:
        conn.execute(stmt)
    conn.execute(
        "INSERT INTO schema_version(version) VALUES (?) ON CONFLICT(version) DO NOTHING",
        (SCHEMA_VERSION,),
    )


def init_markets(conn: Any) -> None:
    cols = {row[1] for row in conn.execute("PRAGMA table_info(accounts)").fetchall()}
    if "is_bot" not in cols:
        conn.execute("ALTER TABLE accounts ADD COLUMN is_bot INTEGER NOT NULL DEFAULT 0")
    for stmt in MARKET_STATEMENTS:
        conn.execute(stmt)
    market_cols = {row[1] for row in conn.execute("PRAGMA table_info(markets)").fetchall()}
    if "resolve_at" not in market_cols:
        conn.execute("ALTER TABLE markets ADD COLUMN resolve_at TEXT")
    if "category" not in market_cols:
        conn.execute("ALTER TABLE markets ADD COLUMN category TEXT")


def init_demo(conn: Any) -> None:
    for stmt in DEMO_STATEMENTS:
        conn.execute(stmt)


def init_seed(conn: Any) -> None:
    conn.execute(SEED_MARKER_STATEMENT)
