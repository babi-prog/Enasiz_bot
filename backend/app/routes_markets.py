"""HTTP routes for markets, orders, admin actions and JWT-scoped user portfolio routes."""

from __future__ import annotations

import asyncio
import hmac
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr

from . import history, markets, seed, suggestions
from .auth import current_account_id, require_same_account
from .errors import ApiError, QueueFullError


class MarketCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: StrictStr
    resolution_source: StrictStr
    fallback_source: StrictStr
    resolve_at: StrictStr | None = None
    category: StrictStr | None = None


class ResolveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resolution: Literal["YES", "NO", "VOID"]


class OrderCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: StrictInt
    client_order_id: StrictStr = Field(min_length=1, max_length=128)
    outcome: Literal["YES", "NO"]
    action: Literal["BUY", "SELL"]
    price_mu: StrictInt
    qty: StrictInt


class CancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: StrictInt


class SuggestionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: StrictStr
    resolution_source_hint: StrictStr | None = None
    resolve_at: StrictStr | None = None


class SuggestionApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: StrictStr | None = None
    resolution_source: StrictStr | None = None
    fallback_source: StrictStr | None = None
    resolve_at: StrictStr | None = None
    category: StrictStr | None = None


def _require_admin(request: Request, provided: str | None) -> None:
    cfg = request.app.state.settings
    expected = cfg.admin_key.encode("utf-8")
    if not expected:
        raise HTTPException(status_code=503, detail="admin is not configured")
    if not provided or not hmac.compare_digest(expected, provided.encode("utf-8")):
        raise HTTPException(status_code=403, detail="invalid admin key")


def _to_http(exc: Exception) -> HTTPException:
    if isinstance(exc, ApiError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail)
    if isinstance(exc, QueueFullError):
        return HTTPException(status_code=503, detail="order queue is full")
    raise exc


