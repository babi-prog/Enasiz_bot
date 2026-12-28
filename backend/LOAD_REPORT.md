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
- `MATCHER_WRITER_MODE` env var selects the matcher writer connection: `long-lived`
  (default; one reused connection owned by the single matcher worker) or `per-tx`
  (comparison baseline; opens and closes a connection for every command). Invalid
  values fail fast with `ValueError`. `/debug/metrics` reports
  `matcher.writer.{mode,connected,closed,opens,closes,reopens,last_close_ms}`.
- `/debug/metrics` now includes timing breakdowns (all milliseconds):
  - `matcher.queue_wait_ms`: enqueue -> worker start wait.
  - `matcher.exec_ms`: worker execution of a queued command (in the worker thread,
    including its DB transaction).
  - `db.tx_open_ms`: `connect()` (connection setup and pragmas).
  - `db.tx_begin_ms`: `BEGIN IMMEDIATE`/`BEGIN`.
  - `db.tx_exec_ms`: time inside the transaction callback (`fn(conn)`).
  - `db.tx_commit_ms`: time inside `COMMIT` (includes WAL write + fsync under `FULL`; the
    measured commit/fsync component).
  - `db.tx_close_ms`: time inside `conn.close()` (for the long-lived matcher writer each
    transaction records `0.0` here because no close happens per transaction; the one
    shutdown close is measured as `matcher.writer.last_close_ms`).
  - `db.tx_total_ms`: whole transaction call (open + begin + exec + commit + close).
  Each entry has `count`, `sum_ms`, `avg_ms`, `max_ms` (cumulative since process start).
  `load/run_load.py` snapshots before/after the traffic window and reports window means
  from counter deltas in `timing_window` (`max_ms_lifetime` is cumulative).
- `load/run_load.py --sync-mode FULL|NORMAL` passes the mode to the server subprocess
  and verifies the server-reported mode matches; `--writer-mode long-lived|per-tx` does
  the same for the matcher writer and is verified in `summary.config`/`ok`.

The FULL vs NORMAL section below was recorded at commit `33a9c63`, before
`tx_begin_ms`/`tx_close_ms` and the long-lived writer existed; its raw outputs are left
verbatim. In that older output `tx_open_ms` also included `BEGIN`, and `tx_total_ms`
did not include connection close. The follow-up section later in this file uses the
current definitions above.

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

## Follow-up experiment (same machine, 2026-12-28)

### 1. Connection close timing and one long-lived matcher writer

Changes:

- `db.run_tx` / `WriterConnection` now time `tx_close_ms` (`conn.close()`) separately and
  report `tx_open_ms` (connect + pragmas) separately from `tx_begin_ms` (`BEGIN`), with
  `tx_total_ms` including close.
- The single matcher worker now owns one `WriterConnection` (`MATCHER_WRITER_MODE=long-lived`,
  the default). It is created with `check_same_thread=False` and a lock serializes
  transactions, so it is safe across threads; every error rolls the transaction back
  before propagating; a closed/broken connection is discarded and reopened once; and
  `Matcher.stop()` (FastAPI lifespan shutdown) closes it. `per-tx` keeps the old
  fresh-connection-per-command behavior for comparison only. `FULL` stays the default
  synchronous mode.
- Covered by `tests/test_writer_connection.py`: reuse of one connection across four
  threads, rollback after callback errors, reopen after an externally closed handle,
  shutdown close observed through the real app lifespan, and `per-tx` baseline behavior.

Measurement: 8 interleaved pairs (per-tx, then long-lived, repeated 8 times), same
command each run:

```powershell
.\.venv\Scripts\python.exe load\run_load.py --sync-mode FULL --writer-mode per-tx --duration 10 --workers 16 --seed 42
.\.venv\Scripts\python.exe load\run_load.py --sync-mode FULL --writer-mode long-lived --duration 10 --workers 16 --seed 42
```

