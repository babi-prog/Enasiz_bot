"""Database access for SQLite and Postgres.

Mode is chosen only by the environment: a non-empty ``DATABASE_URL`` selects
Postgres; otherwise SQLite uses ``DB_PATH`` (WAL, ``SQLITE_SYNCHRONOUS``,
``BEGIN IMMEDIATE``).  Business SQL always uses ``?`` placeholders; the
Postgres connection wrapper converts them to ``%s`` and escapes literal ``%``.
Schema DDL lives in ``schema_sqlite`` and ``schema_postgres`` only.

Postgres rules:
- Every write transaction is READ COMMITTED and its first statement is
  ``SELECT pg_advisory_xact_lock(<constant>)``.
- Read transactions are REPEATABLE READ READ ONLY and never take that lock.
- At most 3 connections are kept per process: 1 writer + 2 readers.
- Broken connections are discarded and reopened; waiting for a free connection
  times out with an API 503.
- Retryable failures retry the whole transaction at most once only when the
  caller declares the transaction replay-safe (unique ref / idempotency key).
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

import psycopg

from . import schema_postgres, schema_sqlite
from .config import get_settings, parse_synchronous
from .errors import ApiError

T = TypeVar("T")
DbConnection = Any
DbRow = Any

_log = logging.getLogger("enasiz.db")

_busy_lock = threading.Lock()
_busy_retries = 0
_busy_failures = 0
_TX_TIMING_KEYS = ("open_ms", "begin_ms", "exec_ms", "commit_ms", "close_ms", "total_ms")
_tx_timings: dict[str, dict[str, float]] = {
    name: {"count": 0.0, "sum_ms": 0.0, "max_ms": 0.0} for name in _TX_TIMING_KEYS
}

MAX_BUSY_RETRIES = 3

# Fixed transaction-level advisory lock key. All write transactions take it first.
ADVISORY_LOCK_KEY = 0x454E4153495A
# Session-level leader key reserved for background worker coordination.
LEADER_LOCK_KEY = ADVISORY_LOCK_KEY + 1

PG_MAX_READERS = 2
PG_CONNECT_TIMEOUT_S = 5
PG_STATEMENT_TIMEOUT_MS = 5000
PG_LOCK_TIMEOUT_MS = 5000
PG_IDLE_IN_TX_TIMEOUT_MS = 10000
POOL_ACQUIRE_TIMEOUT_S = 5.0
HEALTH_CHECK_TIMEOUT_S = 1.0
STARTUP_RETRY_ATTEMPTS = 3
STARTUP_RETRY_DELAY_S = 0.25


class DatabaseUnavailable(ApiError):
    """Sanitized database failure surfaced as HTTP 503."""

    def __init__(self) -> None:
        super().__init__(503, "database unavailable")


class DatabaseStartupError(RuntimeError):
    """Sanitized startup failure; never contains connection details."""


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


def utc_now_text() -> str:
    """Portable UTC timestamp text, identical to SQLite ``datetime('now')`` output."""
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")


def resolve_db_path(db_path: str | None = None) -> str:
    return db_path if db_path else get_settings().db_path


def _database_url() -> str:
    """Read the Postgres connection string from the environment only."""
    return os.environ.get("DATABASE_URL", "")


def db_mode() -> str:
    return "postgres" if _database_url() != "" else "sqlite"


def _log_db_failure(operation: str, exc: BaseException) -> None:
    """Log only exception class and SQLSTATE (never connection details)."""
    sqlstate = getattr(exc, "sqlstate", None)
    _log.warning(
        "db %s failed: %s sqlstate=%s",
        operation,
        type(exc).__name__,
        sqlstate if sqlstate else "none",
    )


def _sqlstate(exc: BaseException) -> str | None:
    state = getattr(exc, "sqlstate", None)
    return str(state) if state else None


def _is_pg_connection_lost(exc: BaseException) -> bool:
    state = _sqlstate(exc)
    if state is not None:
        if state.startswith("08"):
            return True
        if state in ("57P01", "57P02", "57P03", "58030"):
            return True
    if isinstance(exc, psycopg.InterfaceError):
        return True
    if isinstance(exc, psycopg.OperationalError) and state is None:
        return True
    return False


def _is_pg_retryable_error(exc: BaseException) -> bool:
    state = _sqlstate(exc)
    if state in ("40P01", "40001"):
        return True
    return _is_pg_connection_lost(exc)


def _is_pg_unavailable_error(exc: BaseException) -> bool:
    if isinstance(exc, DatabaseUnavailable):
        return True
    state = _sqlstate(exc)
    return state in ("55P03", "57014", "53300")


def _is_raw_broken(raw: Any) -> bool:
    try:
        return bool(raw.closed or raw.broken)
    except Exception:
        return True


def convert_sql_placeholders(sql: str) -> str:
    """Convert ``?`` placeholders to ``%s`` and escape literal ``%`` for psycopg.

    Placeholders inside single-quoted strings, double-quoted identifiers,
    line/block comments and dollar-quoted strings are left untouched.
    """
    converted, _ = _convert_sql(sql)
    return converted


def _convert_sql(sql: str) -> tuple[str, bool]:
    out: list[str] = []
    i = 0
    n = len(sql)
    state = "normal"
    dollar_tag = ""
    has_placeholder = False

    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""

        if state == "normal":
            if ch == "'":
                out.append(ch)
                state = "single"
                i += 1
            elif ch == '"':
                out.append(ch)
                state = "double"
                i += 1
            elif ch == "-" and nxt == "-":
                out.append("--")
                state = "line_comment"
                i += 2
            elif ch == "/" and nxt == "*":
                out.append("/*")
                state = "block_comment"
                i += 2
            elif ch == "$":
                end = i + 1
                if end < n and sql[end] == "$":
                    end += 1
                else:
                    while end < n and (sql[end].isalnum() or sql[end] == "_"):
                        end += 1
                    if end < n and sql[end] == "$" and end > i + 1:
                        end += 1
                    else:
                        end = -1
                if end != -1:
                    dollar_tag = sql[i:end]
                    out.append(dollar_tag)
                    state = "dollar"
                    i = end
                else:
                    out.append(ch)
                    i += 1
            elif ch == "?":
                out.append("%s")
                has_placeholder = True
                i += 1
            elif ch == "%":
                out.append("%%")
                i += 1
            else:
                out.append(ch)
                i += 1
        elif state == "single":
            if ch == "'":
                if nxt == "'":
                    out.append("''")
                    i += 2
                else:
                    out.append(ch)
                    state = "normal"
                    i += 1
            elif ch == "%":
                out.append("%%")
                i += 1
            else:
                out.append(ch)
                i += 1
        elif state == "double":
            if ch == '"':
                if nxt == '"':
                    out.append('""')
                    i += 2
                else:
                    out.append(ch)
                    state = "normal"
                    i += 1
            elif ch == "%":
                out.append("%%")
                i += 1
            else:
                out.append(ch)
                i += 1
        elif state == "line_comment":
            if ch == "%":
                out.append("%%")
            else:
                out.append(ch)
            if ch == "\n":
                state = "normal"
            i += 1
        elif state == "block_comment":
            if ch == "*" and nxt == "/":
                out.append("*/")
                state = "normal"
                i += 2
            elif ch == "%":
                out.append("%%")
                i += 1
            else:
                out.append(ch)
                i += 1
        elif state == "dollar":
            if sql.startswith(dollar_tag, i):
                out.append(dollar_tag)
                i += len(dollar_tag)
                state = "normal"
            elif ch == "%":
                out.append("%%")
                i += 1
            else:
                out.append(ch)
                i += 1

    return "".join(out), has_placeholder


class _PgRow:
    __slots__ = ("_values", "_index")

    def __init__(self, values: tuple[Any, ...], names: list[str]) -> None:
        self._values = tuple(_normalize_pg_value(value) for value in values)
        self._index = {name: idx for idx, name in enumerate(names)}

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            return self._values[self._index[key]]
        return self._values[key]

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def keys(self) -> list[str]:
        return list(self._index)

    def __repr__(self) -> str:
        return f"_PgRow({self._values!r})"


def _normalize_pg_value(value: Any) -> Any:
    if isinstance(value, datetime):
        aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return aware.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")
    return value


class _PgCursor:
    def __init__(self, cur: Any) -> None:
        self._cur = cur
        self._names = [col.name for col in cur.description] if cur.description else []

    def _row(self, values: tuple[Any, ...] | None) -> Any:
        if values is None:
            return None
        return _PgRow(tuple(values), self._names)

    def fetchone(self) -> Any:
        return self._row(self._cur.fetchone())

    def fetchall(self) -> list[Any]:
        return [self._row(row) for row in self._cur.fetchall()]

    def fetchmany(self, size: int | None = None) -> list[Any]:
        rows = self._cur.fetchmany() if size is None else self._cur.fetchmany(size)
        return [self._row(row) for row in rows]

    def __iter__(self):
        for row in self._cur:
            yield self._row(row)

    @property
    def rowcount(self) -> int:
        return int(self._cur.rowcount)

    @property
    def description(self) -> Any:
        return self._cur.description

    def close(self) -> None:
        self._cur.close()

    def __enter__(self) -> _PgCursor:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class PgConnection:
    """Thin DB-API-like wrapper adding placeholder conversion and row access."""

    def __init__(self, raw: Any) -> None:
        self._raw = raw
        self._closed = False
        self._on_close: Callable[[PgConnection, Any], None] | None = None

    @property
    def raw(self) -> Any:
        return self._raw

    @property
    def closed(self) -> bool:
        return self._closed or bool(self._raw.closed)

    @property
    def broken(self) -> bool:
        return bool(self._raw.broken)

    @property
    def in_transaction(self) -> bool:
        if self.closed:
            return False
        try:
            from psycopg.pq import TransactionStatus

            return self._raw.info.transaction_status != TransactionStatus.IDLE
        except Exception:
            return False

    def execute(self, sql: str, params: Any = None) -> _PgCursor:
        if self.closed:
            raise psycopg.InterfaceError("connection is closed")
        converted, has_placeholder = _convert_sql(sql)
        cur = self._raw.cursor()
        try:
            if has_placeholder or params is not None:
                bound = tuple(params) if params is not None else ()
                cur.execute(converted, bound)
            else:
                cur.execute(sql)
        except BaseException:
            try:
                cur.close()
            except Exception:
                pass
            raise
        return _PgCursor(cur)

    def rollback_quietly(self) -> None:
        if self._raw.closed or self._raw.broken:
            return
        try:
            from psycopg.pq import TransactionStatus

            status = self._raw.info.transaction_status
            if status not in (TransactionStatus.INTRANS, TransactionStatus.INERROR):
                return
            cur = self._raw.cursor()
            try:
                cur.execute("ROLLBACK")
            finally:
                cur.close()
        except Exception:
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._on_close is not None:
            callback = self._on_close
            self._on_close = None
            callback(self, self._raw)
            return
        try:
            self._raw.close()
        except Exception:
            pass


def _open_raw_pg_connection(connect_timeout: float | None = None) -> Any:
    url = _database_url()
    timeout = PG_CONNECT_TIMEOUT_S if connect_timeout is None else connect_timeout
    try:
        raw = psycopg.connect(
            url,
            connect_timeout=timeout,
            prepare_threshold=None,
            autocommit=True,
        )
    except Exception as exc:
        _log_db_failure("connect", exc)
        raise DatabaseUnavailable() from None
    try:
        cur = raw.cursor()
        try:
            cur.execute(f"SET statement_timeout = '{PG_STATEMENT_TIMEOUT_MS}ms'")
            cur.execute(f"SET lock_timeout = '{PG_LOCK_TIMEOUT_MS}ms'")
            cur.execute(
                "SET idle_in_transaction_session_timeout = "
                f"'{PG_IDLE_IN_TX_TIMEOUT_MS}ms'"
            )
            cur.execute("SET TIME ZONE 'UTC'")
        finally:
            cur.close()
    except Exception as exc:
        _log_db_failure("configure", exc)
        try:
            raw.close()
        except Exception:
            pass
        raise DatabaseUnavailable() from None
    return raw


class _PgPool:
    """In-repo pool: exactly 1 writer connection and at most 2 reader connections."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._closed = False
        self._writer_lock = threading.Lock()
        self._writer_raw: Any | None = None
        self._writer_opens = 0
        self._writer_closes = 0
        self._writer_reopens = 0
        self._writer_last_close_ms = 0.0
        self._reader_cond = threading.Condition(self._lock)
        self._idle_readers: list[Any] = []
        self._reader_count = 0
        self._reader_opens = 0
        self._reader_closes = 0

    def stats(self) -> dict[str, object]:
        with self._lock:
            idle = len(self._idle_readers)
            reader_count = self._reader_count
            writer_open = int(self._writer_raw is not None)
            writer_opens = self._writer_opens
            writer_closes = self._writer_closes
            writer_reopens = self._writer_reopens
            last_close_ms = self._writer_last_close_ms
            reader_opens = self._reader_opens
            reader_closes = self._reader_closes
            closed = self._closed
        return {
            "closed": closed,
            "writer_connected": writer_open,
            "writer_opens": writer_opens,
            "writer_closes": writer_closes,
            "writer_reopens": writer_reopens,
            "writer_last_close_ms": round(last_close_ms, 3),
            "readers_open": reader_count,
            "readers_idle": idle,
            "readers_opens": reader_opens,
            "readers_closes": reader_closes,
            "total_open": writer_open + reader_count,
        }

    def acquire_writer(self) -> Any:
        if not self._writer_lock.acquire(timeout=POOL_ACQUIRE_TIMEOUT_S):
            raise DatabaseUnavailable()
        try:
            with self._lock:
                if self._closed:
                    raise DatabaseUnavailable()
            raw = self._writer_raw
            if raw is not None and _is_raw_broken(raw):
                self._discard_writer(raw)
                raw = None
            if raw is None:
                raw = _open_raw_pg_connection()
                with self._lock:
                    if self._closed:
                        try:
                            raw.close()
                        except Exception:
                            pass
                        raise DatabaseUnavailable()
                    self._writer_raw = raw
                    self._writer_opens += 1
                    if self._writer_opens > 1:
                        self._writer_reopens += 1
            return raw
        except BaseException:
            self._writer_lock.release()
            raise

    def _discard_writer(self, raw: Any) -> None:
        t0 = time.perf_counter()
        try:
            if not raw.closed:
                raw.close()
        except Exception:
            pass
        with self._lock:
            if self._writer_raw is raw:
                self._writer_raw = None
            self._writer_closes += 1
            self._writer_last_close_ms = (time.perf_counter() - t0) * 1000.0

    def release_writer(self, raw: Any, *, broken: bool) -> None:
        try:
            wrapper = PgConnection(raw)
            wrapper.rollback_quietly()
            if broken or _is_raw_broken(raw):
                self._discard_writer(raw)
        finally:
            self._writer_lock.release()

    def close_writer(self) -> None:
        if not self._writer_lock.acquire(timeout=POOL_ACQUIRE_TIMEOUT_S):
            return
        try:
            raw = self._writer_raw
            if raw is not None:
                self._discard_writer(raw)
        finally:
            self._writer_lock.release()

    def acquire_reader(
        self,
        timeout: float | None = None,
        connect_timeout: float | None = None,
    ) -> Any:
        timeout = POOL_ACQUIRE_TIMEOUT_S if timeout is None else timeout
        deadline = time.monotonic() + timeout
        with self._reader_cond:
            while True:
                if self._closed:
                    raise DatabaseUnavailable()
                while self._idle_readers:
                    raw = self._idle_readers.pop()
                    if _is_raw_broken(raw):
                        self._discard_idle_reader_locked(raw)
                        continue
                    return raw
                if self._reader_count < PG_MAX_READERS:
                    self._reader_count += 1
                    open_slot = True
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise DatabaseUnavailable()
                self._reader_cond.wait(timeout=remaining)
        if open_slot:
            try:
                raw = _open_raw_pg_connection(connect_timeout=connect_timeout)
            except BaseException:
                with self._reader_cond:
                    self._reader_count -= 1
                    self._reader_cond.notify()
                raise
            with self._reader_cond:
                if self._closed:
                    try:
                        raw.close()
                    except Exception:
                        pass
                    self._reader_count -= 1
                    self._reader_cond.notify()
                    raise DatabaseUnavailable()
                self._reader_opens += 1
            return raw
        raise DatabaseUnavailable()  # pragma: no cover

    def _discard_idle_reader_locked(self, raw: Any) -> None:
        try:
            if not raw.closed:
                raw.close()
        except Exception:
            pass
        self._reader_count -= 1
        self._reader_closes += 1

    def release_reader(self, raw: Any, *, broken: bool) -> None:
        wrapper = PgConnection(raw)
        if not broken:
            wrapper.rollback_quietly()
        broken = broken or _is_raw_broken(raw)
        with self._reader_cond:
            if broken or self._closed:
                try:
                    if not raw.closed:
                        raw.close()
                except Exception:
                    pass
                self._reader_count -= 1
                self._reader_closes += 1
            else:
                self._idle_readers.append(raw)
            self._reader_cond.notify()

    def close(self) -> None:
        with self._reader_cond:
            self._closed = True
            while self._idle_readers:
                raw = self._idle_readers.pop()
                try:
                    if not raw.closed:
                        raw.close()
                except Exception:
                    pass
                self._reader_count -= 1
                self._reader_closes += 1
            self._reader_cond.notify_all()
        if self._writer_lock.acquire(timeout=POOL_ACQUIRE_TIMEOUT_S):
            try:
                raw = self._writer_raw
                if raw is not None:
                    self._discard_writer(raw)
            finally:
                self._writer_lock.release()


