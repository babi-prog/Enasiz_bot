#!/usr/bin/env python
"""Local single-process production-shape proof for the dashboard endpoints.

Starts ``python backend/run.py`` from the repository root with a temporary SQLite
database and fake local-only secrets, seeds demo markets through the existing
admin endpoint, signs a test Telegram initData string, creates one forecast
trade and resolution through existing endpoints, then verifies the read-only
dashboard/history/ledger endpoints, auth behavior, matcher inactivity, database
immutability, process RSS, and unbounded history-scan row counts.

Run from backend/:
    .\\.venv\\Scripts\\python.exe scripts\\local_proof.py

Only http://localhost or http://127.0.0.1 target URLs are accepted. Any other
URL is refused before a server is started or a request is sent.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import hmac
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1"})

# Fake local-only secrets; never real deployment credentials.
BOT_TOKEN = "1000000000:PROOF_FAKE_BOT_TOKEN_abcdef"
JWT_SECRET = "proof-jwt-secret-0123456789abcdef"
ADMIN_KEY = "proof-admin-key-0123456789abcdef"
PROOF_TELEGRAM_ID = 990_000_001

LEDGER_KIND_LABELS = frozenset(
    {
        "welcome_grant",
        "demo_deposit",
        "order_reserved",
        "order_released",
        "result_payment",
        "adjustment",
    }
)


class ProofError(RuntimeError):
    """The local production proof did not hold."""


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def validate_local_base_url(raw: str) -> str:
    """Return a normalized localhost-only http base URL or raise ValueError."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("refusing non-localhost URL: base URL is empty")
    text = raw.strip()
    parsed = urlsplit(text)
    if parsed.scheme.lower() != "http":
        raise ValueError(
            f"refusing non-localhost URL: only local http URLs are allowed ({text})"
        )
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(
            f"refusing non-localhost URL: credentials are not allowed ({text})"
        )
    host = (parsed.hostname or "").lower()
    if host not in LOCAL_HOSTS:
        raise ValueError(f"refusing non-localhost URL: {text}")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError(
            f"refusing non-localhost URL: path/query/fragment are not allowed ({text})"
        )
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"refusing non-localhost URL: invalid port ({text})") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError(f"refusing non-localhost URL: invalid port ({text})")
    authority = host if port is None else f"{host}:{port}"
    return f"http://{authority}"


