from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from app import invariants
from app.auth import issue_token
from app.config import Settings
from app.db import WriterConnection, connect, init_schema, run_tx
from app.ledger import create_account, create_account_tx, post_entry
from app.main import create_app
from app.markets import create_market_tx

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"


def _db(tmp_path, name: str = "writer.db") -> str:
    path = str(tmp_path / name)
    init_schema(path)
    return path


def _settings(db_path: str, debug: bool = True) -> Settings:
    return Settings(
        db_path=db_path,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret=JWT_SECRET,
        admin_key=ADMIN,
        debug_metrics=debug,
    )


def test_writer_connection_reuses_one_connection_across_threads(tmp_path) -> None:
    db_path = _db(tmp_path)
    writer = WriterConnection(db_path)
    try:
        writer.run_tx(
            lambda c: c.execute("CREATE TABLE t(v INTEGER NOT NULL)")
        )
        first_conn = writer.connection
        assert first_conn is not None
        assert writer.opens == 1 and writer.reopens == 0 and writer.closes == 0
        assert writer.stats()["connected"] == 1
        writer.run_tx(lambda c: c.execute("INSERT INTO t(v) VALUES (1)"))
        assert writer.connection is first_conn
        assert writer.opens == 1 and writer.reopens == 0

        barrier = threading.Barrier(4)
        errors: list[BaseException] = []

        def worker() -> None:
            try:
                barrier.wait(timeout=10)
                for _ in range(25):
                    writer.run_tx(lambda c: c.execute("INSERT INTO t(v) VALUES (2)"))
            except BaseException as exc:  # pragma: no cover - asserted below
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert not errors
        assert writer.connection is first_conn
        assert writer.opens == 1 and writer.reopens == 0
        assert writer.run_tx(
            lambda c: c.execute("SELECT COUNT(*) FROM t").fetchone()[0]
        ) == 1 + 4 * 25
    finally:
        writer.close()
    assert writer.closed is True
    assert writer.connection is None
    assert writer.closes == 1
    assert writer.stats()["connected"] == 0
    assert writer.stats()["last_close_ms"] >= 0
    with pytest.raises(RuntimeError):
        writer.run_tx(lambda c: c.execute("SELECT 1"))
    writer.close()  # idempotent
    assert writer.closes == 1


def test_writer_connection_rolls_back_after_errors_and_stays_usable(tmp_path) -> None:
    db_path = _db(tmp_path)
    writer = WriterConnection(db_path)
    try:
        account = writer.run_tx(lambda c: create_account(c, 5001))
        conn_obj = writer.connection

        def failing(conn) -> None:
            conn.execute(
                "INSERT INTO ledger_entries(account_id, delta_mu, kind, ref) "
                "VALUES (?, ?, 'GRANT', 'bad:rollback')",
                (account.id, 5),
            )
            conn.execute(
                "UPDATE accounts SET balance_mu = balance_mu + 5 WHERE id = ?",
                (account.id,),
            )
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            writer.run_tx(failing)

        assert conn_obj is not None and conn_obj.in_transaction is False
        assert writer.run_tx(
            lambda c: c.execute(
                "SELECT COUNT(*) FROM ledger_entries WHERE ref = 'bad:rollback'"
            ).fetchone()[0]
        ) == 0
        assert writer.run_tx(
            lambda c: c.execute(
                "SELECT balance_mu FROM accounts WHERE id = ?", (account.id,)
            ).fetchone()[0]
        ) == 1_000_000
        assert writer.connection is conn_obj
        assert writer.opens == 1 and writer.reopens == 0
        # A second error in the middle of a nested savepoint also rolls back cleanly.
        with pytest.raises(ValueError):
            writer.run_tx(_raise_after_write(account.id))
        assert writer.run_tx(
            lambda c: c.execute(
                "SELECT balance_mu FROM accounts WHERE id = ?", (account.id,)
            ).fetchone()[0]
        ) == 1_000_000
        assert writer.connection is conn_obj
    finally:
        writer.close()
    assert invariants.check(db_path) == []


def _raise_after_write(account_id: int):
    def _fn(conn) -> None:
        post_entry(conn, account_id, -10, "ORDER_RESERVE", "reserve:rollback-test")
        conn.execute("SAVEPOINT inner")
        conn.execute("ROLLBACK TO SAVEPOINT inner")
        conn.execute("RELEASE SAVEPOINT inner")
        raise ValueError("rollback")

    return _fn