_pool_lock = threading.Lock()
_pg_pool: _PgPool | None = None
_pg_pool_url: str | None = None


def _get_pg_pool() -> _PgPool:
    global _pg_pool, _pg_pool_url
    url = _database_url()
    with _pool_lock:
        if _pg_pool is None or _pg_pool_url != url:
            if _pg_pool is not None:
                _pg_pool.close()
            _pg_pool = _PgPool()
            _pg_pool_url = url
        return _pg_pool


def reset_pg_pool() -> None:
    global _pg_pool, _pg_pool_url
    with _pool_lock:
        if _pg_pool is not None:
            _pg_pool.close()
        _pg_pool = None
        _pg_pool_url = None


def close_pg_pool() -> None:
    reset_pg_pool()


def pool_stats() -> dict[str, object]:
    if db_mode() != "postgres":
        return {"mode": "sqlite"}
    return {"mode": "postgres", **_get_pg_pool().stats()}


def _sqlite_health_ok(db_path: str | None, timeout_s: float) -> bool:
    path = resolve_db_path(db_path)
    try:
        if not os.path.isfile(path):
            return False
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=max(timeout_s, 0.05))
        try:
            conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
            return True
        finally:
            conn.close()
    except Exception as exc:
        _log_db_failure("health", exc)
        return False


