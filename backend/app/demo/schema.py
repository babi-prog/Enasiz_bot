"""Schema for the isolated demo deposit add-on. Demo money only; no real gateway.

Dialect DDL lives in ``app.schema_sqlite`` / ``app.schema_postgres`` so the demo
add-on stays import-isolated until enabled.
"""

from __future__ import annotations

from ..db import init_demo_schema as _init_demo_schema


def init_demo_schema(db_path: str | None = None) -> None:
    _init_demo_schema(db_path)
