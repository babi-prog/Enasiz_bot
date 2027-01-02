"""G3 mode-parity coverage: reads, dashboard, seed and health.

Postgres tests require TEST_DATABASE_URL and skip with the shared exact message
when it is not set. SQLite and Postgres read outputs are compared byte-for-byte
against the same deterministic fixture.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient

from app import db, invariants, seed, stats
from app.auth import issue_token
from app.config import Settings
from app.db import init_schema
from app.ledger import create_account_tx
from app.main import create_app
from app.markets import init_markets_schema

BACKEND_DIR = Path(__file__).resolve().parents[1]
LOAD_DIR = BACKEND_DIR / "load"
if str(LOAD_DIR) not in sys.path:
    sys.path.insert(0, str(LOAD_DIR))

import run_load  # noqa: E402

ADMIN_KEY = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"
BOT_TOKEN = "123456:G3_FAKE_BOT_TOKEN_FOR_TESTS_ONLY"
TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")


def _settings(db_path: str) -> Settings:
    return Settings(
        db_path=db_path,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token=BOT_TOKEN,
        jwt_secret=JWT_SECRET,
        admin_key=ADMIN_KEY,
        debug_metrics=False,
    )


def _init_base(db_path: str | None) -> None:
    init_schema(db_path)
    init_markets_schema(db_path)


def _build_parity_dataset(db_path: str | None) -> None:
    """Deterministic same rows in both modes, with fixed timestamps and IDs."""
    _init_base(db_path)
    seeded = seed.seed_demo_markets(db_path)
    assert seeded["created_count"] == 11

    def _do(conn) -> None:
        for index, mid in enumerate(range(1, 12), start=1):
            conn.execute(
                "UPDATE markets SET created_at = ? WHERE id = ?",
                (f"2027-01-01 00:00:{index:02d}", mid),
            )

        a = int(
            conn.execute(
                "INSERT INTO accounts(telegram_id, balance_mu, created_at) "
                "VALUES (?, ?, ?) RETURNING id",
                (1001, 996_250, "2027-01-01 00:00:10"),
            ).fetchone()[0]
        )
        b = int(
            conn.execute(
                "INSERT INTO accounts(telegram_id, balance_mu, created_at) "
                "VALUES (?, ?, ?) RETURNING id",
                (1002, 996_800, "2027-01-01 00:00:11"),
            ).fetchone()[0]
        )
        assert (a, b) == (1, 2)

        market_specs = [
            ("Parity open market?", "OPEN", None, None, "2027-01-02 00:00:01"),
            ("Parity traded market?", "OPEN", None, None, "2027-01-02 00:00:02"),
            (
                "Parity resolved market?",
                "RESOLVED",
                "YES",
                "2027-02-01 00:00:01",
                "2027-01-02 00:00:03",
            ),
            (
                "Parity void market?",
                "VOID",
                "VOID",
                "2027-02-02 00:00:01",
                "2027-01-02 00:00:04",
            ),
        ]
        market_ids: list[int] = []
        for question, status, resolution, resolved_at, created_at in market_specs:
            market_ids.append(
                int(
                    conn.execute(
                        "INSERT INTO markets(question, resolution_source, fallback_source, "
                        "status, resolution, resolved_at, created_at) "
                        "VALUES (?, 'source A', 'source B', ?, ?, ?, ?) RETURNING id",
                        (question, status, resolution, resolved_at, created_at),
                    ).fetchone()[0]
                )
            )
        assert market_ids == [12, 13, 14, 15]

        ledger_rows = [
            (a, 1_000_000, "GRANT", "grant:1", "2027-01-01 00:00:10"),
            (a, -2_000, "ORDER_RESERVE", "reserve:1", "2027-01-01 00:00:11"),
            (a, -1_200, "ORDER_RESERVE", "reserve:2", "2027-01-01 00:00:12"),
            (a, -600, "ORDER_RESERVE", "reserve:3", "2027-01-01 00:00:13"),
            (a, 50, "DRIP", "drip:parity", "2027-01-01 00:00:14"),
            (b, 1_000_000, "GRANT", "grant:2", "2027-01-01 00:00:10"),
            (b, -1_800, "ORDER_RESERVE", "reserve:4", "2027-01-01 00:00:11"),
            (b, -1_400, "ORDER_RESERVE", "reserve:5", "2027-01-01 00:00:12"),
        ]
        ledger_ids = []
        for account_id, delta, kind, ref, created_at in ledger_rows:
            ledger_ids.append(
                int(
                    conn.execute(
                        "INSERT INTO ledger_entries(account_id, delta_mu, kind, ref, created_at) "
                        "VALUES (?, ?, ?, ?, ?) RETURNING id",
                        (account_id, delta, kind, ref, created_at),
                    ).fetchone()[0]
                )
            )
        assert ledger_ids == list(range(1, 9))

        order_rows = [
            (
                a,
                12,
                "open-bid",
                "YES",
                "BUY",
                400,
                5,
                5,
                2_000,
                "OPEN",
                1,
                "2027-01-03 00:00:01",
            ),
            (
                a,
                13,
                "trade-a",
                "YES",
                "BUY",
                400,
                3,
                0,
                0,
                "FILLED",
                2,
                "2027-01-03 00:00:02",
            ),
            (
                b,
                13,
                "trade-b",
                "NO",
                "BUY",
                600,
                3,
                0,
                0,
                "FILLED",
                3,
                "2027-01-03 00:00:03",
            ),
            (
                a,
                14,
                "res-a",
                "YES",
                "BUY",
                300,
                2,
                0,
                0,
                "FILLED",
                4,
                "2027-01-03 00:00:04",
            ),
            (
                b,
                14,
                "res-b",
                "NO",
                "BUY",
                700,
                2,
                0,
                0,
                "FILLED",
                5,
                "2027-01-03 00:00:05",
            ),
        ]
        order_ids = []
        for row in order_rows:
            order_ids.append(
                int(
                    conn.execute(
                        "INSERT INTO orders(account_id, market_id, client_order_id, outcome, "
                        "action, price_mu, qty, remaining, reserved_mu, status, seq, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
                        row,
                    ).fetchone()[0]
                )
            )
        assert order_ids == [1, 2, 3, 4, 5]

        conn.execute(
            "INSERT INTO positions(account_id, market_id, yes_qty, no_qty, reserved_yes, "
            "reserved_no) VALUES (?, ?, ?, ?, ?, ?)",
            (a, 13, 3, 0, 0, 0),
        )
        conn.execute(
            "INSERT INTO positions(account_id, market_id, yes_qty, no_qty, reserved_yes, "
            "reserved_no) VALUES (?, ?, ?, ?, ?, ?)",
            (b, 13, 0, 3, 0, 0),
        )

        trade_rows = [
            (13, 2, 3, 3, 400, "MINT", "2027-01-03 00:00:06"),
            (14, 4, 5, 2, 300, "MINT", "2027-01-03 00:00:07"),
        ]
        trade_ids = []
        for row in trade_rows:
            trade_ids.append(
                int(
                    conn.execute(
                        "INSERT INTO trades(market_id, maker_order_id, taker_order_id, qty, "
                        "yes_price_mu, type, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
                        row,
                    ).fetchone()[0]
                )
            )
        assert trade_ids == [1, 2]

    db.run_tx(_do, db_path=db_path)


def _auth(account_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_token(account_id, _settings('unused.db'))}"}


def _collect_reads(db_path: str) -> dict[str, tuple[int, str]]:
    app = create_app(_settings(db_path), mm_enabled=False)
    outputs: dict[str, tuple[int, str]] = {}
    with TestClient(app) as client:
        headers_a = _auth(1)
        headers_b = _auth(2)
        for path in (
            "/api/markets",
            "/api/markets/12",
            "/api/markets/12/book",
            "/api/markets/13/book",
            "/api/me/dashboard",
            "/api/me/portfolio",
            "/api/me/positions",
            "/api/me/balance",
        ):
            response = client.get(path, headers=headers_a)
            outputs[path] = (response.status_code, response.text)
        response = client.get("/api/me/dashboard", headers=headers_b)
        outputs["/api/me/dashboard?b"] = (response.status_code, response.text)

        for name, path in (
            ("history", "/api/me/history?limit=1"),
            ("ledger", "/api/me/ledger?limit=2"),
        ):
            cursor: str | None = None
            page_no = 0
            while True:
                query = path + (f"&cursor={cursor}" if cursor is not None else "")
                response = client.get(query, headers=headers_a)
                outputs[f"{name}:{page_no}:{cursor}"] = (response.status_code, response.text)
                assert response.status_code == 200, response.text
                cursor = response.json()["next_cursor"]
                page_no += 1
                if cursor is None:
                    break
                assert page_no <= 20
    return outputs


def _timestamp_values(value) -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ("created_at", "resolved_at", "resolve_at") and isinstance(child, str):
                found.append(child)
            else:
                found.extend(_timestamp_values(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_timestamp_values(child))
    return found


def test_cross_mode_read_json_identical(
    pg_schema: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pg_url = os.environ["DATABASE_URL"]
    sqlite_path = str(tmp_path / "parity.db")

    monkeypatch.delenv("DATABASE_URL", raising=False)
    db.reset_pg_pool()
    assert db.db_mode() == "sqlite"
    _build_parity_dataset(sqlite_path)
    sqlite_outputs = _collect_reads(sqlite_path)

    monkeypatch.setenv("DATABASE_URL", pg_url)
    db.reset_pg_pool()
    assert db.db_mode() == "postgres"
    _build_parity_dataset(None)
    pg_outputs = _collect_reads(None)

    assert sqlite_outputs == pg_outputs
    for key, (status, body) in sqlite_outputs.items():
        assert status == 200, key
        payload = json.loads(body)
        assert "Decimal" not in body
        assert isinstance(payload, (dict, list))
        timestamps = _timestamp_values(payload)
        assert all(TIMESTAMP_RE.match(ts) for ts in timestamps), (key, timestamps)

    # Multi-page history/ledger cursors and payloads are identical in both modes.
    assert any(key.startswith("history:2:") for key in sqlite_outputs)
    assert any(key.startswith("ledger:2:") for key in sqlite_outputs)
    dashboard = json.loads(sqlite_outputs["/api/me/dashboard"][1])
    assert type(dashboard["reserved_mu"]) is int
    assert dashboard["reserved_mu"] == 2000


def _assert_read_tx_rejects_write(db_path: str | None, expect_postgres: bool) -> None:
    _init_base(db_path)
    account_id = create_account_tx(4242, db_path=db_path).id
    before = db.run_read(
        lambda conn: int(conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]),
        db_path=db_path,
    )

    with pytest.raises(Exception) as stats_exc:
        stats.run_read(
            lambda conn: conn.execute(
                "INSERT INTO accounts(telegram_id, balance_mu) VALUES (?, 0)",
                (4243,),
            ),
            db_path=db_path,
        )
    with pytest.raises((sqlite3.OperationalError, psycopg.Error)):
        db.run_read(
            lambda conn: conn.execute(
                "INSERT INTO accounts(telegram_id, balance_mu) VALUES (?, 0)",
                (4244,),
            ),
            db_path=db_path,
        )
    if expect_postgres:
        assert isinstance(stats_exc.value, psycopg.Error)
        assert stats_exc.value.sqlstate == "25006"
        tx_modes = stats.run_read(
            lambda conn: (
                str(conn.execute("SHOW transaction_isolation").fetchone()[0]),
                str(conn.execute("SHOW transaction_read_only").fetchone()[0]),
            ),
            db_path=db_path,
        )
        assert tx_modes == ("repeatable read", "on")
    else:
        assert "readonly" in str(stats_exc.value).lower()
        query_only = stats.run_read(
            lambda conn: int(conn.execute("PRAGMA query_only").fetchone()[0]),
            db_path=db_path,
        )
        assert query_only == 1
    after = db.run_read(
        lambda conn: int(conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]),
        db_path=db_path,
    )
    assert after == before == 1
    assert account_id == 1


def test_read_transactions_are_read_only_both_modes(
    pg_schema: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pg_url = os.environ["DATABASE_URL"]
    sqlite_path = str(tmp_path / "readonly.db")

    monkeypatch.delenv("DATABASE_URL", raising=False)
    db.reset_pg_pool()
    _assert_read_tx_rejects_write(sqlite_path, expect_postgres=False)

    monkeypatch.setenv("DATABASE_URL", pg_url)
    db.reset_pg_pool()
    _assert_read_tx_rejects_write(None, expect_postgres=True)


def _spawn_seed_processes(
    env: dict[str, str], args: list[list[str]]
) -> list[tuple[int, str, str]]:
    procs = [
        subprocess.Popen(
            cmd,
            cwd=str(BACKEND_DIR),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for cmd in args
    ]
    results = []
    for proc in procs:
        stdout, stderr = proc.communicate(timeout=60)
        results.append((proc.returncode, stdout, stderr))
    return results


def _assert_seed_process_results(results: list[tuple[int, str, str]]) -> None:
    for code, stdout, stderr in results:
        assert code == 0, stderr
        assert "postgresql://" not in stdout + stderr
    bodies = [json.loads(stdout) for _, stdout, _ in results]
    created = sorted(mid for body in bodies for mid in body["created_market_ids"])
    existing = sorted(mid for body in bodies for mid in body["existing_market_ids"])
    assert created == [1, 2, 3, 4]
    assert existing == [1, 2, 3, 4]


def test_seed_concurrent_processes_sqlite(tmp_path: Path) -> None:
    db_path = str(tmp_path / "seed-concurrent.db")
    env = os.environ.copy()
    env.pop("DATABASE_URL", None)
    cmd = [sys.executable, "-m", "app.seed", "--db-path", db_path]
    results = _spawn_seed_processes(env, [cmd, cmd])
    _assert_seed_process_results(results)
    conn = db.connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM markets").fetchone()[0] == 11
        assert conn.execute("SELECT COUNT(*) FROM seed_markers").fetchone()[0] == 4
        assert (
            conn.execute("SELECT COUNT(DISTINCT seed_key) FROM seed_markers").fetchone()[0]
            == 4
        )
    finally:
        conn.close()
    assert invariants.check(db_path) == []


def test_postgres_seed_concurrent_processes(pg_schema: str) -> None:
    assert db.db_mode() == "postgres"
    env = os.environ.copy()
    cmd = [sys.executable, "-m", "app.seed", "--db-path", "unused.db"]
    results = _spawn_seed_processes(env, [cmd, cmd])
    _assert_seed_process_results(results)
    assert (
        db.run_read(
            lambda conn: int(
                conn.execute("SELECT COUNT(*) FROM markets").fetchone()[0]
            )
        )
        == 11
    )
    assert (
        db.run_read(
            lambda conn: int(
                conn.execute("SELECT COUNT(*) FROM seed_markers").fetchone()[0]
            )
        )
        == 4
    )
    assert (
        db.run_read(
            lambda conn: int(
                conn.execute(
                    "SELECT COUNT(DISTINCT seed_key) FROM seed_markers"
                ).fetchone()[0]
            )
        )
        == 4
    )
    assert invariants.check() == []


def _http_concurrent_seed(db_path: str) -> list[tuple[int, dict[str, object]]]:
    app = create_app(_settings(db_path), mm_enabled=False)
    with TestClient(app, raise_server_exceptions=False) as client:
        barrier = threading.Barrier(2)

        def call() -> tuple[int, dict[str, object]]:
            barrier.wait(timeout=10)
            response = client.post(
                "/api/admin/seed", headers={"X-Admin-Key": ADMIN_KEY}
            )
            assert response.status_code == 200, response.text
            return response.status_code, response.json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(call) for _ in range(2)]
            return [f.result(timeout=60) for f in futures]


def test_seed_http_concurrent_no_500_both_modes(
    pg_schema: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pg_url = os.environ["DATABASE_URL"]
    sqlite_path = str(tmp_path / "seed-http.db")

    monkeypatch.delenv("DATABASE_URL", raising=False)
    db.reset_pg_pool()
    sqlite_results = _http_concurrent_seed(sqlite_path)
    assert [status for status, _ in sqlite_results] == [200, 200]
    assert sorted(
        mid for _, body in sqlite_results for mid in body["created_market_ids"]
    ) == [1, 2, 3, 4]
    assert sorted(
        mid for _, body in sqlite_results for mid in body["existing_market_ids"]
    ) == [1, 2, 3, 4]

    monkeypatch.setenv("DATABASE_URL", pg_url)
    db.reset_pg_pool()
    pg_results = _http_concurrent_seed("unused.db")
    assert [status for status, _ in pg_results] == [200, 200]
    assert sorted(
        mid for _, body in pg_results for mid in body["created_market_ids"]
    ) == [1, 2, 3, 4]
    assert sorted(
        mid for _, body in pg_results for mid in body["existing_market_ids"]
    ) == [1, 2, 3, 4]
    assert (
        db.run_read(
            lambda conn: int(
                conn.execute("SELECT COUNT(*) FROM markets").fetchone()[0]
            )
        )
        == 11
    )
    assert (
        db.run_read(
            lambda conn: int(
                conn.execute("SELECT COUNT(*) FROM seed_markers").fetchone()[0]
            )
        )
        == 4
    )


def test_postgres_health_fields_and_db_down_is_fast_and_sanitized(
    pg_schema: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    app = create_app(_settings("unused.db"), mm_enabled=False)
    with TestClient(app) as client:
        healthy = client.get("/health")
        assert healthy.status_code == 200
        assert healthy.json() == {
            "status": "ok",
            "db_path": "unused.db",
            "sync_mode": "FULL",
            "db_mode": "postgres",
            "db_ok": True,
        }
        assert "postgresql://" not in healthy.text
        assert "127.0.0.1" not in healthy.text

        secret = "g3-health-secret-987654"
        monkeypatch.setenv(
            "DATABASE_URL",
            f"postgresql://someone:{secret}@127.0.0.1:1/nope?sslmode=disable",
        )
        db.reset_pg_pool()
        caplog.set_level(logging.DEBUG)
        started = time.monotonic()
        down = client.get("/health")
        elapsed = time.monotonic() - started
        assert down.status_code == 200
        assert down.json() == {
            "status": "ok",
            "db_path": "unused.db",
            "sync_mode": "FULL",
            "db_mode": "postgres",
            "db_ok": False,
        }
        assert elapsed < 1.8
        for text in (down.text, caplog.text):
            assert secret not in text
            assert "postgresql://" not in text
            assert "127.0.0.1" not in text


def test_sqlite_health_db_ok_false_when_file_missing_without_writing(
    tmp_path: Path,
) -> None:
    db_path = str(tmp_path / "gone.db")
    app = create_app(_settings(db_path), mm_enabled=False)
    with TestClient(app) as client:
        assert client.get("/health").json()["db_ok"] is True
        os.remove(db_path)
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "db_path": "gone.db",
            "sync_mode": "FULL",
            "db_mode": "sqlite",
            "db_ok": False,
        }
        assert not os.path.exists(db_path)


def _local_proof_round(
    *,
    mode: str,
    db_path: str,
    tmp_path: Path,
    telegram_id: int,
) -> None:
    port = run_load.free_port()
    log_path = str(tmp_path / f"proof-{mode}-1.log")
    proc = run_load.start_server(db_path, port, log_path)
    base = f"http://127.0.0.1:{port}"
    try:
        run_load.wait_health(base, proc)
        with httpx.Client(base_url=base, timeout=10.0) as client:
            health = client.get("/health").json()
            assert health["db_mode"] == mode
            assert health["db_ok"] is True
            seeded = client.post(
                "/api/admin/seed", headers={"X-Admin-Key": run_load.ADMIN_KEY}
            )
            assert seeded.status_code == 200, seeded.text
            assert len(seeded.json()["created_market_ids"]) == 4
            assert seeded.json()["created_count"] == 11
            aid, token = run_load.login(base, telegram_id)
            markets = client.get("/api/markets").json()
            assert len(markets) == 11
            mid = int(markets[0]["id"])
            payload = {
                "account_id": aid,
                "client_order_id": "proof-order-1",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 400,
                "qty": 2,
            }
            placed = client.post(
                f"/api/markets/{mid}/orders",
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )
            assert placed.status_code == 200, placed.text
            order_id = int(placed.json()["order"]["id"])
    finally:
        run_load.stop_server(proc)

    port2 = run_load.free_port()
    log_path2 = str(tmp_path / f"proof-{mode}-2.log")
    proc2 = run_load.start_server(db_path, port2, log_path2)
    base2 = f"http://127.0.0.1:{port2}"
    try:
        run_load.wait_health(base2, proc2)
        with httpx.Client(base_url=base2, timeout=10.0) as client:
            health = client.get("/health").json()
            assert health["db_mode"] == mode
            assert health["db_ok"] is True
            aid2, token2 = run_load.login(base2, telegram_id)
            markets = client.get("/api/markets").json()
            assert len(markets) == 11
            headers = {"Authorization": f"Bearer {token2}"}
            portfolio = client.get("/api/me/portfolio", headers=headers)
            assert portfolio.status_code == 200, portfolio.text
            body = portfolio.json()
            assert body["account_id"] == aid2
            assert any(o["id"] == order_id for o in body["orders"])
            dash = client.get("/api/me/dashboard", headers=headers)
            assert dash.status_code == 200, dash.text
            dbody = dash.json()
            assert dbody["reserved_mu"] == 800
            assert any(o["id"] == order_id for o in dbody["open_orders"])
    finally:
        run_load.stop_server(proc2)
    for path in (log_path, log_path2):
        log_text = Path(path).read_text(encoding="utf-8", errors="replace")
        assert "postgresql://" not in log_text


def test_local_proof_restart_sqlite(tmp_path: Path) -> None:
    db_path = str(tmp_path / "proof.db")
    _local_proof_round(
        mode="sqlite", db_path=db_path, tmp_path=tmp_path, telegram_id=880001
    )
    assert invariants.check(db_path) == []


def test_postgres_local_proof_restart(pg_schema: str, tmp_path: Path) -> None:
    assert db.db_mode() == "postgres"
    _local_proof_round(
        mode="postgres", db_path="unused.db", tmp_path=tmp_path, telegram_id=880002
    )
    assert invariants.check() == []
