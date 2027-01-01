"""FastAPI app factory. Run with exactly ONE uvicorn worker process."""

from __future__ import annotations

import asyncio
import contextlib
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from . import db
from .auth import register_auth_routes
from .config import Settings, load_settings
from .db import init_schema
from .markets import backfill_categories, backfill_resolve_at, init_markets_schema
from .matcher import Matcher
from .routes_dashboard import register_dashboard_routes
from .routes_markets import register_market_routes
from .telegram_bot import register_telegram_routes

DEFAULT_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "dist"


def create_app(
    settings: Settings | None = None,
    gateway=None,
    mm_enabled: bool = True,
    frontend_dist: str | Path | None = None,
) -> FastAPI:
    cfg = settings or load_settings()
    dist_dir = Path(frontend_dist) if frontend_dist is not None else DEFAULT_FRONTEND_DIST

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        leader_guard = db.LeaderGuard()
        app.state.leader_guard = leader_guard
        matcher: Matcher | None = None
        stop_event: asyncio.Event | None = None
        demo_task: asyncio.Task | None = None
        notify_stop: asyncio.Event | None = None
        notify_task: asyncio.Task | None = None
        telegram_stop: asyncio.Event | None = None
        telegram_task: asyncio.Task | None = None
        daily_stop: asyncio.Event | None = None
        daily_task: asyncio.Task | None = None
        try:
            await asyncio.to_thread(init_schema, cfg.db_path)
            await asyncio.to_thread(init_markets_schema, cfg.db_path)
            await asyncio.to_thread(backfill_resolve_at, cfg.db_path)
            await asyncio.to_thread(backfill_categories, cfg.db_path)

            matcher = Matcher(
                cfg.db_path,
                mm_bot_id=None,
                writer_mode=cfg.matcher_writer_mode,
                leader_guard=leader_guard,
            )
            app.state.matcher = matcher
            if mm_enabled:
                from . import mm_bot

                matcher.mm_bot_id = await asyncio.to_thread(
                    mm_bot.ensure_bot_account, cfg.db_path
                )
            await matcher.start()
            if await asyncio.to_thread(leader_guard.ensure_leader):
                daily_result: dict[str, object] | None = None
                if cfg.daily_markets_enabled:
                    from . import daily_markets

                    daily_result = await asyncio.to_thread(
                        daily_markets.ensure_daily_market, cfg.db_path
                    )
                if mm_enabled:
                    await asyncio.to_thread(
                        mm_bot.backfill_open_markets, cfg.db_path, matcher.mm_bot_id
                    )
                    if (
                        daily_result is not None
                        and daily_result.get("created")
                        and daily_result.get("market") is not None
                    ):
                        matcher.schedule_requote(
                            int(daily_result["market"]["id"])  # type: ignore[index]
                        )
            if cfg.daily_markets_enabled:
                from . import daily_markets

                daily_stop = asyncio.Event()
                daily_task = asyncio.create_task(
                    daily_markets.daily_market_loop(
                        cfg.db_path, matcher, daily_stop, leader_guard=leader_guard
                    )
                )

            if cfg.bot_token and cfg.telegram_webhook_secret and cfg.public_base_url:
                from . import telegram_bot

                telegram_stop = asyncio.Event()
                telegram_task = asyncio.create_task(
                    telegram_bot.registration_loop(
                        cfg.bot_token,
                        cfg.telegram_webhook_secret,
                        cfg.public_base_url,
                        telegram_stop,
                        leader_guard,
                    )
                )

            if cfg.bot_token:
                from . import notifications

                notify_stop = asyncio.Event()
                notify_task = asyncio.create_task(
                    notifications.sender_loop(
                        cfg.db_path, cfg.bot_token, notify_stop, leader_guard=leader_guard
                    )
                )

            if cfg.demo_deposits_enabled:
                # Imported lazily: core startup never touches app.demo when the flag is off.
                from .demo import schema as demo_schema
                from .demo import service as demo_service
                from .demo.gateway import MockGateway, gateway_from_env

                if app.state.gateway is None:
                    app.state.gateway = gateway_from_env()
                await asyncio.to_thread(demo_schema.init_demo_schema, cfg.db_path)
                if await asyncio.to_thread(leader_guard.ensure_leader):
                    await asyncio.to_thread(demo_service.process_due, cfg.db_path)
                stop_event = asyncio.Event()
                demo_task = asyncio.create_task(
                    demo_service.scheduler_loop(
                        cfg.db_path, stop_event, leader_guard=leader_guard
                    )
                )
                assert isinstance(app.state.gateway, MockGateway)
            yield
        finally:
            if telegram_stop is not None:
                telegram_stop.set()
            if telegram_task is not None:
                telegram_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await telegram_task
            if notify_stop is not None:
                notify_stop.set()
            if notify_task is not None:
                notify_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await notify_task
            if stop_event is not None:
                stop_event.set()
            if demo_task is not None:
                demo_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await demo_task
            if daily_stop is not None:
                daily_stop.set()
            if daily_task is not None:
                daily_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await daily_task
            if matcher is not None:
                await matcher.stop()
            await asyncio.to_thread(leader_guard.close)
            await asyncio.to_thread(db.close_pg_pool)

    app = FastAPI(title="Enasiz backend prototype", lifespan=lifespan)
    app.state.settings = cfg
    app.state.gateway = gateway
    app.state.matcher = None
    app.state.leader_guard = None
    app.state.mm_enabled = mm_enabled

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-Admin-Key",
            "X-Demo-Webhook-Secret",
        ],
        expose_headers=["Retry-After"],
        max_age=600,
    )

    register_auth_routes(app)
    register_market_routes(app)
    register_dashboard_routes(app)
    register_telegram_routes(app)

    if cfg.demo_deposits_enabled:
        from .demo.gateway import gateway_from_env
        from .demo.routes import register_demo_routes

        if app.state.gateway is None:
            app.state.gateway = gateway_from_env()
        register_demo_routes(app)

    @app.get("/health")
    async def health() -> dict[str, object]:
        try:
            db_ok = await asyncio.wait_for(
                asyncio.to_thread(db.health_ok, cfg.db_path),
                timeout=db.HEALTH_CHECK_TIMEOUT_S,
            )
        except Exception:
            db_ok = False
        return {
            "status": "ok",
            "db_path": os.path.basename(cfg.db_path),
            "sync_mode": cfg.sqlite_synchronous,
            "db_mode": db.db_mode(),
            "db_ok": bool(db_ok),
        }

    if cfg.debug_metrics:

        @app.get("/api/debug/metrics")
        async def debug_metrics(request: Request) -> dict[str, object]:
            matcher = request.app.state.matcher
            return {
                "matcher": matcher.stats() if matcher is not None else None,
                "db": db.metrics_snapshot(),
            }

    @app.api_route(
        "/{full_path:path}",
        methods=["GET", "HEAD"],
        include_in_schema=False,
        response_model=None,
    )
    async def frontend_fallback(full_path: str) -> FileResponse | JSONResponse:
        normalized = full_path.strip("/")
        if normalized == "api" or normalized.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})

        if not dist_dir.is_dir():
            if not normalized:
                return JSONResponse(
                    status_code=200,
                    content={
                        "message": (
                            "Enasiz API is running. Frontend dist/ is not built; "
                            "run npm run build."
                        )
                    },
                )
            return JSONResponse(
                status_code=404,
                content={"message": "Frontend dist/ is not built; run npm run build."},
            )

        index = dist_dir / "index.html"
        if normalized:
            root = dist_dir.resolve()
            candidate = (dist_dir / normalized).resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                return JSONResponse(status_code=404, content={"detail": "Not Found"})
            if candidate.is_file():
                return FileResponse(candidate)
        if index.is_file():
            return FileResponse(index)
        return JSONResponse(
            status_code=404,
            content={"message": "Frontend index.html is missing; run npm run build."},
        )

    @app.api_route(
        "/api/{rest:path}",
        methods=["POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        include_in_schema=False,
        response_model=None,
    )
    async def api_fallback(rest: str) -> JSONResponse:
        request_path = "/api/" + rest
        for route in app.router.routes:
            if getattr(route, "name", None) in {"api_fallback", "frontend_fallback"}:
                continue
            pattern = getattr(route, "path_regex", None)
            if pattern is not None and pattern.match(request_path):
                return JSONResponse(
                    status_code=405, content={"detail": "Method Not Allowed"}
                )
        return JSONResponse(status_code=404, content={"detail": "Not Found"})

    return app


app = create_app()