def register_market_routes(app: FastAPI) -> None:
    router = APIRouter(prefix="/api")

    @router.post("/admin/seed")
    async def admin_seed_demo_markets(
        request: Request,
        x_admin_key: str | None = Header(default=None),
    ) -> JSONResponse:
        _require_admin(request, x_admin_key)
        cfg = request.app.state.settings
        result = await asyncio.to_thread(seed.seed_demo_markets, cfg.db_path)
        matcher = request.app.state.matcher
        if matcher is not None:
            requoted: set[int] = set()
            for market in [*result["markets"], *result["slate_markets"]]:
                market_id = int(market["id"])
                if market["status"] == "OPEN" and market_id not in requoted:
                    requoted.add(market_id)
                    matcher.schedule_requote(market_id)
        return JSONResponse(status_code=200, content=result)

    @router.post("/admin/markets")
    async def admin_create_market(
        body: MarketCreateRequest,
        request: Request,
        x_admin_key: str | None = Header(default=None),
    ) -> JSONResponse:
        _require_admin(request, x_admin_key)
        cfg = request.app.state.settings
        try:
            market = await asyncio.to_thread(
                markets.create_market,
                cfg.db_path,
                body.question,
                body.resolution_source,
                body.fallback_source,
                body.resolve_at,
                body.category,
            )
        except ApiError as exc:
            raise _to_http(exc) from exc
        request.app.state.matcher.schedule_requote(int(market["id"]))
        return JSONResponse(status_code=200, content=market)

    @router.post("/admin/markets/{market_id}/resolve")
    async def admin_resolve_market(
        market_id: int,
        body: ResolveRequest,
        request: Request,
        x_admin_key: str | None = Header(default=None),
    ) -> JSONResponse:
        _require_admin(request, x_admin_key)
        try:
            result = await request.app.state.matcher.submit(
                "RESOLVE", market_id=market_id, resolution=body.resolution
            )
        except (ApiError, QueueFullError) as exc:
            raise _to_http(exc) from exc
        return JSONResponse(status_code=200, content=result)

    @router.post("/suggestions")
    async def create_suggestion(
        body: SuggestionCreateRequest,
        request: Request,
        caller_id: int = Depends(current_account_id),
    ) -> JSONResponse:
        cfg = request.app.state.settings
        try:
            result = await asyncio.to_thread(
                suggestions.create_suggestion,
                cfg.db_path,
                caller_id,
                body.question,
                body.resolution_source_hint,
                body.resolve_at,
            )
        except ApiError as exc:
            raise _to_http(exc) from exc
        return JSONResponse(status_code=200, content=result)

    @router.get("/admin/suggestions")
    async def admin_list_suggestions(
        request: Request,
        x_admin_key: str | None = Header(default=None),
    ) -> JSONResponse:
        _require_admin(request, x_admin_key)
        cfg = request.app.state.settings
        result = await asyncio.to_thread(suggestions.list_pending_suggestions, cfg.db_path)
        return JSONResponse(status_code=200, content=result)

    @router.post("/admin/suggestions/{suggestion_id}/approve")
    async def admin_approve_suggestion(
        suggestion_id: int,
        body: SuggestionApproveRequest,
        request: Request,
        x_admin_key: str | None = Header(default=None),
    ) -> JSONResponse:
        _require_admin(request, x_admin_key)
        cfg = request.app.state.settings
        overrides: dict[str, object] = {
            "question": body.question,
            "resolution_source": body.resolution_source,
            "fallback_source": body.fallback_source,
        }
        if "resolve_at" in body.model_fields_set:
            overrides["resolve_at"] = body.resolve_at
        if "category" in body.model_fields_set:
            overrides["category"] = body.category
        try:
            result = await asyncio.to_thread(
                suggestions.approve_suggestion,
                cfg.db_path,
                suggestion_id,
                **overrides,
            )
        except ApiError as exc:
            raise _to_http(exc) from exc
        request.app.state.matcher.schedule_requote(int(result["market"]["id"]))
        return JSONResponse(status_code=200, content=result)

    @router.post("/admin/suggestions/{suggestion_id}/reject")
    async def admin_reject_suggestion(
        suggestion_id: int,
        request: Request,
        x_admin_key: str | None = Header(default=None),
    ) -> JSONResponse:
        _require_admin(request, x_admin_key)
        cfg = request.app.state.settings
        try:
            result = await asyncio.to_thread(
                suggestions.reject_suggestion, cfg.db_path, suggestion_id
            )
        except ApiError as exc:
            raise _to_http(exc) from exc
        return JSONResponse(status_code=200, content=result)

    @router.get("/markets")
    async def list_markets(
        request: Request,
        bucket: str | None = Query(default=None),
    ) -> JSONResponse:
        cfg = request.app.state.settings
        try:
            result = await asyncio.to_thread(markets.list_markets, cfg.db_path, bucket)
        except ApiError as exc:
            raise _to_http(exc) from exc
        return JSONResponse(status_code=200, content=result)

    @router.get("/markets/{market_id}/history")
    async def get_market_history(
        market_id: int,
        request: Request,
        range_name: str = Query(default="1d", alias="range"),
    ) -> JSONResponse:
        cfg = request.app.state.settings
        try:
            result = await asyncio.to_thread(
                history.get_market_history, cfg.db_path, market_id, range_name
            )
        except ApiError as exc:
            raise _to_http(exc) from exc
        return JSONResponse(
            status_code=200,
            content=result,
            headers={"Cache-Control": "public, max-age=5"},
        )

    @router.get("/markets/{market_id}")
    async def get_market(market_id: int, request: Request) -> JSONResponse:
        cfg = request.app.state.settings
        try:
            market = await asyncio.to_thread(markets.get_market, cfg.db_path, market_id)
        except ApiError as exc:
            raise _to_http(exc) from exc
        return JSONResponse(status_code=200, content=market)

    @router.get("/markets/{market_id}/book")
    async def get_book(market_id: int, request: Request) -> JSONResponse:
        cfg = request.app.state.settings
        try:
            book = await asyncio.to_thread(markets.get_book, cfg.db_path, market_id)
        except ApiError as exc:
            raise _to_http(exc) from exc
        return JSONResponse(status_code=200, content=book)

    @router.post("/markets/{market_id}/orders")
    async def place_order(
        market_id: int,
        body: OrderCreateRequest,
        request: Request,
        caller_id: int = Depends(current_account_id),
    ) -> JSONResponse:
        account_id = require_same_account(caller_id, body.account_id)
        try:
            result = await request.app.state.matcher.submit(
                "PLACE",
                account_id=account_id,
                market_id=market_id,
                client_order_id=body.client_order_id,
                outcome=body.outcome,
                action=body.action,
                price_mu=body.price_mu,
                qty=body.qty,
            )
        except (ApiError, QueueFullError) as exc:
            raise _to_http(exc) from exc
        return JSONResponse(status_code=200, content=result)

    @router.post("/markets/{market_id}/orders/{order_id}/cancel")
    async def cancel_order(
        market_id: int,
        order_id: int,
        body: CancelRequest,
        request: Request,
        caller_id: int = Depends(current_account_id),
    ) -> JSONResponse:
        account_id = require_same_account(caller_id, body.account_id)
        try:
            result = await request.app.state.matcher.submit(
                "CANCEL",
                account_id=account_id,
                order_id=order_id,
                market_id=market_id,
            )
        except (ApiError, QueueFullError) as exc:
            raise _to_http(exc) from exc
        return JSONResponse(status_code=200, content=result)

    @router.get("/me/portfolio")
    async def me_portfolio(
        request: Request,
        account_id: int | None = Query(default=None),
        caller_id: int = Depends(current_account_id),
    ) -> JSONResponse:
        aid = require_same_account(caller_id, account_id)
        try:
            portfolio = await asyncio.to_thread(
                markets.get_portfolio, request.app.state.settings.db_path, aid
            )
        except ApiError as exc:
            raise _to_http(exc) from exc
        return JSONResponse(status_code=200, content=portfolio)

    @router.get("/me/positions")
    async def me_positions(
        request: Request,
        account_id: int | None = Query(default=None),
        caller_id: int = Depends(current_account_id),
    ) -> JSONResponse:
        aid = require_same_account(caller_id, account_id)
        try:
            portfolio = await asyncio.to_thread(
                markets.get_portfolio, request.app.state.settings.db_path, aid
            )
        except ApiError as exc:
            raise _to_http(exc) from exc
        return JSONResponse(
            status_code=200,
            content={"account_id": aid, "positions": portfolio["positions"]},
        )

    @router.get("/me/balance")
    async def me_balance(
        request: Request,
        account_id: int | None = Query(default=None),
        caller_id: int = Depends(current_account_id),
    ) -> JSONResponse:
        aid = require_same_account(caller_id, account_id)
        try:
            portfolio = await asyncio.to_thread(
                markets.get_portfolio, request.app.state.settings.db_path, aid
            )
        except ApiError as exc:
            raise _to_http(exc) from exc
        return JSONResponse(
            status_code=200,
            content={"account_id": aid, "balance_mu": portfolio["balance_mu"]},
        )

    app.include_router(router)
