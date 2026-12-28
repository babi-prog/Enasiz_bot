"""FastAPI app factory. Run with exactly ONE uvicorn worker process."""

from __future__ import annotations

import asyncio
import contextlib
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from .config import Settings, load_settings
from .db import init_schema


def create_app(settings: Settings | None = None, gateway=None) -> FastAPI:
    cfg = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_schema(cfg.db_path)
        stop_event: asyncio.Event | None = None
        task: asyncio.Task | None = None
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
            task = asyncio.create_task(demo_service.scheduler_loop(cfg.db_path, stop_event))
            assert isinstance(app.state.gateway, MockGateway)
        try:
            yield
        finally:
            if stop_event is not None:
                stop_event.set()
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title="Enasiz backend prototype", lifespan=lifespan)
    app.state.settings = cfg
    app.state.gateway = gateway

    if cfg.demo_deposits_enabled:
        from .demo.gateway import gateway_from_env
        from .demo.routes import register_demo_routes

        if app.state.gateway is None:
            app.state.gateway = gateway_from_env()
        register_demo_routes(app)

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {"status": "ok", "db_path": os.path.basename(cfg.db_path)}

    return app


app = create_app()
