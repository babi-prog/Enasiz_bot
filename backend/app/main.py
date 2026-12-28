"""FastAPI app factory. Run with exactly ONE uvicorn worker process."""

from __future__ import annotations

import asyncio
import contextlib
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from . import db
from .auth import register_auth_routes
from .config import Settings, load_settings
from .db import init_schema
from .markets import init_markets_schema, list_open_market_ids
from .matcher import Matcher
from .routes_markets import register_market_routes


def create_app(
    settings: Settings | None = None, gateway=None, mm_enabled: bool = True
) -> FastAPI:
    cfg = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_schema(cfg.db_path)
        init_markets_schema(cfg.db_path)

        matcher = Matcher(
            cfg.db_path,
            mm_bot_id=None,
            writer_mode=cfg.matcher_writer_mode,
        )
        app.state.matcher = matcher
        if mm_enabled:
            from . import mm_bot

            matcher.mm_bot_id = await asyncio.to_thread(
                mm_bot.ensure_bot_account, cfg.db_path
            )
        await matcher.start()
        if mm_enabled:
            for market_id in await asyncio.to_thread(list_open_market_ids, cfg.db_path):
                matcher.schedule_requote(market_id)

        stop_event: asyncio.Event | None = None
        demo_task: asyncio.Task | None = None
        if cfg.demo_deposits_enabled:
            # Imported lazily: core startup never touches app.demo when the flag is off.
            from .demo import schema as demo_schema
            from .demo import service as demo_service
            from .demo.gateway import MockGateway, gateway_from_env

            if app.state.gateway is None:
                app.state.gateway = gateway_from_env()
            demo_schema.init_demo_schema(cfg.db_path)
            await asyncio.to_thread(demo_service.process_due, cfg.db_path)
            stop_event = asyncio.Event()
            demo_task = asyncio.create_task(demo_service.scheduler_loop(cfg.db_path, stop_event))
            assert isinstance(app.state.gateway, MockGateway)
        try:
            yield
        finally:
            if stop_event is not None:
                stop_event.set()
            if demo_task is not None:
                demo_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await demo_task
            await matcher.stop()

    app = FastAPI(title="Enasiz backend prototype", lifespan=lifespan)
    app.state.settings = cfg
    app.state.gateway = gateway
    app.state.matcher = None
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

    if cfg.demo_deposits_enabled:
        from .demo.gateway import gateway_from_env
        from .demo.routes import register_demo_routes

        if app.state.gateway is None:
            app.state.gateway = gateway_from_env()
        register_demo_routes(app)

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {"status": "ok", "db_path": os.path.basename(cfg.db_path)}

    if cfg.debug_metrics:

        @app.get("/debug/metrics")
        async def debug_metrics(request: Request) -> dict[str, object]:
            matcher = request.app.state.matcher
            return {
                "matcher": matcher.stats() if matcher is not None else None,
                "db": db.metrics_snapshot(),
            }

    return app


app = create_app()
