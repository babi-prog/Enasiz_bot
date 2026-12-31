"""Single-queue, single-worker order matcher.

One YES-term book per market:
  Bids: BUY YES at p, SELL NO at (1000 - p)
  Asks: SELL YES at p, BUY NO at (1000 - p)
Price-time priority; execution at the maker's yes-equivalent price.

Match types:
  BUY  vs BUY  -> MINT     (both pay into collateral, 1000 per share)
  SELL vs SELL -> MERGE    (collateral releases 1000 per share to the two sellers)
  BUY  vs SELL -> TRANSFER (shares move from seller to buyer, mu from buyer to seller)
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from .config import parse_writer_mode
from .db import WriterConnection, run_tx, utc_now_text
from .errors import ApiError, QueueFullError
from .ledger import OverdraftError, post_entry
from .markets import (
    COLLATERAL_PER_PAIR,
    QTY_MAX,
    QTY_MIN,
    TICK_MAX,
    TICK_MIN,
    TICK_STEP,
    VOID_PAYOUT_PER_SHARE,
    adjust_position,
    effective_yes_price,
    get_market_tx,
    order_to_dict,
)
from .notifications import (
    SYSTEM_TELEGRAM_IDS,
    enqueue_resolution_notification,
)

QUEUE_MAXSIZE = 1000

OUTCOMES = ("YES", "NO")
ACTIONS = ("BUY", "SELL")
RESOLUTIONS = ("YES", "NO", "VOID")


def _is_strict_int(value: object) -> bool:
    return type(value) is int


def _validate_order_params(
    outcome: str, action: str, price_mu: int, qty: int, client_order_id: str
) -> None:
    if outcome not in OUTCOMES:
        raise ApiError(422, "outcome must be YES or NO")
    if action not in ACTIONS:
        raise ApiError(422, "action must be BUY or SELL")
    if not isinstance(client_order_id, str) or not client_order_id.strip():
        raise ApiError(422, "client_order_id must be a non-empty string")
    if len(client_order_id) > 128:
        raise ApiError(422, "client_order_id must be at most 128 characters")
    if not _is_strict_int(price_mu):
        raise ApiError(422, "price_mu must be an integer")
    if price_mu < TICK_MIN or price_mu > TICK_MAX or price_mu % TICK_STEP != 0:
        raise ApiError(422, "price_mu must be 10..990 in steps of 10")
    if not _is_strict_int(qty):
        raise ApiError(422, "qty must be an integer")
    if qty < QTY_MIN or qty > QTY_MAX:
        raise ApiError(422, "qty must be 1..10000")


def _book_side(action: str, outcome: str) -> str:
    return "BID" if (action == "BUY") == (outcome == "YES") else "ASK"


def _own_price(outcome: str, yes_price: int) -> int:
    return yes_price if outcome == "YES" else COLLATERAL_PER_PAIR - yes_price


def _order_row(conn: sqlite3.Connection, order_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:  # pragma: no cover - defensive
        raise ApiError(404, "order not found")
    return row


def _release_open_order(conn: sqlite3.Connection, order: sqlite3.Row) -> None:
    """Cancel an OPEN order, releasing its remaining reserve. No ownership check."""
    order_id = order["id"]
    account_id = order["account_id"]
    if order["action"] == "BUY":
        if order["reserved_mu"] > 0:
            post_entry(
                conn, account_id, order["reserved_mu"], "ORDER_RELEASE", f"release:{order_id}"
            )
    else:
        remaining = order["remaining"]
        if remaining > 0:
            key = "reserved_yes_delta" if order["outcome"] == "YES" else "reserved_no_delta"
            adjust_position(
                conn, account_id, order["market_id"], **{key: -remaining}
            )
    conn.execute(
        "UPDATE orders SET status = 'CANCELLED', remaining = 0, reserved_mu = 0 WHERE id = ?",
        (order_id,),
    )


def cancel_order_tx(
    conn: sqlite3.Connection, account_id: int, order_id: int, market_id: int | None = None
) -> dict[str, object]:
    row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None or (market_id is not None and row["market_id"] != market_id):
        raise ApiError(404, "order not found")
    if row["account_id"] != account_id:
        raise ApiError(403, "order belongs to another account")
    if row["status"] != "OPEN":
        return {"order": order_to_dict(row), "cancelled": False}
    _release_open_order(conn, row)
    return {"order": order_to_dict(_order_row(conn, order_id)), "cancelled": True}


def place_order_tx(
    conn: sqlite3.Connection,
    account_id: int,
    market_id: int,
    client_order_id: str,
    outcome: str,
    action: str,
    price_mu: int,
    qty: int,
) -> dict[str, object]:
    if not _is_strict_int(account_id) or not _is_strict_int(market_id):
        raise ApiError(422, "account_id and market_id must be integers")
    _validate_order_params(outcome, action, price_mu, qty, client_order_id)

    # Idempotency: same client_order_id with an identical payload returns the stored result.
    existing = conn.execute(
        "SELECT * FROM orders WHERE account_id = ? AND client_order_id = ?",
        (account_id, client_order_id),
    ).fetchone()
    if existing is not None:
        same = (
            existing["market_id"] == market_id
            and existing["outcome"] == outcome
            and existing["action"] == action
            and existing["price_mu"] == price_mu
            and existing["qty"] == qty
        )
        if not same:
            raise ApiError(409, "client_order_id already used with a different order")
        return json.loads(existing["result_json"])

    account = conn.execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if account is None:
        raise ApiError(404, "account not found")
    market = conn.execute("SELECT * FROM markets WHERE id = ?", (market_id,)).fetchone()
    if market is None:
        raise ApiError(404, "market not found")
    if market["status"] != "OPEN":
        raise ApiError(409, "market is not open")

    # Validate funding BEFORE writing anything.
    if action == "SELL":
        pos = conn.execute(
            "SELECT yes_qty, no_qty, reserved_yes, reserved_no FROM positions "
            "WHERE account_id = ? AND market_id = ?",
            (account_id, market_id),
        ).fetchone()
        if outcome == "YES":
            available = (pos["yes_qty"] - pos["reserved_yes"]) if pos is not None else 0
        else:
            available = (pos["no_qty"] - pos["reserved_no"]) if pos is not None else 0
        if available < qty:
            raise ApiError(400, "insufficient shares")

    seq = int(conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM orders").fetchone()[0])
    reserved_mu = price_mu * qty if action == "BUY" else 0
    cur = conn.execute(
        "INSERT INTO orders(account_id, market_id, client_order_id, outcome, action, "
        "price_mu, qty, remaining, reserved_mu, status, seq) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?) RETURNING id",
        (
            account_id,
            market_id,
            client_order_id,
            outcome,
            action,
            price_mu,
            qty,
            qty,
            reserved_mu,
            seq,
        ),
    )
    taker_id = int(cur.fetchone()[0])

    if action == "BUY":
        try:
            post_entry(
                conn, account_id, -(price_mu * qty), "ORDER_RESERVE", f"reserve:{taker_id}"
            )
        except OverdraftError as exc:
            raise ApiError(400, "insufficient balance") from exc
    else:
        key = "reserved_yes_delta" if outcome == "YES" else "reserved_no_delta"
        adjust_position(conn, account_id, market_id, **{key: qty})

    taker_side = _book_side(action, outcome)
    taker_yes_limit = effective_yes_price(outcome, price_mu)
    taker_rem = qty
    taker_price = price_mu

    # Snapshot crossing resting orders in strict price-time priority for this taker.
    open_rows = conn.execute(
        "SELECT * FROM orders WHERE market_id = ? AND status = 'OPEN' AND id != ?",
        (market_id, taker_id),
    ).fetchall()
    makers: list[dict[str, object]] = []
    for row in open_rows:
        maker_side = _book_side(row["action"], row["outcome"])
        if maker_side == taker_side:
            continue
        maker_yes = effective_yes_price(row["outcome"], row["price_mu"])
        if taker_side == "BID" and maker_yes <= taker_yes_limit:
            pass
        elif taker_side == "ASK" and maker_yes >= taker_yes_limit:
            pass
        else:
            continue
        makers.append(
            {
                "id": row["id"],
                "account_id": row["account_id"],
                "outcome": row["outcome"],
                "action": row["action"],
                "price_mu": row["price_mu"],
                "remaining": row["remaining"],
                "reserved_mu": row["reserved_mu"],
                "seq": row["seq"],
                "yes_price": maker_yes,
            }
        )
    if taker_side == "BID":
        makers.sort(key=lambda m: (m["yes_price"], m["seq"], m["id"]))
    else:
        makers.sort(key=lambda m: (-m["yes_price"], m["seq"], m["id"]))

    fills: list[dict[str, object]] = []
    cancelled_self: list[int] = []
    collateral_delta = 0

    for maker in makers:
        if taker_rem == 0:
            break
        maker_id = int(maker["id"])
        maker_account = int(maker["account_id"])
        maker_remaining = int(maker["remaining"])
        if maker_remaining <= 0:
            continue

        # Self-trade: cancel own oldest resting order that would match, then continue.
        if maker_account == account_id:
            maker_row = _order_row(conn, maker_id)
            if maker_row["status"] != "OPEN":
                continue
            _release_open_order(conn, maker_row)
            cancelled_self.append(maker_id)
            continue

        q = min(taker_rem, maker_remaining)
        exec_yes = int(maker["yes_price"])
        maker_action = str(maker["action"])
        maker_outcome = str(maker["outcome"])
        if maker_action == "BUY" and action == "BUY":
            trade_type = "MINT"
        elif maker_action == "SELL" and action == "SELL":
            trade_type = "MERGE"
        else:
            trade_type = "TRANSFER"

        trade_cur = conn.execute(
            "INSERT INTO trades(market_id, maker_order_id, taker_order_id, qty, "
            "yes_price_mu, type) VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
            (market_id, maker_id, taker_id, q, exec_yes, trade_type),
        )
        trade_id = int(trade_cur.fetchone()[0])

        # --- Maker updates ---
        maker_new_remaining = maker_remaining - q
        if maker_action == "BUY":
            maker_reserved_after = int(maker["reserved_mu"]) - int(maker["price_mu"]) * q
            conn.execute(
                "UPDATE orders SET remaining = ?, reserved_mu = ?, status = ? WHERE id = ?",
                (
                    maker_new_remaining,
                    maker_reserved_after,
                    "FILLED" if maker_new_remaining == 0 else "OPEN",
                    maker_id,
                ),
            )
            maker["remaining"] = maker_new_remaining
            maker["reserved_mu"] = maker_reserved_after
            if maker_outcome == "YES":
                adjust_position(conn, maker_account, market_id, yes_delta=q)
            else:
                adjust_position(conn, maker_account, market_id, no_delta=q)
        else:
            key = "reserved_yes_delta" if maker_outcome == "YES" else "reserved_no_delta"
            qty_key = "yes_delta" if maker_outcome == "YES" else "no_delta"
            adjust_position(
                conn, maker_account, market_id, **{key: -q, qty_key: -q}
            )
            conn.execute(
                "UPDATE orders SET remaining = ?, status = ? WHERE id = ?",
                (
                    maker_new_remaining,
                    "FILLED" if maker_new_remaining == 0 else "OPEN",
                    maker_id,
                ),
            )
            maker["remaining"] = maker_new_remaining
            maker_proceeds = _own_price(maker_outcome, exec_yes) * q
            post_entry(
                conn,
                maker_account,
                maker_proceeds,
                "SETTLEMENT",
                f"settle:{maker_id}:{trade_id}",
            )

        # --- Taker updates ---
        taker_improvement = 0
        if action == "BUY":
            actual_pay = _own_price(outcome, exec_yes) * q
            taker_improvement = taker_price * q - actual_pay
            if taker_improvement < 0:  # pragma: no cover - defensive
                raise RuntimeError("negative price improvement")
            if taker_improvement > 0:
                post_entry(
                    conn,
                    account_id,
                    taker_improvement,
                    "ORDER_RELEASE",
                    f"improve:{taker_id}:{trade_id}",
                )
            if outcome == "YES":
                adjust_position(conn, account_id, market_id, yes_delta=q)
            else:
                adjust_position(conn, account_id, market_id, no_delta=q)
        else:
            key = "reserved_yes_delta" if outcome == "YES" else "reserved_no_delta"
            qty_key = "yes_delta" if outcome == "YES" else "no_delta"
            adjust_position(conn, account_id, market_id, **{key: -q, qty_key: -q})
            taker_proceeds = _own_price(outcome, exec_yes) * q
            post_entry(
                conn,
                account_id,
                taker_proceeds,
                "SETTLEMENT",
                f"settle:{taker_id}:{trade_id}",
            )

        # --- Collateral ---
        if trade_type == "MINT":
            collateral_delta += COLLATERAL_PER_PAIR * q
        elif trade_type == "MERGE":
            collateral_delta -= COLLATERAL_PER_PAIR * q

        taker_rem -= q
        fills.append(
            {
                "trade_id": trade_id,
                "maker_order_id": maker_id,
                "taker_order_id": taker_id,
                "maker_account_id": maker_account,
                "taker_account_id": account_id,
                "qty": q,
                "yes_price_mu": exec_yes,
                "type": trade_type,
                "price_improvement_mu": taker_improvement,
            }
        )

    if collateral_delta != 0:
        conn.execute(
            "UPDATE markets SET collateral_mu = collateral_mu + ? WHERE id = ?",
            (collateral_delta, market_id),
        )

    final_status = "FILLED" if taker_rem == 0 else "OPEN"
    final_reserved = price_mu * taker_rem if action == "BUY" else 0
    conn.execute(
        "UPDATE orders SET remaining = ?, reserved_mu = ?, status = ? WHERE id = ?",
        (taker_rem, final_reserved, final_status, taker_id),
    )

    result: dict[str, object] = {
        "order": order_to_dict(_order_row(conn, taker_id)),
        "fills": fills,
        "cancelled_self_order_ids": cancelled_self,
    }
    conn.execute(
        "UPDATE orders SET result_json = ? WHERE id = ?", (json.dumps(result), taker_id)
    )
    return result


def resolve_market_tx(
    conn: sqlite3.Connection, market_id: int, resolution: str
) -> dict[str, object]:
    if resolution not in RESOLUTIONS:
        raise ApiError(422, "resolution must be YES, NO or VOID")
    market = conn.execute("SELECT * FROM markets WHERE id = ?", (market_id,)).fetchone()
    if market is None:
        raise ApiError(404, "market not found")
    if market["status"] != "OPEN":
        return {
            "market": get_market_tx(conn, market_id),
            "resolved": False,
            "cancelled_orders": [],
            "settlements": [],
            "total_settled_mu": 0,
        }

    cancelled: list[int] = []
    open_orders = conn.execute(
        "SELECT * FROM orders WHERE market_id = ? AND status = 'OPEN' ORDER BY id",
        (market_id,),
    ).fetchall()
    for order in open_orders:
        _release_open_order(conn, order)
        cancelled.append(int(order["id"]))

    collateral_before = int(market["collateral_mu"])
    total_settled = 0
    settlements: list[dict[str, object]] = []
    positions = conn.execute(
        "SELECT p.*, a.telegram_id, a.is_bot FROM positions p "
        "JOIN accounts a ON a.id = p.account_id "
        "WHERE p.market_id = ? ORDER BY p.account_id",
        (market_id,),
    ).fetchall()
    question = str(market["question"])
    for pos in positions:
        yes_qty = int(pos["yes_qty"])
        no_qty = int(pos["no_qty"])
        if resolution == "YES":
            payout = COLLATERAL_PER_PAIR * yes_qty
        elif resolution == "NO":
            payout = COLLATERAL_PER_PAIR * no_qty
        else:
            payout = VOID_PAYOUT_PER_SHARE * (yes_qty + no_qty)
        if payout > 0:
            post_entry(
                conn,
                pos["account_id"],
                payout,
                "SETTLEMENT",
                f"settle:resolve:{market_id}:{pos['account_id']}",
            )
            total_settled += payout
            settlements.append({"account_id": pos["account_id"], "amount_mu": payout})
        telegram_id = int(pos["telegram_id"])
        if (
            (yes_qty > 0 or no_qty > 0)
            and not bool(pos["is_bot"])
            and telegram_id not in SYSTEM_TELEGRAM_IDS
        ):
            enqueue_resolution_notification(
                conn,
                account_id=int(pos["account_id"]),
                telegram_id=telegram_id,
                market_id=market_id,
                question=question,
                resolution=resolution,
                payout_mu=payout,
            )
        conn.execute(
            "UPDATE positions SET yes_qty = 0, no_qty = 0, reserved_yes = 0, reserved_no = 0 "
            "WHERE account_id = ? AND market_id = ?",
            (pos["account_id"], market_id),
        )

    if total_settled != collateral_before:
        raise RuntimeError(
            f"settlement mismatch: paid {total_settled} vs collateral {collateral_before}"
        )

    new_status = "VOID" if resolution == "VOID" else "RESOLVED"
    conn.execute(
        "UPDATE markets SET status = ?, resolution = ?, collateral_mu = 0, "
        "resolved_at = ? WHERE id = ?",
        (new_status, resolution, utc_now_text(), market_id),
    )
    return {
        "market": get_market_tx(conn, market_id),
        "resolved": True,
        "cancelled_orders": cancelled,
        "settlements": settlements,
        "total_settled_mu": total_settled,
    }


TxRunner = Callable[..., dict]


def process_command_with(
    runner: TxRunner, cmd: dict[str, object], mm_bot_id: int | None
) -> dict:
    kind = cmd["type"]
    if kind == "PLACE":
        # Replay-safe: client_order_id idempotency is checked inside the locked
        # transaction, so replaying after a retryable failure returns the
        # original stored result.
        return runner(
            lambda conn: place_order_tx(
                conn,
                cmd["account_id"],  # type: ignore[arg-type]
                cmd["market_id"],  # type: ignore[arg-type]
                cmd["client_order_id"],  # type: ignore[arg-type]
                cmd["outcome"],  # type: ignore[arg-type]
                cmd["action"],  # type: ignore[arg-type]
                cmd["price_mu"],  # type: ignore[arg-type]
                cmd["qty"],  # type: ignore[arg-type]
            ),
            retry_safe=True,
        )
    if kind == "CANCEL":
        return runner(
            lambda conn: cancel_order_tx(
                conn,
                cmd["account_id"],  # type: ignore[arg-type]
                cmd["order_id"],  # type: ignore[arg-type]
                cmd.get("market_id"),  # type: ignore[arg-type]
            )
        )
    if kind == "RESOLVE":
        return runner(
            lambda conn: resolve_market_tx(
                conn,
                cmd["market_id"],  # type: ignore[arg-type]
                cmd["resolution"],  # type: ignore[arg-type]
            )
        )
    if kind == "MM_REQUOTE":
        if mm_bot_id is None:
            return {"skipped": "no_bot"}
        from . import mm_bot

        return runner(
            lambda conn: mm_bot.mm_requote_tx(conn, mm_bot_id, int(cmd["market_id"]))
        )
    raise ApiError(400, "unknown command type")


def process_command(db_path: str, cmd: dict[str, object], mm_bot_id: int | None) -> dict:
    """Run one command in its own per-transaction connection (comparison path)."""

    def runner(fn: Callable[[sqlite3.Connection], dict], *, retry_safe: bool = False) -> dict:
        return run_tx(fn, db_path=db_path, retry_safe=retry_safe)

    return process_command_with(runner, cmd, mm_bot_id)


class Matcher:
    """ONE asyncio.Queue (maxsize 1000) and ONE worker task per process."""

    def __init__(
        self,
        db_path: str,
        mm_bot_id: int | None = None,
        writer_mode: str = "long-lived",
        leader_guard: Any | None = None,
    ) -> None:
        self.db_path = db_path
        self.mm_bot_id = mm_bot_id
        self.writer_mode = parse_writer_mode(writer_mode)
        self.leader_guard = leader_guard
        self.writer: WriterConnection | None = (
            WriterConnection(db_path, name="matcher") if self.writer_mode == "long-lived" else None
        )
        self.queue: asyncio.Queue[dict[str, object]] = asyncio.Queue(maxsize=QUEUE_MAXSIZE)
        self._pending_requotes: deque[int] = deque()
        self._task: asyncio.Task | None = None
        self.processed = 0
        self._queue_wait_count = 0
        self._queue_wait_sum_ms = 0.0
        self._queue_wait_max_ms = 0.0
        self._exec_count = 0
        self._exec_sum_ms = 0.0
        self._exec_max_ms = 0.0

    def _command_runner(self) -> TxRunner:
        if self.writer is not None:
            return self.writer.run_tx

        def runner(
            fn: Callable[[sqlite3.Connection], dict], *, retry_safe: bool = False
        ) -> dict:
            return run_tx(fn, db_path=self.db_path, retry_safe=retry_safe)

        return runner

    async def start(self) -> None:
        self._task = asyncio.create_task(self._worker())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        if self.writer is not None:
            self.writer.close()

    def schedule_requote(self, market_id: int) -> None:
        cmd: dict[str, object] = {
            "type": "MM_REQUOTE",
            "market_id": market_id,
            "future": None,
            "_enqueued_at": time.perf_counter(),
        }
        try:
            self.queue.put_nowait(cmd)
        except asyncio.QueueFull:
            self._pending_requotes.append(market_id)

    @staticmethod
    def _timing_dict(count: int, total_ms: float, max_ms: float) -> dict[str, object]:
        return {
            "count": count,
            "sum_ms": round(total_ms, 3),
            "avg_ms": round(total_ms / count, 3) if count else 0.0,
            "max_ms": round(max_ms, 3),
        }

    def stats(self) -> dict[str, object]:
        writer_stats = (
            self.writer.stats()
            if self.writer is not None
            else {
                "name": "ephemeral",
                "connected": 0,
                "closed": False,
                "opens": 0,
                "closes": 0,
                "reopens": 0,
                "last_close_ms": 0.0,
            }
        )
        return {
            "processed": self.processed,
            "queue_size": self.queue.qsize(),
            "queue_maxsize": self.queue.maxsize,
            "pending_requotes": len(self._pending_requotes),
            "worker_alive": int(self._task is not None and not self._task.done()),
            "queue_wait_ms": self._timing_dict(
                self._queue_wait_count, self._queue_wait_sum_ms, self._queue_wait_max_ms
            ),
            "exec_ms": self._timing_dict(
                self._exec_count, self._exec_sum_ms, self._exec_max_ms
            ),
            "writer": {"mode": self.writer_mode, **writer_stats},
        }

    async def submit(self, cmd_type: str, **payload: object) -> dict:
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict] = loop.create_future()
        cmd: dict[str, object] = {
            "type": cmd_type,
            "future": fut,
            "_enqueued_at": time.perf_counter(),
            **payload,
        }
        try:
            self.queue.put_nowait(cmd)
        except asyncio.QueueFull as exc:
            raise QueueFullError("order queue is full") from exc
        return await fut

    async def _worker(self) -> None:
        while True:
            while self._pending_requotes and not self.queue.full():
                market_id = self._pending_requotes.popleft()
                self.queue.put_nowait(
                    {
                        "type": "MM_REQUOTE",
                        "market_id": market_id,
                        "future": None,
                        "_enqueued_at": time.perf_counter(),
                    }
                )
            cmd = await self.queue.get()
            try:
                await self._run_one(cmd)
            finally:
                self.queue.task_done()

    async def _run_one(self, cmd: dict[str, object]) -> None:
        fut = cmd.get("future")
        started = time.perf_counter()
        enqueued = cmd.get("_enqueued_at")
        if isinstance(enqueued, (int, float)):
            wait_ms = max(0.0, (started - float(enqueued)) * 1000.0)
            self._queue_wait_count += 1
            self._queue_wait_sum_ms += wait_ms
            if wait_ms > self._queue_wait_max_ms:
                self._queue_wait_max_ms = wait_ms
        try:
            def _execute() -> dict:
                if cmd["type"] == "MM_REQUOTE" and self.leader_guard is not None:
                    if not self.leader_guard.ensure_leader():
                        return {"skipped": "not_leader"}
                return process_command_with(self._command_runner(), cmd, self.mm_bot_id)

            result = await asyncio.to_thread(_execute)
            self.processed += 1
            # Bot requotes after each trade in a market and after resolve/void.
            cmd_type = cmd["type"]
            if cmd_type == "PLACE" and result.get("fills"):
                self.schedule_requote(int(cmd["market_id"]))  # type: ignore[arg-type]
            elif cmd_type == "RESOLVE" and result.get("resolved"):
                self.schedule_requote(int(cmd["market_id"]))  # type: ignore[arg-type]
            elif cmd_type == "MM_REQUOTE" and result.get("trades"):
                self.schedule_requote(int(cmd["market_id"]))  # type: ignore[arg-type]
            if isinstance(fut, asyncio.Future) and not fut.done():
                fut.set_result(result)
        except Exception as exc:  # a failed command must not kill the worker
            if isinstance(fut, asyncio.Future) and not fut.done():
                fut.set_exception(exc)
        finally:
            exec_ms = (time.perf_counter() - started) * 1000.0
            self._exec_count += 1
            self._exec_sum_ms += exec_ms
            if exec_ms > self._exec_max_ms:
                self._exec_max_ms = exec_ms
