"""Daily short-cycle markets on Addis Ababa time (EAT, UTC+3, no DST).

One market is created per Addis calendar day at 06:00 EAT from a rotating
template list and resolves the next day at 21:00 EAT. A dedicated
``daily_markets`` table with UNIQUE(addis_day) enforces at most one issue per
day; ``ensure_daily_market`` is idempotent across repeated ticks, sleeps and
redeploys. Creation only inserts a market; the existing admin resolution path
handles payouts and notifications.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone
from typing import Any

from .db import DbConnection, run_tx
from .markets import market_to_dict

log = logging.getLogger("enasiz.daily_markets")

ADDIS_TZ = timezone(timedelta(hours=3), "EAT")
CREATE_HOUR_EAT = 6
RESOLVE_HOUR_EAT = 21
POLL_INTERVAL_S = 30.0


@dataclass(frozen=True)
class DailyTemplate:
    key: str
    question: str
    resolution_source: str
    fallback_source: str
    category: str


DAILY_TEMPLATES: tuple[DailyTemplate, ...] = (
    DailyTemplate(
        key="addis-rain-today",
        question="Will Addis Ababa record rain today?",
        resolution_source="National Meteorology Agency daily report (demo fixture)",
        fallback_source="Manual review by demo operator",
        category="weather",
    ),
    DailyTemplate(
        key="five-daily-forecasts",
        question="Will at least five forecasts be placed on enasiz today?",
        resolution_source="enasiz public order book (demo fixture)",
        fallback_source="Manual review by demo operator",
        category="community",
    ),
    DailyTemplate(
        key="book-quoted-by-noon",
        question=(
            "Will the daily short-cycle market be quoted on both sides "
            "before noon Addis time today?"
        ),
        resolution_source="enasiz public market book (demo fixture)",
        fallback_source="Manual review by demo operator",
        category="tech",
    ),
    DailyTemplate(
        key="culture-forecast-today",
        question="Will a forecast be placed in the culture category today?",
        resolution_source="enasiz public order book (demo fixture)",
        fallback_source="Manual review by demo operator",
        category="culture",
    ),
    DailyTemplate(
        key="ethiopian-top-ten-today",
        question="Will an Ethiopian athlete finish in the top ten of a major race today?",
        resolution_source="Official race results (demo fixture)",
        fallback_source="Manual review by demo operator",
        category="sports",
    ),
)


def now_utc() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def addis_datetime(moment: datetime) -> datetime:
    return _as_utc(moment).astimezone(ADDIS_TZ)


def addis_day(moment: datetime) -> date:
    return addis_datetime(moment).date()


def create_at_for_day(day: date) -> datetime:
    """06:00 EAT on ``day`` as a UTC-aware datetime."""
    return datetime.combine(day, time(CREATE_HOUR_EAT), tzinfo=ADDIS_TZ).astimezone(UTC)


def resolve_at_for_day(day: date) -> datetime:
    """21:00 EAT on the next Addis day as a UTC-aware datetime."""
    return datetime.combine(
        day + timedelta(days=1), time(RESOLVE_HOUR_EAT), tzinfo=ADDIS_TZ
    ).astimezone(UTC)


def resolve_at_text(day: date) -> str:
    return resolve_at_for_day(day).strftime("%Y-%m-%d %H:%M:%S")


def template_for_day(day: date) -> DailyTemplate:
    return DAILY_TEMPLATES[day.toordinal() % len(DAILY_TEMPLATES)]


def _row_market(conn: DbConnection, market_id: int) -> dict[str, object] | None:
    row = conn.execute("SELECT * FROM markets WHERE id = ?", (market_id,)).fetchone()
    return market_to_dict(row) if row is not None else None


def ensure_daily_market(
    db_path: str | None = None, *, now: datetime | None = None
) -> dict[str, object]:
    """Create today's Addis daily market once; idempotent and safe to rerun."""
    current = _as_utc(now if now is not None else now_utc())
    local = current.astimezone(ADDIS_TZ)
    day = local.date()
    day_key = day.isoformat()
    eligible = local.hour >= CREATE_HOUR_EAT
    template = template_for_day(day)

    def _do(conn: DbConnection) -> dict[str, object]:
        existing = conn.execute(
            "SELECT market_id, template_key FROM daily_markets WHERE addis_day = ?",
            (day_key,),
        ).fetchone()
        if existing is not None:
            market = _row_market(conn, int(existing["market_id"]))
            return {
                "created": False,
                "day": day_key,
                "template_key": str(existing["template_key"]),
                "market": market,
            }
        if not eligible:
            return {
                "created": False,
                "day": day_key,
                "template_key": template.key,
                "market": None,
                "reason": "before_create_time",
            }
        row = conn.execute(
            "INSERT INTO markets(question, resolution_source, fallback_source, "
            "resolve_at, category) VALUES (?, ?, ?, ?, ?) RETURNING *",
            (
                template.question,
                template.resolution_source,
                template.fallback_source,
                resolve_at_text(day),
                template.category,
            ),
        ).fetchone()
        market_id = int(row["id"])
        conn.execute(
            "INSERT INTO daily_markets(addis_day, market_id, template_key) "
            "VALUES (?, ?, ?)",
            (day_key, market_id, template.key),
        )
        return {
            "created": True,
            "day": day_key,
            "template_key": template.key,
            "market": market_to_dict(row),
        }

    # Replay-safe: a retry after a lost commit sees the UNIQUE(addis_day) row.
    return run_tx(_do, db_path=db_path, retry_safe=True)


async def daily_market_loop(
    db_path: str,
    matcher: Any | None,
    stop_event: asyncio.Event,
    leader_guard: Any | None = None,
) -> None:
    """Periodically ensure the daily market while this process is leader."""
    while not stop_event.is_set():
        try:
            is_leader = (
                True
                if leader_guard is None
                else await asyncio.to_thread(leader_guard.ensure_leader)
            )
            if is_leader:
                result = await asyncio.to_thread(ensure_daily_market, db_path)
                if (
                    result.get("created")
                    and matcher is not None
                    and getattr(matcher, "mm_bot_id", None) is not None
                    and result.get("market") is not None
                ):
                    matcher.schedule_requote(int(result["market"]["id"]))
        except Exception:  # keep the loop alive; next tick retries
            log.exception("daily market tick failed")
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=POLL_INTERVAL_S)
        except TimeoutError:
            pass