All 16 runs: `ok=true`, all HTTP responses `200` (0 transport errors), `integrity_check=ok`,
`journal_mode=wal`, 0 invariant problems, `busy_retries=0`/`busy_failures=0`. Writer
stats confirmed the mode: every long-lived run had `connected=1, opens=1, reopens=0`;
every per-tx run had `connected=0, opens=0` for the matcher writer (its tx used fresh
connections counted in `db.tx_close_ms`). In long-lived mode the non-zero `tx_open_ms` /
`tx_close_ms` averages are from read routes, which still open/close one read-only
connection per request; matcher writer transactions record `open_ms=0` (after the one
initial open) and `close_ms=0` by construction, and the single handle close is measured
at shutdown (`last_close_ms`).

Medians across the 8 runs per mode (range in parentheses):

| Metric | Before: per-tx (n=8) | After: long-lived (n=8) |
|---|---|---|
| Requests/s | 34.95 (29.0 - 48.8) | 120.25 (100.6 - 160.5) |
| Orders placed/s (`200` calls) | 25.7 (21.3 - 35.1) | 86.55 (72.4 - 117.1) |
| Total requests | 366.5 (304 - 502) | 1220 (1021 - 1620) |
| Orders placed | 270 (223 - 361) | 878.5 (735 - 1182) |
| Fills | 155 (128 - 196) | 533.5 (438 - 734) |
| HTTP latency p50 ms | 488.065 (340.48 - 613.23) | 135.075 (96.93 - 173.4) |
| HTTP latency p95 ms | 655.795 (525.86 - 805.48) | 201.005 (162.23 - 257.46) |
| HTTP latency p99 ms | 810.335 (649.56 - 1199.0) | 264.405 (193.44 - 439.16) |
| Queue wait avg ms | 480.576 (358.114 - 581.024) | 132.748 (100.108 - 159.436) |
| Matcher exec avg ms | 24.989 (18.516 - 30.554) | 7.255 (5.367 - 8.678) |
| DB tx open avg ms | 10.546 (8.253 - 12.932) | 3.812 (2.97 - 4.724) |
| DB tx begin avg ms | 0.567 (0.374 - 0.696) | 1.972 (1.444 - 3.556) |
| DB tx exec avg ms | 2.07 (1.488 - 2.809) | 3.542 (2.71 - 4.434) |
| DB tx commit avg ms | 4.329 (3.551 - 5.016) | 1.695 (1.292 - 2.002) |
| DB tx close avg ms | 4.8 (3.028 - 5.981) | 0.107 (0.078 - 0.149) |
| DB tx total avg ms | 22.548 (16.933 - 27.155) | 11.297 (8.503 - 14.529) |
| Invariant problems / integrity | 0 / ok in all 8 | 0 / ok in all 8 |

Observed effect: reusing one writer connection removed the per-command connection
open/close cost from the matcher command path (matcher exec avg 24.989 -> 7.255 ms;
per-tx close alone averaged 4.8 ms), raising median request throughput 34.95 -> 120.25
req/s and orders/s 25.7 -> 86.55 on this same machine, with clean invariants in all
runs. The remaining latency is mostly queue wait behind the single worker (132.748 ms
median avg).

Per-run values (all 16 runs):