def _pg_health_ok(timeout_s: float) -> bool:
    try:
        pool = _get_pg_pool()
        raw = pool.acquire_reader(
            timeout=max(timeout_s, 0.05),
            connect_timeout=min(max(timeout_s, 0.05), float(PG_CONNECT_TIMEOUT_S)),
        )
    except DatabaseUnavailable:
        return False
    except Exception as exc:
        _log_db_failure("health", exc)
        return False
    wrapper = PgConnection(raw)
    broken = False
    try:
        wrapper.execute("SELECT 1").fetchone()
        return True
    except Exception as exc:
        broken = True
        _log_db_failure("health", exc)
        return False
    finally:
        pool.release_reader(raw, broken=broken or wrapper.broken)


def health_ok(
    db_path: str | None = None, timeout_s: float = HEALTH_CHECK_TIMEOUT_S
) -> bool:
    """Fast, read-only liveness check; never raises or returns connection details."""
    if db_mode() == "postgres":
        return _pg_health_ok(timeout_s)
    return _sqlite_health_ok(db_path, timeout_s)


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


def _connect_sqlite(
    db_path: str | None = None, *, check_same_thread: bool = True
) -> sqlite3.Connection:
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


def connect(db_path: str | None = None, *, check_same_thread: bool = True) -> DbConnection:
    """Open a connection with autocommit semantics and mode pragmas/settings."""
    if db_mode() == "postgres":
        pool = _get_pg_pool()
        raw = pool.acquire_reader()
        wrapper = PgConnection(raw)

        def _release(wrapper_obj: PgConnection, raw_obj: Any) -> None:
            broken = wrapper_obj.broken or bool(raw_obj.closed)
            pool.release_reader(raw_obj, broken=broken)

        wrapper._on_close = _release
        return wrapper
    return _connect_sqlite(db_path, check_same_thread=check_same_thread)


