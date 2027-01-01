#!/usr/bin/env python
"""HTTP load experiment against a real single-worker uvicorn server.

Starts the FastAPI app in a subprocess with a fresh SQLite DB (WAL, synchronous=FULL),
logs in N users through Telegram initData -> JWT, then drives concurrent order/cancel/read
traffic for a fixed duration. Prints measured numbers as JSON on the final line. Verifies
the ledger/market invariants on the database after shutdown.

Run from backend/:
    .\\.venv\\Scripts\\python.exe load\\run_load.py
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import hmac
import json
import os
import random
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter, deque
from pathlib import Path
from urllib.parse import urlencode

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import httpx  # noqa: E402

from app import invariants  # noqa: E402

BOT_TOKEN = "1000000000:LOAD_TEST_FAKE_BOT_TOKEN_abcdef"
JWT_SECRET = "load-test-jwt-secret-0123456789abcdef"
ADMIN_KEY = "load-admin-key-0123456789abcdef"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def sign_init_data(telegram_id: int, bot_token: str = BOT_TOKEN) -> str:
    """Build a spec-compliant signed initData string for a fake Telegram user."""
    fields = {
        "auth_date": str(int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(
            {
                "id": telegram_id,
                "first_name": f"Load{telegram_id}",
                "username": f"load{telegram_id}",
            },
            separators=(",", ":"),
        ),
    }
    data_check_string = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    signature = hmac.new(
        secret, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return urlencode({**fields, "hash": signature})


def start_server(
    db_path: str,
    port: int,
    log_path: str,
    synchronous: str = "FULL",
    writer_mode: str = "long-lived",
) -> subprocess.Popen:
    env = os.environ.copy()
    env.update(
        {
            "DB_PATH": db_path,
            "DEMO_DEPOSITS_ENABLED": "true",
            "DAILY_MARKETS_ENABLED": "false",
            "DEMO_WEBHOOK_SECRET": "load-demo-webhook-secret",
            "DEMO_GATEWAY_DELAY_MS": "200",
            "DEMO_DEPOSIT_TTL_MS": "60000",
            "BOT_TOKEN": BOT_TOKEN,
            "JWT_SECRET": JWT_SECRET,
            "ADMIN_KEY": ADMIN_KEY,
            "DEBUG_METRICS": "true",
            "SQLITE_SYNCHRONOUS": synchronous,
            "MATCHER_WRITER_MODE": writer_mode,
            "PYTHONPATH": str(BACKEND_DIR),
        }
    )
    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--workers",
        "1",
        "--log-level",
        "warning",
    ]
    log_file = open(log_path, "wb")  # noqa: SIM115 - closed by stop_server
    proc = subprocess.Popen(
        cmd,
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    proc._load_log = log_file  # type: ignore[attr-defined]
    return proc


def stop_server(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
    finally:
        log_file = getattr(proc, "_load_log", None)
        if log_file is not None:
            log_file.close()


def wait_health(base_url: str, proc: subprocess.Popen, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    with httpx.Client(base_url=base_url, timeout=2.0) as client:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"server exited early with code {proc.returncode}")
            try:
                r = client.get("/health")
                if r.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
    raise RuntimeError("server did not become healthy in time")


def login(base_url: str, telegram_id: int) -> tuple[int, str]:
    with httpx.Client(base_url=base_url, timeout=10.0) as client:
        r = client.post(
            "/api/auth/telegram", json={"init_data": sign_init_data(telegram_id)}
        )
        r.raise_for_status()
        body = r.json()
        return int(body["account_id"]), str(body["token"])


def percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    idx = min(len(sorted_values) - 1, max(0, int(round((pct / 100.0) * (len(sorted_values) - 1)))))
    return sorted_values[idx]


def db_checks(db_path: str) -> dict[str, object]:
    conn = sqlite3.connect(db_path)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()
    problems = invariants.check(db_path)
    return {
        "integrity_check": integrity,
        "journal_mode": journal,
        "invariant_problems": problems,
    }


def _window_delta(before: dict[str, object], after: dict[str, object]) -> dict[str, object]:
    """Avg over the traffic window from counter deltas; max is process lifetime."""
    count = int(after["count"]) - int(before["count"])  # type: ignore[arg-type]
    delta_sum = float(after["sum_ms"]) - float(before["sum_ms"])  # type: ignore[arg-type]
    return {
        "count": count,
        "sum_ms": round(delta_sum, 3),
        "avg_ms": round(delta_sum / count, 3) if count else 0.0,
        "max_ms_lifetime": after["max_ms"],
    }


def run_load(args: argparse.Namespace) -> dict[str, object]:
    tmpdir = tempfile.mkdtemp(prefix="enasiz-load-")
    db_path = os.path.abspath(args.db or os.path.join(tmpdir, "load.db"))
    log_path = os.path.join(tmpdir, "server.log")
    port = args.port or free_port()
    base_url = f"http://127.0.0.1:{port}"

    proc = start_server(
        db_path,
        port,
        log_path,
        synchronous=args.sync_mode,
        writer_mode=args.writer_mode,
    )
    try:
        wait_health(base_url, proc)
        with httpx.Client(base_url=base_url, timeout=10.0) as admin:
            r = admin.post(
                "/api/admin/markets",
                json={
                    "question": "Load test market?",
                    "resolution_source": "load test source A",
                    "fallback_source": "load test source B",
                },
                headers={"X-Admin-Key": ADMIN_KEY},
            )
            r.raise_for_status()
            market_id = int(r.json()["id"])

        users: list[tuple[int, str]] = [
            login(base_url, 810_000 + i) for i in range(args.workers)
        ]
        with httpx.Client(base_url=base_url, timeout=10.0) as client:
            metrics_before = client.get("/api/debug/metrics").json()

        lock = threading.Lock()
        latencies: list[float] = []
        status_by_kind: dict[str, Counter[str]] = {}
        transport_errors: Counter[str] = Counter()
        fills_total = 0
        open_orders_placed = 0

        ready = threading.Barrier(args.workers + 1)
        start_gate = threading.Event()
        deadline_holder: dict[str, float] = {}

        def record(kind: str, status: int, latency_ms: float) -> None:
            with lock:
                latencies.append(latency_ms)
                status_by_kind.setdefault(kind, Counter())[str(status)] += 1

        def worker(idx: int) -> None:
            nonlocal fills_total, open_orders_placed
            account_id, token = users[idx]
            rng = random.Random(args.seed + idx)
            open_deque: deque[tuple[int, int]] = deque(maxlen=24)
            local_fills = 0
            local_open_placed = 0
            headers = {"Authorization": f"Bearer {token}"}
            with httpx.Client(
                base_url=base_url, timeout=10.0, headers=headers
            ) as client:
                ready.wait()
                start_gate.wait()
                deadline = deadline_holder["deadline"]
                seq = 0
                while time.perf_counter() < deadline:
                    seq += 1
                    roll = rng.random()
                    try:
                        if roll < 0.72:
                            # PLACE: mostly BUY orders around the middle of the book.
                            outcome = rng.choice(["YES", "NO"])
                            price = rng.randrange(250, 750, 10)
                            qty = rng.randint(1, 5)
                            payload = {
                                "account_id": account_id,
                                "client_order_id": f"w{idx}-{seq}",
                                "outcome": outcome,
                                "action": "BUY",
                                "price_mu": price,
                                "qty": qty,
                            }
                            t0 = time.perf_counter()
                            resp = client.post(
                                f"/api/markets/{market_id}/orders", json=payload
                            )
                            elapsed = (time.perf_counter() - t0) * 1000.0
                            record("place", resp.status_code, elapsed)
                            if resp.status_code == 200:
                                body = resp.json()
                                local_fills += len(body.get("fills", []))
                                order = body["order"]
                                if order["status"] == "OPEN":
                                    open_deque.append((market_id, int(order["id"])))
                                    local_open_placed += 1
                        elif roll < 0.86 and open_deque:
                            # CANCEL a previously open order of this user.
                            mid, oid = open_deque.popleft()
                            t0 = time.perf_counter()
                            resp = client.post(
                                f"/api/markets/{mid}/orders/{oid}/cancel",
                                json={"account_id": account_id},
                            )
                            elapsed = (time.perf_counter() - t0) * 1000.0
                            record("cancel", resp.status_code, elapsed)
                        elif roll < 0.94:
                            t0 = time.perf_counter()
                            resp = client.get(f"/api/markets/{market_id}/book")
                            elapsed = (time.perf_counter() - t0) * 1000.0
                            record("book", resp.status_code, elapsed)
                        else:
                            t0 = time.perf_counter()
                            resp = client.get("/api/me/portfolio")
                            elapsed = (time.perf_counter() - t0) * 1000.0
                            record("portfolio", resp.status_code, elapsed)
                    except httpx.HTTPError as exc:
                        with lock:
                            transport_errors[type(exc).__name__] += 1
            with lock:
                fills_total += local_fills
                open_orders_placed += local_open_placed

        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(worker, i) for i in range(args.workers)]
            ready.wait()
            start = time.perf_counter()
            deadline_holder["deadline"] = start + args.duration
            start_gate.set()
            for fut in futures:
                fut.result()
            elapsed_s = time.perf_counter() - start

        with httpx.Client(base_url=base_url, timeout=10.0) as client:
            metrics_after = client.get("/api/debug/metrics").json()
    finally:
        stop_server(proc)

    checks = db_checks(db_path)
    latencies.sort()
    total_requests = len(latencies) + sum(transport_errors.values())
    flat_statuses: Counter[str] = Counter()
    for counts in status_by_kind.values():
        flat_statuses.update(counts)

    method_names = ("place", "cancel", "book", "portfolio")
    breakdown = {
        name: dict(sorted(status_by_kind.get(name, Counter()).items()))
        for name in method_names
    }
    place_200 = status_by_kind.get("place", Counter()).get("200", 0)
    cancel_200 = status_by_kind.get("cancel", Counter()).get("200", 0)
    reported_sync = metrics_after["db"]["synchronous"]
    reported_writer_mode = metrics_after["matcher"]["writer"]["mode"]
    timing_window = {
        "note": (
            "avg_ms is from counter deltas over the traffic window; "
            "max_ms_lifetime is cumulative since server start"
        ),
        "matcher_queue_wait_ms": _window_delta(
            metrics_before["matcher"]["queue_wait_ms"],
            metrics_after["matcher"]["queue_wait_ms"],
        ),
        "matcher_exec_ms": _window_delta(
            metrics_before["matcher"]["exec_ms"], metrics_after["matcher"]["exec_ms"]
        ),
        "db_tx_open_ms": _window_delta(
            metrics_before["db"]["tx_open_ms"], metrics_after["db"]["tx_open_ms"]
        ),
        "db_tx_begin_ms": _window_delta(
            metrics_before["db"]["tx_begin_ms"], metrics_after["db"]["tx_begin_ms"]
        ),
        "db_tx_exec_ms": _window_delta(
            metrics_before["db"]["tx_exec_ms"], metrics_after["db"]["tx_exec_ms"]
        ),
        "db_tx_commit_ms": _window_delta(
            metrics_before["db"]["tx_commit_ms"], metrics_after["db"]["tx_commit_ms"]
        ),
        "db_tx_close_ms": _window_delta(
            metrics_before["db"]["tx_close_ms"], metrics_after["db"]["tx_close_ms"]
        ),
        "db_tx_total_ms": _window_delta(
            metrics_before["db"]["tx_total_ms"], metrics_after["db"]["tx_total_ms"]
        ),
    }

    summary: dict[str, object] = {
        "config": {
            "duration_s": args.duration,
            "workers": args.workers,
            "seed": args.seed,
            "sqlite_synchronous_requested": args.sync_mode,
            "sync_mode": reported_sync,
            "writer_mode_requested": args.writer_mode,
            "writer_mode": reported_writer_mode,
            "journal_mode": checks["journal_mode"],
            "server": "uvicorn --workers 1 (single asyncio.Queue + single matcher worker)",
        },
        "throughput": {
            "elapsed_s": round(elapsed_s, 3),
            "total_requests": total_requests,
            "requests_per_s": round(total_requests / elapsed_s, 1),
            "orders_placed_200": place_200,
            "orders_placed_per_s": round(place_200 / elapsed_s, 1),
            "cancels_200": cancel_200,
            "fills": fills_total,
            "open_orders_resting_at_end_estimate": open_orders_placed,
        },
        "latency_ms": {
            "count": len(latencies),
            "p50": round(percentile(latencies, 50), 2),
            "p95": round(percentile(latencies, 95), 2),
            "p99": round(percentile(latencies, 99), 2),
            "max": round(latencies[-1], 2) if latencies else 0.0,
        },
        "statuses": dict(sorted(flat_statuses.items())),
        "statuses_by_kind": breakdown,
        "transport_errors": dict(transport_errors),
        "timing_window": timing_window,
        "debug_metrics": {
            "delta_matcher_processed": metrics_after["matcher"]["processed"]
            - metrics_before["matcher"]["processed"],
            "db_before": metrics_before["db"],
            "db_after": metrics_after["db"],
            "final_matcher": metrics_after["matcher"],
        },
        "db": {
            "integrity_check": checks["integrity_check"],
            "journal_mode": checks["journal_mode"],
            "invariant_problems": checks["invariant_problems"],
            "path": db_path,
        },
    }
    ok = (
        checks["integrity_check"] == "ok"
        and not checks["invariant_problems"]
        and not transport_errors
        and flat_statuses.get("503", 0) == 0
        and all(int(code) < 500 for code in flat_statuses)
        and reported_sync == args.sync_mode
        and metrics_before["db"]["synchronous"] == args.sync_mode
        and reported_writer_mode == args.writer_mode
        and metrics_before["matcher"]["writer"]["mode"] == args.writer_mode
    )
    summary["ok"] = ok
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Enasiz backend load experiment")
    parser.add_argument("--duration", type=float, default=10.0, help="seconds of traffic")
    parser.add_argument("--workers", type=int, default=16, help="concurrent users/workers")
    parser.add_argument("--seed", type=int, default=42, help="base RNG seed")
    parser.add_argument(
        "--sync-mode",
        choices=("FULL", "NORMAL"),
        default="FULL",
        help="SQLite synchronous mode passed to the server via SQLITE_SYNCHRONOUS",
    )
    parser.add_argument(
        "--writer-mode",
        choices=("long-lived", "per-tx"),
        default="long-lived",
        help="matcher writer connection mode passed via MATCHER_WRITER_MODE",
    )
    parser.add_argument("--db", default=None, help="optional DB path (default: temp DB)")
    parser.add_argument("--port", type=int, default=0, help="optional port (default: free port)")
    args = parser.parse_args()
    summary = run_load(args)
    print(json.dumps(summary, indent=2, sort_keys=False))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
