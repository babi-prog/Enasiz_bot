# Enasiz backend: load and crash experiment report

All numbers below were observed on the machine described here, on 2026-12-28, by running
the scripts in `backend/load/` against a real uvicorn subprocess (one worker) using a
fresh SQLite database in `WAL` mode with `BEGIN IMMEDIATE` for every money write. No
number is estimated or extrapolated. The machine is a shared Windows laptop and showed
significant run-to-run variance; raw per-run values are listed so the comparison is
transparent.

Environment:

- OS: Microsoft Windows 11 Pro 10.0.26300
- CPU: 12th Gen Intel(R) Core(TM) i7-1255U (10 cores / 12 logical processors)
- RAM: 7.7 GB
- Python 3.12.10, SQLite 3.49.1, uvicorn 0.58.0
- Server command (from `backend/`): `python -m uvicorn app.main:app --host 127.0.0.1 --port <free> --workers 1 --log-level warning`
- App config for load runs: `DEMO_DEPOSITS_ENABLED=true`, `DEBUG_METRICS=true`, MM bot enabled

## Experiment tooling added for this comparison

- `SQLITE_SYNCHRONOUS` env var selects the SQLite `PRAGMA synchronous` value: `FULL`
  (default) or `NORMAL`. Every connection applies the selected mode. Invalid values
  fail fast with `ValueError`. `app/config.py::Settings.sqlite_synchronous` exposes the
  parsed value; `/debug/metrics` reports `db.synchronous` as observed by the server.
- `/debug/metrics` now includes timing breakdowns (all milliseconds):
  - `matcher.queue_wait_ms`: enqueue -> worker start wait.
  - `matcher.exec_ms`: worker execution of a queued command (`process_command` in the
    worker thread, including its DB transaction).
  - `db.tx_open_ms`: `connect()` + `BEGIN IMMEDIATE`/`BEGIN` (connection setup, pragmas,
    begin).
  - `db.tx_exec_ms`: time inside the transaction callback (`fn(conn)`).
  - `db.tx_commit_ms`: time inside `COMMIT` (includes WAL write + fsync under `FULL`; the
    measured commit/fsync component).
  - `db.tx_total_ms`: whole `run_tx` call (open + exec + commit).
  Each entry has `count`, `sum_ms`, `avg_ms`, `max_ms` (cumulative since process start).
  `load/run_load.py` snapshots before/after the traffic window and reports window means
  from counter deltas in `timing_window` (`max_ms_lifetime` is cumulative).
- `load/run_load.py --sync-mode FULL|NORMAL` passes the mode to the server subprocess
  and verifies the server-reported mode matches.

## Durability tradeoff (stated plainly)

With `PRAGMA synchronous=FULL` (the default and the production setting), SQLite fsyncs
the WAL on every commit, so an acknowledged commit survives an OS crash or power loss
(assuming honest storage). With `synchronous=NORMAL`, SQLite skips that per-commit WAL
fsync: commits are still written to the OS page cache and still survive an application
or process crash (a killed process does not lose acknowledged commits; WAL recovery
replays them), **but on an OS crash or power loss the last committed transactions since
the most recent WAL sync/checkpoint can be lost**. The database remains consistent
(no corruption is implied), but recently acknowledged money movements may be rolled
back. This is why `NORMAL` is only an experiment knob here and `FULL` remains the
default.

## FULL vs NORMAL comparison