def _rollback_quietly(conn: Any) -> None:
    if conn is None:
        return
    if isinstance(conn, PgConnection):
        conn.rollback_quietly()
        return
    try:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
    except sqlite3.Error:
        pass


def run_tx(
    fn: Callable[[DbConnection], T],
    db_path: str | None = None,
    immediate: bool = True,
    *,
    retry_safe: bool = False,
) -> T:
    """Run ``fn(conn)`` inside one transaction on a pooled/fresh connection."""
    if db_mode() == "postgres":
        return _pg_run_tx(fn, immediate=immediate, retry_safe=retry_safe)
    return _sqlite_run_tx(fn, db_path=db_path, immediate=immediate)


def _sqlite_run_tx(
    fn: Callable[[sqlite3.Connection], T],
    *,
    db_path: str | None,
    immediate: bool,
) -> T:
    path = resolve_db_path(db_path)
    retries = 0
    while True:
        conn: sqlite3.Connection | None = None
        try:
            t0 = time.perf_counter()
            conn = _connect_sqlite(path)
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


def _pg_run_tx(
    fn: Callable[[DbConnection], T],
    *,
    immediate: bool,
    retry_safe: bool,
) -> T:
    pool = _get_pg_pool()
    # One retry is allowed for read-only transactions and replay-safe writes.
    # A stale pooled connection that fails before fn starts is also reopened once:
    # no transaction work has run yet, so this is not a replay.
    for attempt in range(2):
        raw: Any = None
        conn: PgConnection | None = None
        broken = False
        fn_started = False
        t0 = time.perf_counter()
        try:
            if immediate:
                raw = pool.acquire_writer()
            else:
                raw = pool.acquire_reader()
            t_open = time.perf_counter()
            conn = PgConnection(raw)
            if immediate:
                conn.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
                conn.execute("SELECT pg_advisory_xact_lock(?)", (ADVISORY_LOCK_KEY,))
            else:
                conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
            t_begin = time.perf_counter()
            fn_started = True
            result = fn(conn)
            t_exec = time.perf_counter()
            commit_ms = 0.0
            if immediate:
                t_commit = time.perf_counter()
                conn.execute("COMMIT")
                commit_ms = (time.perf_counter() - t_commit) * 1000.0
            else:
                t_rollback = time.perf_counter()
                conn.execute("ROLLBACK")
                commit_ms = (time.perf_counter() - t_rollback) * 1000.0
            t_end = time.perf_counter()
            broken = _is_raw_broken(raw)
            _record_tx_timings(
                open_ms=(t_open - t0) * 1000.0,
                begin_ms=(t_begin - t_open) * 1000.0,
                exec_ms=(t_exec - t_begin) * 1000.0,
                commit_ms=commit_ms,
                close_ms=0.0,
                total_ms=(t_end - t0) * 1000.0,
            )
            if immediate:
                pool.release_writer(raw, broken=broken)
            else:
                pool.release_reader(raw, broken=broken)
            raw = None
            return result
        except BaseException as exc:
            if conn is not None:
                conn.rollback_quietly()
            broken = _is_raw_broken(raw) if raw is not None else True
            if raw is not None:
                if immediate:
                    pool.release_writer(raw, broken=broken or _is_pg_connection_lost(exc))
                else:
                    pool.release_reader(raw, broken=broken or _is_pg_connection_lost(exc))
                raw = None
            retryable = _is_pg_retryable_error(exc)
            can_retry = attempt == 0 and (
                not immediate or retry_safe or not fn_started
            )
            if retryable and can_retry:
                _log_db_failure("tx_retry", exc)
                continue
            if retryable or _is_pg_unavailable_error(exc):
                _log_db_failure("tx", exc)
                raise DatabaseUnavailable() from None
            raise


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

    SQLite uses one real connection serialized by a local lock. Postgres writes
    share the pool's single writer connection (still one writer per process).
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
    def connection(self) -> DbConnection | None:
        if db_mode() == "postgres":
            return None
        return self._conn

    def stats(self) -> dict[str, object]:
        if db_mode() == "postgres":
            pool = _get_pg_pool()
            pool_snapshot = pool.stats()
            return {
                "name": self.name,
                "connected": int(
                    not self._closed and bool(pool_snapshot["writer_connected"])
                ),
                "closed": self._closed,
                "opens": int(pool_snapshot["writer_opens"]),
                "closes": int(pool_snapshot["writer_closes"]),
                "reopens": int(pool_snapshot["writer_reopens"]),
                "last_close_ms": float(pool_snapshot["writer_last_close_ms"]),
            }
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
            conn = _connect_sqlite(self.db_path, check_same_thread=False)
            open_ms = (time.perf_counter() - t0) * 1000.0
            self._conn = conn
            self.opens += 1
            if self.opens > 1:
                self.reopens += 1
            return conn, open_ms
        return self._conn, 0.0

    def run_tx(
        self,
        fn: Callable[[DbConnection], T],
        immediate: bool = True,
        *,
        retry_safe: bool = False,
    ) -> T:
        if db_mode() == "postgres":
            if self._closed:
                raise RuntimeError(f"{self.name} writer connection is closed")
            return _pg_run_tx(fn, immediate=immediate, retry_safe=retry_safe)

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
        if db_mode() == "postgres":
            if self._closed:
                return
            self._closed = True
            _get_pg_pool().close_writer()
            return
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
    fn: Callable[[DbConnection], T],
    db_path: str | None = None,
    immediate: bool = True,
    *,
    retry_safe: bool = False,
) -> T:
    """Run a transaction off the event loop."""
    return await asyncio.to_thread(
        run_tx, fn, db_path, immediate, retry_safe=retry_safe
    )