| Run | req/s | orders/s | fills | p50 ms | p95 ms | p99 ms | queue avg ms | matcher exec avg ms | tx open avg | tx begin avg | tx exec avg | commit avg | close avg | tx total avg | writer opens/reopens | invariant problems | integrity |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| per-tx #1 | 32.2 | 23.6 | 144 | 517.46 | 805.48 | 908.2 | 521.236 | 27.151 | 11.281 | 0.696 | 2.136 | 5.016 | 5.471 | 24.605 | 0/0 | 0 | ok |
| long-lived #1 | 100.6 | 72.4 | 438 | 173.4 | 243.04 | 275.57 | 159.436 | 8.678 | 4.724 | 3.214 | 4.434 | 2.002 | 0.149 | 14.529 | 1/0 | 0 | ok |
| per-tx #2 | 29.0 | 21.3 | 128 | 613.23 | 798.38 | 851.36 | 581.024 | 30.554 | 12.932 | 0.582 | 2.809 | 4.845 | 5.981 | 27.155 | 0/0 | 0 | ok |
| long-lived #2 | 153.3 | 111.8 | 700 | 96.93 | 180.0 | 439.16 | 102.749 | 5.627 | 3.622 | 1.497 | 2.825 | 1.43 | 0.078 | 9.456 | 1/0 | 0 | ok |
| per-tx #3 | 44.0 | 31.7 | 195 | 349.31 | 599.81 | 1199.0 | 392.951 | 20.045 | 8.397 | 0.471 | 1.659 | 3.551 | 4.092 | 18.174 | 0/0 | 0 | ok |
| long-lived #3 | 116.8 | 84.4 | 514 | 133.23 | 217.42 | 369.45 | 136.049 | 7.423 | 4.272 | 2.275 | 3.611 | 1.87 | 0.129 | 12.162 | 1/0 | 0 | ok |
| per-tx #4 | 35.9 | 26.3 | 159 | 482.36 | 623.43 | 649.56 | 470.857 | 24.643 | 10.309 | 0.554 | 2.083 | 4.281 | 4.933 | 22.164 | 0/0 | 0 | ok |
| long-lived #4 | 120.8 | 87.0 | 541 | 136.92 | 205.39 | 253.24 | 131.43 | 7.221 | 4.493 | 1.686 | 3.472 | 1.637 | 0.102 | 11.395 | 1/0 | 0 | ok |
| per-tx #5 | 33.9 | 24.9 | 151 | 539.2 | 651.32 | 677.89 | 495.763 | 25.677 | 11.448 | 0.621 | 2.094 | 4.378 | 4.668 | 23.215 | 0/0 | 0 | ok |
| long-lived #5 | 160.5 | 117.1 | 734 | 99.75 | 162.23 | 193.44 | 100.108 | 5.367 | 2.97 | 1.444 | 2.71 | 1.297 | 0.079 | 8.503 | 1/0 | 0 | ok |
| per-tx #6 | 39.4 | 28.4 | 172 | 423.02 | 660.27 | 769.31 | 432.623 | 22.463 | 9.701 | 0.452 | 2.056 | 3.931 | 4.118 | 20.262 | 0/0 | 0 | ok |
| long-lived #6 | 155.4 | 113.4 | 701 | 100.66 | 169.29 | 216.0 | 102.466 | 5.516 | 3.277 | 1.804 | 2.841 | 1.292 | 0.101 | 9.318 | 1/0 | 0 | ok |
| per-tx #7 | 48.8 | 35.1 | 196 | 340.48 | 525.86 | 661.08 | 358.114 | 18.516 | 8.253 | 0.374 | 1.488 | 3.786 | 3.028 | 16.933 | 0/0 | 0 | ok |
| long-lived #7 | 119.7 | 86.1 | 526 | 138.08 | 196.62 | 217.88 | 134.066 | 7.289 | 3.554 | 2.14 | 3.638 | 1.752 | 0.112 | 11.2 | 1/0 | 0 | ok |
| per-tx #8 | 34.0 | 25.1 | 151 | 493.77 | 718.46 | 907.83 | 490.294 | 25.335 | 10.782 | 0.58 | 2.027 | 4.4 | 5.135 | 22.932 | 0/0 | 0 | ok |
| long-lived #8 | 105.0 | 75.9 | 457 | 147.6 | 257.46 | 305.9 | 152.895 | 8.317 | 4.001 | 3.556 | 4.193 | 1.884 | 0.137 | 13.777 | 1/0 | 0 | ok |

In long-lived runs `opens=1, reopens=0` is the matcher writer; in per-tx runs
`opens=0` is the matcher writer (no long-lived handle). Close timings in long-lived
runs cover read-route connections.

### 2. Accounting scenario: mint YES/NO at 600/400, resell YES at 900, VOID

Observed on current code before adding the permanent test (and reproduced in the new
test `tests/test_markets.py::test_mint_resell_void_conserves_mu_no_negative_system_accounts`):

- Accounts: A, B, C each received the 1,000,000 mu welcome grant (3,000,000 total); the
  bot ("system-like") account was also created with its normal 1,000,000 grant and did
  not trade in this scenario (4,000,000 total in the permanent test).