Identical parameters for every run: `--duration 10 --workers 16 --seed 42`, same
fresh-temp-DB-per-run setup, one server worker. 8 runs per mode were collected
(interleaved). One FULL run (#2) hit a host stall: the client threads were paused long
enough to produce 16 `ReadTimeout` transport errors and exit code 1; its SQLite
`integrity_check` was still `ok` and it had 0 invariant problems, but it is excluded
from the median table and shown in the per-run table. All other FULL runs (7) and all
NORMAL runs (8) completed with `ok=true`, zero transport errors and all HTTP 200.

Medians across the clean runs (rule: `ok=true` and zero transport errors; range in
parentheses):

| Metric | FULL (n=7) | NORMAL (n=8) |
|---|---|---|
| Requests/s | 33.6 (10.8 - 52.1) | 33.35 (10.8 - 50.7) |
| Orders placed/s (`200` calls) | 24.5 (7.8 - 37.9) | 24.35 (7.9 - 36.6) |
| HTTP latency p50 ms | 506.23 (329.32 - 1616.57) | 506.61 (335.84 - 1561.99) |
| HTTP latency p95 ms | 697.38 (482.9 - 2213.66) | 708.81 (471.84 - 2573.68) |
| HTTP latency p99 ms | 810.16 (537.68 - 2370.12) | 812.66 (595.45 - 2707.19) |
| Queue wait avg ms | 498.97 (327.32 - 1569.95) | 504.71 (337.68 - 1504.95) |
| Matcher exec avg ms | 25.78 (17.1 - 88.42) | 26.23 (17.51 - 83.12) |
| DB tx open avg ms | 11.71 (8.10 - 51.19) | 11.89 (8.33 - 42.82) |
| DB tx exec avg ms | 2.26 (1.52 - 6.16) | 2.2 (1.48 - 3.39) |
| DB tx commit/fsync avg ms | 4.48 (3.15 - 8.37) | 3.15 (2.32 - 13.71) |
| DB tx total avg ms | 18.69 (12.78 - 65.74) | 17.4 (12.18 - 59.93) |
| Invariant problems | 0 in all 7 runs | 0 in all 8 runs |
| `PRAGMA integrity_check` | `ok` in all 7 runs | `ok` in all 8 runs |
| `PRAGMA journal_mode` | `wal` in all 7 runs | `wal` in all 8 runs |
| `busy_retries` / `busy_failures` | 0 / 0 in all runs | 0 / 0 in all runs |

What the numbers show on this machine:

- End-to-end throughput and latency were effectively the same for FULL and NORMAL:
  the medians differ by less than the run-to-run range, and the queue wait (~500 ms
  median for 16 concurrent clients behind one matcher worker) dominates client latency.
- The measured commit/fsync time was lower under NORMAL (median per-run average
  3.15 ms vs 4.48 ms), and `db.tx_total_ms` was slightly lower (17.4 vs 18.69 ms), but
  that saving is small relative to the rest of each transaction: opening a connection
  and running the per-connection pragmas averaged ~11.7-11.9 ms, and the transaction
  body averaged ~2.2-2.3 ms. This breakdown was measured only, no refactor was done.
- A single pair of adjacent clean runs (FULL #6 vs NORMAL #6) was: 49.2 vs 47.9 req/s,
  35.4 vs 34.5 orders/s, p50 338.68 vs 347.16 ms, p95 532.23 vs 511.45 ms, p99 563.93 vs
  626.67 ms, commit avg 3.212 vs 2.781 ms, both invariant-clean.

### Per-run observed values (all 16 runs)

| Run | ok | elapsed s | requests | req/s | orders | orders/s | fills | p50 ms | p95 ms | p99 ms | queue avg ms | matcher exec avg ms | tx open avg ms | tx exec avg ms | commit avg ms | invariants | integrity |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| FULL #1 | true | 10.355 | 540 | 52.1 | 392 | 37.9 | 218 | 329.32 | 482.9 | 537.68 | 327.316 | 17.1 | 8.101 | 1.53 | 3.148 | 0 | ok |
| FULL #2 | false | 16.501 | 29 | 1.8 | 9 | 0.5 | 4 | 624.54 | 5332.84 | 6478.32 | 4869.871 | 1309.842 | 360.375 | 1.918 | 203.518 | 0 | ok |
| FULL #3 | true | 10.51 | 353 | 33.6 | 258 | 24.5 | 152 | 506.23 | 697.38 | 854.47 | 498.969 | 25.783 | 11.71 | 2.262 | 4.71 | 0 | ok |
| FULL #4 | true | 11.441 | 123 | 10.8 | 89 | 7.8 | 42 | 1616.57 | 2213.66 | 2370.12 | 1569.947 | 88.416 | 51.192 | 6.164 | 8.366 | 0 | ok |
| FULL #5 | true | 10.429 | 495 | 47.5 | 357 | 34.2 | 193 | 347.86 | 578.7 | 721.95 | 363.09 | 18.826 | 8.622 | 1.571 | 3.444 | 0 | ok |
| FULL #6 | true | 10.353 | 509 | 49.2 | 366 | 35.4 | 209 | 338.68 | 532.23 | 563.93 | 350.047 | 18.081 | 8.745 | 1.519 | 3.212 | 0 | ok |
| FULL #7 | true | 10.346 | 323 | 31.2 | 238 | 23.0 | 132 | 569.37 | 757.06 | 810.16 | 539.513 | 27.96 | 13.737 | 2.447 | 4.475 | 0 | ok |
| FULL #8 | true | 10.52 | 289 | 27.5 | 214 | 20.3 | 120 | 610.87 | 953.23 | 1034.19 | 618.131 | 31.733 | 14.829 | 2.884 | 5.442 | 0 | ok |
| NORMAL #1 | true | 10.63 | 355 | 33.4 | 261 | 24.6 | 144 | 498.49 | 729.23 | 797.59 | 496.581 | 25.826 | 12.131 | 2.201 | 3.06 | 0 | ok |
| NORMAL #2 | true | 12.384 | 134 | 10.8 | 98 | 7.9 | 57 | 1561.99 | 2573.68 | 2707.19 | 1504.952 | 83.121 | 42.822 | 3.388 | 13.706 | 0 | ok |
| NORMAL #3 | true | 11.03 | 239 | 21.7 | 182 | 16.5 | 102 | 698.94 | 1522.72 | 1911.91 | 779.066 | 40.548 | 17.939 | 2.206 | 7.36 | 0 | ok |
| NORMAL #4 | true | 10.449 | 530 | 50.7 | 382 | 36.6 | 217 | 335.84 | 471.84 | 595.45 | 337.681 | 17.509 | 8.325 | 1.538 | 2.316 | 0 | ok |
| NORMAL #5 | true | 10.347 | 451 | 43.6 | 324 | 31.3 | 187 | 356.93 | 688.39 | 827.73 | 395.179 | 20.088 | 9.861 | 1.771 | 2.499 | 0 | ok |
| NORMAL #6 | true | 10.375 | 497 | 47.9 | 358 | 34.5 | 200 | 347.16 | 511.45 | 626.67 | 359.044 | 18.672 | 9.911 | 1.48 | 2.781 | 0 | ok |
| NORMAL #7 | true | 10.412 | 335 | 32.2 | 246 | 23.6 | 139 | 514.72 | 775.39 | 871.6 | 524.486 | 27.139 | 12.069 | 2.342 | 3.242 | 0 | ok |
| NORMAL #8 | true | 10.615 | 353 | 33.3 | 256 | 24.1 | 142 | 535.35 | 677.52 | 725.79 | 512.838 | 26.628 | 11.717 | 2.294 | 3.393 | 0 | ok |

FULL #2 detail: `statuses {"200": 13}`, `transport_errors {"ReadTimeout": 16}`,
`ok=false`, exit code 1; after shutdown `integrity_check=ok`, `journal_mode=wal`,
`invariant_problems=[]`. The run was distorted by a host-level stall (max single
commit 2858.269 ms, max connection open 5690.503 ms); the database state itself was
valid. All 8 NORMAL runs passed the stop condition (invariants clean, integrity ok).

### Verbatim outputs: back-to-back clean pair FULL #6 and NORMAL #6

Commands:

```powershell
.\.venv\Scripts\python.exe load\run_load.py --sync-mode FULL --duration 10 --workers 16 --seed 42
.\.venv\Scripts\python.exe load\run_load.py --sync-mode NORMAL --duration 10 --workers 16 --seed 42
```

FULL #6 (exit 0):

```json
{
  "config": {
    "duration_s": 10.0,
    "workers": 16,
    "seed": 42,
    "sqlite_synchronous_requested": "FULL",
    "sync_mode": "FULL",
    "journal_mode": "wal",
    "server": "uvicorn --workers 1 (single asyncio.Queue + single matcher worker)"
  },
  "throughput": {
    "elapsed_s": 10.353,
    "total_requests": 509,
    "requests_per_s": 49.2,
    "orders_placed_200": 366,
    "orders_placed_per_s": 35.4,
    "cancels_200": 65,
    "fills": 209,
    "open_orders_resting_at_end_estimate": 237
  },
  "latency_ms": {
    "count": 509,
    "p50": 338.68,
    "p95": 532.23,
    "p99": 563.93,
    "max": 596.52
  },
  "statuses": {
    "200": 509
  },
  "statuses_by_kind": {
    "place": {
      "200": 366
    },
    "cancel": {
      "200": 65
    },
    "book": {
      "200": 46
    },
    "portfolio": {
      "200": 32
    }
  },
  "transport_errors": {},
  "timing_window": {
    "note": "avg_ms is from counter deltas over the traffic window; max_ms_lifetime is cumulative since server start",
    "matcher_queue_wait_ms": {
      "count": 572,
      "sum_ms": 200226.851,
      "avg_ms": 350.047,
      "max_ms_lifetime": 555.684
    },
    "matcher_exec_ms": {
      "count": 572,
      "sum_ms": 10342.559,
      "avg_ms": 18.081,
      "max_ms_lifetime": 137.971
    },
    "db_tx_open_ms": {
      "count": 707,
      "sum_ms": 6182.584,
      "avg_ms": 8.745,
      "max_ms_lifetime": 175.652
    },
    "db_tx_exec_ms": {
      "count": 707,
      "sum_ms": 1073.778,
      "avg_ms": 1.519,
      "max_ms_lifetime": 23.946
    },
    "db_tx_commit_ms": {
      "count": 707,
      "sum_ms": 2270.745,
      "avg_ms": 3.212,
      "max_ms_lifetime": 309.303
    },
    "db_tx_total_ms": {
      "count": 707,
      "sum_ms": 9529.782,
      "avg_ms": 13.479,
      "max_ms_lifetime": 311.709
    }
  },
  "debug_metrics": {
    "delta_matcher_processed": 572,
    "db_before": {
      "busy_retries": 0,
      "busy_failures": 0,
      "synchronous": "FULL",
      "tx_open_ms": {
        "count": 54,
        "sum_ms": 427.815,
        "avg_ms": 7.923,
        "max_ms": 175.652
      },
      "tx_exec_ms": {
        "count": 54,
        "sum_ms": 13.88,
        "avg_ms": 0.257,
        "max_ms": 2.513
      },
      "tx_commit_ms": {
        "count": 54,
        "sum_ms": 403.65,
        "avg_ms": 7.475,
        "max_ms": 309.303
      },
      "tx_total_ms": {
        "count": 54,
        "sum_ms": 845.52,
        "avg_ms": 15.658,
        "max_ms": 311.709
      }
    },
    "db_after": {
      "busy_retries": 0,
      "busy_failures": 0,
      "synchronous": "FULL",
      "tx_open_ms": {
        "count": 761,
        "sum_ms": 6610.399,
        "avg_ms": 8.686,
        "max_ms": 175.652
      },
      "tx_exec_ms": {
        "count": 761,
        "sum_ms": 1087.658,
        "avg_ms": 1.429,
        "max_ms": 23.946
      },
      "tx_commit_ms": {
        "count": 761,
        "sum_ms": 2674.395,
        "avg_ms": 3.514,
        "max_ms": 309.303
      },
      "tx_total_ms": {
        "count": 761,
        "sum_ms": 10375.302,
        "avg_ms": 13.634,
        "max_ms": 311.709
      }
    },
    "final_matcher": {
      "processed": 573,
      "queue_size": 0,
      "queue_maxsize": 1000,
      "pending_requotes": 0,
      "worker_alive": 1,
      "queue_wait_ms": {
        "count": 573,
        "sum_ms": 200228.249,
        "avg_ms": 349.438,
        "max_ms": 555.684
      },
      "exec_ms": {
        "count": 573,
        "sum_ms": 10362.743,
        "avg_ms": 18.085,
        "max_ms": 137.971
      }
    }
  },
  "db": {
    "integrity_check": "ok",
    "journal_mode": "wal",
    "invariant_problems": [],
    "path": "<temp dir>\\enasiz-load-0e3wqasr\\load.db"
  },
  "ok": true
}
```

NORMAL #6 (exit 0):

```json
{
  "config": {
    "duration_s": 10.0,
    "workers": 16,
    "seed": 42,
    "sqlite_synchronous_requested": "NORMAL",
    "sync_mode": "NORMAL",
    "journal_mode": "wal",
    "server": "uvicorn --workers 1 (single asyncio.Queue + single matcher worker)"
  },
  "throughput": {
    "elapsed_s": 10.375,
    "total_requests": 497,
    "requests_per_s": 47.9,
    "orders_placed_200": 358,
    "orders_placed_per_s": 34.5,
    "cancels_200": 60,
    "fills": 200,
    "open_orders_resting_at_end_estimate": 229
  },
  "latency_ms": {
    "count": 497,
    "p50": 347.16,
    "p95": 511.45,
    "p99": 626.67,
    "max": 640.34
  },
  "statuses": {
    "200": 497
  },
  "statuses_by_kind": {
    "place": {
      "200": 358
    },
    "cancel": {
      "200": 60
    },
    "book": {
      "200": 47
    },
    "portfolio": {
      "200": 32
    }
  },
  "transport_errors": {},
  "timing_window": {
    "note": "avg_ms is from counter deltas over the traffic window; max_ms_lifetime is cumulative since server start",
    "matcher_queue_wait_ms": {
      "count": 555,
      "sum_ms": 199269.314,
      "avg_ms": 359.044,
      "max_ms_lifetime": 624.721
    },
    "matcher_exec_ms": {
      "count": 555,
      "sum_ms": 10363.096,
      "avg_ms": 18.672,
      "max_ms_lifetime": 301.221
    },
    "db_tx_open_ms": {
      "count": 690,
      "sum_ms": 6838.713,
      "avg_ms": 9.911,
      "max_ms_lifetime": 315.621
    },
    "db_tx_exec_ms": {
      "count": 690,
      "sum_ms": 1020.991,
      "avg_ms": 1.48,
      "max_ms_lifetime": 29.458
    },
    "db_tx_commit_ms": {
      "count": 690,
      "sum_ms": 1919.083,
      "avg_ms": 2.781,
      "max_ms_lifetime": 282.436
    },
    "db_tx_total_ms": {
      "count": 690,
      "sum_ms": 9781.077,
      "avg_ms": 14.175,
      "max_ms_lifetime": 316.435
    }
  },
  "debug_metrics": {
    "delta_matcher_processed": 555,
    "db_before": {
      "busy_retries": 0,
      "busy_failures": 0,
      "synchronous": "NORMAL",
      "tx_open_ms": {
        "count": 56,
        "sum_ms": 316.474,
        "avg_ms": 5.651,
        "max_ms": 13.931
      },
      "tx_exec_ms": {
        "count": 56,
        "sum_ms": 49.521,
        "avg_ms": 0.884,
        "max_ms": 29.458
      },
      "tx_commit_ms": {
        "count": 56,
        "sum_ms": 78.904,
        "avg_ms": 1.409,
        "max_ms": 5.794
      },
      "tx_total_ms": {
        "count": 56,
        "sum_ms": 445.153,
        "avg_ms": 7.949,
        "max_ms": 36.966
      }
    },
    "db_after": {
      "busy_retries": 0,
      "busy_failures": 0,
      "synchronous": "NORMAL",
      "tx_open_ms": {
        "count": 746,
        "sum_ms": 7155.187,
        "avg_ms": 9.591,
        "max_ms": 315.621
      },
      "tx_exec_ms": {
        "count": 746,
        "sum_ms": 1070.512,
        "avg_ms": 1.435,
        "max_ms": 29.458
      },
      "tx_commit_ms": {
        "count": 746,
        "sum_ms": 1997.987,
        "avg_ms": 2.678,
        "max_ms": 282.436
      },
      "tx_total_ms": {
        "count": 746,
        "sum_ms": 10226.23,
        "avg_ms": 13.708,
        "max_ms": 316.435
      }
    },
    "final_matcher": {
      "processed": 556,
      "queue_size": 0,
      "queue_maxsize": 1000,
      "pending_requotes": 0,
      "worker_alive": 1,
      "queue_wait_ms": {
        "count": 556,
        "sum_ms": 199270.116,
        "avg_ms": 358.399,
        "max_ms": 624.721
      },
      "exec_ms": {
        "count": 556,
        "sum_ms": 10388.109,
        "avg_ms": 18.684,
        "max_ms": 301.221
      }
    }
  },
  "db": {
    "integrity_check": "ok",
    "journal_mode": "wal",
    "invariant_problems": [],
    "path": "<temp dir>\\enasiz-load-tsby0881\\load.db"
  },
  "ok": true
}
```

## Read routes: matcher queue vs direct DB read (report only, no refactor)

None of the read routes enter the matcher queue. They call `markets.*` through
`asyncio.to_thread`, and those functions run a read-only transaction
(`run_tx(..., immediate=False)` -> `BEGIN`, not `BEGIN IMMEDIATE`) on their own SQLite
connection, concurrent with the single matcher writer via WAL:

| Route | Handler path | Matcher queue? |
|---|---|---|
| `GET /markets` | `markets.list_markets` -> `run_tx(immediate=False)` | No - direct DB read |
| `GET /markets/{id}` | `markets.get_market` -> `run_tx(immediate=False)` | No - direct DB read |
| `GET /markets/{id}/book` | `markets.get_book` -> `run_tx(immediate=False)` | No - direct DB read |
| `GET /me/portfolio` | `markets.get_portfolio` -> `run_tx(immediate=False)` | No - direct DB read |
| `GET /me/positions` | `markets.get_portfolio` -> `run_tx(immediate=False)` | No - direct DB read |
| `GET /me/balance` | `markets.get_portfolio` -> `run_tx(immediate=False)` | No - direct DB read |

Only `POST /markets/{id}/orders`, `POST /markets/{id}/orders/{order_id}/cancel` and
`POST /admin/markets/{id}/resolve` submit to the matcher queue. Verified in
`tests/test_metrics.py::test_read_routes_bypass_matcher_queue`: 5 rounds of the four
read endpoints (20 GETs) left `matcher.processed` at 0, `matcher.queue_wait_ms.count` at
0 and `matcher.exec_ms.count` at 0, while `db.tx_total_ms.count` and
`db.tx_commit_ms.count` each increased by exactly 20 (one read-only transaction per
request). No refactor was made.

## Crash run (SQLite `synchronous=FULL`)

Command:

```powershell
.\.venv\Scripts\python.exe load\crash_test.py --workers 6 --crash-after 1.5 --seed 99
```

Exit code: `0` (`"ok": true`). 6 concurrent users placed orders while the script
hard-killed the uvicorn process with `Popen.kill()` after 1.5 s, then restarted on the
same DB and retried every attempted `client_order_id`.

| Check | Observed |
|---|---|
| Client order attempts recorded before kill | 50 |
| Responses acknowledged before kill | 44 (`200`) |
| In-flight requests cut by kill | 6 (`transport:ReadError`) |
| Retried attempts after restart | 50, all returned `200` |
| Acknowledged responses replayed identically | 44 / 44 |
| Second retry identical to first retry | 50 / 50 |
| Duplicate `(account_id, client_order_id)` rows | 0 |
| Missing order rows / orders without exactly one reserve entry | 0 / 0 |
| Duplicate ledger refs | 0 |
| Post-restart health, new orders, resting order, cancel, resolve, book | all `200`, `cancelled: true`, `resolved: true` |
| `PRAGMA integrity_check` / `journal_mode` | `ok` / `wal` |
| Invariant problems (`app.invariants`) | none (`[]`) |
| Final DB rows | 72 orders, 31 trades, 153 ledger entries |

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
    "attempts_recorded": 50,
    "acknowledged_before_crash": 44,
    "crash_after_s": 1.5,
    "kill_terminate_s": 0.009,
    "client_observed": {
      "200": 44,
      "transport:ReadError": 6
    },
    "exit_code": 1
  },
  "recovery": {
    "retried_attempts": 50,
    "retry_200": 50,
    "retry_failures": [],
    "acknowledged_before_crash": 44,
    "replay_exactly_matched_ack": 44,
    "replay_mismatch_cids": [],
    "double_retry_mismatches": [],
    "orders_rows_for_attempted_cids": 50,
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
    "total_orders": 72,
    "total_trades": 31,
    "total_ledger_entries": 153,
    "path": "<temp dir>\\enasiz-crash-l8l9q34v\\crash.db"
  },
  "problems": [],
  "ok": true
}
```

## Reproduce

From `backend/`:

```powershell
.\.venv\Scripts\python.exe load\run_load.py --sync-mode FULL --duration 10 --workers 16 --seed 42
.\.venv\Scripts\python.exe load\run_load.py --sync-mode NORMAL --duration 10 --workers 16 --seed 42
.\.venv\Scripts\python.exe load\crash_test.py --workers 6 --crash-after 1.5 --seed 99
```

Both load modes are also smoke-tested in `tests/test_load_scripts.py`, and
`SQLITE_SYNCHRONOUS`/timing metrics are tested in `tests/test_metrics.py`. `pytest` and
`ruff` run clean on this commit (see commit gate output in the conversation).
