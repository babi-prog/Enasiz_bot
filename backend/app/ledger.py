"""Append-only ledger primitives. All money amounts are integer mu (1000 mu = 1 point)."""

from __future__ import annotations

from dataclasses import dataclass

from .db import DbConnection, DbRow, run_tx

WELCOME_GRANT_MU = 1_000_000

ALLOWED_KINDS = frozenset(
    {"GRANT", "DEMO_DEPOSIT", "ORDER_RESERVE", "ORDER_RELEASE", "SETTLEMENT", "DRIP"}
)


class LedgerError(Exception):
    """Base error for ledger operations."""


class RefConflict(LedgerError):
    """Same ref reused with different account/delta/kind."""


class OverdraftError(LedgerError):
    """Posting the entry would make the account balance negative."""


class ValidationError(LedgerError):
    """Invalid ledger input."""


@dataclass(frozen=True)
class Account:
    id: int
    telegram_id: int
    balance_mu: int


def _row_to_account(row: DbRow) -> Account:
    return Account(id=row["id"], telegram_id=row["telegram_id"], balance_mu=row["balance_mu"])


def _require_int(value: object, name: str) -> int:
    # bool is a subclass of int: reject it explicitly.
    if type(value) is not int:
        raise ValidationError(f"{name} must be a strict integer")
    return value


def create_account(conn: DbConnection, telegram_id: int) -> Account:
    """Create account + 1,000,000 mu welcome grant in the caller's transaction.

    Repeating the call for an existing telegram_id returns the existing account and
    never creates a second grant.
    """
    tid = _require_int(telegram_id, "telegram_id")
    cur = conn.execute(
        "INSERT INTO accounts(telegram_id, balance_mu) VALUES (?, 0) "
        "ON CONFLICT(telegram_id) DO NOTHING",
        (tid,),
    )
    row = conn.execute(
        "SELECT id, telegram_id, balance_mu FROM accounts WHERE telegram_id = ?", (tid,)
    ).fetchone()
    if row is None:  # pragma: no cover - defensive
        raise LedgerError("account insert failed")
    account_id = row["id"]
    if cur.rowcount == 1:
        post_entry(conn, account_id, WELCOME_GRANT_MU, "GRANT", f"grant:{account_id}")
    fresh = conn.execute(
        "SELECT id, telegram_id, balance_mu FROM accounts WHERE id = ?", (account_id,)
    ).fetchone()
    return _row_to_account(fresh)


def create_account_tx(telegram_id: int, db_path: str | None = None) -> Account:
    def _do(conn: DbConnection) -> Account:
        return create_account(conn, telegram_id)

    # Replay-safe: repeating the transaction for the same telegram_id returns
    # the existing account and never posts a second grant.
    return run_tx(_do, db_path=db_path, retry_safe=True)


def post_entry(
    conn: DbConnection,
    account_id: int,
    delta_mu: int,
    kind: str,
    ref: str,
) -> int:
    """Append a ledger entry and update balance inside the caller's transaction.

    - Same ref with identical (account_id, delta_mu, kind) is a no-op returning the
      original entry id.
    - Same ref with different data raises ``RefConflict`` without writing.
    - Resulting negative balance raises ``OverdraftError``; a SAVEPOINT guarantees no
      partial write survives even if the caller catches the error.
    """
    _require_int(account_id, "account_id")
    delta = _require_int(delta_mu, "delta_mu")
    if delta == 0:
        raise ValidationError("delta_mu must be non-zero")
    if kind not in ALLOWED_KINDS:
        raise ValidationError("invalid ledger kind")
    if not isinstance(ref, str) or not ref:
        raise ValidationError("ref must be a non-empty string")

    existing = conn.execute(
        "SELECT id, account_id, delta_mu, kind FROM ledger_entries WHERE ref = ?", (ref,)
    ).fetchone()
    if existing is not None:
        if (
            existing["account_id"] == account_id
            and existing["delta_mu"] == delta
            and existing["kind"] == kind
        ):
            return int(existing["id"])
        raise RefConflict(f"ref {ref!r} already used with different data")

    conn.execute("SAVEPOINT post_entry")
    try:
        cur = conn.execute(
            "INSERT INTO ledger_entries(account_id, delta_mu, kind, ref) "
            "VALUES (?, ?, ?, ?) RETURNING id",
            (account_id, delta, kind, ref),
        )
        entry_id = int(cur.fetchone()[0])
        upd = conn.execute(
            "UPDATE accounts SET balance_mu = balance_mu + ? "
            "WHERE id = ? AND balance_mu + ? >= 0",
            (delta, account_id, delta),
        )
        if upd.rowcount != 1:
            exists = conn.execute(
                "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
            ).fetchone()
            if exists is None:
                raise ValidationError(f"account {account_id} does not exist")
            raise OverdraftError("insufficient balance")
        conn.execute("RELEASE SAVEPOINT post_entry")
        return entry_id
    except BaseException:
        conn.execute("ROLLBACK TO SAVEPOINT post_entry")
        conn.execute("RELEASE SAVEPOINT post_entry")
        raise


def get_balance(conn: DbConnection, account_id: int) -> int:
    _require_int(account_id, "account_id")
    row = conn.execute(
        "SELECT balance_mu FROM accounts WHERE id = ?", (account_id,)
    ).fetchone()
    if row is None:
        raise ValidationError(f"account {account_id} does not exist")
    return int(row["balance_mu"])


def get_account_by_telegram(conn: DbConnection, telegram_id: int) -> Account | None:
    row = conn.execute(
        "SELECT id, telegram_id, balance_mu FROM accounts WHERE telegram_id = ?",
        (telegram_id,),
    ).fetchone()
    return _row_to_account(row) if row is not None else None