def sign_init_data(telegram_id: int, bot_token: str = BOT_TOKEN) -> str:
    """Build a spec-compliant signed initData string for a fake local user."""
    fields = {
        "auth_date": str(int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(
            {
                "id": telegram_id,
                "first_name": f"Proof{telegram_id}",
                "username": f"proof{telegram_id}",
            },
            separators=(",", ":"),
        ),
    }
    data_check_string = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    signature = hmac.new(
        secret, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return urlencode({**fields, "hash": signature})


def process_memory_mib(pid: int) -> dict[str, float | None]:
    """Best-effort RSS reporting without adding a dependency."""
    try:
        if os.name == "nt":
            from ctypes import wintypes

            class ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            kernel32.OpenProcess.argtypes = [
                wintypes.DWORD,
                wintypes.BOOL,
                wintypes.DWORD,
            ]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            psapi.GetProcessMemoryInfo.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(ProcessMemoryCounters),
                wintypes.DWORD,
            ]
            psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
            handle = kernel32.OpenProcess(0x1000 | 0x0010, False, pid)
            if not handle:
                return {"rss_mib": None, "peak_rss_mib": None}
            try:
                counters = ProcessMemoryCounters()
                counters.cb = ctypes.sizeof(counters)
                ok = psapi.GetProcessMemoryInfo(
                    handle, ctypes.byref(counters), counters.cb
                )
                if not ok:
                    return {"rss_mib": None, "peak_rss_mib": None}
                return {
                    "rss_mib": round(counters.WorkingSetSize / 1_048_576, 2),
                    "peak_rss_mib": round(counters.PeakWorkingSetSize / 1_048_576, 2),
                }
            finally:
                kernel32.CloseHandle(handle)

        status_path = Path(f"/proc/{pid}/status")
        if status_path.is_file():
            rss_kb = None
            peak_kb = None
            for line in status_path.read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    rss_kb = int(line.split()[1])
                elif line.startswith("VmHWM:"):
                    peak_kb = int(line.split()[1])
            return {
                "rss_mib": round(rss_kb / 1024, 2) if rss_kb is not None else None,
                "peak_rss_mib": round(peak_kb / 1024, 2) if peak_kb is not None else None,
            }

        output = subprocess.check_output(
            ["ps", "-o", "rss=", "-p", str(pid)], text=True
        ).strip()
        if output:
            rss_kb = int(output.splitlines()[0].strip())
            return {"rss_mib": round(rss_kb / 1024, 2), "peak_rss_mib": None}
    except Exception:
        pass
    return {"rss_mib": None, "peak_rss_mib": None}


def parent_pid(pid: int) -> int | None:
    """Return the OS parent PID without adding a dependency."""
    try:
        if os.name == "nt":
            from ctypes import wintypes

            class ProcessEntry32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260),
                ]

            th32cs_snapprocess = 0x00000002
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateToolhelp32Snapshot.argtypes = [
                wintypes.DWORD,
                wintypes.DWORD,
            ]
            kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            kernel32.Process32FirstW.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(ProcessEntry32W),
            ]
            kernel32.Process32FirstW.restype = wintypes.BOOL
            kernel32.Process32NextW.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(ProcessEntry32W),
            ]
            kernel32.Process32NextW.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            snapshot = kernel32.CreateToolhelp32Snapshot(th32cs_snapprocess, 0)
            if snapshot == wintypes.HANDLE(-1).value:
                return None
            try:
                entry = ProcessEntry32W()
                entry.dwSize = ctypes.sizeof(entry)
                ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
                while ok:
                    if int(entry.th32ProcessID) == pid:
                        return int(entry.th32ParentProcessID)
                    ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
            finally:
                kernel32.CloseHandle(snapshot)
            return None

        stat_path = Path(f"/proc/{pid}/stat")
        if stat_path.is_file():
            stat = stat_path.read_text(encoding="utf-8")
            after_comm = stat.rsplit(")", 1)[1].split()
            return int(after_comm[1])
        output = subprocess.check_output(
            ["ps", "-o", "ppid=", "-p", str(pid)], text=True
        ).strip()
        return int(output.splitlines()[0].strip()) if output else None
    except Exception:
        return None


def is_same_or_descendant(pid: int, ancestor_pid: int) -> bool:
    current: int | None = pid
    for _ in range(10):
        if current is None or current <= 0:
            return False
        if current == ancestor_pid:
            return True
        parent = parent_pid(current)
        if parent is None or parent == current:
            return False
        current = parent
    return False


