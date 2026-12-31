"""Telegram bot commands via webhook (read-only replies).

The webhook endpoint authenticates Telegram with the secret header, handles one
private-chat message command, and sends one plain-text reply (the /start button
is the only markup). Startup registers the webhook and command list under the
process leader guard when the required environment values are present.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
from typing import Any

import httpx
from fastapi import APIRouter, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from . import markets
from .config import Settings
from .db import DbConnection, run_read
from .notifications import format_points

log = logging.getLogger("enasiz.telegram_bot")

TELEGRAM_API_BASE = "https://api.telegram.org"
TELEGRAM_TIMEOUT_S = 5.0
WEBHOOK_PATH = "/api/telegram/webhook"
MAX_MARKETS = 5
DEFAULT_YES_PRICE_MU = 500

BOT_COMMANDS: tuple[tuple[str, str], ...] = (
    ("start", "Open enasiz"),
    ("markets", "See open markets"),
    ("balance", "Your points balance"),
    ("help", "How enasiz works"),
)

TEXT_START = (
    "Welcome to enasiz!\n\n"
    "enasiz is a place to forecast real questions with free points. "
    "Every new account gets 1,000 free points. "
    "Points are not money and have no cash value.\n\n"
    "Tap Open enasiz to start."
)
TEXT_NO_MARKETS = "No open markets right now."
TEXT_BALANCE_NOT_FOUND = "Open enasiz once to create your account."
TEXT_FALLBACK = "Send /help to see what I can do."
TEXT_HELP = (
    "How enasiz works:\n"
    "1. Pick a question and make a forecast.\n"
    "2. Choose YES or NO.\n"
    "3. A right forecast earns points. A wrong one earns nothing.\n"
    "4. Each market resolves from its listed source.\n\n"
    "Commands:\n"
    "/start - welcome and open enasiz\n"
    "/markets - up to 5 open markets with YES percent\n"
    "/balance - your points balance\n"
    "/help - this help"
)


def _api_url(bot_token: str, method: str) -> str:
    return f"{TELEGRAM_API_BASE}/bot{bot_token}/{method}"


def _post_telegram(bot_token: str, method: str, payload: dict[str, Any]) -> int:
    response = httpx.post(
        _api_url(bot_token, method),
        json=payload,
        timeout=TELEGRAM_TIMEOUT_S,
    )
    status = int(response.status_code)
    if status < 200 or status >= 300:
        log.warning("telegram %s failed: status=%s", method, status)
    return status


def set_commands(bot_token: str) -> int:
    payload = {
        "commands": [
            {"command": command, "description": description}
            for command, description in BOT_COMMANDS
        ]
    }
    return _post_telegram(bot_token, "setMyCommands", payload)


def register_webhook(bot_token: str, webhook_secret: str, public_base_url: str) -> int:
    payload = {
        "url": public_base_url.rstrip("/") + WEBHOOK_PATH,
        "secret_token": webhook_secret,
        "allowed_updates": ["message"],
    }
    return _post_telegram(bot_token, "setWebhook", payload)


def register_startup(bot_token: str, webhook_secret: str, public_base_url: str) -> bool:
    """Register webhook and commands; any failure is logged and never fatal.

    Returns True only when setWebhook succeeded (2xx), so callers can retry
    registration instead of silently leaving the bot without a webhook.
    """
    if not (bot_token and webhook_secret and public_base_url):
        log.info(
            "telegram registration skipped: bot_token=%s secret=%s base_url=%s",
            bool(bot_token),
            bool(webhook_secret),
            bool(public_base_url),
        )
        return False
    ok = False
    try:
        status = register_webhook(bot_token, webhook_secret, public_base_url)
        ok = 200 <= status < 300
        log.info("telegram setWebhook status=%s", status)
    except Exception as exc:
        log.warning("telegram setWebhook failed: %s", type(exc).__name__)
    try:
        status = set_commands(bot_token)
        log.info("telegram setMyCommands status=%s", status)
    except Exception as exc:
        log.warning("telegram setMyCommands failed: %s", type(exc).__name__)
    return ok


async def registration_loop(
    bot_token: str,
    webhook_secret: str,
    public_base_url: str,
    stop_event: asyncio.Event,
    leader_guard: Any,
    retry_interval_s: float = 30.0,
) -> None:
    """Retry webhook registration until it succeeds under leadership.

    During a redeploy overlap the old instance may still hold the leader
    lock when the new one starts; a one-shot registration would be skipped
    and never retried, leaving the bot silent. This loop keeps trying.
    """
    while not stop_event.is_set():
        try:
            if await asyncio.to_thread(leader_guard.ensure_leader):
                if await asyncio.to_thread(
                    register_startup, bot_token, webhook_secret, public_base_url
                ):
                    return
            else:
                log.info("telegram registration waiting for leadership")
        except Exception as exc:
            log.warning("telegram registration loop error: %s", type(exc).__name__)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=retry_interval_s)
            return
        except TimeoutError:
            continue


def send_message(
    bot_token: str,
    chat_id: int,
    text: str,
    reply_markup: dict[str, Any] | None = None,
) -> int:
    payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    response = httpx.post(
        _api_url(bot_token, "sendMessage"),
        json=payload,
        timeout=TELEGRAM_TIMEOUT_S,
    )
    return int(response.status_code)


def _current_yes_price_mu(conn: DbConnection, market_id: int) -> int:
    last = markets.last_trade_yes_price(conn, market_id)
    if last is not None:
        return last
    rows = conn.execute(
        "SELECT action, outcome, price_mu FROM orders "
        "WHERE market_id = ? AND status = 'OPEN'",
        (market_id,),
    ).fetchall()
    bids: list[int] = []
    asks: list[int] = []
    for row in rows:
        yes_price = markets.effective_yes_price(row["outcome"], int(row["price_mu"]))
        if markets.book_side(row["action"], row["outcome"]) == "BID":
            bids.append(yes_price)
        else:
            asks.append(yes_price)
    if bids and asks:
        return (max(bids) + min(asks)) // 2
    if bids:
        return max(bids)
    if asks:
        return min(asks)
    return DEFAULT_YES_PRICE_MU


def _percent(price_mu: int) -> int:
    pct = (int(price_mu) + 5) // 10
    return max(0, min(100, pct))


def _markets_text(db_path: str) -> str:
    def _do(conn: DbConnection) -> str:
        rows = conn.execute(
            "SELECT id, question FROM markets WHERE status = 'OPEN' ORDER BY id LIMIT ?",
            (MAX_MARKETS,),
        ).fetchall()
        if not rows:
            return TEXT_NO_MARKETS
        lines: list[str] = []
        for row in rows:
            price = _current_yes_price_mu(conn, int(row["id"]))
            lines.append(f"{row['question']} - YES {_percent(price)}%")
        return "\n".join(lines)

    return run_read(_do, db_path=db_path)


def _balance_text(db_path: str, telegram_id: int) -> str:
    def _do(conn: DbConnection) -> int | None:
        row = conn.execute(
            "SELECT balance_mu FROM accounts WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()
        return None if row is None else int(row["balance_mu"])

    balance_mu = run_read(_do, db_path=db_path)
    if balance_mu is None:
        return TEXT_BALANCE_NOT_FOUND
    return f"Your balance: {format_points(balance_mu)} points."


def parse_command(text: str) -> str:
    stripped = text.strip()
    if not stripped or not stripped.startswith("/"):
        return ""
    head = stripped.split(maxsplit=1)[0]
    return head[1:].split("@", 1)[0].lower()


def build_reply(
    cfg: Settings, text: str, telegram_id: int
) -> tuple[str, dict[str, Any] | None]:
    command = parse_command(text)
    if command == "start":
        markup: dict[str, Any] | None = None
        if cfg.public_base_url:
            markup = {
                "inline_keyboard": [
                    [{"text": "Open enasiz", "web_app": {"url": cfg.public_base_url}}]
                ]
            }
        return TEXT_START, markup
    if command == "markets":
        return _markets_text(cfg.db_path), None
    if command == "balance":
        return _balance_text(cfg.db_path, telegram_id), None
    if command == "help":
        return TEXT_HELP, None
    return TEXT_FALLBACK, None


def _authorized(cfg: Settings, provided: str | None) -> bool:
    expected = cfg.telegram_webhook_secret
    if not expected or not isinstance(provided, str):
        return False
    return hmac.compare_digest(expected.encode("utf-8"), provided.encode("utf-8"))


async def _handle_update(cfg: Settings, update: object) -> None:
    if not isinstance(update, dict):
        return
    message = update.get("message")
    if not isinstance(message, dict):
        return
    chat = message.get("chat")
    if not isinstance(chat, dict) or chat.get("type") != "private":
        return
    text = message.get("text")
    if not isinstance(text, str):
        return
    chat_id = chat.get("id")
    if not isinstance(chat_id, int) or isinstance(chat_id, bool):
        return
    sender = message.get("from")
    telegram_id = sender.get("id") if isinstance(sender, dict) else chat_id
    if not isinstance(telegram_id, int) or isinstance(telegram_id, bool):
        telegram_id = chat_id
    reply_text, markup = await asyncio.to_thread(build_reply, cfg, text, telegram_id)
    if not cfg.bot_token:
        return
    try:
        await asyncio.to_thread(send_message, cfg.bot_token, chat_id, reply_text, markup)
    except Exception as exc:
        log.warning("telegram reply failed: %s", type(exc).__name__)


def register_telegram_routes(app: FastAPI) -> None:
    router = APIRouter(prefix="/api")

    @router.post("/telegram/webhook")
    async def telegram_webhook(
        request: Request,
        x_telegram_bot_api_secret_token: str | None = Header(default=None),
    ) -> JSONResponse:
        cfg: Settings = request.app.state.settings
        if not _authorized(cfg, x_telegram_bot_api_secret_token):
            raise HTTPException(status_code=403, detail="forbidden")
        try:
            update = await request.json()
        except Exception:
            update = None
        try:
            await _handle_update(cfg, update)
        except Exception as exc:
            log.warning("telegram update failed: %s", type(exc).__name__)
        return JSONResponse(status_code=200, content={"ok": True})

    app.include_router(router)
