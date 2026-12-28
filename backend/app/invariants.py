"""Invariant checker. ``check(db_path)`` returns a list of human-readable violations.

CLI: ``python -m app.invariants [db_path]`` exits 1 when any violation is found.
"""

from __future__ import annotations

import sqlite3
import sys

from .config import get_settings
from .ledger import WELCOME_GRANT_MU

DEPOSIT_KINDS = ("GRANT", "DEMO_DEPOSIT", "DRIP")


def _tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','trigger')"
    ).fetchall()
    return {r[0] for r in rows}


def _check_base(conn: sqlite3.Connection, names: set[str], v: list[str]) -> None:
    # Append-only triggers must exist.
    for trig in ("ledger_entries_no_update", "ledger_entries_no_delete"):
        if trig not in names:
            v.append(f"missing trigger {trig}")

    # Per-account balance must equal the sum of its ledger entries.
    rows = conn.execute(
        "SELECT a.id, a.balance_mu, COALESCE(SUM(e.delta_mu), 0) AS ledger_sum "
        "FROM accounts a LEFT JOIN ledger_entries e ON e.account_id = a.id "
        "GROUP BY a.id"
    ).fetchall()
    total_balance = 0
    for account_id, balance, ledger_sum in rows:
        total_balance += balance
        if balance < 0:
            v.append(f"account {account_id} has negative balance {balance}")
        if balance != ledger_sum:
            v.append(
                f"account {account_id} balance {balance} != ledger sum {ledger_sum}"
            )

    # Every account has exactly its welcome grant of 1,000,000 mu with ref grant:{id}.
    for (account_id,) in conn.execute("SELECT id FROM accounts").fetchall():
        grant = conn.execute(
            "SELECT delta_mu, kind FROM ledger_entries WHERE ref = ?",
            (f"grant:{account_id}",),
        ).fetchone()
        if grant is None:
            v.append(f"account {account_id} missing welcome grant")
        elif grant[0] != WELCOME_GRANT_MU or grant[1] != "GRANT":
            v.append(f"account {account_id} welcome grant has wrong amount/kind")

    # No duplicate refs (also enforced by UNIQUE).
    dups = conn.execute(
        "SELECT ref, COUNT(*) c FROM ledger_entries GROUP BY ref HAVING c > 1"
    ).fetchall()
    for ref, c in dups:
        v.append(f"duplicate ledger ref {ref!r} x{c}")

    # Conservation: balances + open order reserves + market collateral == inflow kinds.
    deposit_sum = conn.execute(
        "SELECT COALESCE(SUM(delta_mu), 0) FROM ledger_entries WHERE kind IN (?,?,?)",
        DEPOSIT_KINDS,
    ).fetchone()[0]
    reserved_sum = 0
    if "orders" in names:
        reserved_sum = conn.execute(
            "SELECT COALESCE(SUM(reserved_mu), 0) FROM orders WHERE status = 'OPEN'"
        ).fetchone()[0]
    collateral_sum = 0
    if "markets" in names:
        collateral_sum = conn.execute(
            "SELECT COALESCE(SUM(collateral_mu), 0) FROM markets"
        ).fetchone()[0]
    if total_balance + reserved_sum + collateral_sum != deposit_sum:
        v.append(
            f"conservation violated: balances {total_balance} + reserved {reserved_sum} "
            f"+ collateral {collateral_sum} != deposits {deposit_sum}"
        )


def _check_demo(conn: sqlite3.Connection, v: list[str]) -> None:
    rows = conn.execute(
        "SELECT ref, account_id, amount_mu, state FROM demo_deposits"
    ).fetchall()
    for ref, account_id, amount_mu, state in rows:
        entries = conn.execute(
            "SELECT account_id, delta_mu, kind FROM ledger_entries WHERE ref = ?",
            (f"demo:{ref}",),
        ).fetchall()
        if state == "confirmed":
            if len(entries) != 1:
                v.append(
                    f"confirmed demo deposit {ref} has {len(entries)} ledger entries (want 1)"
                )
            else:
                e_account, e_delta, e_kind = entries[0]
                if (e_account, e_delta, e_kind) != (account_id, amount_mu, "DEMO_DEPOSIT"):
                    v.append(f"confirmed demo deposit {ref} ledger entry does not match")
        elif entries:
            v.append(
                f"demo deposit {ref} in state {state} must not have ledger entries "
                f"(found {len(entries)})"
            )

    # Any demo:* ledger entry must belong to a confirmed deposit.
    for (ledger_ref,) in conn.execute(
        "SELECT ref FROM ledger_entries WHERE ref LIKE 'demo:%'"
    ).fetchall():
        ref = ledger_ref.split(":", 1)[1]
        row = conn.execute(
            "SELECT state FROM demo_deposits WHERE ref = ?", (ref,)
        ).fetchone()
        if row is None:
            v.append(f"ledger entry {ledger_ref} has no matching demo deposit")
        elif row[0] != "confirmed":
            v.append(f"ledger entry {ledger_ref} exists while deposit state is {row[0]}")


def check(db_path: str | None = None) -> list[str]:
    path = db_path or get_settings().db_path
    violations: list[str] = []
    try:
        conn = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=5.0)
    except sqlite3.Error as exc:
        return [f"cannot open database {path}: {exc}"]
    try:
        names = _tables(conn)
        if "accounts" not in names or "ledger_entries" not in names:
            return [f"database {path} missing core tables"]
        _check_base(conn, names, violations)
        if "demo_deposits" in names:
            _check_demo(conn, violations)
    except sqlite3.Error as exc:
        violations.append(f"checker error: {exc}")
    finally:
        conn.close()
    return violations


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    path = args[0] if args else get_settings().db_path
    violations = check(path)
    if violations:
        print(f"INVARIANTS FAILED for {path}:")
        for item in violations:
            print(f"  - {item}")
        return 1
    print(f"OK: invariants hold for {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
