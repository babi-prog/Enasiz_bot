"""Resolution notification outbox and Telegram sender.

Resolution transactions only insert PENDING rows. A single background loop drains
them after commit under the process leader guard. Plain text only (no parse_mode).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

import httpx

from .db import DbConnection, run_read, run_tx, utc_now_text

log = logging.getLogger("enasiz.notifications")

POLL_INTERVAL_S = 10.0
BATCH_SIZE = 20
MAX_ATTEMPTS = 3
TELEGRAM_API_BASE = "https://api.telegram.org"
TELEGRAM_TIMEOUT_S = 5.0
KIND_RESOLUTION = "RESOLUTION"
# Disclosed system bot account; any other system bot is expected to have is_bot=1.
SYSTEM_TELEGRAM_IDS = frozenset({10_000_000_001})


def format_points(payout_mu: int) -> str:
    """Format integer mu as points with at most 2 decimals, trailing zeros trimmed."""
    if payout_mu <= 0:
        return "0"
    cents = (int(payout_mu) + 5) // 10
    whole, frac = divmod(cents, 100)
    if frac == 0:
        return str(whole)
    if frac % 10 == 0:
        return f"{whole}.{frac // 10}"
    return f"{whole}.{frac:02d}"


def build_resolution_text(question: str, resolution: str, payout_mu: int) -> str:
    points = format_points(payout_mu)
    return f'enasiz: "{question}" resolved {resolution}. Your payout: {points} points.'


def enqueue_resolution_notification(
    conn: DbConnection,
    *,
    account_id: int,
    telegram_id: int,
    market_id: int,
    question: str,
    resolution: str,
    payout_mu: int,
) -> None:
    """Insert one PENDING row inside the caller's resolution transaction (idempotent)."""
    payload = build_resolution_text(question, resolution, payout_mu)
    conn.execute(
        "INSERT INTO notifications(account_id, telegram_id, market_id, kind, payload_text) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(account_id, market_id, kind) DO NOTHING",
        (account_id, telegram_id, market_id, KIND_RESOLUTION, payload),
    )


def send_telegram(bot_token: str, chat_id: int, text: str) -> int:
    """POST sendMessage as plain text; return the HTTP status code."""
    url = f"{TELEGRAM_API_BASE}/bot{bot_token}/sendMessage"
    response = httpx.post(
        url,
        json={"chat_id": chat_id, "text": text},
        timeout=TELEGRAM_TIMEOUT_S,
    )
    return int(response.status_code)


def drain_once(
    db_path: str | None,
    bot_token: str,
    *,
    send: Callable[[str, int, str], int] | None = None,
) -> int:
    """Send one batch of PENDING rows; never raises on Telegram/network errors."""
    poster = send_telegram if send is None else send

    def _fetch(conn: DbConnection) -> list[Any]:
        return conn.execute(
            "SELECT id, telegram_id, payload_text, attempts FROM notifications "
            "WHERE status = 'PENDING' ORDER BY created_at, id LIMIT ?",
            (BATCH_SIZE,),
        ).fetchall()

    rows = run_read(_fetch, db_path=db_path)
    processed = 0
    for row in rows:
        attempts = int(row["attempts"]) + 1
        error_class = ""
        try:
            code: int | None = poster(
                bot_token, int(row["telegram_id"]), str(row["payload_text"])
            )
        except Exception as exc:
            code = None
            error_class = type(exc).__name__
        if code is not None and 200 <= code < 300:
            status = "SENT"
            sent_at: str | None = utc_now_text()
        elif code == 403:
            status = "FAILED"
            sent_at = None
        elif attempts >= MAX_ATTEMPTS:
            status = "FAILED"
            sent_at = None
        else:
            status = "PENDING"
            sent_at = None
        if status != "SENT":
            detail = error_class or f"status={status} code={code}"
            _log_send_failure(int(row["id"]), attempts, detail)

        def _update(
            conn: DbConnection,
            *,
            nid: int = int(row["id"]),
            st: str = status,
            at: int = attempts,
            sa: str | None = sent_at,
        ) -> None:
            conn.execute(
                "UPDATE notifications SET status = ?, attempts = ?, sent_at = ? WHERE id = ?",
                (st, at, sa, nid),
            )

        run_tx(_update, db_path=db_path)
        processed += 1
    return processed


def _log_send_failure(notification_id: int, attempts: int, detail: str) -> None:
    log.warning(
        "notification %s send attempt %s failed: %s",
        notification_id,
        attempts,
        detail,
    )


async def sender_loop(
    db_path: str | None,
    bot_token: str,
    stop: asyncio.Event,
    leader_guard: Any | None = None,
) -> None:
    """Poll PENDING notifications every 10s while this process is the leader."""
    while not stop.is_set():
        try:
            is_leader = (
                True
                if leader_guard is None
                else await asyncio.to_thread(leader_guard.ensure_leader)
            )
            if is_leader:
                await asyncio.to_thread(drain_once, db_path, bot_token)
        except Exception:  # keep the loop alive; next tick retries
            log.exception("notification sender tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=POLL_INTERVAL_S)
        except TimeoutError:
            pass