def read_log(log_path: str) -> str:
    try:
        text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def start_server(
    db_path: str,
    port: int,
    log_path: str,
) -> tuple[subprocess.Popen, object]:
    env = os.environ.copy()
    env.update(
        {
            "DB_PATH": db_path,
            "PORT": str(port),
            "BOT_TOKEN": BOT_TOKEN,
            "JWT_SECRET": JWT_SECRET,
            "ADMIN_KEY": ADMIN_KEY,
            "DEMO_DEPOSITS_ENABLED": "false",
            "DEMO_WEBHOOK_SECRET": "",
            "DEBUG_METRICS": "true",
            "SQLITE_SYNCHRONOUS": "FULL",
            "MATCHER_WRITER_MODE": "long-lived",
            "CORS_ORIGINS": "",
            "PYTHONPATH": str(BACKEND_DIR),
        }
    )
    log_file = open(log_path, "wb", buffering=0)  # noqa: SIM115 - closed on stop
    proc = subprocess.Popen(
        [sys.executable, str(REPO_ROOT / "backend" / "run.py")],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    return proc, log_file


def _terminate_pid(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass


def stop_server(
    proc: subprocess.Popen,
    log_file: object,
    server_pids: list[int] | None = None,
) -> None:
    try:
        for pid in server_pids or []:
            if pid != proc.pid:
                _terminate_pid(pid)
        if proc.poll() is None:
            if os.name == "nt":
                _terminate_pid(proc.pid)
            else:
                proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
        for pid in server_pids or []:
            if pid != proc.pid:
                _terminate_pid(pid)
    finally:
        try:
            log_file.close()  # type: ignore[attr-defined]
        except Exception:
            pass


def wait_health(client: httpx.Client, proc: subprocess.Popen, log_path: str) -> dict:
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise ProofError(
                f"server exited early with code {proc.returncode}: "
                f"{read_log(log_path)[-2000:]}"
            )
        try:
            response = client.get("/health")
            if response.status_code == 200:
                return response.json()
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise ProofError(f"server did not become healthy in time: {read_log(log_path)[-2000:]}")


def wait_for_book_quote(client: httpx.Client, market_id: int, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    last: dict | None = None
    while time.monotonic() < deadline:
        response = client.get(f"/api/markets/{market_id}/book")
        if response.status_code == 200:
            last = response.json()
            if last.get("asks"):
                return last
        time.sleep(0.05)
    raise ProofError(f"market {market_id} did not receive a resting ask: {last}")


def wait_matcher_quiescence(client: httpx.Client, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    stable = 0
    last_processed: int | None = None
    last_metrics: dict | None = None
    while time.monotonic() < deadline:
        response = client.get("/api/debug/metrics")
        if response.status_code == 200:
            metrics = response.json()
            matcher = metrics.get("matcher") or {}
            processed = matcher.get("processed")
            idle = (
                matcher.get("queue_size") == 0
                and matcher.get("pending_requotes") == 0
                and isinstance(processed, int)
            )
            if idle and processed == last_processed:
                stable += 1
            elif idle:
                stable = 1
                last_processed = processed
            else:
                stable = 0
            last_metrics = metrics
            if stable >= 3:
                return metrics
        time.sleep(0.2)
    raise ProofError(f"matcher did not become quiescent: {last_metrics}")


def db_snapshot(db_path: str) -> dict[str, list[tuple]]:
    conn = sqlite3.connect(db_path)
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
        ]
        return {
            table: sorted(
                tuple(row)
                for row in conn.execute(f"SELECT * FROM {table}").fetchall()
            )
            for table in tables
        }
    finally:
        conn.close()


def history_scan_counts(db_path: str, account_id: int) -> dict[str, int]:
    conn = sqlite3.connect(db_path)
    try:
        def _count(sql: str, params: tuple[object, ...] = ()) -> int:
            return int(conn.execute(sql, params).fetchone()[0])

        return {
            "accounts_total": _count("SELECT COUNT(*) FROM accounts"),
            "markets_total": _count("SELECT COUNT(*) FROM markets"),
            "resolved_or_void_markets_loaded_by_dashboard_and_history": _count(
                "SELECT COUNT(*) FROM markets WHERE status IN ('RESOLVED','VOID')"
            ),
            "orders_total": _count("SELECT COUNT(*) FROM orders"),
            "orders_for_account": _count(
                "SELECT COUNT(*) FROM orders WHERE account_id = ?", (account_id,)
            ),
            "trades_total": _count("SELECT COUNT(*) FROM trades"),
            "fills_for_account": _count(
                "SELECT COUNT(*) FROM ("
                "SELECT t.id FROM trades t JOIN orders o ON o.id = t.maker_order_id "
                "WHERE o.account_id = ? "
                "UNION ALL "
                "SELECT t.id FROM trades t JOIN orders o ON o.id = t.taker_order_id "
                "WHERE o.account_id = ?"
                ")",
                (account_id, account_id),
            ),
            "positions_total": _count("SELECT COUNT(*) FROM positions"),
            "positions_for_account": _count(
                "SELECT COUNT(*) FROM positions WHERE account_id = ?", (account_id,)
            ),
            "ledger_entries_total": _count("SELECT COUNT(*) FROM ledger_entries"),
            "ledger_entries_for_account": _count(
                "SELECT COUNT(*) FROM ledger_entries WHERE account_id = ?",
                (account_id,),
            ),
        }
    finally:
        conn.close()


def _require(response: httpx.Response, status: int, label: str) -> dict:
    if response.status_code != status:
        raise ProofError(
            f"{label}: expected HTTP {status}, got {response.status_code}: {response.text[:500]}"
        )
    body = response.json()
    if not isinstance(body, dict):
        raise ProofError(f"{label}: expected JSON object")
    return body


def _verify_dashboard_payloads(
    dashboard: dict,
    history: dict,
    ledger: dict,
    account_id: int,
    market_id: int,
    failures: list[str],
) -> None:
    def check(condition: bool, message: str) -> None:
        if not condition:
            failures.append(message)

    check(dashboard.get("account_id") == account_id, "dashboard account_id mismatch")
    balance = dashboard.get("balance") or {}
    balance_mu = balance.get("balance_mu")
    points = balance.get("points")
    remainder_mu = balance.get("remainder_mu")
    check(type(balance_mu) is int, "dashboard balance_mu must be a strict int")
    check(type(points) is int, "dashboard points must be a strict int")
    check(type(remainder_mu) is int, "dashboard remainder_mu must be a strict int")
    if type(balance_mu) is int and type(points) is int and type(remainder_mu) is int:
        check(balance_mu == points * 1000 + remainder_mu, "balance split mismatch")
        check(points == balance_mu // 1000, "points floor division mismatch")
        check(remainder_mu == balance_mu % 1000, "remainder modulo mismatch")

    stats = dashboard.get("stats") or {}
    check(stats.get("resolved") == 1, "expected exactly one resolved forecast")
    check(stats.get("correct") == 1, "expected one correct resolved forecast")
    check(stats.get("accuracy_bps") == 10000, "expected accuracy_bps=10000")
    check(stats.get("streak") == 1, "expected current streak=1")
    check(stats.get("best_streak") == 1, "expected best streak=1")
    calibration = stats.get("calibration") or []
    check(len(calibration) == 10, "expected 10 calibration buckets")
    check(
        sum(int(bucket.get("count", 0)) for bucket in calibration) == 1,
        "calibration counts should sum to resolved forecasts",
    )

    latest = dashboard.get("latest_result") or {}
    check(latest.get("market_id") == market_id, "latest_result market mismatch")
    check(latest.get("side") == "yes", "latest_result side should be lowercase yes")
    check(latest.get("result") == "yes", "latest_result result should be yes")
    check(latest.get("correct") is True, "latest_result should be correct")
    check(type(latest.get("entry_price_mu")) is int, "entry_price_mu must be int")
    suggested = dashboard.get("suggested_market")
    check(
        isinstance(suggested, dict) and suggested.get("id") != market_id,
        "expected a suggested open market distinct from the traded market",
    )
    check(dashboard.get("positions") == [], "expected no open positions after resolve")
    check(dashboard.get("open_orders") == [], "expected no open orders after resolve")

    history_items = history.get("items")
    check(isinstance(history_items, list), "history items must be a list")
    if isinstance(history_items, list):
        sides = {str(item.get("side")) for item in history_items}
        actions = {
            str(item.get("action"))
            for item in history_items
            if item.get("kind") == "fill"
        }
        check(
            sides <= {"yes", "no"},
            f"history returned raw or invalid sides: {sorted(sides)}",
        )
        check(
            actions <= {"buy", "sell"},
            f"history returned raw or invalid actions: {sorted(actions)}",
        )
        check(
            any(
                item.get("kind") == "result" and item.get("market_id") == market_id
                for item in history_items
            ),
            "history is missing the resolved result",
        )
        check(
            any(
                item.get("kind") == "fill" and item.get("market_id") == market_id
                for item in history_items
            ),
            "history is missing the forecast fill",
        )

    ledger_items = ledger.get("items")
    check(isinstance(ledger_items, list), "ledger items must be a list")
    if isinstance(ledger_items, list):
        check(bool(ledger_items), "ledger is empty")
    if isinstance(ledger_items, list) and ledger_items:
        kinds = {str(item.get("kind")) for item in ledger_items}
        check(
            kinds <= LEDGER_KIND_LABELS,
            f"ledger returned unmapped kinds: {sorted(kinds)}",
        )
        check("welcome_grant" in kinds, "ledger missing welcome_grant")
        check("result_payment" in kinds, "ledger missing result_payment")
        ordered = sorted(ledger_items, key=lambda item: int(item["id"]))
        running = 0
        for item in ordered:
            delta = item.get("delta_mu")
            after = item.get("balance_after_mu")
            check(type(delta) is int, "ledger delta_mu must be int")
            check(type(after) is int, "ledger balance_after_mu must be int")
            if type(delta) is int and type(after) is int:
                running += delta
                check(after == running, "ledger running balance mismatch")
        check(running == balance_mu, "ledger final balance does not match dashboard balance")
        check(
            ledger_items[0].get("balance_after_mu") == balance_mu,
            "newest ledger entry balance_after_mu should match current balance",
        )


def run_proof(base_url_override: str | None = None, keep_temp: bool = False) -> dict:
    if base_url_override is not None:
        normalized = validate_local_base_url(base_url_override)
        parsed = urlsplit(normalized)
        request_host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        base_url = f"http://{request_host}:{port}"
    else:
        port = free_port()
        request_host = "127.0.0.1"
        base_url = f"http://{request_host}:{port}"
    base_url = validate_local_base_url(base_url)

    tmpdir = tempfile.mkdtemp(prefix="enasiz-proof-")
    db_path = os.path.join(tmpdir, "proof.db")
    log_path = os.path.join(tmpdir, "server.log")
    proc: subprocess.Popen | None = None
    log_file: object | None = None
    observed_server_pids: list[int] = []
    failures: list[str] = []

    try:
        proc, log_file = start_server(db_path, port, log_path)
        launched_pid = proc.pid
        try:
            with httpx.Client(
                base_url=base_url,
                timeout=10.0,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                health = wait_health(client, proc, log_path)
                if health != {
                    "status": "ok",
                    "db_path": "proof.db",
                    "sync_mode": "FULL",
                }:
                    raise ProofError(f"unexpected /health body: {health}")

                # Wait briefly for the single-process startup log line.
                startup_pids: list[int] = []
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    log_text = read_log(log_path)
                    startup_pids = [
                        int(pid)
                        for pid in re.findall(
                            r"Started server process \[(\d+)\]", log_text
                        )
                    ]
                    if startup_pids:
                        break
                    time.sleep(0.05)
                observed_server_pids = list(startup_pids)

                seed_response = client.post(
                    "/api/admin/seed", headers={"X-Admin-Key": ADMIN_KEY}
                )
                seed_body = _require(seed_response, 200, "admin seed")
                if seed_body.get("mm_quoting") is not True:
                    raise ProofError("seed did not report mm_quoting=true")
                created_ids = seed_body.get("created_market_ids") or []
                if len(created_ids) != 4:
                    raise ProofError(f"expected 4 seeded markets, got {created_ids}")
                market_id = int(seed_body["markets"][0]["id"])
                wait_for_book_quote(client, market_id)

                auth_response = client.post(
                    "/api/auth/telegram",
                    json={"init_data": sign_init_data(PROOF_TELEGRAM_ID)},
                )
                auth_body = _require(auth_response, 200, "telegram auth")
                account_id = auth_body.get("account_id")
                token = auth_body.get("token")
                if type(account_id) is not int or not isinstance(token, str):
                    raise ProofError("auth response did not include account_id/token")
                auth_headers = {"Authorization": f"Bearer {token}"}

                order_response = client.post(
                    f"/api/markets/{market_id}/orders",
                    headers=auth_headers,
                    json={
                        "account_id": account_id,
                        "client_order_id": "local-proof-yes-1",
                        "outcome": "YES",
                        "action": "BUY",
                        "price_mu": 990,
                        "qty": 1,
                    },
                )
                order_body = _require(order_response, 200, "place proof forecast")
                fills = order_body.get("fills") or []
                if not fills:
                    raise ProofError(f"proof forecast did not fill: {order_body}")
                fill_qty = sum(int(fill["qty"]) for fill in fills)

                resolve_response = client.post(
                    f"/api/admin/markets/{market_id}/resolve",
                    headers={"X-Admin-Key": ADMIN_KEY},
                    json={"resolution": "YES"},
                )
                resolve_body = _require(resolve_response, 200, "resolve proof market")
                if resolve_body.get("resolved") is not True:
                    raise ProofError(f"proof market was not resolved: {resolve_body}")

                metrics_before = wait_matcher_quiescence(client)
                snapshot_before = db_snapshot(db_path)
                scan_counts = history_scan_counts(db_path, account_id)

                unauth = client.get("/api/me/dashboard")
                if unauth.status_code != 401:
                    failures.append(
                        f"dashboard without JWT returned {unauth.status_code}, expected 401"
                    )
                mismatch = client.get(
                    "/api/me/dashboard",
                    params={"account_id": account_id + 999_999},
                    headers=auth_headers,
                )
                if mismatch.status_code != 403:
                    failures.append(
                        f"dashboard account mismatch returned {mismatch.status_code}, expected 403"
                    )
                if mismatch.status_code == 403 and mismatch.json().get("detail") != (
                    "account_id does not match token"
                ):
                    failures.append("dashboard mismatch detail was not the expected 403 detail")

                dashboard = _require(
                    client.get(
                        "/api/me/dashboard",
                        params={"account_id": account_id},
                        headers=auth_headers,
                    ),
                    200,
                    "GET /api/me/dashboard",
                )
                history = _require(
                    client.get(
                        "/api/me/history",
                        params={"account_id": account_id, "limit": 200},
                        headers=auth_headers,
                    ),
                    200,
                    "GET /api/me/history",
                )
                ledger = _require(
                    client.get(
                        "/api/me/ledger",
                        params={"account_id": account_id, "limit": 200},
                        headers=auth_headers,
                    ),
                    200,
                    "GET /api/me/ledger",
                )

                # Exercise cursors as the UI does, without relying on one page.
                first_history = _require(
                    client.get(
                        "/api/me/history",
                        params={"account_id": account_id, "limit": 1},
                        headers=auth_headers,
                    ),
                    200,
                    "GET /api/me/history page 1",
                )
                if not first_history.get("next_cursor"):
                    failures.append("history limit=1 did not return next_cursor")
                    paged_history_items = first_history.get("items", [])
                else:
                    second_history = _require(
                        client.get(
                            "/api/me/history",
                            params={
                                "account_id": account_id,
                                "limit": 1,
                                "cursor": first_history["next_cursor"],
                            },
                            headers=auth_headers,
                        ),
                        200,
                        "GET /api/me/history page 2",
                    )
                    paged_history_items = first_history.get("items", []) + second_history.get(
                        "items", []
                    )
                    if second_history.get("next_cursor") is not None:
                        failures.append("history limit=1 page 2 still has next_cursor")
                if paged_history_items != history.get("items"):
                    failures.append("history cursor pagination did not match full page")

                paged_ledger_items: list[dict] = []
                cursor: str | None = None
                seen_cursors: set[str] = set()
                for _ in range(50):
                    params: dict[str, object] = {
                        "account_id": account_id,
                        "limit": 1,
                    }
                    if cursor is not None:
                        params["cursor"] = cursor
                    page = _require(
                        client.get(
                            "/api/me/ledger",
                            params=params,
                            headers=auth_headers,
                        ),
                        200,
                        "GET /api/me/ledger paged",
                    )
                    paged_ledger_items.extend(page.get("items", []))
                    cursor = page.get("next_cursor")
                    if cursor is None:
                        break
                    if cursor in seen_cursors:
                        failures.append("ledger cursor repeated")
                        break
                    seen_cursors.add(cursor)
                else:
                    failures.append("ledger pagination exceeded 50 pages")
                if paged_ledger_items != ledger.get("items"):
                    failures.append("ledger cursor pagination did not match full page")

                _verify_dashboard_payloads(
                    dashboard,
                    history,
                    ledger,
                    account_id,
                    market_id,
                    failures,
                )

                metrics_after = client.get("/api/debug/metrics")
                if metrics_after.status_code != 200:
                    failures.append("debug metrics unavailable after read calls")
                    metrics_after_body: dict = {}
                else:
                    metrics_after_body = metrics_after.json()
                snapshot_after = db_snapshot(db_path)

                before_matcher = metrics_before.get("matcher") or {}
                after_matcher = metrics_after_body.get("matcher") or {}
                if after_matcher.get("processed") != before_matcher.get("processed"):
                    failures.append("read endpoints changed matcher processed count")
                if after_matcher.get("queue_size") != 0:
                    failures.append("read endpoints left matcher queue non-empty")
                if after_matcher.get("pending_requotes") != 0:
                    failures.append("read endpoints created pending matcher requotes")

                if snapshot_after != snapshot_before:
                    failures.append("database content changed during dashboard/history/ledger GETs")

                log_text = read_log(log_path)
                started_process_pids = [
                    int(pid)
                    for pid in re.findall(
                        r"Started server process \[(\d+)\]", log_text
                    )
                ]
                observed_server_pids = list(started_process_pids)
                server_pid = (
                    started_process_pids[0]
                    if len(set(started_process_pids)) == 1
                    else None
                )
                server_parent_pid = parent_pid(server_pid) if server_pid is not None else None
                single_process = (
                    server_pid is not None
                    and not any(
                        pid != server_pid for pid in started_process_pids
                    )
                    and is_same_or_descendant(server_pid, launched_pid)
                    and "Started reloader process" not in log_text
                )
                if not single_process:
                    failures.append(
                        "server log did not show exactly one uvicorn server process "
                        f"descended from the launched command: log pids "
                        f"{started_process_pids}, launched pid {launched_pid}"
                    )
                if "Started reloader process" in log_text:
                    failures.append("server log shows a reloader process")

                memory = (
                    process_memory_mib(server_pid)
                    if server_pid is not None
                    else {"rss_mib": None, "peak_rss_mib": None}
                )
                table_row_counts = {
                    table: len(rows) for table, rows in snapshot_before.items()
                }
        finally:
            if proc is not None and log_file is not None:
                stop_server(proc, log_file, observed_server_pids)
                proc = None
                log_file = None

        # Integrity check after shutdown, still on the temporary DB.
        conn = sqlite3.connect(db_path)
        try:
            integrity_check = conn.execute("PRAGMA integrity_check").fetchone()[0]
            journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            conn.close()
        if integrity_check != "ok":
            failures.append(f"SQLite integrity check failed: {integrity_check}")

        summary: dict[str, object] = {
            "ok": not failures,
            "failures": failures,
            "mode": "spawned-production-run.py",
            "target": {
                "base_url": base_url,
                "host": request_host,
                "localhost_only": True,
            },
            "server": {
                "production_start_command": "python backend/run.py",
                "executed_command": [
                    sys.executable,
                    str(REPO_ROOT / "backend" / "run.py"),
                ],
                "launched_pid": launched_pid,
                "pid": server_pid,
                "server_parent_pid": server_parent_pid,
                "started_process_pids": started_process_pids,
                "single_process": single_process,
                "process_model": (
                    "one uvicorn server process (Windows venv python.exe launcher is parent only)"
                    if server_pid is not None and server_pid != launched_pid
                    else "one uvicorn server process equals the launched process"
                ),
                "rss_mib": memory.get("rss_mib"),
                "peak_rss_mib": memory.get("peak_rss_mib"),
                "health": health,
                "sync_mode": health.get("sync_mode"),
            },
            "setup": {
                "seed_created_market_ids": created_ids,
                "market_id": market_id,
                "account_id": account_id,
                "order_id": (order_body.get("order") or {}).get("id"),
                "fill_qty": fill_qty,
                "resolved": resolve_body.get("resolved"),
            },
            "checks": {
                "health_ok": health.get("status") == "ok",
                "dashboard_without_jwt_401": unauth.status_code == 401,
                "dashboard_mismatch_403": mismatch.status_code == 403,
                "dashboard_200": True,
                "history_200": True,
                "ledger_200": True,
                "history_pagination_matches": paged_history_items
                == history.get("items"),
                "ledger_pagination_matches": paged_ledger_items == ledger.get("items"),
                "matcher_processed_unchanged": after_matcher.get("processed")
                == before_matcher.get("processed"),
                "matcher_queue_idle": after_matcher.get("queue_size") == 0,
                "database_unchanged_by_reads": snapshot_after == snapshot_before,
                "single_process_started": single_process,
            },
            "history_scan": {
                "unbounded": True,
                "indexes_added": False,
                "note": (
                    "No indexes were added. get_dashboard() and get_history() replay "
                    "all per-account fills and load all RESOLVED/VOID markets before "
                    "slicing; get_history() and get_ledger() load all per-account rows "
                    "then paginate in Python; get_ledger() recomputes balance_after_mu "
                    "with a running sum over all account ledger rows."
                ),
                "row_counts": scan_counts,
                "table_row_counts": table_row_counts,
                "response_item_counts": {
                    "history": len(history.get("items") or []),
                    "ledger": len(ledger.get("items") or []),
                },
            },
            "db": {
                "integrity_check": integrity_check,
                "journal_mode": journal_mode,
                "temporary": True,
                "kept": keep_temp,
            },
        }
        if keep_temp:
            summary["temp_dir"] = tmpdir
        return summary
    except Exception as exc:
        log_tail = read_log(log_path)[-2000:] if os.path.exists(log_path) else ""
        prefix = "" if isinstance(exc, ProofError) else f"{type(exc).__name__}: "
        raise ProofError(
            f"{prefix}{exc} | server_log_tail: {log_tail}"
        ) from exc
    finally:
        if proc is not None and log_file is not None:
            stop_server(proc, log_file, observed_server_pids)
        if not keep_temp:
            shutil.rmtree(tmpdir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Start the local production server with a temp DB/fake secrets and "
            "verify the read-only dashboard endpoints. Non-localhost URLs are refused."
        )
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help=(
            "optional http://localhost or http://127.0.0.1 URL/port for the spawned "
            "local server; any non-localhost URL is refused"
        ),
    )
    parser.add_argument(
        "--keep-temp",
        action="store_true",
        help="keep the temporary DB/log directory for inspection",
    )
    args = parser.parse_args(argv)
    if args.base_url is not None:
        try:
            validate_local_base_url(args.base_url)
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return 2
    try:
        summary = run_proof(args.base_url, keep_temp=args.keep_temp)
    except Exception as exc:
        print(
            json.dumps(
                {"ok": False, "error": f"{type(exc).__name__}: {exc}"},
                indent=2,
                ensure_ascii=False,
            )
        )
        return 1
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if summary.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
