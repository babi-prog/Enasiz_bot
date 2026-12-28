#!/usr/bin/env python
"""Hard-crash experiment against a real single-worker uvicorn server.

Starts the app, drives concurrent order placement, kills the server process with
``Popen.kill()`` (no graceful shutdown) while requests are in flight, restarts it on the
same SQLite DB, then retries every attempted client_order_id with its original payload.
Checks: WAL recovery, invariants, idempotent replay (acknowledged responses are returned
unchanged), one order row and one reserve entry per client_order_id, and normal service
after restart (new orders, cancel, resolve).

Run from backend/:
    .\\.venv\\Scripts\\python.exe load\\crash_test.py
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import random
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter
from pathlib import Path

LOAD_DIR = Path(__file__).resolve().parent
BACKEND_DIR = LOAD_DIR.parent
for p in (str(LOAD_DIR), str(BACKEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import httpx  # noqa: E402
from run_load import (  # noqa: E402
    ADMIN_KEY,
    db_checks,
    free_port,
    login,
    start_server,
    stop_server,
    wait_health,
)


def _market_body() -> dict[str, str]:
    return {
        "question": "Crash test market?",
        "resolution_source": "crash test source A",
        "fallback_source": "crash test source B",
    }


def _acked_db_state_before_retry(
    db_path: str, acked: dict[str, dict[str, object]]
) -> dict[str, object]:
    """Verify every acknowledged order is fully persisted before any retry is sent."""
    conn = sqlite3.connect(db_path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    present = 0
    missing: list[str] = []
    mismatched: list[str] = []
    try:
        for cid in sorted(acked):
            rec = acked[cid]
            payload = rec["payload"]
            response = rec["response"]
            rows = conn.execute(
                "SELECT * FROM orders WHERE account_id = ? AND client_order_id = ?",
                (payload["account_id"], cid),
            ).fetchall()
            if len(rows) != 1:
                missing.append(cid)
                continue
            row = rows[0]
            ok = True
            expected_order = response.get("order", {})
            assert isinstance(expected_order, dict)
            # Immutable identity fields must match; remaining/reserved_mu/status may have
            # legitimately changed after the ack due to later fills or cancels.
            for key in (
                "id",
                "account_id",
                "market_id",
                "client_order_id",
                "outcome",
                "action",
                "price_mu",
                "qty",
                "seq",
            ):
                if key in expected_order and row[key] != expected_order[key]:
                    ok = False
                    break
            try:
                stored_result = json.loads(row["result_json"])
            except (TypeError, ValueError):
                stored_result = None
            if stored_result != response:
                ok = False
            reserve = conn.execute(
                "SELECT account_id, delta_mu, kind FROM ledger_entries WHERE ref = ?",
                (f"reserve:{row['id']}",),
            ).fetchall()
            expected_reserve = (
                payload["account_id"],
                -int(payload["price_mu"]) * int(payload["qty"]),
                "ORDER_RESERVE",
            )
            if [tuple(r) for r in reserve] != [expected_reserve]:
                ok = False
            if ok:
                present += 1
            else:
                mismatched.append(cid)
    finally:
        conn.close()
    return {
        "checked": len(acked),
        "present": present,
        "missing": missing,
        "mismatched": mismatched,
    }


def run_crash(args: argparse.Namespace) -> dict[str, object]:
    tmpdir = tempfile.mkdtemp(prefix="enasiz-crash-")
    db_path = os.path.abspath(args.db or os.path.join(tmpdir, "crash.db"))
    port1 = args.port or free_port()
    base1 = f"http://127.0.0.1:{port1}"

    proc = start_server(db_path, port1, os.path.join(tmpdir, "server1.log"))
    try:
        wait_health(base1, proc)
        with httpx.Client(base_url=base1, timeout=10.0) as admin:
            r = admin.post(
                "/api/admin/markets", json=_market_body(), headers={"X-Admin-Key": ADMIN_KEY}
            )
            r.raise_for_status()
            market_id = int(r.json()["id"])

        users = [login(base1, 820_000 + i) for i in range(args.workers)]

        attempts: list[dict[str, object]] = []
        acked: dict[str, dict[str, object]] = {}
        lock = threading.Lock()
        stop_event = threading.Event()
        response_counts: Counter[str] = Counter()
        ready = threading.Barrier(args.workers + 1)

        def worker(idx: int) -> None:
            account_id, token = users[idx]
            rng = random.Random(args.seed + idx)
            headers = {"Authorization": f"Bearer {token}"}
            seq = 0
            with httpx.Client(base_url=base1, timeout=5.0, headers=headers) as client:
                ready.wait()
                while not stop_event.is_set():
                    seq += 1
                    outcome = rng.choice(["YES", "NO"])
                    price = rng.randrange(250, 750, 10)
                    qty = rng.randint(1, 5)
                    cid = f"crash-w{idx}-{seq}"
                    payload = {
                        "account_id": account_id,
                        "client_order_id": cid,
                        "outcome": outcome,
                        "action": "BUY",
                        "price_mu": price,
                        "qty": qty,
                    }
                    with lock:
                        attempts.append(
                            {
                                "account_id": account_id,
                                "token": token,
                                "client_order_id": cid,
                                "payload": payload,
                            }
                        )
                    try:
                        resp = client.post(
                            f"/api/markets/{market_id}/orders", json=payload
                        )
                        if resp.status_code == 200:
                            with lock:
                                acked[cid] = {
                                    "payload": payload,
                                    "response": resp.json(),
                                }
                                response_counts["200"] += 1
                        else:
                            with lock:
                                response_counts[str(resp.status_code)] += 1
                    except httpx.HTTPError as exc:
                        with lock:
                            response_counts[f"transport:{type(exc).__name__}"] += 1
                        if stop_event.is_set():
                            break

        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = [pool.submit(worker, i) for i in range(args.workers)]
            ready.wait()
            time.sleep(args.crash_after)
            kill_at = time.perf_counter()
            proc.kill()  # hard crash: TerminateProcess on Windows, SIGKILL elsewhere
            proc.wait(timeout=10)
            stop_event.set()
            for fut in futures:
                fut.result()
            kill_elapsed = time.perf_counter() - kill_at
    finally:
        stop_server(proc)

    crash_snapshot = {
        "attempts_recorded": len(attempts),
        "acknowledged_before_crash": len(acked),
        "crash_after_s": args.crash_after,
        "kill_terminate_s": round(kill_elapsed, 3),
        "client_observed": dict(sorted(response_counts.items())),
        "exit_code": proc.returncode,
    }

    # ---- Invariant gate BEFORE any retry: every acknowledged order must already be
    # durably present in SQLite (order row + stored result + reserve entry).
    pre_retry = _acked_db_state_before_retry(db_path, acked)
    if pre_retry["missing"] or pre_retry["mismatched"]:
        raise AssertionError(
            "acknowledged orders not fully persisted before retry: "
            f"missing={pre_retry['missing'][:5]} "
            f"mismatched={pre_retry['mismatched'][:5]}"
        )

    # ---- Restart on the same DB (fresh process, same port family).
    port2 = free_port()
    base2 = f"http://127.0.0.1:{port2}"
    proc2 = start_server(db_path, port2, os.path.join(tmpdir, "server2.log"))
    retry_ok = 0
    replay_matches_ack = 0
    replay_mismatch_cids: list[str] = []
    retry_failures: list[dict[str, object]] = []
    double_retry_mismatch: list[str] = []
    post_ops: dict[str, object] = {}
    try:
        wait_health(base2, proc2)
        with httpx.Client(base_url=base2, timeout=10.0) as client:
            health = client.get("/health")
            metrics = client.get("/api/debug/metrics")
            post_ops["health_after_restart"] = health.status_code
            post_ops["metrics_after_restart"] = metrics.status_code

            # Retry every attempted payload (acknowledged, in-flight or never sent).
            first_results: dict[str, dict[str, object]] = {}
            for rec in attempts:
                cid = str(rec["client_order_id"])
                headers = {"Authorization": f"Bearer {rec['token']}"}
                payload = rec["payload"]
                r1 = client.post(
                    f"/api/markets/{market_id}/orders", json=payload, headers=headers
                )
                if r1.status_code != 200:
                    retry_failures.append({"cid": cid, "status": r1.status_code})
                    continue
                body1 = r1.json()
                retry_ok += 1
                first_results[cid] = body1
                if cid in acked:
                    if body1 == acked[cid]["response"]:
                        replay_matches_ack += 1
                    else:
                        replay_mismatch_cids.append(cid)
                r2 = client.post(
                    f"/api/markets/{market_id}/orders", json=payload, headers=headers
                )
                if r2.status_code != 200 or r2.json() != body1:
                    double_retry_mismatch.append(cid)

            # Post-restart service: new orders, cancel, resolve.
            aid0, tok0 = users[0]
            aid1, tok1 = users[1]
            h0 = {"Authorization": f"Bearer {tok0}"}
            h1 = {"Authorization": f"Bearer {tok1}"}
            r_a = client.post(
                f"/api/markets/{market_id}/orders",
                json={
                    "account_id": aid0,
                    "client_order_id": f"post-{uuid.uuid4().hex[:8]}",
                    "outcome": "YES",
                    "action": "BUY",
                    "price_mu": 600,
                    "qty": 2,
                },
                headers=h0,
            )
            r_b = client.post(
                f"/api/markets/{market_id}/orders",
                json={
                    "account_id": aid1,
                    "client_order_id": f"post-{uuid.uuid4().hex[:8]}",
                    "outcome": "NO",
                    "action": "BUY",
                    "price_mu": 600,
                    "qty": 2,
                },
                headers=h1,
            )
            r_rest = client.post(
                f"/api/markets/{market_id}/orders",
                json={
                    "account_id": aid0,
                    "client_order_id": f"post-{uuid.uuid4().hex[:8]}",
                    "outcome": "YES",
                    "action": "BUY",
                    "price_mu": 10,
                    "qty": 1,
                },
                headers=h0,
            )
            rest_ok = r_rest.status_code == 200
            rest_id = r_rest.json()["order"]["id"] if rest_ok else None
            if rest_id is not None:
                r_cancel = client.post(
                    f"/api/markets/{market_id}/orders/{rest_id}/cancel",
                    json={"account_id": aid0},
                    headers=h0,
                )
            else:
                r_cancel = None
            r_resolve = client.post(
                f"/api/admin/markets/{market_id}/resolve",
                json={"resolution": "VOID"},
                headers={"X-Admin-Key": ADMIN_KEY},
            )
            post_ops.update(
                {
                    "new_order_a": r_a.status_code,
                    "new_order_b": r_b.status_code,
                    "resting_order": r_rest.status_code,
                    "cancel": r_cancel.status_code if r_cancel is not None else None,
                    "cancel_body": r_cancel.json().get("cancelled")
                    if r_cancel is not None
                    else None,
                    "resolve": r_resolve.status_code,
                    "resolve_body": r_resolve.json().get("resolved")
                    if r_resolve.status_code == 200
                    else None,
                    "book_after": client.get(f"/api/markets/{market_id}/book").status_code,
                }
            )
    finally:
        stop_server(proc2)

    # ---- SQLite-level post-crash checks on the DB file.
    conn = sqlite3.connect(db_path)
    try:
        cids = {str(rec["client_order_id"]) for rec in attempts}
        placeholders = ",".join("?" for _ in cids)
        order_rows = conn.execute(
            f"SELECT id, account_id, client_order_id, price_mu, qty FROM orders "
            f"WHERE client_order_id IN ({placeholders})",
            tuple(cids),
        ).fetchall()
        duplicate_cids = conn.execute(
            "SELECT COUNT(*) FROM (SELECT account_id, client_order_id FROM orders "
            "GROUP BY account_id, client_order_id HAVING COUNT(*) > 1)"
        ).fetchone()[0]
        reserve_counts = conn.execute(
            "SELECT o.id, COUNT(le.id) FROM orders o LEFT JOIN ledger_entries le "
            "ON le.ref = 'reserve:' || o.id "
            "WHERE o.client_order_id IN (" + placeholders + ") GROUP BY o.id",
            tuple(cids),
        ).fetchall()
        ledger_dup_refs = conn.execute(
            "SELECT COUNT(*) FROM (SELECT ref FROM ledger_entries GROUP BY ref "
            "HAVING COUNT(*) > 1)"
        ).fetchone()[0]
        total_orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        total_trades = conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0]
        total_entries = conn.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0]
    finally:
        conn.close()

    missing_rows = sorted(cids - {row[2] for row in order_rows})
    bad_reserves = sorted(
        row[0] for row in reserve_counts if row[1] != 1
    )
    checks = db_checks(db_path)

    problems: list[str] = []
    if crash_snapshot["attempts_recorded"] == 0:
        problems.append("no order attempts were recorded before the crash")
    if retry_failures:
        problems.append(f"{len(retry_failures)} retries failed")
    if missing_rows:
        problems.append(f"{len(missing_rows)} client_order_id rows missing")
    if replay_mismatch_cids:
        problems.append(
            f"{len(replay_mismatch_cids)} acknowledged responses changed on replay"
        )
    if double_retry_mismatch:
        problems.append(f"{len(double_retry_mismatch)} double-retries differed")
    if duplicate_cids:
        problems.append(f"{duplicate_cids} duplicate (account_id, client_order_id) rows")
    if bad_reserves:
        problems.append(f"{len(bad_reserves)} orders without exactly one reserve entry")
    if ledger_dup_refs:
        problems.append(f"{ledger_dup_refs} duplicate ledger refs")
    if checks["integrity_check"] != "ok":
        problems.append(f"integrity_check={checks['integrity_check']}")
    if checks["journal_mode"] != "wal":
        problems.append(f"journal_mode={checks['journal_mode']}")
    if checks["invariant_problems"]:
        problems.append(f"invariant problems: {checks['invariant_problems'][:5]}")
    if post_ops.get("health_after_restart") != 200:
        problems.append("health failed after restart")
    for key in ("new_order_a", "new_order_b", "resting_order"):
        if post_ops.get(key) != 200:
            problems.append(f"{key} returned {post_ops.get(key)}")
    if post_ops.get("cancel_body") is not True:
        problems.append("cancel after restart failed")
    if post_ops.get("resolve_body") is not True:
        problems.append("resolve after restart failed")

    summary: dict[str, object] = {
        "config": {
            "workers": args.workers,
            "seed": args.seed,
            "crash_after_s": args.crash_after,
            "kill_method": "Popen.kill() (hard terminate, no graceful shutdown)",
            "db_engine": "SQLite WAL, synchronous=FULL",
        },
        "crash": crash_snapshot,
        "recovery": {
            "acked_checked_in_db_before_retry": pre_retry["checked"],
            "acked_present_in_db_before_retry": pre_retry["present"],
            "acked_missing_in_db_before_retry": pre_retry["missing"][:5],
            "acked_mismatched_in_db_before_retry": pre_retry["mismatched"][:5],
            "retried_attempts": len(attempts),
            "retry_200": retry_ok,
            "retry_failures": retry_failures[:5],
            "acknowledged_before_crash": len(acked),
            "replay_exactly_matched_ack": replay_matches_ack,
            "replay_mismatch_cids": replay_mismatch_cids[:5],
            "double_retry_mismatches": double_retry_mismatch[:5],
            "orders_rows_for_attempted_cids": len(order_rows),
            "missing_rows": missing_rows[:5],
            "duplicate_client_ids": duplicate_cids,
            "orders_without_single_reserve_entry": len(bad_reserves),
            "duplicate_ledger_refs": ledger_dup_refs,
        },
        "post_restart_ops": post_ops,
        "db": {
            "integrity_check": checks["integrity_check"],
            "journal_mode": checks["journal_mode"],
            "invariant_problems": checks["invariant_problems"],
            "total_orders": total_orders,
            "total_trades": total_trades,
            "total_ledger_entries": total_entries,
            "path": db_path,
        },
        "problems": problems,
        "ok": not problems,
    }
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Enasiz backend crash experiment")
    parser.add_argument("--workers", type=int, default=6, help="concurrent writers")
    parser.add_argument(
        "--crash-after", type=float, default=1.5, help="seconds of traffic before kill"
    )
    parser.add_argument("--seed", type=int, default=99, help="RNG seed")
    parser.add_argument("--db", default=None, help="optional DB path (default: temp DB)")
    parser.add_argument("--port", type=int, default=0, help="optional first port")
    args = parser.parse_args()
    summary = run_crash(args)
    print(json.dumps(summary, indent=2, sort_keys=False))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
