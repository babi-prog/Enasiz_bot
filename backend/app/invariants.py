"""Invariant checker. ``check(db_path)`` returns a list of human-readable violations.

CLI: ``python -m app.invariants [db_path]`` exits 1 when any violation is found.

Mode follows the environment like the rest of the app: a non-empty
``DATABASE_URL`` checks Postgres inside one read-only transaction; otherwise the
SQLite file at ``db_path`` (or ``DB_PATH``) is checked.
"""

from __future__ import annotations

import sqlite3
import sys

from . import db
from .config import get_settings
from .ledger import WELCOME_GRANT_MU

DEPOSIT_KINDS = ("GRANT", "DEMO_DEPOSIT", "DRIP")


def _tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','trigger')"
    ).fetchall()
    return {r[0] for r in rows}


def _pg_tables(conn) -> set[str]:
    tables = {
        r[0]
        for r in conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
        ).fetchall()
    }
    triggers = {
        r[0]
        for r in conn.execute(
            "SELECT t.tgname FROM pg_trigger t "
            "JOIN pg_class c ON c.oid = t.tgrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = current_schema() AND NOT t.tgisinternal"
        ).fetchall()
    }
    return tables | triggers


def _check_base(conn, names: set[str], v: list[str]) -> None:
    # Append-only triggers must exist.
    for trig in ("ledger_entries_no_update", "ledger_entries_no_delete"):
        if trig not in names:
            v.append(f"missing trigger {trig}")

    # Per-account balance must equal the sum of its ledger entries.
    rows = conn.execute(
        "SELECT a.id, a.balance_mu, "
        "CAST(COALESCE(SUM(e.delta_mu), 0) AS BIGINT) AS ledger_sum "
        "FROM accounts a LEFT JOIN ledger_entries e ON e.account_id = a.id "
        "GROUP BY a.id ORDER BY a.id"
    ).fetchall()
    total_balance = 0
    for account_id, balance, ledger_sum in rows:
        total_balance += int(balance)
        if balance < 0:
            v.append(f"account {account_id} has negative balance {balance}")
        if balance != ledger_sum:
            v.append(
                f"account {account_id} balance {balance} != ledger sum {ledger_sum}"
            )

    # Every account has exactly its welcome grant of 1,000,000 mu with ref grant:{id}.
    for (account_id,) in conn.execute("SELECT id FROM accounts ORDER BY id").fetchall():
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
        "SELECT ref, COUNT(*) FROM ledger_entries GROUP BY ref HAVING COUNT(*) > 1"
    ).fetchall()
    for ref, c in dups:
        v.append(f"duplicate ledger ref {ref!r} x{c}")

    # Conservation: balances + open order reserves + market collateral == inflow kinds.
    deposit_sum = int(
        conn.execute(
            "SELECT CAST(COALESCE(SUM(delta_mu), 0) AS BIGINT) FROM ledger_entries "
            "WHERE kind IN (?,?,?)",
            DEPOSIT_KINDS,
        ).fetchone()[0]
    )
    reserved_sum = 0
    if "orders" in names:
        reserved_sum = int(
            conn.execute(
                "SELECT CAST(COALESCE(SUM(reserved_mu), 0) AS BIGINT) FROM orders "
                "WHERE status = 'OPEN'"
            ).fetchone()[0]
        )
    collateral_sum = 0
    if "markets" in names:
        collateral_sum = int(
            conn.execute(
                "SELECT CAST(COALESCE(SUM(collateral_mu), 0) AS BIGINT) FROM markets"
            ).fetchone()[0]
        )
    if total_balance + reserved_sum + collateral_sum != deposit_sum:
        v.append(
            f"conservation violated: balances {total_balance} + reserved {reserved_sum} "
            f"+ collateral {collateral_sum} != deposits {deposit_sum}"
        )


