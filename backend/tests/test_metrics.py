from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app import db, invariants
from app.auth import issue_token
from app.config import (
    Settings,
    load_settings,
    parse_synchronous,
    parse_writer_mode,
)
from app.db import run_tx
from app.ledger import create_account_tx
from app.main import create_app
from app.markets import create_market_tx

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"
TIMING_KEYS = {"count", "sum_ms", "avg_ms", "max_ms"}


def _settings(db_path: str, debug: bool) -> Settings:
    return Settings(
        db_path=db_path,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret=JWT_SECRET,
        admin_key=ADMIN,
        debug_metrics=debug,
    )


def _bearer(account_id: int) -> dict[str, str]:
    token = issue_token(account_id, _settings("unused", False))
    return {"Authorization": f"Bearer {token}"}


def _assert_timing_shape(timing: dict[str, object], min_count: int = 0) -> None:
    assert set(timing) == TIMING_KEYS
    assert isinstance(timing["count"], int)
    assert timing["count"] >= min_count
    assert timing["sum_ms"] >= 0
    assert timing["max_ms"] >= 0
    if timing["count"] > 0:
        expected_avg = round(timing["sum_ms"] / timing["count"], 3)
        assert timing["avg_ms"] == pytest.approx(expected_avg, abs=0.002)


