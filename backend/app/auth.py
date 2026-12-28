"""Telegram initData validation + HS256 JWT stub.

NOTE: never trust initDataUnsafe from the Telegram WebApp client. Always validate the
signed initData string server-side as done here.

Validation algorithm:
  secret = HMAC_SHA256(key="WebAppData", msg=BOT_TOKEN)
  data_check_string = all received fields except "hash", URL-decoded, sorted by key,
                      joined as "key=value" with "\\n"
  check hex HMAC_SHA256(secret, data_check_string) against "hash" with compare_digest
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl

import jwt
from fastapi import APIRouter, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictStr

from .config import Settings
from .db import run_tx
from .ledger import create_account_tx

TOKEN_TTL_SECONDS = 15 * 60
INIT_DATA_MAX_AGE_SECONDS = 24 * 60 * 60
INIT_DATA_MAX_FUTURE_SECONDS = 60


class AuthError(Exception):
    """Invalid initData or JWT."""


@dataclass(frozen=True)
class InitDataResult:
    telegram_id: int
    auth_date: int
    user: dict[str, object]


def validate_init_data(
    init_data: str, bot_token: str, now_s: int | None = None
) -> InitDataResult:
    if not isinstance(init_data, str) or not init_data:
        raise AuthError("invalid initData")
    if not bot_token:
        raise AuthError("auth is not configured")

    fields: dict[str, str] = {}
    for key, value in parse_qsl(init_data, keep_blank_values=True):
        if key in fields:
            raise AuthError("invalid initData: duplicate field")
        fields[key] = value

    if "hash" not in fields:
        raise AuthError("invalid initData: missing hash")
    provided_hash = fields.pop("hash")
    data_check_string = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    computed = hmac.new(
        secret, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not provided_hash or not hmac.compare_digest(computed, provided_hash):
        raise AuthError("invalid initData signature")

    if "auth_date" not in fields:
        raise AuthError("invalid initData: missing auth_date")
    try:
        auth_date = int(fields["auth_date"])
    except ValueError as exc:
        raise AuthError("invalid initData: bad auth_date") from exc
    now = int(time.time()) if now_s is None else now_s
    if now - auth_date > INIT_DATA_MAX_AGE_SECONDS:
        raise AuthError("initData is too old")
    if auth_date - now > INIT_DATA_MAX_FUTURE_SECONDS:
        raise AuthError("initData auth_date is in the future")

    user_raw = fields.get("user")
    if user_raw is None:
        raise AuthError("invalid initData: missing user")
    try:
        user = json.loads(user_raw)
    except json.JSONDecodeError as exc:
        raise AuthError("invalid initData: bad user JSON") from exc
    if not isinstance(user, dict) or type(user.get("id")) is not int:
        raise AuthError("invalid initData: bad user id")
    return InitDataResult(telegram_id=int(user["id"]), auth_date=auth_date, user=user)


def issue_token(
    account_id: int,
    settings: Settings,
    ttl_seconds: int = TOKEN_TTL_SECONDS,
    now: datetime | None = None,
) -> str:
    if not settings.jwt_secret:
        raise AuthError("auth is not configured")
    issued = now or datetime.now(UTC)
    payload = {
        "sub": str(account_id),
        "iat": int(issued.timestamp()),
        "exp": int((issued + timedelta(seconds=ttl_seconds)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_token(token: str, settings: Settings) -> int:
    if not settings.jwt_secret:
        raise AuthError("auth is not configured")
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            options={"require": ["exp", "iat", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise AuthError("invalid or expired token") from exc
    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.isdigit():
        raise AuthError("invalid token subject")
    return int(sub)


def _account_from_header(request: Request, authorization: str | None) -> int:
    cfg: Settings = request.app.state.settings
    if not cfg.jwt_secret:
        raise HTTPException(status_code=503, detail="auth is not configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    token = authorization[len("Bearer ") :].strip()
    if not token:
        raise HTTPException(status_code=401, detail="missing bearer token")
    try:
        return decode_token(token, cfg)
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


async def current_account_id(
    request: Request, authorization: str | None = Header(default=None)
) -> int:
    """FastAPI dependency: derive identity from the JWT subject only."""
    return _account_from_header(request, authorization)


def require_same_account(token_account_id: int, body_account_id: int | None) -> int:
    """Reject a mismatched body account_id with 403; identity always comes from JWT."""
    if body_account_id is not None and body_account_id != token_account_id:
        raise HTTPException(status_code=403, detail="account_id does not match token")
    return token_account_id


class TelegramAuthRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    init_data: StrictStr = Field(min_length=1, max_length=8192)


def register_auth_routes(app: FastAPI) -> None:
    router = APIRouter(prefix="/api/auth", tags=["auth"])

    @router.post("/telegram")
    async def auth_telegram(body: TelegramAuthRequest, request: Request):
        cfg: Settings = request.app.state.settings
        if not cfg.bot_token or not cfg.jwt_secret:
            raise HTTPException(status_code=503, detail="auth is not configured")
        try:
            result = validate_init_data(body.init_data, cfg.bot_token)
        except AuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        account = await asyncio.to_thread(create_account_tx, result.telegram_id, cfg.db_path)
        token = issue_token(account.id, cfg)
        return {
            "token": token,
            "token_type": "bearer",
            "expires_in": TOKEN_TTL_SECONDS,
            "account_id": account.id,
        }

    @router.post("/renew")
    async def auth_renew(request: Request, authorization: str | None = Header(default=None)):
        cfg: Settings = request.app.state.settings
        if not cfg.jwt_secret:
            raise HTTPException(status_code=503, detail="auth is not configured")
        account_id = _account_from_header(request, authorization)

        def _exists(conn) -> bool:
            return (
                conn.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone()
                is not None
            )

        if not await asyncio.to_thread(run_tx, _exists, cfg.db_path, False):
            raise HTTPException(status_code=401, detail="account not found")
        token = issue_token(account_id, cfg)
        return {
            "token": token,
            "token_type": "bearer",
            "expires_in": TOKEN_TTL_SECONDS,
            "account_id": account_id,
        }

    app.include_router(router)