def _check_demo(conn, v: list[str]) -> None:
    rows = conn.execute(
        "SELECT ref, account_id, amount_mu, state FROM demo_deposits ORDER BY id"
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
    # substr() is used instead of LIKE because LIKE case rules differ by mode.
    for (ledger_ref,) in conn.execute(
        "SELECT ref FROM ledger_entries WHERE substr(ref, 1, 5) = ?", ("demo:",)
    ).fetchall():
        ref = ledger_ref.split(":", 1)[1]
        row = conn.execute(
            "SELECT state FROM demo_deposits WHERE ref = ?", (ref,)
        ).fetchone()
        if row is None:
            v.append(f"ledger entry {ledger_ref} has no matching demo deposit")
        elif row[0] != "confirmed":
            v.append(f"ledger entry {ledger_ref} exists while deposit state is {row[0]}")


def _check_markets(conn, names: set[str], v: list[str]) -> None:
    needed = {"markets", "positions", "orders", "trades"}
    if not needed.issubset(names):
        v.append(f"incomplete market tables: have {sorted(needed & names)}, need {sorted(needed)}")
        return

    # --- Per-market share and collateral conservation ---
    for mid, status, resolution, collateral in conn.execute(
        "SELECT id, status, resolution, collateral_mu FROM markets ORDER BY id"
    ).fetchall():
        total_yes = int(
            conn.execute(
                "SELECT CAST(COALESCE(SUM(yes_qty), 0) AS BIGINT) FROM positions "
                "WHERE market_id = ?",
                (mid,),
            ).fetchone()[0]
        )
        total_no = int(
            conn.execute(
                "SELECT CAST(COALESCE(SUM(no_qty), 0) AS BIGINT) FROM positions "
                "WHERE market_id = ?",
                (mid,),
            ).fetchone()[0]
        )
        if total_yes != total_no:
            v.append(f"market {mid}: total YES {total_yes} != total NO {total_no}")
        if collateral != 1000 * total_yes:
            v.append(
                f"market {mid}: collateral {collateral} != 1000 * total YES ({1000 * total_yes})"
            )
        if status == "OPEN":
            if resolution is not None:
                v.append(f"market {mid}: OPEN market has resolution {resolution}")
        elif status == "RESOLVED":
            if resolution not in ("YES", "NO"):
                v.append(f"market {mid}: RESOLVED with bad resolution {resolution}")
            if total_yes != 0 or total_no != 0 or collateral != 0:
                v.append(f"market {mid}: resolved market still holds shares or collateral")
        elif status == "VOID":
            if resolution != "VOID":
                v.append(f"market {mid}: VOID with resolution {resolution}")
            if total_yes != 0 or total_no != 0 or collateral != 0:
                v.append(f"market {mid}: void market still holds shares or collateral")
        else:
            v.append(f"market {mid}: unknown status {status}")

    # --- Open-order reserves vs remaining quantities ---
    for row in conn.execute(
        "SELECT id, market_id, account_id, outcome, action, price_mu, remaining, "
        "reserved_mu, status, qty FROM orders ORDER BY id"
    ).fetchall():
        oid, mid, aid, outcome, action, price, remaining, reserved, status, qty = row
        if status == "OPEN":
            if remaining <= 0 or remaining > qty:
                v.append(f"order {oid}: OPEN with bad remaining {remaining} (qty {qty})")
            if action == "BUY":
                if reserved != price * remaining:
                    v.append(
                        f"order {oid}: OPEN BUY reserved_mu {reserved} != price*remaining "
                        f"({price * remaining})"
                    )
            elif reserved != 0:
                v.append(f"order {oid}: OPEN SELL has reserved_mu {reserved}")
        else:
            if remaining != 0 or reserved != 0:
                v.append(
                    f"order {oid}: {status} order has remaining={remaining} reserved_mu={reserved}"
                )

    # --- Position reserved shares match open SELL orders (both directions) ---
    pos_rows = conn.execute(
        "SELECT account_id, market_id, reserved_yes, reserved_no FROM positions"
    ).fetchall()
    pos_map = {(r[0], r[1]): (r[2], r[3]) for r in pos_rows}
    expected: dict[tuple[int, int], list[int]] = {}
    for aid, mid, outcome, _action, remaining, _status in conn.execute(
        "SELECT account_id, market_id, outcome, action, remaining, status FROM orders "
        "WHERE status = 'OPEN' AND action = 'SELL'"
    ).fetchall():
        key = (aid, mid)
        bucket = expected.setdefault(key, [0, 0])
        bucket[0 if outcome == "YES" else 1] += remaining
    market_status = {
        r[0]: r[1] for r in conn.execute("SELECT id, status FROM markets").fetchall()
    }
    for key in set(pos_map) | set(expected):
        exp_yes, exp_no = expected.get(key, (0, 0))
        got_yes, got_no = pos_map.get(key, (0, 0))
        if (got_yes, got_no) != (exp_yes, exp_no):
            v.append(
                f"position {key}: reserved YES/NO ({got_yes},{got_no}) != open SELL remaining "
                f"({exp_yes},{exp_no})"
            )
    for _aid, mid in pos_map:
        if mid not in market_status:
            v.append(f"position for market {mid}: references missing market")

    # --- No crossed book, no open orders in closed markets ---
    by_market: dict[int, list[tuple[int, str, str, int]]] = {}
    for mid, aid, outcome, action, price, _remaining in conn.execute(
        "SELECT market_id, account_id, outcome, action, price_mu, remaining "
        "FROM orders WHERE status = 'OPEN'"
    ).fetchall():
        side = "BID" if (action == "BUY") == (outcome == "YES") else "ASK"
        yes_price = price if outcome == "YES" else 1000 - price
        by_market.setdefault(mid, []).append((aid, side, outcome, yes_price))
    for mid, rows in by_market.items():
        if market_status.get(mid) != "OPEN":
            v.append(f"market {mid}: has {len(rows)} open orders while not OPEN")
            continue
        bids = [r[3] for r in rows if r[1] == "BID"]
        asks = [r[3] for r in rows if r[1] == "ASK"]
        if bids and asks and max(bids) >= min(asks):
            v.append(f"market {mid}: crossed book max bid {max(bids)} >= min ask {min(asks)}")

    # --- Duplicate idempotency keys ---
    for aid, cid, count in conn.execute(
        "SELECT account_id, client_order_id, COUNT(*) FROM orders "
        "GROUP BY account_id, client_order_id HAVING COUNT(*) > 1"
    ).fetchall():
        v.append(f"duplicate order key account {aid} client_order_id {cid!r} x{count}")

    # --- Trade consistency ---
    for row in conn.execute(
        "SELECT t.id, t.type, t.yes_price_mu, mo.action, mo.outcome, mo.price_mu, "
        "ko.action, ko.outcome, t.qty "
        "FROM trades t JOIN orders mo ON mo.id = t.maker_order_id "
        "JOIN orders ko ON ko.id = t.taker_order_id ORDER BY t.id"
    ).fetchall():
        tid, ttype, yes_price, m_action, m_outcome, m_price, t_action, t_outcome, qty = row
        if m_action == "BUY" and t_action == "BUY":
            want = "MINT"
        elif m_action == "SELL" and t_action == "SELL":
            want = "MERGE"
        else:
            want = "TRANSFER"
            if m_outcome != t_outcome:
                v.append(f"trade {tid}: TRANSFER between different outcomes")
        if ttype != want:
            v.append(f"trade {tid}: type {ttype} != expected {want}")
        maker_yes = m_price if m_outcome == "YES" else 1000 - m_price
        if yes_price != maker_yes:
            v.append(f"trade {tid}: yes_price {yes_price} != maker price {maker_yes}")
        if qty <= 0:
            v.append(f"trade {tid}: non-positive qty {qty}")


def _run_checks(conn, names: set[str], label: str) -> list[str]:
    violations: list[str] = []
    if "accounts" not in names or "ledger_entries" not in names:
        return [f"database {label} missing core tables"]
    _check_base(conn, names, violations)
    if "demo_deposits" in names:
        _check_demo(conn, violations)
    if "markets" in names:
        _check_markets(conn, names, violations)
    return violations


def _check_postgres() -> list[str]:
    def _do(conn) -> list[str]:
        return _run_checks(conn, _pg_tables(conn), "postgres")

    try:
        return db.run_read(_do)
    except db.DatabaseUnavailable:
        return ["cannot open database postgres: database unavailable"]
    except Exception as exc:
        return [f"checker error: {type(exc).__name__}: {exc}"]


def check(db_path: str | None = None) -> list[str]:
    if db.db_mode() == "postgres":
        return _check_postgres()
    path = db_path or get_settings().db_path
    try:
        conn = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=5.0)
    except sqlite3.Error as exc:
        return [f"cannot open database {path}: {exc}"]
    try:
        return _run_checks(conn, _tables(conn), path)
    except sqlite3.Error as exc:
        return [f"checker error: {exc}"]
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if db.db_mode() == "postgres":
        label = "postgres"
        violations = check()
    else:
        path = args[0] if args else get_settings().db_path
        label = path
        violations = check(path)
    if violations:
        print(f"INVARIANTS FAILED for {label}:")
        for item in violations:
            print(f"  - {item}")
        return 1
    print(f"OK: invariants hold for {label}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