- A `BUY YES 600 x 10` -> `OPEN` (reserves 6,000 mu). Balances: A 994,000 / B 1,000,000 / C 1,000,000.
- B `BUY NO 400 x 10` matches A -> `MINT` at YES price 600, qty 10. Collateral 10,000 mu.
  A holds 10 YES, B holds 10 NO. Balances: A 994,000 / B 996,000 / C 1,000,000.
- A `SELL YES 900 x 10` -> `OPEN`; C `BUY YES 900 x 10` matches -> `TRANSFER` at 900,
  qty 10. Collateral stays 10,000 mu; A holds 0 YES, B holds 10 NO, C holds 10 YES.
  Balances: A 1,003,000 / B 996,000 / C 991,000.
- `VOID` resolution pays 500 per share: 5,000 mu to B and 5,000 mu to C (`total_settled_mu=10,000`);
  collateral 10,000 -> 0. Final balances: A 1,003,000 / B 1,001,000 / C 996,000;
  sum = 3,000,000 mu, equal to the sum of welcome grants. All positions zero, market
  `status=VOID, resolution=VOID, collateral_mu=0`, ledger sum = 3,000,000 (4,000,000
  including the untouched bot account in the test), 0 accounts with balance < 0
  (including the bot account, which stayed at 1,000,000), `app.invariants.check(db) == []`.

Conclusion: current behavior conserves mu exactly and leaves no system/bot account
negative in this scenario; no accounting code was changed.

### 3. Welcome grant and `/auth/renew` behavior (reported, not changed)

Welcome grant, observed via three consecutive `POST /auth/telegram` calls for the same
Telegram user (`telegram_id=777001`): all three returned `200` with `account_id=1`; the
DB had exactly one account row (balance 1,000,000) and exactly one ledger entry
(`GRANT` 1,000,000, ref `grant:1`). `create_account` inserts with
`ON CONFLICT(telegram_id) DO NOTHING` and posts the grant only when a new row was
created (`cur.rowcount == 1`), with the unique ref `grant:{account_id}`. So a new user
gets 1,000,000 mu exactly once.

`/auth/renew`:

- Expired token -> `401 {"detail":"invalid or expired token"}` (PyJWT verifies `exp`).
  Missing bearer -> `401 {"detail":"missing bearer token"}`; garbage token -> `401
  {"detail":"invalid or expired token"}`.
- Valid token -> `200` with a new token and `expires_in: 900` (15 minutes from renewal).
  There is **no absolute session cap or renewal-count limit**: a 14-minute-old token
  renewed to a token whose `exp - original_iat` was 1740 s (> the 900 s default TTL),
  and four consecutive renewals 1 s apart each extended the session to 901, 902, 903,
  904 s after the original issue time. A session can be extended indefinitely by
  renewing before expiry.
- Neither the grant logic nor `/auth/renew` was changed, per instruction; existing
  behavior is reported above.

### 4. Crash test with pre-retry persistence gate (20 randomized runs)

`load/crash_test.py` now checks the database **after the kill and before any retry is
sent** (and before the restarted server handles a retry). For every acknowledged
`client_order_id` it asserts: exactly one `orders` row for `(account_id,
client_order_id)`; immutable fields (`id`, `account_id`, `market_id`,
`client_order_id`, `outcome`, `action`, `price_mu`, `qty`, `seq`) match the
acknowledged response's order; stored `result_json` equals the acknowledged response
JSON; and exactly one reserve ledger entry exists with ref `reserve:{order_id}`,
account `account_id`, delta `-price_mu * qty`, kind `ORDER_RESERVE`. Any missing or
mismatched acknowledged order raises `AssertionError` immediately, before restart or
retry. The counts are also reported under `recovery.acked_checked_in_db_before_retry`,
`acked_present_in_db_before_retry`, `acked_missing_in_db_before_retry` and
`acked_mismatched_in_db_before_retry`.

20 runs were executed with random kill times (uniform 0.5-1.9 s rounded to ms; seed
101-120; `--workers 6`; default `FULL` synchronous mode and default long-lived matcher
writer), for example:

