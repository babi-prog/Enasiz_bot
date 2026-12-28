"""Schema for the isolated demo deposit add-on. Demo money only; no real gateway."""

from __future__ import annotations

import sqlite3

from ..db import run_tx

DEMO_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS demo_deposits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER NOT NULL REFERENCES accounts(id),
        ref TEXT UNIQUE NOT NULL,
        idempotency_key TEXT NOT NULL,
        amount_mu INTEGER NOT NULL CHECK(amount_mu >= 1 AND amount_mu <= 10000000),
        state TEXT NOT NULL CHECK(state IN ('pending','confirmed','failed','expired')),
        confirm_after INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        UNIQUE(account_id, idempotency_key)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_demo_deposits_state ON demo_deposits(state)",
    """
    CREATE TRIGGER IF NOT EXISTS demo_deposits_terminal_immutable
    BEFORE UPDATE ON demo_deposits
    WHEN OLD.state IN ('confirmed','failed','expired')
    BEGIN
        SELECT RAISE(ABORT, 'demo deposit is in a terminal state');
    END
    """,
)


def init_demo_schema(db_path: str | None = None) -> None:
    def _do(conn: sqlite3.Connection) -> None:
        for stmt in DEMO_SCHEMA_STATEMENTS:
            conn.execute(stmt)

    run_tx(_do, db_path=db_path)
