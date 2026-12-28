# Enasiz backend: load and crash experiment report

All numbers below were observed on the machine described here, on 2026-12-28, by running
the two scripts in `backend/load/` against a real uvicorn subprocess (one worker) using a
fresh SQLite database in `WAL` mode with `PRAGMA synchronous=FULL` and `BEGIN IMMEDIATE`
for every money write. No number is estimated or extrapolated.

Environment:

- OS: Microsoft Windows 11 Pro 10.0.26300
- CPU: 12th Gen Intel(R) Core(TM) i7-1255U (10 cores / 12 logical processors)
- RAM: 7.7 GB
- Python 3.12.10, SQLite 3.49.1, uvicorn 0.58.0
- Server command (from `backend/`): `python -m uvicorn app.main:app --host 127.0.0.1 --port <free> --workers 1 --log-level warning`
- App config for both runs: `DEMO_DEPOSITS_ENABLED=true`, `DEBUG_METRICS=true`, MM bot enabled

## Headline: load run with SQLite `synchronous=FULL`

Command (run from `backend/`):

```powershell
.\.venv\Scripts\python.exe load\run_load.py --duration 10 --workers 16 --seed 42
```

Exit code: `0` (`"ok": true`)

| Metric | Observed |
|---|---|
| Requested duration / measured elapsed | 10.0 s / 10.521 s |
| Workers (one JWT user each) | 16 |
| Total HTTP requests | 342 |
| Throughput (all requests) | 32.5 req/s |
| Orders placed (`POST /markets/{id}/orders` -> 200) | 251 (23.9 orders/s) |
| Orders filled (sum of fills returned by order responses) | 146 |
| Cancels (-> 200) | 44 |
| Order book reads (-> 200) | 24 |
| Portfolio reads (-> 200) | 23 |
| HTTP statuses | `200`: 342 (no 4xx/5xx, no 503) |
| Transport errors | 0 |
| Latency p50 | 534.19 ms |
| Latency p95 | 816.40 ms |
| Latency p99 | 881.94 ms |
| Latency max | 920.24 ms |
| Matcher processed delta during window | 396 |
| Matcher queue size at end / maxsize | 0 / 1000 |
| Pending requotes at end / worker alive | 0 / 1 |
| `busy_retries` / `busy_failures` (`/debug/metrics` db counters) | 0 / 0 |
| `PRAGMA integrity_check` after shutdown | `ok` |
| `PRAGMA journal_mode` | `wal` |
| Invariant problems after shutdown (`app.invariants`) | none (`[]`) |

`delta_matcher_processed` (396) is larger than the 295 client order/cancel requests
because the matcher queue also processes internal bot requotes (`MM_REQUOTE`) triggered
after trades (146 fills). The queue drained to 0 and no command failed or was lost.

Verbatim script output:

```json
{
  "config": {
    "duration_s": 10.0,
    "workers": 16,
    "seed": 42,
    "sync_mode": "FULL",
    "journal_mode": "wal",
    "server": "uvicorn --workers 1 (single asyncio.Queue + single matcher worker)"
  },
  "throughput": {
    "elapsed_s": 10.521,
    "total_requests": 342,
    "requests_per_s": 32.5,
    "orders_placed_200": 251,
    "orders_placed_per_s": 23.9,
    "cancels_200": 44,
    "fills": 146,
    "open_orders_resting_at_end_estimate": 159
  },
  "latency_ms": {
    "count": 342,
    "p50": 534.19,
    "p95": 816.4,
    "p99": 881.94,
    "max": 920.24
  },
  "statuses": {
    "200": 342
  },
  "statuses_by_kind": {
    "place": {
      "200": 251
    },
    "cancel": {
      "200": 44
    },
    "book": {
      "200": 24
    },
    "portfolio": {
      "200": 23
    }
  },
  "transport_errors": {},
  "debug_metrics": {
    "delta_matcher_processed": 396,
    "db_before": {
      "busy_retries": 0,
      "busy_failures": 0
    },
    "db_after": {
      "busy_retries": 0,
      "busy_failures": 0
    },
    "final_matcher": {
      "processed": 397,
      "queue_size": 0,
      "queue_maxsize": 1000,
      "pending_requotes": 0,
      "worker_alive": 1
    }
  },
  "db": {
    "integrity_check": "ok",
    "journal_mode": "wal",
    "invariant_problems": [],
    "path": "<temp dir>\\enasiz-load-nvxgzkpo\\load.db"
  },
  "ok": true
}
```

Note on the load shape: every user starts with only the 1,000,000 mu welcome grant, and
the 16 workers issue sequential requests each, so the 16 concurrent callers queue behind
the single matcher worker. 342 requests over 10.5 s on this laptop reflects the full
durability cost (`synchronous=FULL` fsync per committed transaction) on this machine.