```powershell
.\.venv\Scripts\python.exe load\crash_test.py --workers 6 --crash-after 0.682 --seed 101
```

Aggregate observed results (all 20 runs exited 0 with `ok=true` and `problems=[]`):

| Check | Observed (20 runs) |
|---|---|
| Attempts recorded before kill | 3121 |
| Acknowledged `200` before kill | 3001 |
| In-flight cut by kill (`transport:ReadError`) | 120 (6 per run) |
| Acknowledged orders checked in DB **before retry** | 3001 / 3001 present |
| Missing / mismatched acknowledged orders before retry | 0 / 0 |
| Retries after restart returning `200` | 3121 / 3121 |
| Second retries identical to first retry | 3121 / 3121 |
| Acknowledged responses replayed identically | 3001 / 3001 |
| Duplicate `(account_id, client_order_id)` rows | 0 in all runs |
| Missing order rows after all retries | 0 in all runs |
| Orders without exactly one reserve entry | 0 in all runs |
| Duplicate ledger refs | 0 in all runs |
| Post-restart health/orders/cancel/resolve/book | all 200, `cancelled: true`, `resolved: true` |
| `PRAGMA integrity_check` / `journal_mode` | `ok` / `wal` in all 20 runs |
| Invariant problems | none (`[]`) in all 20 runs |

The pre-retry gate passed in every run: every acknowledged order was already fully
persisted (order row, exact response JSON, reserve entry) before any retry was issued.
No invariant or assertion failed, so the stop condition was not triggered.

| Run | crash after s | attempts | acked | acked present / checked pre-retry | retry 200 | replay exact match | duplicate ids | invariant problems | integrity |
|---|---|---|---|---|---|---|---|---|---|
| 1 | 0.682 | 90 | 84 | 84 / 84 | 90 / 90 | 84 | 0 | 0 | ok |
| 2 | 0.959 | 123 | 117 | 117 / 117 | 123 / 123 | 117 | 0 | 0 | ok |
| 3 | 1.637 | 134 | 128 | 128 / 128 | 134 / 134 | 128 | 0 | 0 | ok |
| 4 | 1.116 | 137 | 131 | 131 / 131 | 137 / 137 | 131 | 0 | 0 | ok |
| 5 | 1.505 | 139 | 133 | 133 / 133 | 139 / 139 | 133 | 0 | 0 | ok |
| 6 | 0.876 | 150 | 144 | 144 / 144 | 150 / 150 | 144 | 0 | 0 | ok |
| 7 | 1.638 | 154 | 148 | 148 / 148 | 154 / 154 | 148 | 0 | 0 | ok |
| 8 | 1.216 | 124 | 118 | 118 / 118 | 124 / 124 | 118 | 0 | 0 | ok |
| 9 | 0.853 | 91 | 85 | 85 / 85 | 91 / 91 | 85 | 0 | 0 | ok |
| 10 | 0.974 | 110 | 104 | 104 / 104 | 110 / 110 | 104 | 0 | 0 | ok |
| 11 | 1.19 | 200 | 194 | 194 / 194 | 200 / 200 | 194 | 0 | 0 | ok |
| 12 | 1.682 | 195 | 189 | 189 / 189 | 195 / 195 | 189 | 0 | 0 | ok |
| 13 | 0.885 | 101 | 95 | 95 / 95 | 101 / 101 | 95 | 0 | 0 | ok |
| 14 | 0.637 | 83 | 77 | 77 / 77 | 83 / 83 | 77 | 0 | 0 | ok |
| 15 | 1.266 | 228 | 222 | 222 / 222 | 228 / 228 | 222 | 0 | 0 | ok |
| 16 | 0.921 | 156 | 150 | 150 / 150 | 156 / 156 | 150 | 0 | 0 | ok |
| 17 | 1.654 | 145 | 139 | 139 / 139 | 145 / 145 | 139 | 0 | 0 | ok |
| 18 | 1.509 | 139 | 133 | 133 / 133 | 139 / 139 | 133 | 0 | 0 | ok |
| 19 | 1.826 | 432 | 426 | 426 / 426 | 432 / 432 | 426 | 0 | 0 | ok |
| 20 | 1.508 | 190 | 184 | 184 / 184 | 190 / 190 | 184 | 0 | 0 | ok |

