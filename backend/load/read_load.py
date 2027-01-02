#!/usr/bin/env python
"""Local 15-user read experiment for dashboard and markets (both DB modes).

SQLite mode uses a fresh temporary database. Postgres mode requires
TEST_DATABASE_URL (localhost only), creates an isolated temporary schema and
passes the connection string to the server through its environment only. The
connection string is never printed or written to a log.

Run from backend/:
    .\\.venv\\Scripts\\python.exe load\\read_load.py --mode sqlite
    .\\.venv\\Scripts\\python.exe load\\read_load.py --mode postgres
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import httpx  # noqa: E402
import psycopg  # noqa: E402
from psycopg.conninfo import conninfo_to_dict, make_conninfo  # noqa: E402

from app import db, invariants  # noqa: E402

LOAD_DIR = Path(__file__).resolve().parent
if str(LOAD_DIR) not in sys.path:
    sys.path.insert(0, str(LOAD_DIR))

import run_load  # noqa: E402

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
USERS = 15
ITERATIONS = 30


def _validate_local_url(raw: str) -> dict[str, object]:
    try:
        params = conninfo_to_dict(raw)
    except Exception:
        raise ValueError("TEST_DATABASE_URL is not a valid Postgres connection string") from None
    hosts: list[str] = []
    for key in ("host", "hostaddr"):
        value = params.get(key)
        if value:
            hosts.extend(part.strip() for part in str(value).split(",") if part.strip())
    if not hosts:
        hosts = ["localhost"]
    if any(host not in LOCAL_HOSTS for host in hosts):
        raise ValueError("TEST_DATABASE_URL must point to localhost")
    return params


def _postgres_env(raw: str) -> tuple[str, str]:
    params = _validate_local_url(raw)
    schema = f"enasiz_load_{uuid.uuid4().hex[:12]}"
    admin = psycopg.connect(raw, autocommit=True)
    try:
        admin.execute(f'CREATE SCHEMA "{schema}"')
    finally:
        admin.close()
    env_params = dict(params)
    options = str(env_params.get("options", "")).strip()
    env_params["options"] = f"{options} -c search_path={schema}".strip()
    return schema, make_conninfo(**env_params)


def _drop_schema(raw: str, schema: str) -> None:
    db.reset_pg_pool()
    admin = psycopg.connect(raw, autocommit=True)
    try:
        admin.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    finally:
        admin.close()


def _percentiles(samples: list[float]) -> dict[str, object]:
    ordered = sorted(samples)
    return {
        "samples": len(ordered),
        "p50_ms": round(run_load.percentile(ordered, 50), 3),
        "p95_ms": round(run_load.percentile(ordered, 95), 3),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="15-user local read load.")
    parser.add_argument("--mode", choices=("sqlite", "postgres"), default="sqlite")
    parser.add_argument("--iterations", type=int, default=ITERATIONS)
    args = parser.parse_args(argv)
    mode = args.mode
    iterations = max(1, args.iterations)

    old_database_url = os.environ.get("DATABASE_URL")
    tempdir: tempfile.TemporaryDirectory[str] | None = None
    schema: str | None = None
    raw_pg_url: str | None = None
    proc = None
    try:
        if mode == "postgres":
            raw_pg_url = os.environ.get("TEST_DATABASE_URL")
            if not raw_pg_url:
                raise SystemExit(
                    "Postgres mode needs TEST_DATABASE_URL (localhost only)"
                )
            schema, child_url = _postgres_env(raw_pg_url)
            os.environ["DATABASE_URL"] = child_url
            db_path = "unused.db"
        else:
            os.environ.pop("DATABASE_URL", None)
            tempdir = tempfile.TemporaryDirectory()
            db_path = str(Path(tempdir.name) / "read-load.db")

        port = run_load.free_port()
        log_dir = tempdir.name if tempdir is not None else tempfile.gettempdir()
        log_path = str(Path(log_dir) / f"read-load-{mode}-{uuid.uuid4().hex[:8]}.log")
        proc = run_load.start_server(db_path, port, log_path)
        base = f"http://127.0.0.1:{port}"
        run_load.wait_health(base, proc)

        with httpx.Client(base_url=base, timeout=10.0) as client:
            health = client.get("/health").json()
            assert health["db_mode"] == mode
            assert health["db_ok"] is True
            seeded = client.post(
                "/api/admin/seed", headers={"X-Admin-Key": run_load.ADMIN_KEY}
            )
            assert seeded.status_code == 200, seeded.text
            markets = client.get("/api/markets").json()
            assert len(markets) == 11

            users: list[tuple[int, str]] = []
            for i in range(USERS):
                account_id, token = run_load.login(base, 990_000 + i)
                users.append((account_id, token))
                payload = {
                    "account_id": account_id,
                    "client_order_id": f"read-load-{i}",
                    "outcome": "YES",
                    "action": "BUY",
                    "price_mu": 100 + i * 10,
                    "qty": 2,
                }
                placed = client.post(
                    f"/api/markets/{markets[i % len(markets)]['id']}/orders",
                    json=payload,
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert placed.status_code == 200, placed.text

        for _, token in users:
            with httpx.Client(base_url=base, timeout=10.0) as client:
                headers = {"Authorization": f"Bearer {token}"}
                assert client.get("/api/me/dashboard", headers=headers).status_code == 200
                assert client.get("/api/markets").status_code == 200

        samples: dict[str, list[float]] = {"dashboard": [], "markets": []}
        lock = threading.Lock()
        barrier = threading.Barrier(USERS)
        errors: list[str] = []

        def worker(token: str) -> None:
            local: dict[str, list[float]] = {"dashboard": [], "markets": []}
            try:
                with httpx.Client(base_url=base, timeout=10.0) as client:
                    headers = {"Authorization": f"Bearer {token}"}
                    barrier.wait(timeout=15)
                    for _ in range(iterations):
                        t0 = time.perf_counter()
                        r1 = client.get("/api/me/dashboard", headers=headers)
                        t1 = time.perf_counter()
                        r2 = client.get("/api/markets")
                        t2 = time.perf_counter()
                        if r1.status_code != 200 or r2.status_code != 200:
                            errors.append(
                                f"dashboard={r1.status_code} markets={r2.status_code}"
                            )
                            return
                        local["dashboard"].append((t1 - t0) * 1000.0)
                        local["markets"].append((t2 - t1) * 1000.0)
            except Exception as exc:
                errors.append(type(exc).__name__)
            finally:
                with lock:
                    for key in samples:
                        samples[key].extend(local[key])

        threads = [
            threading.Thread(target=worker, args=(token,)) for _, token in users
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=120)
        if any(thread.is_alive() for thread in threads):
            raise RuntimeError("read load worker timed out")
        if errors:
            raise RuntimeError(f"read load errors: {errors[:3]}")

        run_load.stop_server(proc)
        proc = None
        invariants_ok = invariants.check(db_path if mode == "sqlite" else None) == []
        if not invariants_ok:
            raise RuntimeError("invariants failed after read load")

        result = {
            "label": "local",
            "mode": mode,
            "users": USERS,
            "iterations_per_user": iterations,
            "dashboard": _percentiles(samples["dashboard"]),
            "markets": _percentiles(samples["markets"]),
            "invariants_ok": invariants_ok,
        }
        print(json.dumps(result, sort_keys=True))
        return 0
    finally:
        if proc is not None:
            run_load.stop_server(proc)
        if schema is not None and raw_pg_url is not None:
            _drop_schema(raw_pg_url, schema)
        if old_database_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old_database_url
        if tempdir is not None:
            tempdir.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