def test_writer_connection_reopens_if_broken(tmp_path) -> None:
    db_path = _db(tmp_path)
    writer = WriterConnection(db_path)
    try:
        account = writer.run_tx(lambda c: create_account(c, 5002))
        first_conn = writer.connection
        assert first_conn is not None
        first_conn.close()  # simulate a broken / externally closed handle

        balance = writer.run_tx(
            lambda c: c.execute(
                "SELECT balance_mu FROM accounts WHERE id = ?", (account.id,)
            ).fetchone()[0]
        )
        assert balance == 1_000_000
        assert writer.connection is not first_conn
        assert writer.opens == 2 and writer.reopens == 1

        writer.run_tx(
            lambda c: post_entry(c, account.id, 100, "DRIP", "drip:reopen-test")
        )
        assert writer.run_tx(
            lambda c: c.execute(
                "SELECT balance_mu FROM accounts WHERE id = ?", (account.id,)
            ).fetchone()[0]
        ) == 1_000_100
        assert writer.opens == 2 and writer.reopens == 1
    finally:
        writer.close()
    assert invariants.check(db_path) == []


def test_app_matcher_uses_long_lived_writer_and_closes_on_shutdown(tmp_path) -> None:
    db_path = str(tmp_path / "app.db")
    app = create_app(_settings(db_path, debug=True), mm_enabled=False)
    init_schema(db_path)
    account_id = create_account_tx(7101, db_path=db_path).id
    token = issue_token(account_id, _settings("unused", debug=False))
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        matcher = app.state.matcher
        writer = matcher.writer
        assert writer is not None
        assert matcher.writer_mode == "long-lived"
        created = client.post(
            "/api/admin/markets",
            json={
                "question": "Writer?",
                "resolution_source": "source A",
                "fallback_source": "source B",
            },
            headers={"X-Admin-Key": ADMIN},
        )
        assert created.status_code == 200, created.text
        market_id = created.json()["id"]
        # Wait for the admin-create requote (skipped without bot), then place an order.
        r = client.post(
            f"/api/markets/{market_id}/orders",
            json={
                "account_id": account_id,
                "client_order_id": "writer-1",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 300,
                "qty": 2,
            },
            headers=headers,
        )
        assert r.status_code == 200, r.text
        stats = client.get("/api/debug/metrics").json()["matcher"]
        assert stats["writer"]["mode"] == "long-lived"
        assert stats["writer"]["connected"] == 1
        assert stats["writer"]["opens"] == 1
        assert stats["writer"]["reopens"] == 0
        assert stats["writer"]["closed"] is False
        assert writer.connection is not None
    # The FastAPI lifespan called matcher.stop(), which closed the writer connection.
    assert writer.closed is True
    assert writer.connection is None
    assert writer.closes == 1
    assert writer.stats()["last_close_ms"] >= 0
    assert invariants.check(db_path) == []


def test_app_matcher_per_tx_mode_opens_and_closes_per_command(tmp_path) -> None:
    db_path = str(tmp_path / "app_pertx.db")
    settings = Settings(
        db_path=db_path,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret=JWT_SECRET,
        admin_key=ADMIN,
        debug_metrics=True,
        matcher_writer_mode="per-tx",
    )
    app = create_app(settings, mm_enabled=False)
    init_schema(db_path)
    account_id = create_account_tx(7102, db_path=db_path).id
    token = issue_token(account_id, _settings("unused", debug=False))
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        market_id = int(
            run_tx(
                lambda c: create_market_tx(c, "Per-tx?", "source A", "source B"),
                db_path=db_path,
            )["id"]
        )
        before = client.get("/api/debug/metrics").json()
        r = client.post(
            f"/api/markets/{market_id}/orders",
            json={
                "account_id": account_id,
                "client_order_id": "pertx-1",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 300,
                "qty": 2,
            },
            headers=headers,
        )
        assert r.status_code == 200, r.text
        after = client.get("/api/debug/metrics").json()
        assert after["matcher"]["writer"]["mode"] == "per-tx"
        assert after["matcher"]["writer"]["connected"] == 0
        assert after["matcher"]["writer"]["opens"] == 0
        close_delta = (
            after["db"]["tx_close_ms"]["count"] - before["db"]["tx_close_ms"]["count"]
        )
        assert close_delta == 1  # exactly the one place-order command transaction
        # No long-lived open connection remains in per-tx mode.
        conn = connect(db_path)
        try:
            assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1
        finally:
            conn.close()
    assert invariants.check(db_path) == []
