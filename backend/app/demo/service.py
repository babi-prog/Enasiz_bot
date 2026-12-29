"""Demo deposit state machine. Every state change and ledger credit share ONE transaction."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from typing import Any

from ..db import run_tx
from ..ledger import post_entry
from .gateway import MockGateway

log = logging.getLogger("enasiz.demo")

MIN_AMOUNT_MU = 1
MAX_AMOUNT_MU = 10_000_000
TERMINAL_STATES = frozenset({"confirmed", "failed", "expired"})
WEBHOOK_STATUSES = frozenset({"confirmed", "failed", "expired"})
LEDGER_KIND = "DEMO_DEPOSIT"


class DemoError(Exception):
    """Base error for the demo deposit module."""


class DemoNotFound(DemoError):
    """Referenced account or deposit does not exist."""


class DemoConflict(DemoError):
    """Idempotency key reused with a different amount."""


class DemoValidation(DemoError):
    """Invalid input."""


def now_ms() -> int:
    return int(time.time() * 1000)


def _require_int(value: object, name: str) -> int:
    if type(value) is not int:
        raise DemoValidation(f"{name} must be an integer")
    return value


def _row_to_dict(row) -> dict[str, object]:
    return {
        "id": row["id"],
        "account_id": row["account_id"],
        "ref": row["ref"],
        "idempotency_key": row["idempotency_key"],
        "amount_mu": row["amount_mu"],
        "state": row["state"],
        "confirm_after": row["confirm_after"],
        "expires_at": row["expires_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _get_row(conn, ref: str):
    return conn.execute("SELECT * FROM demo_deposits WHERE ref = ?", (ref,)).fetchone()


def create_deposit(
    db_path: str,
    account_id: int,
    amount_mu: int,
    idempotency_key: str,
    gateway: MockGateway,
    at_ms: int | None = None,
) -> tuple[dict[str, object], bool]:
    """Create a pending demo deposit. Returns (deposit, created_new)."""
    account_id = _require_int(account_id, "account_id")
    amount_mu = _require_int(amount_mu, "amount_mu")
    if amount_mu < MIN_AMOUNT_MU or amount_mu > MAX_AMOUNT_MU:
        raise DemoValidation("amount_mu must be in 1..10000000")
    if not isinstance(idempotency_key, str) or not idempotency_key or len(idempotency_key) > 128:
        raise DemoValidation("idempotency_key must be a non-empty string up to 128 chars")
    ts = now_ms() if at_ms is None else at_ms

    def _do(conn):
        existing = conn.execute(
            "SELECT * FROM demo_deposits WHERE account_id = ? AND idempotency_key = ?",
            (account_id, idempotency_key),
        ).fetchone()
        if existing is not None:
            if existing["amount_mu"] != amount_mu:
                raise DemoConflict("idempotency_key reused with a different amount_mu")
            return _row_to_dict(existing), False
        account = conn.execute(
            "SELECT id FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if account is None:
            raise DemoNotFound("account not found")
        ref = "dep_" + secrets.token_hex(12)
        conn.execute(
            "INSERT INTO demo_deposits(account_id, ref, idempotency_key, amount_mu, state, "
            "confirm_after, expires_at, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?)",
            (
                account_id,
                ref,
                idempotency_key,
                amount_mu,
                gateway.confirm_after(ts),
                gateway.expires_at(ts),
                ts,
                ts,
            ),
        )
        return _row_to_dict(_get_row(conn, ref)), True

    return run_tx(_do, db_path=db_path)


def get_deposit(db_path: str, ref: str) -> dict[str, object] | None:
    def _do(conn):
        row = _get_row(conn, ref)
        return _row_to_dict(row) if row is not None else None

    return run_tx(_do, db_path=db_path, immediate=False)


def handle_webhook(
    db_path: str,
    ref: str,
    status: str,
    at_ms: int | None = None,
) -> dict[str, object]:
    """Apply a gateway webhook. Terminal states never change and never move money twice."""
    if status not in WEBHOOK_STATUSES:
        raise DemoValidation("invalid status")
    if not isinstance(ref, str) or not ref:
        raise DemoValidation("ref must be a non-empty string")
    ts = now_ms() if at_ms is None else at_ms

    def _do(conn):
        row = _get_row(conn, ref)
        if row is None:
            raise DemoNotFound("deposit not found")
        current = row["state"]
        if current in TERMINAL_STATES:
            return _row_to_dict(row)
        new_state: str
        if status == "confirmed":
            if ts > row["expires_at"]:
                new_state = "expired"
            else:
                post_entry(
                    conn,
                    row["account_id"],
                    row["amount_mu"],
                    LEDGER_KIND,
                    f"demo:{ref}",
                )
                new_state = "confirmed"
        else:
            new_state = status
        conn.execute(
            "UPDATE demo_deposits SET state = ?, updated_at = ? WHERE id = ? AND state = 'pending'",
            (new_state, ts, row["id"]),
        )
        return _row_to_dict(_get_row(conn, ref))

    # Replay-safe: terminal states never change and the ledger ref is unique.
    return run_tx(_do, db_path=db_path, retry_safe=True)


def process_due(db_path: str, at_ms: int | None = None) -> int | None:
    """Apply simulated gateway callbacks / expiries for pending rows.

    Returns the next epoch-ms timestamp at which a pending row needs attention,
    or None when nothing is pending.
    """
    ts = now_ms() if at_ms is None else at_ms

    def _do(conn):
        rows = conn.execute(
            "SELECT * FROM demo_deposits WHERE state = 'pending' ORDER BY id"
        ).fetchall()
        for row in rows:
            if ts > row["expires_at"]:
                conn.execute(
                    "UPDATE demo_deposits SET state = 'expired', updated_at = ? WHERE id = ?",
                    (ts, row["id"]),
                )
            elif ts >= row["confirm_after"]:
                post_entry(
                    conn,
                    row["account_id"],
                    row["amount_mu"],
                    LEDGER_KIND,
                    f"demo:{row['ref']}",
                )
                conn.execute(
                    "UPDATE demo_deposits SET state = 'confirmed', updated_at = ? WHERE id = ?",
                    (ts, row["id"]),
                )
        pending = conn.execute(
            "SELECT confirm_after, expires_at FROM demo_deposits WHERE state = 'pending'"
        ).fetchall()
        next_ms: int | None = None
        for row in pending:
            wake = min(row["confirm_after"], row["expires_at"])
            if wake <= ts:
                wake = ts + 1
            if next_ms is None or wake < next_ms:
                next_ms = wake
        return next_ms

    return run_tx(_do, db_path=db_path)


async def scheduler_loop(
    db_path: str, stop: asyncio.Event, leader_guard: Any | None = None
) -> None:
    """Background mock-gateway loop: confirm at confirm_after, expire at expires_at."""
    while not stop.is_set():
        timeout = 0.25
        try:
            is_leader = (
                True
                if leader_guard is None
                else await asyncio.to_thread(leader_guard.ensure_leader)
            )
            if is_leader:
                next_ms = await asyncio.to_thread(process_due, db_path)
                if next_ms is not None:
                    remaining = (next_ms - now_ms()) / 1000.0
                    timeout = max(0.005, min(remaining, 0.25))
        except Exception:  # keep the loop alive; next tick retries
            log.exception("demo scheduler tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=timeout)
        except TimeoutError:
            pass
