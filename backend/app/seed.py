"""Idempotent demo-market seeding for local/EthioDeploy demo instances.

Run as ``python -m app.seed`` (uses DB_PATH or ``--db-path``) or call
``POST /api/admin/seed`` with ``X-Admin-Key`` while the server is running so the
matcher immediately schedules mm_bot quotes for each open seeded market.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from .config import load_settings
from .db import DbConnection, ensure_seed_schema_tx, init_schema, run_tx
from .markets import init_markets_schema, market_to_dict


@dataclass(frozen=True)
class SeedMarket:
    key: str
    question: str
    resolution_source: str
    fallback_source: str
    resolve_at: str
    category: str


@dataclass(frozen=True)
class SlateMarket:
    question: str
    resolution_source: str
    fallback_source: str
    resolve_at_addis: str
    category: str


def _addis_to_utc_text(value: str) -> str:
    """Convert an Addis (EAT, UTC+3, no DST) wall time to UTC storage text."""
    local = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    return (local - timedelta(hours=3)).strftime("%Y-%m-%d %H:%M:%S")


SEED_MARKETS: tuple[SeedMarket, ...] = (
    SeedMarket(
        key="addis-rain-apr-2027",
        question="Will Addis Ababa get rain in the first week of April 2027?",
        resolution_source="National Meteorology Agency (demo fixture)",
        fallback_source="Manual review by demo operator",
        resolve_at="2027-04-07 00:00:00",
        category="weather",
    ),
    SeedMarket(
        key="boston-marathon-2027",
        question="Will an Ethiopian athlete win the 2027 Boston Marathon title?",
        resolution_source="Official race results (demo fixture)",
        fallback_source="Manual review by demo operator",
        resolve_at="2027-04-20 00:00:00",
        category="sports",
    ),
    SeedMarket(
        key="grade-12-pass-2027",
        question="Will the 2027 Grade 12 national exam pass rate exceed 10%?",
        resolution_source="Education Ministry release (demo fixture)",
        fallback_source="Manual review by demo operator",
        resolve_at="2027-09-30 00:00:00",
        category="exams",
    ),
    SeedMarket(
        key="moon-landing-2027",
        question="Will people land on the Moon before 31 December 2027?",
        resolution_source="Space agency reports (demo fixture)",
        fallback_source="Manual review by demo operator",
        resolve_at="2027-12-31 00:00:00",
        category="tech",
    ),
)

# Slate resolve dates are Addis time (EAT, UTC+3, no DST), copied verbatim and
# converted to UTC at insert. Arsenal (2 Jan 18:00 EAT kick-off, resolves 21:00
# EAT) is inserted even if the seed runs after kick-off; babi resolves manually.
SLATE_MARKETS: tuple[SlateMarket, ...] = (
    SlateMarket(
        question="Will Arsenal beat Ipswich Town by 3 or more goals on Saturday 2 January?",
        resolution_source="Premier League official result (kick-off 18:00 Addis)",
        fallback_source="manual review by demo operator",
        resolve_at_addis="2027-01-02 21:00:00",
        category="sports",
    ),
    SlateMarket(
        question="Will Manchester City beat Tottenham Hotspur on Sunday 3 January?",
        resolution_source="Premier League official result (kick-off 19:30 Addis)",
        fallback_source="manual review by demo operator",
        resolve_at_addis="2027-01-03 22:00:00",
        category="sports",
    ),
    SlateMarket(
        question="Will the enasiz demo group reach 10 forecasters by Friday 8 January?",
        resolution_source="enasiz admin account count",
        fallback_source="manual count by demo operator",
        resolve_at_addis="2027-01-08 21:00:00",
        category="tech",
    ),
    SlateMarket(
        question="Will total forecasts placed on enasiz pass 50 by Friday 8 January?",
        resolution_source="enasiz admin forecast count",
        fallback_source="manual count by demo operator",
        resolve_at_addis="2027-01-08 21:00:00",
        category="tech",
    ),
    SlateMarket(
        question="Will Addis Ababa get rain on Sunday 10 January?",
        resolution_source="National Meteorology Agency daily report",
        fallback_source="manual review by demo operator",
        resolve_at_addis="2027-01-11 09:00:00",
        category="weather",
    ),
    SlateMarket(
        question="Will Chelsea beat Newcastle United on Sunday 3 January?",
        resolution_source="Premier League official result (kick-off 17:00 Addis)",
        fallback_source="manual review by demo operator",
        resolve_at_addis="2027-01-03 20:00:00",
        category="sports",
    ),
    SlateMarket(
        question="Will an Ethiopian athlete win a 2027 Boston Marathon title?",
        resolution_source="Boston Marathon official results",
        fallback_source="manual review by demo operator",
        resolve_at_addis="2027-04-20 21:00:00",
        category="sports",
    ),
    SlateMarket(
        question="Will the 2027 Grade 12 national exam pass rate exceed 10%?",
        resolution_source="Ministry of Education official announcement",
        fallback_source="manual review by demo operator",
        resolve_at_addis="2027-09-30 21:00:00",
        category="exams",
    ),
)


def seed_demo_markets(db_path: str | None = None) -> dict[str, object]:
    """Create missing demo markets once; safe to call after every redeploy."""
    path = db_path or load_settings().db_path
    init_schema(path)
    init_markets_schema(path)

    def _do(conn: DbConnection) -> dict[str, object]:
        ensure_seed_schema_tx(conn)
        created_ids: list[int] = []
        existing_ids: list[int] = []
        by_key: dict[str, dict[str, object]] = {}
        for spec in SEED_MARKETS:
            marker = conn.execute(
                "SELECT market_id FROM seed_markers WHERE seed_key = ?", (spec.key,)
            ).fetchone()
            row = None
            if marker is not None:
                row = conn.execute(
                    "SELECT * FROM markets WHERE id = ?", (marker["market_id"],)
                ).fetchone()
            if row is None:
                # Also adopt an identical market created before markers existed.
                row = conn.execute(
                    "SELECT * FROM markets WHERE question = ? AND resolution_source = ? "
                    "AND fallback_source = ? ORDER BY id LIMIT 1",
                    (spec.question, spec.resolution_source, spec.fallback_source),
                ).fetchone()
            if row is None:
                row = conn.execute(
                    "INSERT INTO markets(question, resolution_source, fallback_source, "
                    "resolve_at, category) VALUES (?, ?, ?, ?, ?) RETURNING *",
                    (
                        spec.question.strip(),
                        spec.resolution_source.strip(),
                        spec.fallback_source.strip(),
                        spec.resolve_at,
                        spec.category,
                    ),
                ).fetchone()
                created_ids.append(int(row["id"]))
            else:
                existing_ids.append(int(row["id"]))
                refreshed = False
                if row["resolve_at"] is None:
                    conn.execute(
                        "UPDATE markets SET resolve_at = ? WHERE id = ? AND resolve_at IS NULL",
                        (spec.resolve_at, row["id"]),
                    )
                    refreshed = True
                if row["category"] is None:
                    conn.execute(
                        "UPDATE markets SET category = ? WHERE id = ? AND category IS NULL",
                        (spec.category, row["id"]),
                    )
                    refreshed = True
                if refreshed:
                    row = conn.execute(
                        "SELECT * FROM markets WHERE id = ?", (row["id"],)
                    ).fetchone()
            if marker is None:
                conn.execute(
                    "INSERT INTO seed_markers(seed_key, market_id) VALUES (?, ?)",
                    (spec.key, row["id"]),
                )
            else:
                conn.execute(
                    "UPDATE seed_markers SET market_id = ? WHERE seed_key = ?",
                    (row["id"], spec.key),
                )
            by_key[spec.key] = market_to_dict(row)

        slate_created_ids: list[int] = []
        slate_skipped_ids: list[int] = []
        slate_markets: list[dict[str, object]] = []
        for slate in SLATE_MARKETS:
            row = conn.execute(
                "SELECT * FROM markets WHERE question = ? ORDER BY id LIMIT 1",
                (slate.question,),
            ).fetchone()
            if row is not None:
                # Exact-question idempotency: never duplicate or modify existing rows.
                slate_skipped_ids.append(int(row["id"]))
                slate_markets.append(market_to_dict(row))
                continue
            row = conn.execute(
                "INSERT INTO markets(question, resolution_source, fallback_source, "
                "resolve_at, category) VALUES (?, ?, ?, ?, ?) RETURNING *",
                (
                    slate.question,
                    slate.resolution_source,
                    slate.fallback_source,
                    _addis_to_utc_text(slate.resolve_at_addis),
                    slate.category,
                ),
            ).fetchone()
            slate_created_ids.append(int(row["id"]))
            slate_markets.append(market_to_dict(row))

        markets = [by_key[spec.key] for spec in SEED_MARKETS]
        return {
            "created_market_ids": created_ids,
            "existing_market_ids": existing_ids,
            "markets": markets,
            "mm_quoting": True,
            "slate_created_ids": slate_created_ids,
            "slate_skipped_ids": slate_skipped_ids,
            "slate_markets": slate_markets,
            "created_count": len(created_ids) + len(slate_created_ids),
            "skipped_count": len(existing_ids) + len(slate_skipped_ids),
            "slate_created_count": len(slate_created_ids),
            "slate_skipped_count": len(slate_skipped_ids),
        }

    return run_tx(_do, db_path=path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Idempotently seed demo markets.")
    parser.add_argument("--db-path", default=None, help="SQLite path (default: DB_PATH)")
    args = parser.parse_args(argv)
    result = seed_demo_markets(args.db_path)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
