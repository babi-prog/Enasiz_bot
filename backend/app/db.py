"""SQLite access: one connection per operation, WAL, FULL sync (default), BEGIN IMMEDIATE.

Money writes always run through ``run_tx`` which wraps the whole transaction in a
retry loop (at most 3 retries on SQLITE_BUSY) and rolls back completely on any error.
``SQLITE_SYNCHRONOUS`` can be set to ``NORMAL`` for comparison experiments only.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import TypeVar

from .config import get_settings, parse_synchronous

T = TypeVar("T")

_busy_lock = threading.Lock()
_busy_retries = 0
_busy_failures = 0
_TX_TIMING_KEYS = ("open_ms", "exec_ms", "commit_ms", "total_ms")
_tx_timings: dict[str, dict[str, float]] = {
    name: {"count": 0.0, "sum_ms": 0.0, "max_ms": 0.0} for name in _TX_TIMING_KEYS
}

MAX_BUSY_RETRIES = 3


def record_busy_retry() -> None:
    global _busy_retries
    with _busy_lock:
        _busy_retries += 1


def record_busy_failure() -> None:
    global _busy_failures
    with _busy_lock:
        _busy_failures += 1


def _record_tx_timings(
    open_ms: float, exec_ms: float, commit_ms: float, total_ms: float
) -> None:
    values = (open_ms, exec_ms, commit_ms, total_ms)
    with _busy_lock:
        for name, value in zip(_TX_TIMING_KEYS, values, strict=True):
            metric = _tx_timings[name]
            metric["count"] += 1
            metric["sum_ms"] += value
            if value > metric["max_ms"]:
                metric["max_ms"] = value


def _timing_public(metric: dict[str, float]) -> dict[str, float | int]:
    count = int(metric["count"])
    total = float(metric["sum_ms"])
    return {
        "count": count,
        "sum_ms": round(total, 3),
        "avg_ms": round(total / count, 3) if count else 0.0,
        "max_ms": round(float(metric["max_ms"]), 3),
    }


def metrics_snapshot() -> dict[str, object]:
    with _busy_lock:
        timings = {name: _timing_public(metric) for name, metric in _tx_timings.items()}
        busy_retries = _busy_retries
        busy_failures = _busy_failures
    return {
        "busy_retries": busy_retries,
        "busy_failures": busy_failures,
        "synchronous": parse_synchronous(os.environ.get("SQLITE_SYNCHRONOUS")),
        "tx_open_ms": timings["open_ms"],
        "tx_exec_ms": timings["exec_ms"],
        "tx_commit_ms": timings["commit_ms"],
        "tx_total_ms": timings["total_ms"],
    }


def reset_metrics() -> None:
    global _busy_retries, _busy_failures
    with _busy_lock:
        _busy_retries = 0
        _busy_failures = 0
        for metric in _tx_timings.values():
            metric["count"] = 0.0
            metric["sum_ms"] = 0.0
            metric["max_ms"] = 0.0


def resolve_db_path(db_path: str | None = None) -> str:
    return db_path if db_path else get_settings().db_path


def is_busy_error(exc: BaseException) -> bool:
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def _apply_pragmas(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    mode = parse_synchronous(os.environ.get("SQLITE_SYNCHRONOUS"))
    # mode is validated against the fixed allow-list FULL/NORMAL.
    conn.execute(f"PRAGMA synchronous={mode}")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")


def connect(db_path: str | None = None) -> sqlite3.Connection:
    """Open one connection with autocommit (isolation_level=None) and pragmas applied."""
    path = resolve_db_path(db_path)
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        _apply_pragmas(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _rollback_quietly(conn: sqlite3.Connection | None) -> None:
    if conn is None:
        return
    try:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
    except sqlite3.Error:
        pass


def run_tx(
    fn: Callable[[sqlite3.Connection], T],
    db_path: str | None = None,
    immediate: bool = True,
) -> T:
    """Run ``fn(conn)`` inside one transaction, retrying the WHOLE thing on SQLITE_BUSY."""
    path = resolve_db_path(db_path)
    retries = 0
    while True:
        conn: sqlite3.Connection | None = None
        try:
            t0 = time.perf_counter()
            conn = connect(path)
            conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            t1 = time.perf_counter()
            result = fn(conn)
            t2 = time.perf_counter()
            commit_ms = 0.0
            if conn.in_transaction:
                t_commit = time.perf_counter()
                conn.execute("COMMIT")
                commit_ms = (time.perf_counter() - t_commit) * 1000.0
            t3 = time.perf_counter()
            _record_tx_timings(
                open_ms=(t1 - t0) * 1000.0,
                exec_ms=(t2 - t1) * 1000.0,
                commit_ms=commit_ms,
                total_ms=(t3 - t0) * 1000.0,
            )
            return result
        except sqlite3.OperationalError as exc:
            _rollback_quietly(conn)
            if is_busy_error(exc):
                if retries < MAX_BUSY_RETRIES:
                    retries += 1
                    record_busy_retry()
                    continue
                record_busy_failure()
            raise
        except BaseException:
            _rollback_quietly(conn)
            raise
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass


async def arun_tx(
    fn: Callable[[sqlite3.Connection], T],
    db_path: str | None = None,
    immediate: bool = True,
) -> T:
    """Run a transaction off the event loop."""
    return await asyncio.to_thread(run_tx, fn, db_path, immediate)


SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        telegram_id INTEGER UNIQUE NOT NULL,
        balance_mu INTEGER NOT NULL CHECK(balance_mu >= 0),
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ledger_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER NOT NULL REFERENCES accounts(id),
        delta_mu INTEGER NOT NULL CHECK(delta_mu != 0),
        kind TEXT NOT NULL CHECK(kind IN
            ('GRANT','DEMO_DEPOSIT','ORDER_RESERVE','ORDER_RELEASE','SETTLEMENT','DRIP')),
        ref TEXT UNIQUE NOT NULL,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_ledger_account ON ledger_entries(account_id)",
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


def init_schema(db_path: str | None = None) -> None:
    def _do(conn: sqlite3.Connection) -> None:
        for stmt in SCHEMA_STATEMENTS:
            conn.execute(stmt)

    run_tx(_do, db_path=db_path)
