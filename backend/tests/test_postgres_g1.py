from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import db
from app.config import Settings
from app.demo import service as demo_service
from app.ledger import create_account_tx, post_entry
from app.main import create_app
from app.matcher import Matcher

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _init_all() -> None:
    db.init_schema()
    db.init_markets_schema()
    db.init_demo_schema()
    db.run_tx(db.ensure_seed_schema_tx)


def _all(sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    return db.run_tx(
        lambda conn: [tuple(row) for row in conn.execute(sql, params).fetchall()],
        immediate=False,
    )


def _one(sql: str, params: tuple[object, ...] = ()) -> tuple[object, ...]:
    rows = _all(sql, params)
    assert rows
    return rows[0]


def _violation(sql: str, params: tuple[object, ...] = ()) -> str:
    with pytest.raises(psycopg.Error) as excinfo:
        db.run_tx(lambda conn: conn.execute(sql, params))
    return str(excinfo.value.sqlstate)


def _account(tid: int, balance: int = 0) -> int:
    row = db.run_tx(
        lambda conn: tuple(
            conn.execute(
                "INSERT INTO accounts(telegram_id, balance_mu) VALUES (?, ?) RETURNING id",
                (tid, balance),
            ).fetchone()
        )
    )
    return int(row[0])


def _market(question: str = "Q?") -> int:
    row = db.run_tx(
        lambda conn: tuple(
            conn.execute(
                "INSERT INTO markets(question, resolution_source, fallback_source) "
                "VALUES (?, 'source', 'fallback') RETURNING id",
                (question,),
            ).fetchone()
        )
    )
    return int(row[0])


def test_postgres_schema_init_twice_and_concurrently(pg_schema: str) -> None:
    assert db.db_mode() == "postgres"
    assert pg_schema.startswith("enasiz_test_")

    _init_all()
    _init_all()

    tables = {
        row[0]
        for row in _all(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
        )
    }
    assert tables == {
        "accounts",
        "ledger_entries",
        "schema_version",
        "markets",
        "positions",
        "orders",
        "trades",
        "demo_deposits",
        "seed_markers",
        "notifications",
        "suggestions",
        "daily_markets",
    }
    assert _one("SELECT version FROM schema_version") == (1,)
    assert _one("SELECT COUNT(*) FROM schema_version") == (1,)

    triggers = {
        row[0]
        for row in _all(
            "SELECT t.tgname FROM pg_trigger t "
            "JOIN pg_class c ON c.oid = t.tgrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = current_schema() AND NOT t.tgisinternal"
        )
    }
    assert {
        "ledger_entries_no_update",
        "ledger_entries_no_delete",
        "ledger_entries_no_truncate",
        "demo_deposits_terminal_immutable",
    } <= triggers

    constraints = {
        row[0]
        for row in _all(
            "SELECT con.conname FROM pg_constraint con "
            "JOIN pg_namespace n ON n.oid = con.connamespace "
            "WHERE n.nspname = current_schema()"
        )
    }
    assert {
        "uq_accounts_telegram_id",
        "ck_accounts_balance_nonnegative",
        "fk_ledger_entries_account",
        "ck_ledger_entries_delta_nonzero",
        "ck_ledger_entries_kind",
        "uq_ledger_entries_ref",
        "ck_markets_question_nonempty",
        "ck_markets_resolution_source_nonempty",
        "ck_markets_fallback_source_nonempty",
        "ck_markets_status",
        "ck_markets_resolution",
        "ck_markets_collateral_nonnegative",
        "fk_positions_account",
        "fk_positions_market",
        "ck_positions_yes_qty_nonnegative",
        "ck_positions_no_qty_nonnegative",
        "ck_positions_reserved_yes_nonnegative",
        "ck_positions_reserved_no_nonnegative",
        "ck_positions_reserved_yes_le_yes",
        "ck_positions_reserved_no_le_no",
        "pk_positions",
        "fk_orders_account",
        "fk_orders_market",
        "ck_orders_outcome",
        "ck_orders_action",
        "ck_orders_price",
        "ck_orders_qty",
        "ck_orders_remaining",
        "ck_orders_reserved_nonnegative",
        "ck_orders_status",
        "uq_orders_account_client_order_id",
        "fk_trades_market",
        "fk_trades_maker_order",
        "fk_trades_taker_order",
        "ck_trades_qty",
        "ck_trades_price",
        "ck_trades_type",
        "fk_demo_deposits_account",
        "uq_demo_deposits_ref",
        "ck_demo_deposits_amount",
        "ck_demo_deposits_state",
        "uq_demo_deposits_account_idempotency",
        "fk_seed_markers_market",
    } <= constraints

    indexes = {
        row[0]
        for row in _all(
            "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"
        )
    }
    assert {
        "idx_ledger_account",
        "idx_ledger_account_id",
        "idx_positions_market",
        "idx_orders_book",
        "idx_orders_account",
        "idx_trades_market",
        "idx_orders_account_status_id",
        "idx_orders_account_market",
        "idx_trades_maker_order_id",
        "idx_trades_taker_order_id",
        "idx_markets_status_resolved_at_id",
        "idx_markets_status_id",
        "idx_demo_deposits_state",
        "idx_demo_deposits_state_id",
    } <= indexes

    columns = {
        (row[0], row[1]): (row[2], row[3], row[4])
        for row in _all(
            "SELECT table_name, column_name, data_type, is_identity, "
            "identity_generation FROM information_schema.columns "
            "WHERE table_schema = current_schema()"
        )
    }
    for table in ("accounts", "ledger_entries", "markets", "orders", "trades", "demo_deposits"):
        data_type, is_identity, generation = columns[(table, "id")]
        assert data_type == "bigint"
        assert is_identity == "YES"
        assert generation == "BY DEFAULT"
    for table, column in (
        ("accounts", "created_at"),
        ("ledger_entries", "created_at"),
        ("markets", "created_at"),
        ("markets", "resolved_at"),
        ("orders", "created_at"),
        ("trades", "created_at"),
        ("schema_version", "applied_at"),
        ("seed_markers", "created_at"),
    ):
        assert columns[(table, column)][0] == "timestamp with time zone"

    env = os.environ.copy()
    code = (
        "from app import db; "
        "db.init_schema(); db.init_markets_schema(); db.init_demo_schema()"
    )
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", code],
            cwd=str(BACKEND_DIR),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(3)
    ]
    for proc in procs:
        stdout, stderr = proc.communicate(timeout=60)
        assert proc.returncode == 0, (stdout, stderr)
        assert "postgresql://" not in stderr
    assert _one("SELECT COUNT(*) FROM schema_version") == (1,)

    # Explicit-id inserts advance the identity sequence on the next schema init.
    explicit = _account(990001)
    assert explicit >= 1
    db.run_tx(
        lambda conn: conn.execute(
            "INSERT INTO accounts(id, telegram_id, balance_mu) VALUES (?, ?, 0)",
            (100, 990002),
        )
    )
    db.init_schema()
    next_row = db.run_tx(
        lambda conn: tuple(
            conn.execute(
                "INSERT INTO accounts(telegram_id, balance_mu) VALUES (?, 0) RETURNING id",
                (990003,),
            ).fetchone()
        )
    )
    assert int(next_row[0]) == 101

    db.run_tx(
        lambda conn: conn.execute(
            "INSERT INTO markets(id, question, resolution_source, fallback_source) "
            "VALUES (50, 'explicit', 's', 'f')"
        )
    )
    db.init_markets_schema()
    next_market = db.run_tx(
        lambda conn: tuple(
            conn.execute(
                "INSERT INTO markets(question, resolution_source, fallback_source) "
                "VALUES ('next', 's', 'f') RETURNING id"
            ).fetchone()
        )
    )
    assert int(next_market[0]) == 51


