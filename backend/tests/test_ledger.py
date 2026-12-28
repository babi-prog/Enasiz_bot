from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import invariants
from app.db import connect, init_schema, run_tx
from app.ledger import (
    WELCOME_GRANT_MU,
    OverdraftError,
    RefConflict,
    ValidationError,
    create_account_tx,
    get_balance,
    post_entry,
)


def _account(db_path: str, telegram_id: int = 1001) -> int:
    return create_account_tx(telegram_id, db_path=db_path).id


def test_create_account_grants_once(db_path: str) -> None:
    first = create_account_tx(42, db_path=db_path)
    second = create_account_tx(42, db_path=db_path)
    assert first.id == second.id
    assert first.balance_mu == WELCOME_GRANT_MU
    assert second.balance_mu == WELCOME_GRANT_MU

    conn = connect(db_path)
    try:
        entries = conn.execute(
            "SELECT kind, delta_mu, ref FROM ledger_entries WHERE account_id = ?",
            (first.id,),
        ).fetchall()
    finally:
        conn.close()
    assert len(entries) == 1
    assert entries[0]["kind"] == "GRANT"
    assert entries[0]["delta_mu"] == WELCOME_GRANT_MU
    assert entries[0]["ref"] == f"grant:{first.id}"
    assert invariants.check(db_path) == []


def test_concurrent_double_create_gives_one_grant(db_path: str) -> None:
    def worker(_: int) -> int:
        return create_account_tx(777, db_path=db_path).id

    with ThreadPoolExecutor(max_workers=50) as pool:
        ids = list(pool.map(worker, range(50)))

    assert len(set(ids)) == 1
    account_id = ids[0]
    conn = connect(db_path)
    try:
        n_accounts = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        grants = conn.execute(
            "SELECT COUNT(*) FROM ledger_entries WHERE kind = 'GRANT' AND account_id = ?",
            (account_id,),
        ).fetchone()[0]
        balance = get_balance(conn, account_id)
    finally:
        conn.close()
    assert n_accounts == 1
    assert grants == 1
    assert balance == WELCOME_GRANT_MU
    assert invariants.check(db_path) == []


def test_overdraft_rolls_back_fully(db_path: str) -> None:
    account_id = _account(db_path)

    def spend_too_much(conn: sqlite3.Connection) -> None:
        post_entry(conn, account_id, -500_000, "ORDER_RESERVE", "reserve:1")
        post_entry(conn, account_id, -500_001, "ORDER_RESERVE", "reserve:2")

    with pytest.raises(OverdraftError):
        run_tx(spend_too_much, db_path=db_path)

    conn = connect(db_path)
    try:
        assert get_balance(conn, account_id) == WELCOME_GRANT_MU
        count = conn.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0]
    finally:
        conn.close()
    assert count == 1
    assert invariants.check(db_path) == []


def test_overdraft_savepoint_protects_caller_tx(db_path: str) -> None:
    account_id = _account(db_path)

    def catch_inside(conn: sqlite3.Connection) -> None:
        post_entry(conn, account_id, 400_000, "DEMO_DEPOSIT", "demo:ok")
        with pytest.raises(OverdraftError):
            post_entry(conn, account_id, -1_500_000, "ORDER_RESERVE", "reserve:bad")
        # Earlier write survives, failed one left no trace.
        assert conn.execute(
            "SELECT COUNT(*) FROM ledger_entries WHERE ref = 'reserve:bad'"
        ).fetchone()[0] == 0

    run_tx(catch_inside, db_path=db_path)
    conn = connect(db_path)
    try:
        assert get_balance(conn, account_id) == 1_400_000
    finally:
        conn.close()
    assert invariants.check(db_path) == []


def test_duplicate_ref_same_data_noop_different_data_conflict(db_path: str) -> None:
    account_id = _account(db_path)

    def first(conn: sqlite3.Connection) -> int:
        return post_entry(conn, account_id, 250_000, "DEMO_DEPOSIT", "demo:abc")

    entry_id = run_tx(first, db_path=db_path)
    again = run_tx(first, db_path=db_path)
    assert again == entry_id

    conn = connect(db_path)
    try:
        assert get_balance(conn, account_id) == WELCOME_GRANT_MU + 250_000
        count = conn.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0]
    finally:
        conn.close()
    assert count == 2

    def conflicting(conn: sqlite3.Connection) -> int:
        return post_entry(conn, account_id, 300_000, "DEMO_DEPOSIT", "demo:abc")

    with pytest.raises(RefConflict):
        run_tx(conflicting, db_path=db_path)

    conn = connect(db_path)
    try:
        assert get_balance(conn, account_id) == WELCOME_GRANT_MU + 250_000
        count = conn.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0]
    finally:
        conn.close()
    assert count == 2
    assert invariants.check(db_path) == []


def test_append_only_triggers(db_path: str) -> None:
    account_id = _account(db_path)
    conn = connect(db_path)
    try:
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(
                "UPDATE ledger_entries SET delta_mu = 1 WHERE account_id = ?", (account_id,)
            )
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM ledger_entries WHERE account_id = ?", (account_id,))
        rows = conn.execute(
            "SELECT delta_mu FROM ledger_entries WHERE account_id = ?", (account_id,)
        ).fetchall()
    finally:
        conn.close()
    assert [r[0] for r in rows] == [WELCOME_GRANT_MU]


def test_strict_integer_money(db_path: str) -> None:
    account_id = _account(db_path)
    conn = connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for bad in (1.5, 2.0, True, "100"):
            with pytest.raises(ValidationError):
                post_entry(conn, account_id, bad, "DEMO_DEPOSIT", f"bad:{bad!r}")  # type: ignore[arg-type]
        conn.execute("ROLLBACK")
    finally:
        conn.close()


def test_checker_detects_corrupted_balance(db_path: str) -> None:
    account_id = _account(db_path)
    assert invariants.check(db_path) == []

    raw = sqlite3.connect(db_path)
    try:
        raw.execute("UPDATE accounts SET balance_mu = balance_mu + 1 WHERE id = ?", (account_id,))
        raw.commit()
    finally:
        raw.close()

    violations = invariants.check(db_path)
    assert violations, "checker failed to detect corrupted balance"
    assert any("balance" in v for v in violations)
    assert invariants.main([db_path]) == 1

    raw = sqlite3.connect(db_path)
    try:
        raw.execute("UPDATE accounts SET balance_mu = balance_mu - 1 WHERE id = ?", (account_id,))
        raw.commit()
    finally:
        raw.close()
    assert invariants.check(db_path) == []
    assert invariants.main([db_path]) == 0


def test_schema_is_reinitialisable(db_path: str) -> None:
    init_schema(db_path)
    account_id = _account(db_path)
    assert create_account_tx(1001, db_path=db_path).id == account_id
    assert invariants.check(db_path) == []