def _run_read_sqlite(fn: Callable[[Any], T], db_path: str | None = None) -> T:
    conn = sqlite3.connect(
        resolve_db_path(db_path), timeout=5.0, isolation_level=None
    )
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("BEGIN")
        try:
            return fn(conn)
        finally:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
    finally:
        conn.close()


def run_read(fn: Callable[[DbConnection], T], db_path: str | None = None) -> T:
    """Run one read-only transaction (SQLite query_only / PG RR READ ONLY)."""
    if db_mode() == "postgres":
        return _pg_run_tx(fn, immediate=False, retry_safe=False)
    return _run_read_sqlite(fn, db_path=db_path)


def _schema_module() -> Any:
    return schema_postgres if db_mode() == "postgres" else schema_sqlite


def _run_init_part(fn_name: str, db_path: str | None) -> None:
    mod = _schema_module()

    def _do(conn: DbConnection) -> None:
        getattr(mod, fn_name)(conn)

    if db_mode() != "postgres":
        _sqlite_run_tx(_do, db_path=db_path, immediate=True)
        return

    attempts = STARTUP_RETRY_ATTEMPTS
    for attempt in range(attempts):
        try:
            _pg_run_tx(_do, immediate=True, retry_safe=True)
            return
        except DatabaseUnavailable as exc:
            if attempt + 1 >= attempts:
                _log_db_failure("schema_init", exc)
                raise DatabaseStartupError("database initialization failed") from None
            _log_db_failure("schema_init_retry", exc)
            time.sleep(STARTUP_RETRY_DELAY_S * (attempt + 1))
        except Exception as exc:
            _log_db_failure("schema_init", exc)
            raise DatabaseStartupError("database initialization failed") from None


