"""YES probability history derived from existing fill rows."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from .db import DbConnection, run_read
from .errors import ApiError
from .sql_tables import FILLS_TABLE

HISTORY_RANGES = ("1d", "1w", "all")
MAX_HISTORY_POINTS = 200


def _parse_utc(value: object) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith(("Z", "z")):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _iso_utc(value: object) -> str:
    parsed = _parse_utc(value)
    if parsed is None:
        return str(value)
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_cutoff(range_name: str, now: datetime) -> datetime | None:
    if range_name == "all":
        return None
    window = timedelta(days=1) if range_name == "1d" else timedelta(days=7)
    return now - window


def downsample_points(
    points: list[dict[str, object]], limit: int = MAX_HISTORY_POINTS
) -> list[dict[str, object]]:
    """Downsample evenly, always keeping the first and last points."""
    if limit < 1:
        return []
    if len(points) <= limit:
        return points
    if limit == 1:
        return [points[-1]]
    last_index = len(points) - 1
    step = last_index / (limit - 1)
    indices = [round(index * step) for index in range(limit)]
    return [points[index] for index in indices]


def get_market_history(
    db_path: str,
    market_id: int,
    range_name: str = "1d",
    *,
    now: datetime | None = None,
) -> dict[str, object]:
    if range_name not in HISTORY_RANGES:
        raise ApiError(422, "range must be one of: 1d, 1w, all")
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    else:
        current = current.astimezone(UTC)
    cutoff = _utc_cutoff(range_name, current)

    def _do(conn: DbConnection) -> dict[str, object]:
        exists = conn.execute(
            "SELECT 1 FROM markets WHERE id = ?", (market_id,)
        ).fetchone()
        if exists is None:
            raise ApiError(404, "market not found")
        sql = (
            f"SELECT yes_price_mu, created_at FROM {FILLS_TABLE} "
            "WHERE market_id = ?"
        )
        params: list[object] = [market_id]
        if cutoff is not None:
            sql += " AND created_at >= ?"
            params.append(cutoff.strftime("%Y-%m-%d %H:%M:%S"))
        sql += " ORDER BY created_at ASC, id ASC"
        rows = conn.execute(sql, tuple(params)).fetchall()
        points = [
            {
                "timestamp": _iso_utc(row["created_at"]),
                "yes_percent": int(row["yes_price_mu"]) // 10,
            }
            for row in rows
        ]
        return {
            "market_id": market_id,
            "range": range_name,
            "points": downsample_points(points),
        }

    return run_read(_do, db_path=db_path)
