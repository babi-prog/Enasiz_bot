"""SQLite access: WAL, FULL sync (default), BEGIN IMMEDIATE.

Most operations use a fresh connection via ``run_tx``. The single matcher worker uses
one thread-safe long-lived ``WriterConnection`` (reopened if broken, closed on shutdown).
Money writes always run inside a transaction that rolls back completely on any error;
SQLITE_BUSY retries the whole transaction (at most 3 retries). ``SQLITE_SYNCHRONOUS``
can be set to ``NORMAL`` for comparison experiments only.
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
_TX_TIMING_KEYS = ("open_ms", "begin_ms", "exec_ms", "commit_ms", "close_ms", "total_ms")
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
    open_ms: float,
    begin_ms: float,
    exec_ms: float,
    commit_ms: float,
    close_ms: float,
    total_ms: float,
) -> None:
    values = (open_ms, begin_ms, exec_ms, commit_ms, close_ms, total_ms)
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
        "tx_begin_ms": timings["begin_ms"],
        "tx_exec_ms": timings["exec_ms"],
        "tx_commit_ms": timings["commit_ms"],
        "tx_close_ms": timings["close_ms"],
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


def connect(db_path: str | None = None, *, check_same_thread: bool = True) -> sqlite3.Connection:
    """Open one connection with autocommit (isolation_level=None) and pragmas applied."""
    path = resolve_db_path(db_path)
    conn = sqlite3.connect(
        path, timeout=5.0, isolation_level=None, check_same_thread=check_same_thread
    )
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
    """Run ``fn(conn)`` inside one transaction on a fresh connection (closed in all paths).

    Retries the WHOLE thing on SQLITE_BUSY. Timings cover open (connect + pragmas),
    begin (BEGIN), exec (fn), commit (COMMIT), close (handle close) and their total.
    """
    path = resolve_db_path(db_path)
    retries = 0
    while True:
        conn: sqlite3.Connection | None = None
        try:
            t0 = time.perf_counter()
            conn = connect(path)
            t_open = time.perf_counter()
            conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            t_begin = time.perf_counter()
            result = fn(conn)
            t_exec = time.perf_counter()
            commit_ms = 0.0
            if conn.in_transaction:
                t_commit = time.perf_counter()
                conn.execute("COMMIT")
                commit_ms = (time.perf_counter() - t_commit) * 1000.0
            t_close_start = time.perf_counter()
            try:
                conn.close()
            except sqlite3.Error:
                pass
            t_close_end = time.perf_counter()
            conn = None
            _record_tx_timings(
                open_ms=(t_open - t0) * 1000.0,
                begin_ms=(t_begin - t_open) * 1000.0,
                exec_ms=(t_exec - t_begin) * 1000.0,
                commit_ms=commit_ms,
                close_ms=(t_close_end - t_close_start) * 1000.0,
                total_ms=(t_close_end - t0) * 1000.0,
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


def _is_broken_sqlite_error(exc: BaseException) -> bool:
    if isinstance(exc, sqlite3.ProgrammingError):
        return True
    if isinstance(exc, sqlite3.OperationalError) and not is_busy_error(exc):
        msg = str(exc).lower()
        return any(
            token in msg
            for token in (
                "disk i/o",
                "malformed",
                "not a database",
                "readonly database",
                "unable to open",
                "closed",
                "corrupt",
            )
        )
    return False


class WriterConnection:
    """One long-lived writer connection, safe to call from multiple threads.

    - A lock serializes transactions; the sqlite connection uses check_same_thread=False.
    - Any error rolls the transaction back before propagating.
    - If the connection is closed or broken it is discarded and reopened once.
    - close() rolls back, closes and marks the object closed; run_tx then raises.
    """

    def __init__(self, db_path: str, *, name: str = "writer") -> None:
        self.db_path = db_path
        self.name = name
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._closed = False
        self.opens = 0
        self.closes = 0
        self.reopens = 0
        self.last_close_ms = 0.0

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def connection(self) -> sqlite3.Connection | None:
        return self._conn

    def stats(self) -> dict[str, object]:
        return {
            "name": self.name,
            "connected": int(self._conn is not None and not self._closed),
            "closed": self._closed,
            "opens": self.opens,
            "closes": self.closes,
            "reopens": self.reopens,
            "last_close_ms": round(self.last_close_ms, 3),
        }

    def _discard_locked(self) -> None:
        conn = self._conn
        self._conn = None
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
            self.closes += 1

    def _ensure_locked(self) -> tuple[sqlite3.Connection, float]:
        if self._closed:
            raise RuntimeError(f"{self.name} writer connection is closed")
        if self._conn is None:
            t0 = time.perf_counter()
            conn = connect(self.db_path, check_same_thread=False)
            open_ms = (time.perf_counter() - t0) * 1000.0
            self._conn = conn
            self.opens += 1
            if self.opens > 1:
                self.reopens += 1
            return conn, open_ms
        return self._conn, 0.0

    def run_tx(
        self, fn: Callable[[sqlite3.Connection], T], immediate: bool = True
    ) -> T:
        with self._lock:
            retries = 0
            broken_retries = 0
            while True:
                conn: sqlite3.Connection | None = None
                try:
                    conn, open_ms = self._ensure_locked()
                    t_begin = time.perf_counter()
                    conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
                    t_begin_done = time.perf_counter()
                    result = fn(conn)
                    t_exec_done = time.perf_counter()
                    commit_ms = 0.0
                    if conn.in_transaction:
                        t_commit = time.perf_counter()
                        conn.execute("COMMIT")
                        commit_ms = (time.perf_counter() - t_commit) * 1000.0
                    t_end = time.perf_counter()
                    _record_tx_timings(
                        open_ms=open_ms,
                        begin_ms=(t_begin_done - t_begin) * 1000.0,
                        exec_ms=(t_exec_done - t_begin_done) * 1000.0,
                        commit_ms=commit_ms,
                        close_ms=0.0,
                        total_ms=(t_end - t_begin) * 1000.0 + open_ms,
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
                    if _is_broken_sqlite_error(exc):
                        self._discard_locked()
                        if broken_retries < 1:
                            broken_retries += 1
                            continue
                    raise
                except BaseException as exc:
                    _rollback_quietly(conn)
                    if isinstance(exc, sqlite3.Error) and _is_broken_sqlite_error(exc):
                        self._discard_locked()
                        if broken_retries < 1:
                            broken_retries += 1
                            continue
                    raise

    def close(self) -> None:
        with self._lock:
            self._closed = True
            conn = self._conn
            self._conn = None
            if conn is not None:
                _rollback_quietly(conn)
                t0 = time.perf_counter()
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
                self.last_close_ms = (time.perf_counter() - t0) * 1000.0
                self.closes += 1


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
