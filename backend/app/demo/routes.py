"""HTTP routes for the isolated demo deposit module. Every response carries demo/label."""

from __future__ import annotations

import asyncio
import hmac
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..auth import current_account_id, require_same_account
from ..config import Settings
from . import service
from .gateway import MockGateway


class DepositRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: StrictInt
    amount_mu: StrictInt
    idempotency_key: StrictStr = Field(min_length=1, max_length=128)


class WebhookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref: StrictStr = Field(min_length=1, max_length=128)
    status: Literal["confirmed", "failed", "expired"]


def _with_banner(payload: dict[str, object]) -> dict[str, object]:
    return {**payload, "demo": True, "label": "DEMO"}


def register_demo_routes(app: FastAPI) -> None:
    router = APIRouter(prefix="/api/demo", tags=["demo"])

    @router.post("/deposit")
    async def demo_deposit(
        body: DepositRequest,
        request: Request,
        caller_id: int = Depends(current_account_id),
    ) -> JSONResponse:
        account_id = require_same_account(caller_id, body.account_id)
        cfg: Settings = request.app.state.settings
        gateway: MockGateway = request.app.state.gateway
        try:
            record, _created = await asyncio.to_thread(
                service.create_deposit,
                cfg.db_path,
                account_id,
                body.amount_mu,
                body.idempotency_key,
                gateway,
            )
        except service.DemoValidation as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except service.DemoConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except service.DemoNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return JSONResponse(status_code=200, content=_with_banner(record))

    @router.post("/webhook")
    async def demo_webhook(
        body: WebhookRequest,
        request: Request,
        x_demo_webhook_secret: str | None = Header(default=None),
    ) -> JSONResponse:
        cfg: Settings = request.app.state.settings
        expected = cfg.demo_webhook_secret.encode("utf-8")
        provided = (x_demo_webhook_secret or "").encode("utf-8")
        if not expected:
            raise HTTPException(status_code=503, detail="webhook is not configured")
        if not hmac.compare_digest(expected, provided):
            raise HTTPException(status_code=403, detail="invalid webhook secret")
        try:
            record = await asyncio.to_thread(
                service.handle_webhook, cfg.db_path, body.ref, body.status
            )
        except service.DemoValidation as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except service.DemoNotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return JSONResponse(status_code=200, content=_with_banner(record))

    app.include_router(router)

    @app.exception_handler(StarletteHTTPException)
    async def _demo_http_handler(request: Request, exc: StarletteHTTPException):
        if not request.url.path.startswith("/api/demo"):
            return await http_exception_handler(request, exc)
        content = {"detail": exc.detail, "demo": True, "label": "DEMO"}
        return JSONResponse(
            status_code=exc.status_code,
            content=jsonable_encoder(content),
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(RequestValidationError)
    async def _demo_validation_handler(request: Request, exc: RequestValidationError):
        if not request.url.path.startswith("/api/demo"):
            return await request_validation_exception_handler(request, exc)
        errors = jsonable_encoder(exc.errors())
        return JSONResponse(
            status_code=422,
            content={"detail": errors, "demo": True, "label": "DEMO"},
        )