def init_schema(db_path: str | None = None) -> None:
    _run_init_part("init_core", db_path)


def init_markets_schema(db_path: str | None = None) -> None:
    _run_init_part("init_markets", db_path)


def init_demo_schema(db_path: str | None = None) -> None:
    _run_init_part("init_demo", db_path)


def ensure_seed_schema_tx(conn: DbConnection) -> None:
    """Create seed_markers inside the caller's transaction using dialect DDL."""
    _schema_module().init_seed(conn)


class LeaderGuard:
    """Session-level leader lock for background loops (demo scheduler, MM requote).

    In SQLite mode, the single process is always the leader.
    In Postgres mode, acquires a session advisory lock (``LEADER_LOCK_KEY``) on
    one dedicated autocommit connection and keeps it open while leader. Standby
    instances close the probe connection immediately so they hold zero extra
    connections until they acquire leadership.
    """

    def __init__(self, lock_key: int = LEADER_LOCK_KEY) -> None:
        self._lock_key = lock_key
        self._lock = threading.Lock()
        self._conn: Any | None = None
        self._url: str = ""
        self._held = False
        self._closed = False

    def _discard_locked(self) -> None:
        conn = self._conn
        self._conn = None
        self._held = False
        self._url = ""
        if conn is not None:
            try:
                if not conn.closed:
                    conn.close()
            except Exception:
                pass

    def ensure_leader(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            if db_mode() != "postgres":
                return True
            url = _database_url()
            if self._conn is not None and (self._url != url or _is_raw_broken(self._conn)):
                self._discard_locked()
            if self._conn is not None and self._held:
                try:
                    cur = self._conn.cursor()
                    try:
                        cur.execute("SELECT 1")
                    finally:
                        cur.close()
                    return True
                except Exception as exc:
                    _log_db_failure("leader_ping", exc)
                    self._discard_locked()
                    return False

            try:
                raw = _open_raw_pg_connection()
            except DatabaseUnavailable:
                return False
            try:
                if self._closed:
                    try:
                        raw.close()
                    except Exception:
                        pass
                    return False
                cur = raw.cursor()
                try:
                    cur.execute("SELECT pg_try_advisory_lock(%s)", (self._lock_key,))
                    row = cur.fetchone()
                finally:
                    cur.close()
                if row and bool(row[0]):
                    self._conn = raw
                    self._url = url
                    self._held = True
                    return True
                try:
                    raw.close()
                except Exception:
                    pass
                return False
            except Exception as exc:
                _log_db_failure("leader_acquire", exc)
                try:
                    raw.close()
                except Exception:
                    pass
                return False

    def close(self) -> None:
        with self._lock:
            self._closed = True
            conn = self._conn
            held = self._held
            self._conn = None
            self._held = False
            self._url = ""
        if conn is not None:
            if held and not _is_raw_broken(conn):
                try:
                    cur = conn.cursor()
                    try:
                        cur.execute("SELECT pg_advisory_unlock(%s)", (self._lock_key,))
                    finally:
                        cur.close()
                except Exception:
                    pass
            try:
                if not conn.closed:
                    conn.close()
            except Exception:
                pass