## Crash run with SQLite `synchronous=FULL`

Command (run from `backend/`):

```powershell
.\.venv\Scripts\python.exe load\crash_test.py --workers 6 --crash-after 1.5 --seed 99
```

Exit code: `0` (`"ok": true`)

What happened: 6 concurrent users placed orders while the script hard-killed the uvicorn
server process with `Popen.kill()` (no graceful shutdown) after 1.5 s. The server was
restarted on the same database file, and every attempted `client_order_id` (both
acknowledged and in-flight) was retried with its original payload.

| Check | Observed |
|---|---|
| Client order attempts recorded before kill | 36 |
| Responses acknowledged before kill | 30 (`200`) |
| In-flight requests cut by kill | 6 (`transport:ReadError`) |
| Server exit code after hard kill | 1 |
| Kill termination time | 0.011 s |
| Retried attempts after restart | 36, all returned `200` |
| Acknowledged responses replayed byte-for-byte identical | 30 / 30 |
| Second retry of each payload identical to first retry | 36 / 36 |
| Duplicate `(account_id, client_order_id)` rows | 0 |
| Missing order rows for attempted ids | 0 |
| Orders without exactly one `ORDER_RESERVE` ledger entry | 0 |
| Duplicate ledger refs | 0 |
| Post-restart service: health / new orders / resting order / cancel / resolve / book | `200` / `200`,`200` / `200` / `200` (`cancelled: true`) / `200` (`resolved: true`) / `200` |
| Final DB rows | 89 orders, 21 trades, 185 ledger entries |
| `PRAGMA integrity_check` | `ok` |
| `PRAGMA journal_mode` | `wal` |
| Invariant problems (`app.invariants`) | none (`[]`) |

Interpretation of the observed recovery: the 30 acknowledged writes survived the kill
unchanged; the 6 in-flight requests were resolved exactly once when retried (each
`client_order_id` produced exactly one order row and exactly one reserve debit), and
balances/positions/collateral stayed consistent with the ledger invariants after restart,
new orders, a cancel and a market resolution.

Verbatim script output:

```json
{
  "config": {
    "workers": 6,
    "seed": 99,
    "crash_after_s": 1.5,
    "kill_method": "Popen.kill() (hard terminate, no graceful shutdown)",
    "db_engine": "SQLite WAL, synchronous=FULL"
  },
  "crash": {
    "attempts_recorded": 36,
    "acknowledged_before_crash": 30,
    "crash_after_s": 1.5,
    "kill_terminate_s": 0.011,
    "client_observed": {
      "200": 30,
      "transport:ReadError": 6
    },
    "exit_code": 1
  },
  "recovery": {
    "retried_attempts": 36,
    "retry_200": 36,
    "retry_failures": [],
    "acknowledged_before_crash": 30,
    "replay_exactly_matched_ack": 30,
    "replay_mismatch_cids": [],
    "double_retry_mismatches": [],
    "orders_rows_for_attempted_cids": 36,
    "missing_rows": [],
    "duplicate_client_ids": 0,
    "orders_without_single_reserve_entry": 0,
    "duplicate_ledger_refs": 0
  },
  "post_restart_ops": {
    "health_after_restart": 200,
    "metrics_after_restart": 200,
    "new_order_a": 200,
    "new_order_b": 200,
    "resting_order": 200,
    "cancel": 200,
    "cancel_body": true,
    "resolve": 200,
    "resolve_body": true,
    "book_after": 200
  },
  "db": {
    "integrity_check": "ok",
    "journal_mode": "wal",
    "invariant_problems": [],
    "total_orders": 89,
    "total_trades": 21,
    "total_ledger_entries": 185,
    "path": "<temp dir>\\enasiz-crash-rkc5xczu\\crash.db"
  },
  "problems": [],
  "ok": true
}
```

## Optional comparison: `synchronous=NORMAL`

Not run, and no NORMAL-mode numbers are claimed here. The prototype keeps
`PRAGMA synchronous=FULL` hardcoded for every connection in `app/db.py` as a durability
requirement, so there is no switch to run the same end-to-end stack in NORMAL mode. The
headline numbers above are the FULL-sync numbers only.

## Reproduce

From `backend/`:

```powershell
.\.venv\Scripts\python.exe load\run_load.py --duration 10 --workers 16 --seed 42
.\.venv\Scripts\python.exe load\crash_test.py --workers 6 --crash-after 1.5 --seed 99
```

Both scripts create a fresh temporary SQLite DB, start a real single-worker uvicorn
server, and exit non-zero if invariants fail, if requests error unexpectedly, or if the
crash-recovery checks fail. `pytest` also runs short smoke versions of both scripts in
`tests/test_load_scripts.py`.
