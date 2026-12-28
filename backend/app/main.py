"""FastAPI app factory. Run with exactly ONE uvicorn worker process."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from .config import Settings, load_settings
from .db import init_schema


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_schema(cfg.db_path)
        app.state.settings = cfg
        yield

    app = FastAPI(title="Enasiz backend prototype", lifespan=lifespan)
    app.state.settings = cfg

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {"status": "ok", "db_path": os.path.basename(cfg.db_path)}

    return app


app = create_app()