### 5. Host-stall evidence for the excluded run (FULL #2, 16 `ReadTimeout`s)

The excluded run is the earlier FULL #2 (raw output saved as
`$env:TEMP\enasiz_load_full_2.txt`; server dir `enasiz-load-581znjo0`), from the
FULL/NORMAL comparison above. Observed facts:

- Client side: `ok=false`, exit code 1; the nominal 10 s window took 16.501 s; 13 HTTP
  `200` responses (9 place, 2 book, 2 portfolio, 0 cancel) and **16 transport
  `ReadTimeout`s**; the 13 completed requests had p50 624.54 ms, p95 5332.84 ms,
  p99=max 6478.32 ms.
- Server side stayed up and answered metrics after the window: `worker_alive=1`,
  `final_matcher.processed=13`, `queue_size=17`; `queue_wait_ms` count 14, avg
  4522.165 ms, max 15486.648 ms; `exec_ms` count 13, avg 1432.744 ms, max 5785.67 ms;
  `db_after`: `busy_retries=0`, `busy_failures=0`, tx open avg 360.375 ms / max
  5690.503 ms, commit avg 203.518 ms / max 2858.269 ms, exec max 66.079 ms, tx total
  avg 565.819 ms / max 5782.654 ms.
- Server log: `server.log` exists but is **0 bytes**. Uvicorn ran at `--log-level
  warning`; no warning, error, traceback or SQLite lock message was emitted.
- Database after shutdown: `integrity_check=ok`, `journal_mode=wal`,
  `invariant_problems=[]`; 15 orders, 7 trades, 37 ledger entries. Row timestamps show
  market/bot setup at 09:56:23, account creation through 09:56:52, then user order/trade
  activity only at 09:57:05-09:57:21, with multi-second gaps between individual
  operations.
- Context: this shared Windows laptop was under heavy background load (Code, browser,
  Telegram, explorer processes observed earlier with high cumulative CPU and disk
  samples).

Why this is host-stall evidence: every layer of a normally sub-millisecond/ms path was
stretched to seconds at the same time — client timeouts, matcher queue wait (up to ~15.5 s),
worker execution (~5.8 s), SQLite connection open (~5.7 s), and commit/fsync (~2.9 s) —
while the process stayed alive, SQLite reported zero busy retries/failures (so it is not
lock contention), nothing was logged as an exception, and the resulting DB passed
integrity and all invariants. That pattern is consistent with the whole host (or the
server/client processes) being descheduled/stalled rather than an application error,
lock wait, or corruption. Caveat: the 0-byte server log contains no positive host
telemetry, so the exact stalling host process cannot be identified from these artifacts;
the run was excluded from the median table only because of the client-observed
`ReadTimeout`s and is shown in full above.

## Reproduce

From `backend/`:

```powershell
.\.venv\Scripts\python.exe load\run_load.py --sync-mode FULL --duration 10 --workers 16 --seed 42
.\.venv\Scripts\python.exe load\run_load.py --sync-mode NORMAL --duration 10 --workers 16 --seed 42
.\.venv\Scripts\python.exe load\run_load.py --sync-mode FULL --writer-mode per-tx --duration 10 --workers 16 --seed 42
.\.venv\Scripts\python.exe load\run_load.py --sync-mode FULL --writer-mode long-lived --duration 10 --workers 16 --seed 42
.\.venv\Scripts\python.exe load\crash_test.py --workers 6 --crash-after 1.5 --seed 99
```

Load modes, writer modes, timing metrics and the crash pre-retry gate are smoke-tested in
`tests/test_load_scripts.py`, `tests/test_metrics.py` and
`tests/test_writer_connection.py`; the accounting scenario is
`tests/test_markets.py::test_mint_resell_void_conserves_mu_no_negative_system_accounts`.
`pytest` and `ruff` run clean on this commit (see commit gate output in the conversation).
