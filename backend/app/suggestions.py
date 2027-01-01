"""User-submitted market suggestions and admin decisions.

Explicit SQL only. Writes run in the caller's normal database transaction
(local SQLite writer or Postgres advisory-locked write transaction). Approval
creates the market through the existing ``markets.create_market_tx`` path so
all market invariants and validation stay in one place.
"""

from __future__ import annotations

from typing import Any

from . import markets
from .db import DbConnection, DbRow, run_read, run_tx, utc_now_text
from .errors import ApiError

MAX_QUESTION_CHARS = 200
MAX_PENDING_PER_ACCOUNT = 5
_UNSET = object()


def validate_question(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ApiError(422, "question must be a non-empty string")
    question = raw.strip()
    if len(question) > MAX_QUESTION_CHARS:
        raise ApiError(422, f"question must be at most {MAX_QUESTION_CHARS} characters")
    return question


def normalize_source_hint(raw: object) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ApiError(422, "resolution_source_hint must be a string")
    hint = raw.strip()
    return hint or None


def suggestion_to_dict(row: DbRow) -> dict[str, object]:
    return {
        "id": int(row["id"]),
        "account_id": int(row["account_id"]),
        "question": str(row["question"]),
        "resolution_source_hint": row["resolution_source_hint"],
        "resolve_at": row["resolve_at"],
        "status": str(row["status"]),
        "market_id": None if row["market_id"] is None else int(row["market_id"]),
        "created_at": str(row["created_at"]),
        "decided_at": row["decided_at"],
    }


def create_suggestion_tx(
    conn: DbConnection,
    account_id: int,
    question: object,
    resolution_source_hint: object = None,
    resolve_at: object = None,
) -> dict[str, object]:
    normalized_question = validate_question(question)
    hint = normalize_source_hint(resolution_source_hint)
    normalized_resolve_at = markets.normalize_resolve_at(resolve_at)
    pending = conn.execute(
        "SELECT COUNT(*) FROM suggestions WHERE account_id = ? AND status = 'PENDING'",
        (account_id,),
    ).fetchone()
    if int(pending[0]) >= MAX_PENDING_PER_ACCOUNT:
        raise ApiError(429, "too many pending suggestions")
    row = conn.execute(
        "INSERT INTO suggestions(account_id, question, resolution_source_hint, resolve_at) "
        "VALUES (?, ?, ?, ?) RETURNING *",
        (account_id, normalized_question, hint, normalized_resolve_at),
    ).fetchone()
    return suggestion_to_dict(row)


def create_suggestion(
    db_path: str | None,
    account_id: int,
    question: object,
    resolution_source_hint: object = None,
    resolve_at: object = None,
) -> dict[str, object]:
    return run_tx(
        lambda conn: create_suggestion_tx(
            conn, account_id, question, resolution_source_hint, resolve_at
        ),
        db_path=db_path,
    )


def list_pending_suggestions(db_path: str | None = None) -> list[dict[str, object]]:
    def _do(conn: DbConnection) -> list[dict[str, object]]:
        rows = conn.execute(
            "SELECT * FROM suggestions WHERE status = 'PENDING' "
            "ORDER BY created_at, id"
        ).fetchall()
        return [suggestion_to_dict(row) for row in rows]

    return run_read(_do, db_path=db_path)


def approve_suggestion(
    db_path: str | None,
    suggestion_id: int,
    *,
    question: object = None,
    resolution_source: object = None,
    fallback_source: object = None,
    resolve_at: Any = _UNSET,
    category: Any = _UNSET,
) -> dict[str, object]:
    def _do(conn: DbConnection) -> dict[str, object]:
        row = conn.execute(
            "SELECT * FROM suggestions WHERE id = ?", (suggestion_id,)
        ).fetchone()
        if row is None:
            raise ApiError(404, "suggestion not found")
        if row["status"] != "PENDING":
            raise ApiError(409, "suggestion already decided")

        effective_question = (
            validate_question(question) if question is not None else str(row["question"])
        )
        if resolution_source is not None:
            effective_source = resolution_source
        else:
            effective_source = row["resolution_source_hint"] or ""
        if not isinstance(effective_source, str) or not effective_source.strip():
            raise ApiError(422, "resolution_source is required")
        effective_source = effective_source.strip()

        if fallback_source is not None:
            effective_fallback = fallback_source
        else:
            effective_fallback = effective_source

        effective_resolve_at = (
            row["resolve_at"] if resolve_at is _UNSET else resolve_at
        )
        effective_category = (
            markets.infer_category(effective_question)
            if category is _UNSET
            else category
        )
        market = markets.create_market_tx(
            conn,
            effective_question,
            effective_source,
            effective_fallback,
            effective_resolve_at,
            effective_category,
        )
        updated = conn.execute(
            "UPDATE suggestions SET status = 'APPROVED', market_id = ?, decided_at = ? "
            "WHERE id = ? AND status = 'PENDING' RETURNING *",
            (int(market["id"]), utc_now_text(), suggestion_id),
        ).fetchone()
        if updated is None:
            raise ApiError(409, "suggestion already decided")
        return {"suggestion": suggestion_to_dict(updated), "market": market}

    return run_tx(_do, db_path=db_path)


def reject_suggestion(
    db_path: str | None, suggestion_id: int
) -> dict[str, object]:
    def _do(conn: DbConnection) -> dict[str, object]:
        row = conn.execute(
            "SELECT * FROM suggestions WHERE id = ?", (suggestion_id,)
        ).fetchone()
        if row is None:
            raise ApiError(404, "suggestion not found")
        if row["status"] != "PENDING":
            raise ApiError(409, "suggestion already decided")
        updated = conn.execute(
            "UPDATE suggestions SET status = 'REJECTED', decided_at = ? "
            "WHERE id = ? AND status = 'PENDING' RETURNING *",
            (utc_now_text(), suggestion_id),
        ).fetchone()
        if updated is None:
            raise ApiError(409, "suggestion already decided")
        return suggestion_to_dict(updated)

    return run_tx(_do, db_path=db_path)
