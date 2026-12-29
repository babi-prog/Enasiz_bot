"""Read-only user dashboard routes (GET only, JWT-scoped, never the matcher queue)."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from . import stats
from .auth import current_account_id, require_same_account
from .errors import ApiError


def _to_http(exc: ApiError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


def register_dashboard_routes(app: FastAPI) -> None:
    router = APIRouter(prefix="/api", tags=["dashboard"])

    @router.get("/me/dashboard")
    async def me_dashboard(
        request: Request,
        account_id: int | None = Query(default=None),
        caller_id: int = Depends(current_account_id),
    ) -> JSONResponse:
        aid = require_same_account(caller_id, account_id)
        try:
            payload = await asyncio.to_thread(
                stats.dashboard_for_account,
                request.app.state.settings.db_path,
                aid,
            )
        except ApiError as exc:
            raise _to_http(exc) from exc
        return JSONResponse(status_code=200, content=payload)

    @router.get("/me/history")
    async def me_history(
        request: Request,
        account_id: int | None = Query(default=None),
        cursor: str | None = Query(default=None),
        limit: int = Query(default=stats.DEFAULT_LIMIT),
        caller_id: int = Depends(current_account_id),
    ) -> JSONResponse:
        aid = require_same_account(caller_id, account_id)
        try:
            payload = await asyncio.to_thread(
                stats.history_for_account,
                request.app.state.settings.db_path,
                aid,
                cursor,
                limit,
            )
        except ApiError as exc:
            raise _to_http(exc) from exc
        return JSONResponse(status_code=200, content=payload)

    @router.get("/me/ledger")
    async def me_ledger(
        request: Request,
        account_id: int | None = Query(default=None),
        cursor: str | None = Query(default=None),
        limit: int = Query(default=stats.DEFAULT_LIMIT),
        caller_id: int = Depends(current_account_id),
    ) -> JSONResponse:
        aid = require_same_account(caller_id, account_id)
        try:
            payload = await asyncio.to_thread(
                stats.ledger_for_account,
                request.app.state.settings.db_path,
                aid,
                cursor,
                limit,
            )
        except ApiError as exc:
            raise _to_http(exc) from exc
        return JSONResponse(status_code=200, content=payload)

    app.include_router(router)