def test_postgres_constraints_and_timestamp_format(pg_schema: str) -> None:
    _init_all()
    account_id = _account(1000)

    assert _violation(
        "INSERT INTO accounts(telegram_id, balance_mu) VALUES (?, ?)", (1, -1)
    ) == "23514"
    assert _violation(
        "INSERT INTO accounts(telegram_id, balance_mu) VALUES (1000, 0)"
    ) == "23505"
    assert _violation(
        "INSERT INTO ledger_entries(account_id, delta_mu, kind, ref) "
        "VALUES (?, ?, 'GRANT', 'c:zero')",
        (account_id, 0),
    ) == "23514"
    assert _violation(
        "INSERT INTO ledger_entries(account_id, delta_mu, kind, ref) "
        "VALUES (?, 1, 'NOPE', 'c:kind')",
        (account_id,),
    ) == "23514"
    assert _violation(
        "INSERT INTO ledger_entries(account_id, delta_mu, kind, ref) "
        "VALUES (?, 1, 'GRANT', 'c:missing')",
        (999999,),
    ) == "23503"
    row = db.run_tx(
        lambda conn: tuple(
            conn.execute(
                "INSERT INTO ledger_entries(account_id, delta_mu, kind, ref) "
                "VALUES (?, 10, 'GRANT', 'c:dup') RETURNING id",
                (account_id,),
            ).fetchone()
        )
    )
    assert isinstance(row[0], int)
    assert _violation(
        "INSERT INTO ledger_entries(account_id, delta_mu, kind, ref) "
        "VALUES (?, 10, 'GRANT', 'c:dup')",
        (account_id,),
    ) == "23505"

    assert _violation(
        "INSERT INTO markets(question, resolution_source, fallback_source) "
        "VALUES ('', 's', 'f')"
    ) == "23514"
    assert _violation(
        "INSERT INTO markets(question, resolution_source, fallback_source) "
        "VALUES ('q', ' ', 'f')"
    ) == "23514"
    assert _violation(
        "INSERT INTO markets(question, resolution_source, fallback_source, status) "
        "VALUES ('q', 's', 'f', 'CLOSED')"
    ) == "23514"
    assert _violation(
        "INSERT INTO markets(question, resolution_source, fallback_source, resolution) "
        "VALUES ('q', 's', 'f', 'MAYBE')"
    ) == "23514"
    assert _violation(
        "INSERT INTO markets(question, resolution_source, fallback_source, collateral_mu) "
        "VALUES ('q', 's', 'f', -1)"
    ) == "23514"
    market_id = _market()
    assert _one("SELECT status FROM markets WHERE id = ?", (market_id,)) == ("OPEN",)

    assert _violation(
        "INSERT INTO positions(account_id, market_id, yes_qty, no_qty, "
        "reserved_yes, reserved_no) VALUES (?, ?, 1, 1, 2, 0)",
        (account_id, market_id),
    ) == "23514"
    assert _violation(
        "INSERT INTO positions(account_id, market_id, yes_qty) VALUES (?, ?, -1)",
        (account_id, market_id),
    ) == "23514"
    assert _violation(
        "INSERT INTO positions(account_id, market_id) VALUES (?, ?)",
        (999999, market_id),
    ) == "23503"
    db.run_tx(
        lambda conn: conn.execute(
            "INSERT INTO positions(account_id, market_id, yes_qty) VALUES (?, ?, 1)",
            (account_id, market_id),
        )
    )
    assert _violation(
        "INSERT INTO positions(account_id, market_id) VALUES (?, ?)",
        (account_id, market_id),
    ) == "23505"

    order_insert = (
        "INSERT INTO orders(account_id, market_id, client_order_id, outcome, action, "
        "price_mu, qty, remaining, status, seq) "
        "VALUES (?, ?, ?, 'YES', 'BUY', ?, ?, ?, 'OPEN', ?)"
    )
    assert _violation(order_insert, (account_id, market_id, "o1", 15, 1, 1, 1)) == "23514"
    assert _violation(order_insert, (account_id, market_id, "o2", 300, 1, 2, 2)) == "23514"
    assert _violation(order_insert, (999999, market_id, "o3", 300, 1, 1, 3)) == "23503"
    db.run_tx(
        lambda conn: conn.execute(
            order_insert, (account_id, market_id, "o4", 300, 1, 1, 4)
        )
    )
    assert _violation(
        order_insert, (account_id, market_id, "o4", 300, 1, 1, 5)
    ) == "23505"
    order_id = int(_one("SELECT id FROM orders WHERE client_order_id = 'o4'")[0])

    assert _violation(
        "INSERT INTO trades(market_id, maker_order_id, taker_order_id, qty, "
        "yes_price_mu, type) VALUES (?, ?, ?, 0, 300, 'MINT')",
        (market_id, order_id, order_id),
    ) == "23514"
    assert _violation(
        "INSERT INTO trades(market_id, maker_order_id, taker_order_id, qty, "
        "yes_price_mu, type) VALUES (?, ?, ?, 1, 300, 'NOPE')",
        (market_id, order_id, order_id),
    ) == "23514"
    assert _violation(
        "INSERT INTO trades(market_id, maker_order_id, taker_order_id, qty, "
        "yes_price_mu, type) VALUES (?, 999999, ?, 1, 300, 'MINT')",
        (market_id, order_id),
    ) == "23503"

    assert _violation(
        "INSERT INTO demo_deposits(account_id, ref, idempotency_key, amount_mu, state, "
        "confirm_after, expires_at, created_at, updated_at) "
        "VALUES (?, 'd:1', 'k1', 0, 'pending', 1, 2, 3, 4)",
        (account_id,),
    ) == "23514"
    assert _violation(
        "INSERT INTO demo_deposits(account_id, ref, idempotency_key, amount_mu, state, "
        "confirm_after, expires_at, created_at, updated_at) "
        "VALUES (?, 'd:2', 'k2', 100, 'weird', 1, 2, 3, 4)",
        (account_id,),
    ) == "23514"
    assert _violation(
        "INSERT INTO demo_deposits(account_id, ref, idempotency_key, amount_mu, state, "
        "confirm_after, expires_at, created_at, updated_at) "
        "VALUES (999999, 'd:3', 'k3', 100, 'pending', 1, 2, 3, 4)"
    ) == "23503"
    db.run_tx(
        lambda conn: conn.execute(
            "INSERT INTO demo_deposits(account_id, ref, idempotency_key, amount_mu, "
            "state, confirm_after, expires_at, created_at, updated_at) "
            "VALUES (?, 'd:dup', 'kd', 100, 'pending', 1, 2, 3, 4)",
            (account_id,),
        )
    )
    assert _violation(
        "INSERT INTO demo_deposits(account_id, ref, idempotency_key, amount_mu, state, "
        "confirm_after, expires_at, created_at, updated_at) "
        "VALUES (?, 'd:dup', 'kd2', 100, 'pending', 1, 2, 3, 4)",
        (account_id,),
    ) == "23505"
    assert _violation(
        "INSERT INTO demo_deposits(account_id, ref, idempotency_key, amount_mu, state, "
        "confirm_after, expires_at, created_at, updated_at) "
        "VALUES (?, 'd:dup2', 'kd', 100, 'pending', 1, 2, 3, 4)",
        (account_id,),
    ) == "23505"

    assert _violation(
        "INSERT INTO seed_markers(seed_key, market_id) VALUES ('bad', 999999)"
    ) == "23503"
    db.run_tx(
        lambda conn: conn.execute(
            "INSERT INTO seed_markers(seed_key, market_id) VALUES ('ok', ?)",
            (market_id,),
        )
    )
    assert _violation(
        "INSERT INTO seed_markers(seed_key, market_id) VALUES ('ok', ?)", (market_id,)
    ) == "23505"

    created = _one("SELECT created_at FROM accounts WHERE telegram_id = 1000")[0]
    assert isinstance(created, str)
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", created)
    parsed = datetime.strptime(created, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    assert abs((datetime.now(UTC) - parsed).total_seconds()) < 10

    resolved = db.run_tx(
        lambda conn: tuple(
            conn.execute(
                "UPDATE markets SET status = 'RESOLVED', resolution = 'YES', "
                "resolved_at = ? WHERE id = ? RETURNING resolved_at",
                ("2027-01-02 03:04:05", market_id),
            ).fetchone()
        )
    )
    assert resolved == ("2027-01-02 03:04:05",)


def test_postgres_append_only_and_terminal_triggers(pg_schema: str) -> None:
    _init_all()
    account = create_account_tx(7001)
    assert post_entry_safe(account.id, 25, "DRIP", "trig:1") > 0

    for statement in (
        "UPDATE ledger_entries SET delta_mu = delta_mu + 1",
        "DELETE FROM ledger_entries",
        "TRUNCATE ledger_entries",
    ):
        with pytest.raises(psycopg.Error) as excinfo:
            db.run_tx(lambda conn, stmt=statement: conn.execute(stmt))
        assert "append-only" in str(excinfo.value)
        assert excinfo.value.sqlstate == "P0001"
    assert _one("SELECT COUNT(*) FROM ledger_entries") == (2,)
    assert _one(
        "SELECT balance_mu FROM accounts WHERE id = ?", (account.id,)
    ) == (1_000_025,)

    ref = "dep:trigger"
    db.run_tx(
        lambda conn: conn.execute(
            "INSERT INTO demo_deposits(account_id, ref, idempotency_key, amount_mu, "
            "state, confirm_after, expires_at, created_at, updated_at) "
            "VALUES (?, ?, 'k', 100, 'pending', 1, 2, 3, 4)",
            (account.id, ref),
        )
    )
    db.run_tx(
        lambda conn: conn.execute(
            "UPDATE demo_deposits SET state = 'confirmed', updated_at = 5 WHERE ref = ?",
            (ref,),
        )
    )
    with pytest.raises(psycopg.Error) as excinfo:
        db.run_tx(
            lambda conn: conn.execute(
                "UPDATE demo_deposits SET state = 'failed', updated_at = 6 WHERE ref = ?",
                (ref,),
            )
        )
    assert "terminal state" in str(excinfo.value)
    assert _one("SELECT state FROM demo_deposits WHERE ref = ?", (ref,)) == (
        "confirmed",
    )


def post_entry_safe(account_id: int, delta: int, kind: str, ref: str) -> int:
    return db.run_tx(
        lambda conn: post_entry(conn, account_id, delta, kind, ref),
        retry_safe=True,
    )


def test_postgres_placeholder_converter_and_literal_percent(pg_schema: str) -> None:
    _init_all()
    convert = db.convert_sql_placeholders
    assert convert("SELECT ?") == "SELECT %s"
    assert convert("SELECT ?, ?") == "SELECT %s, %s"
    assert convert("SELECT '?' AS a, ? AS b") == "SELECT '?' AS a, %s AS b"
    assert convert('SELECT "?" AS a, ? AS b') == 'SELECT "?" AS a, %s AS b'
    assert convert("SELECT '100%', ?, 'it''s ?'") == (
        "SELECT '100%%', %s, 'it''s ?'"
    )
    assert convert('SELECT "a""?%" AS x, ?') == 'SELECT "a""?%%" AS x, %s'
    assert convert("SELECT 1 -- ? 50%\n, ? AS b") == (
        "SELECT 1 -- ? 50%%\n, %s AS b"
    )
    assert convert("SELECT 1 /* ? 50% */, ? AS b") == (
        "SELECT 1 /* ? 50%% */, %s AS b"
    )
    assert convert("SELECT $tag$ ? 50% $tag$, ? AS b") == (
        "SELECT $tag$ ? 50%% $tag$, %s AS b"
    )
    assert convert("SELECT 50 % 10, ? AS b") == "SELECT 50 %% 10, %s AS b"

    row = db.run_tx(
        lambda conn: tuple(
            conn.execute(
                "SELECT '100%' AS pct, 'what?' AS q, 'a''b' AS quote, ? AS v, "
                "(" + "?::integer" + " % 10) AS mod",
                (42, 53),
            ).fetchone()
        )
    )
    assert row == ("100%", "what?", "a'b", 42, 3)


def test_postgres_read_write_transaction_semantics(pg_schema: str) -> None:
    _init_all()
    isolation, read_only = db.run_tx(
        lambda conn: (
            conn.execute("SHOW transaction_isolation").fetchone()[0],
            conn.execute("SHOW transaction_read_only").fetchone()[0],
        )
    )
    assert (isolation, read_only) == ("read committed", "off")

    isolation, read_only = db.run_read(
        lambda conn: (
            conn.execute("SHOW transaction_isolation").fetchone()[0],
            conn.execute("SHOW transaction_read_only").fetchone()[0],
        )
    )
    assert (isolation, read_only) == ("repeatable read", "on")

    with pytest.raises(psycopg.Error) as excinfo:
        db.run_read(
            lambda conn: conn.execute(
                "INSERT INTO accounts(telegram_id, balance_mu) VALUES (1, 0)"
            )
        )
    assert excinfo.value.sqlstate == "25006"

    def _write_holds_lock(conn) -> bool:
        probe = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
        try:
            probe.execute("BEGIN")
            try:
                return bool(
                    probe.execute(
                        "SELECT pg_try_advisory_xact_lock(%s)", (db.ADVISORY_LOCK_KEY,)
                    ).fetchone()[0]
                )
            finally:
                probe.execute("ROLLBACK")
        finally:
            probe.close()

    assert db.run_tx(_write_holds_lock) is False

    def _read_does_not_take_lock(conn) -> bool:
        probe = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
        try:
            probe.execute("BEGIN")
            try:
                return bool(
                    probe.execute(
                        "SELECT pg_try_advisory_xact_lock(%s)", (db.ADVISORY_LOCK_KEY,)
                    ).fetchone()[0]
                )
            finally:
                probe.execute("ROLLBACK")
        finally:
            probe.close()

    assert db.run_read(_read_does_not_take_lock) is True


def test_postgres_pool_limit_exhaustion_and_recovery(
    pg_schema: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_all()
    monkeypatch.setattr(db, "POOL_ACQUIRE_TIMEOUT_S", 0.2)

    first = db.connect()
    second = db.connect()
    try:
        assert db.pool_stats()["readers_open"] == 2
        assert db.pool_stats()["total_open"] == 3
        started = time.monotonic()
        with pytest.raises(db.DatabaseUnavailable) as excinfo:
            db.run_tx(lambda conn: conn.execute("SELECT 1").fetchone(), immediate=False)
        elapsed = time.monotonic() - started
        assert excinfo.value.status_code == 503
        assert excinfo.value.detail == "database unavailable"
        assert elapsed < 2.0
        assert db.pool_stats()["total_open"] <= 3
    finally:
        first.close()
        second.close()

    # Writer slot exhaustion also returns 503 after the wait timeout.
    entered = threading.Event()
    release = threading.Event()
    result: list[int] = []
    errors: list[BaseException] = []

    def hold_writer(conn) -> int:
        entered.set()
        assert release.wait(timeout=5)
        return int(conn.execute("SELECT 41 + 1").fetchone()[0])

    def worker() -> None:
        try:
            result.append(db.run_tx(hold_writer))
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    thread = threading.Thread(target=worker)
    thread.start()
    assert entered.wait(timeout=5)
    try:
        with pytest.raises(db.DatabaseUnavailable) as excinfo:
            db.run_tx(lambda conn: conn.execute("SELECT 1"))
        assert excinfo.value.status_code == 503
    finally:
        release.set()
        thread.join(timeout=10)
    assert not errors
    assert result == [42]
    assert db.pool_stats()["total_open"] <= 3


def test_postgres_reconnects_after_server_terminated_connection(
    pg_schema: str,
) -> None:
    _init_all()

    writer_pid = db.run_tx(
        lambda conn: int(conn.execute("SELECT pg_backend_pid()").fetchone()[0])
    )
    assert db.pool_stats()["writer_opens"] == 1
    admin = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
    try:
        admin.execute("SELECT pg_terminate_backend(%s)", (writer_pid,))
        for _ in range(100):
            row = admin.execute(
                "SELECT 1 FROM pg_stat_activity WHERE pid = %s", (writer_pid,)
            ).fetchone()
            if row is None:
                break
            time.sleep(0.02)
    finally:
        admin.close()
    inserted = db.run_tx(
        lambda conn: tuple(
            conn.execute(
                "INSERT INTO accounts(telegram_id, balance_mu) VALUES (?, 0) RETURNING id",
                (8801,),
            ).fetchone()
        )
    )
    assert int(inserted[0]) >= 1
    stats = db.pool_stats()
    assert stats["writer_closes"] >= 1
    assert stats["writer_opens"] >= 2
    assert stats["writer_reopens"] >= 1

    reader_pid = db.run_tx(
        lambda conn: int(conn.execute("SELECT pg_backend_pid()").fetchone()[0]),
        immediate=False,
    )
    admin = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
    try:
        admin.execute("SELECT pg_terminate_backend(%s)", (reader_pid,))
        for _ in range(100):
            row = admin.execute(
                "SELECT 1 FROM pg_stat_activity WHERE pid = %s", (reader_pid,)
            ).fetchone()
            if row is None:
                break
            time.sleep(0.02)
    finally:
        admin.close()
    assert db.run_tx(
        lambda conn: conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0],
        immediate=False,
    ) == 1
    stats = db.pool_stats()
    assert stats["readers_closes"] >= 1
    assert stats["readers_opens"] >= 2


def test_postgres_errors_never_leak_url(
    pg_schema: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "pg-super-secret-password-123"
    bad_url = f"postgresql://someone:{secret}@127.0.0.1:1/nope?sslmode=disable"
    monkeypatch.setenv("DATABASE_URL", bad_url)
    monkeypatch.setattr(db, "STARTUP_RETRY_DELAY_S", 0)
    monkeypatch.setattr(db, "PG_CONNECT_TIMEOUT_S", 0.2)
    db.reset_pg_pool()
    caplog.set_level(logging.DEBUG)

    with pytest.raises(db.DatabaseUnavailable) as tx_exc:
        db.run_tx(lambda conn: conn.execute("SELECT 1"))
    assert tx_exc.value.status_code == 503
    assert tx_exc.value.detail == "database unavailable"
    with pytest.raises(db.DatabaseStartupError) as startup_exc:
        db.init_schema()
    assert str(startup_exc.value) == "database initialization failed"
    for exc in (tx_exc.value, startup_exc.value):
        assert secret not in str(exc)
        assert secret not in repr(exc)
        assert "postgresql://" not in str(exc)
    assert secret not in caplog.text
    assert "postgresql://" not in caplog.text
    assert "sqlstate=" in caplog.text


def test_postgres_test_url_validation_refuses_remote() -> None:
    import conftest

    with pytest.raises(ValueError, match="localhost"):
        conftest.validate_local_test_database_url(
            "postgresql://user:secret@db.example.com:5432/app"
        )
    with pytest.raises(ValueError, match="valid Postgres"):
        conftest.validate_local_test_database_url("not a connection string")
    params = conftest.validate_local_test_database_url(
        "postgresql://user:pw@127.0.0.1:5432/app?sslmode=disable"
    )
    assert params["host"] == "127.0.0.1"
    assert params["sslmode"] == "disable"


def test_sqlite_mode_remains_default_when_database_url_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert db.db_mode() == "sqlite"
    assert db.LeaderGuard().ensure_leader() is True
    monkeypatch.setenv("DATABASE_URL", "")
    assert db.db_mode() == "sqlite"
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/example")
    assert db.db_mode() == "postgres"


def test_postgres_leader_guard_and_failover(pg_schema: str) -> None:
    first = db.LeaderGuard()
    second = db.LeaderGuard()
    try:
        assert first.ensure_leader() is True
        assert second.ensure_leader() is False

        # Re-checking while holding the lock succeeds without stacking locks.
        assert first.ensure_leader() is True
        assert second.ensure_leader() is False

        # Terminate the leader session connection and confirm standby takes over.
        leader_pid = None
        admin = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True)
        try:
            row = admin.execute(
                "SELECT pid FROM pg_locks "
                "WHERE locktype = 'advisory' AND granted AND objid = %s",
                (db.LEADER_LOCK_KEY & 0xFFFFFFFF,),
            ).fetchone()
            if row is not None:
                leader_pid = int(row[0])
            else:
                # Bigint advisory locks use (classid = key >> 32, objid = key & 0xffffffff).
                row = admin.execute(
                    "SELECT pid FROM pg_locks "
                    "WHERE locktype = 'advisory' AND granted AND classid = %s AND objid = %s",
                    ((db.LEADER_LOCK_KEY >> 32) & 0xFFFFFFFF, db.LEADER_LOCK_KEY & 0xFFFFFFFF),
                ).fetchone()
                assert row is not None
                leader_pid = int(row[0])
            admin.execute("SELECT pg_terminate_backend(%s)", (leader_pid,))
            for _ in range(100):
                alive = admin.execute(
                    "SELECT 1 FROM pg_stat_activity WHERE pid = %s", (leader_pid,)
                ).fetchone()
                if alive is None:
                    break
                time.sleep(0.02)
        finally:
            admin.close()

        assert second.ensure_leader() is True
        assert first.ensure_leader() is False
    finally:
        second.close()
        first.close()

    third = db.LeaderGuard()
    try:
        assert third.ensure_leader() is True
    finally:
        third.close()


def test_postgres_main_lifespan_pool_shutdown_and_leader_guard(
    pg_schema: str, tmp_path: Path
) -> None:
    _init_all()
    settings = Settings(
        db_path=str(tmp_path / "unused.db"),
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret="test-jwt-secret-0123456789abcdef",
        admin_key="test-admin-key",
        debug_metrics=False,
    )
    app = create_app(settings, mm_enabled=True)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert app.state.leader_guard is not None
        assert app.state.leader_guard.ensure_leader() is True
        standby = db.LeaderGuard()
        try:
            assert standby.ensure_leader() is False
        finally:
            standby.close()

    # On exit, pool and leader guard are closed cleanly and leadership is released.
    assert db.pool_stats()["total_open"] == 0
    next_leader = db.LeaderGuard()
    try:
        assert next_leader.ensure_leader() is True
    finally:
        next_leader.close()


def test_postgres_leader_guard_blocks_standby_mm_and_demo_scheduler(
    pg_schema: str, tmp_path: Path
) -> None:
    _init_all()
    holder = db.LeaderGuard()
    assert holder.ensure_leader() is True
    standby = db.LeaderGuard()
    try:
        # Standby matcher skips MM_REQUOTE when another process holds LEADER_LOCK_KEY.
        matcher = Matcher(str(tmp_path / "unused.db"), mm_bot_id=1, leader_guard=standby)

        async def _run_mm_and_demo() -> tuple[dict, int]:
            await matcher.start()
            try:
                mm_res = await matcher.submit("MM_REQUOTE", market_id=1)
            finally:
                await matcher.stop()

            stop = asyncio.Event()
            task = asyncio.create_task(
                demo_service.scheduler_loop(
                    str(tmp_path / "unused.db"), stop, leader_guard=standby
                )
            )
            await asyncio.sleep(0.08)
            stop.set()
            await task
            return mm_res, 1

        mm_res, _ = asyncio.run(_run_mm_and_demo())
        assert mm_res == {"skipped": "not_leader"}
    finally:
        standby.close()
        holder.close()


def test_postgres_main_startup_failure_is_sanitized_and_closes_pool(
    pg_schema: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret = "pg-startup-secret-999"
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql://someone:{secret}@127.0.0.1:1/nope?sslmode=disable",
    )
    monkeypatch.setattr(db, "STARTUP_RETRY_DELAY_S", 0)
    monkeypatch.setattr(db, "PG_CONNECT_TIMEOUT_S", 0.2)
    db.reset_pg_pool()

    settings = Settings(
        db_path=str(tmp_path / "unused.db"),
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret="test-jwt-secret-0123456789abcdef",
        admin_key="test-admin-key",
        debug_metrics=False,
    )
    app = create_app(settings, mm_enabled=False)
    with pytest.raises(db.DatabaseStartupError) as excinfo:
        with TestClient(app):
            pass
    assert str(excinfo.value) == "database initialization failed"
    assert secret not in str(excinfo.value)
    assert "postgresql://" not in str(excinfo.value)
    assert db.pool_stats()["total_open"] == 0