def test_debug_metrics_route_is_absent_when_disabled(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("SQLITE_SYNCHRONOUS", raising=False)
    db_path = str(tmp_path / "off.db")
    app = create_app(_settings(db_path, debug=False), mm_enabled=False)
    with TestClient(app) as client:
        r = client.get("/api/debug/metrics")
        assert r.status_code == 404
    schema_paths = app.openapi()["paths"]
    assert "/api/debug/metrics" not in schema_paths


def test_debug_metrics_exposes_matcher_and_db_counters(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("SQLITE_SYNCHRONOUS", raising=False)
    db.reset_metrics()
    db_path = str(tmp_path / "on.db")
    app = create_app(_settings(db_path, debug=True), mm_enabled=False)
    try:
        with TestClient(app) as client:
            aid = create_account_tx(7001, db_path=db_path).id
            headers = _bearer(aid)
            first = client.get("/api/debug/metrics")
            assert first.status_code == 200, first.text
            body = first.json()
            assert set(body) == {"matcher", "db"}
            db_snapshot = body["db"]
            assert db_snapshot["busy_retries"] == 0
            assert db_snapshot["busy_failures"] == 0
            assert db_snapshot["synchronous"] == "FULL"
            for key in (
                "tx_open_ms",
                "tx_begin_ms",
                "tx_exec_ms",
                "tx_commit_ms",
                "tx_close_ms",
                "tx_total_ms",
            ):
                _assert_timing_shape(db_snapshot[key], min_count=1)
            matcher = body["matcher"]
            assert set(matcher) == {
                "processed",
                "queue_size",
                "queue_maxsize",
                "pending_requotes",
                "worker_alive",
                "queue_wait_ms",
                "exec_ms",
                "writer",
            }
            assert matcher["writer"]["mode"] == "long-lived"
            assert matcher["queue_maxsize"] == 1000
            assert matcher["worker_alive"] == 1
            assert matcher["queue_size"] == 0
            _assert_timing_shape(matcher["queue_wait_ms"])
            _assert_timing_shape(matcher["exec_ms"])
            assert matcher["queue_wait_ms"]["count"] == 0

            market = client.post(
                "/api/admin/markets",
                json={"question": "Metrics?", "resolution_source": "s1", "fallback_source": "s2"},
                headers={"X-Admin-Key": ADMIN},
            ).json()
            mid = market["id"]
            before = client.get("/api/debug/metrics").json()
            r = client.post(
                f"/api/markets/{mid}/orders",
                json={
                    "account_id": aid,
                    "client_order_id": "metrics-1",
                    "outcome": "YES",
                    "action": "BUY",
                    "price_mu": 300,
                    "qty": 2,
                },
                headers=headers,
            )
            assert r.status_code == 200, r.text
            after = client.get("/api/debug/metrics").json()
            assert after["matcher"]["processed"] >= before["matcher"]["processed"] + 1
            assert after["matcher"]["queue_size"] == 0
            assert after["matcher"]["worker_alive"] == 1
            assert after["matcher"]["queue_wait_ms"]["count"] >= 1
            assert after["matcher"]["exec_ms"]["count"] >= 1
            assert (
                after["db"]["tx_commit_ms"]["count"]
                > before["db"]["tx_commit_ms"]["count"]
            )
            assert after["db"]["tx_commit_ms"]["avg_ms"] > 0

            # The route reports the live process-wide db snapshot.
            route_snap = client.get("/api/debug/metrics").json()["db"]
            assert route_snap == db.metrics_snapshot()
            time.sleep(0.05)
            assert client.get("/api/debug/metrics").status_code == 200
    finally:
        db.reset_metrics()
    assert invariants.check(db_path) == []


def test_sqlite_synchronous_mode_env_and_pragma(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("SQLITE_SYNCHRONOUS", raising=False)
    assert parse_synchronous(None) == "FULL"
    assert parse_synchronous("") == "FULL"
    assert parse_synchronous(" normal ") == "NORMAL"
    assert parse_synchronous("full") == "FULL"
    with pytest.raises(ValueError):
        parse_synchronous("OFF")

    db_file = str(tmp_path / "sync.db")
    conn = db.connect(db_file)
    try:
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        conn.close()
    assert db.metrics_snapshot()["synchronous"] == "FULL"
    assert load_settings().sqlite_synchronous == "FULL"

    monkeypatch.setenv("SQLITE_SYNCHRONOUS", "normal")
    conn = db.connect(db_file)
    try:
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    finally:
        conn.close()
    assert db.metrics_snapshot()["synchronous"] == "NORMAL"
    assert load_settings().sqlite_synchronous == "NORMAL"

    monkeypatch.setenv("SQLITE_SYNCHRONOUS", "bogus")
    with pytest.raises(ValueError):
        db.connect(db_file)
    with pytest.raises(ValueError):
        load_settings()

    monkeypatch.delenv("SQLITE_SYNCHRONOUS", raising=False)
    monkeypatch.delenv("MATCHER_WRITER_MODE", raising=False)
    assert parse_writer_mode(None) == "long-lived"
    assert parse_writer_mode("per-tx") == "per-tx"
    assert load_settings().matcher_writer_mode == "long-lived"
    with pytest.raises(ValueError):
        parse_writer_mode("bogus")


def test_read_routes_bypass_matcher_queue(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("SQLITE_SYNCHRONOUS", raising=False)
    db.reset_metrics()
    db_path = str(tmp_path / "reads.db")
    app = create_app(_settings(db_path, debug=True), mm_enabled=False)
    try:
        with TestClient(app) as client:
            aid = create_account_tx(7002, db_path=db_path).id
            mid = int(
                run_tx(
                    lambda c: create_market_tx(c, "Reads?", "source A", "source B"),
                    db_path=db_path,
                )["id"]
            )
            headers = _bearer(aid)
            before = client.get("/api/debug/metrics").json()
            for _ in range(5):
                assert client.get(f"/api/markets/{mid}/book").status_code == 200
                assert client.get("/api/me/portfolio", headers=headers).status_code == 200
                assert client.get("/api/me/positions", headers=headers).status_code == 200
                assert client.get("/api/me/balance", headers=headers).status_code == 200
            after = client.get("/api/debug/metrics").json()
            # Read routes never enqueue matcher commands.
            assert after["matcher"]["processed"] == before["matcher"]["processed"] == 0
            assert after["matcher"]["queue_wait_ms"]["count"] == 0
            assert after["matcher"]["exec_ms"]["count"] == 0
            # Each read is its own direct read-only SQLite transaction.
            read_tx_delta = (
                after["db"]["tx_total_ms"]["count"] - before["db"]["tx_total_ms"]["count"]
            )
            commit_tx_delta = (
                after["db"]["tx_commit_ms"]["count"] - before["db"]["tx_commit_ms"]["count"]
            )
            assert read_tx_delta == 20
            assert commit_tx_delta == 20
    finally:
        db.reset_metrics()
    assert invariants.check(db_path) == []
