from __future__ import annotations

import psycopg
import pytest

from app import db, mm_bot, notifications
from app.db import init_schema
from app.ledger import create_account_tx
from app.markets import create_market_tx, init_markets_schema
from app.matcher import place_order_tx, resolve_market_tx


def _init_all() -> None:
    init_schema()
    init_markets_schema()


def _market(question: str = "Will it rain?") -> int:
    market = db.run_tx(
        lambda c: create_market_tx(c, question, "station data", "manual fallback")
    )
    return int(market["id"])


def _acct(tid: int) -> int:
    return create_account_tx(tid).id


def _place(aid: int, mid: int, cid: str, outcome: str, price: int, qty: int) -> None:
    db.run_tx(
        lambda c: place_order_tx(c, aid, mid, cid, outcome, "BUY", price, qty)
    )


def _mint(mid: int, yes_id: int, no_id: int, qty: int, price: int, tag: str) -> None:
    _place(yes_id, mid, f"{tag}-yes", "YES", price, qty)
    _place(no_id, mid, f"{tag}-no", "NO", 1000 - price, qty)


def _all(sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    return db.run_read(
        lambda c: [tuple(row) for row in c.execute(sql, params).fetchall()]
    )


def test_postgres_resolution_notifications_and_unique_constraint(
    pg_schema: str,
) -> None:
    _init_all()
    mid = _market("Will it rain?")
    winner = _acct(3001)
    loser = _acct(3002)
    _mint(mid, winner, loser, 3, 400, "pg-holders")
    bot_id = mm_bot.ensure_bot_account("unused.db")
    holder3 = _acct(3003)
    _place(bot_id, mid, "pg-bot-yes", "YES", 400, 2)
    _place(holder3, mid, "pg-h3-no", "NO", 600, 2)

    result = db.run_tx(lambda c: resolve_market_tx(c, mid, "YES"))
    assert result["resolved"] is True
    rows = _all(
        "SELECT account_id, telegram_id, kind, payload_text, status, attempts, sent_at "
        "FROM notifications ORDER BY id"
    )
    assert len(rows) == 3
    by_account = {int(r[0]): r for r in rows}
    assert set(by_account) == {winner, loser, holder3}
    assert bot_id not in by_account
    assert by_account[winner][2:] == (
        "RESOLUTION",
        'enasiz: "Will it rain?" resolved YES. Your payout: 3 points.',
        "PENDING",
        0,
        None,
    )
    assert int(by_account[winner][1]) == 3001
    assert by_account[loser][3] == (
        'enasiz: "Will it rain?" resolved YES. Your payout: 0 points.'
    )

    again = db.run_tx(lambda c: resolve_market_tx(c, mid, "NO"))
    assert again["resolved"] is False
    assert _all("SELECT COUNT(*) FROM notifications") == [(3,)]

    with pytest.raises(psycopg.errors.UniqueViolation):
        db.run_tx(
            lambda c: c.execute(
                "INSERT INTO notifications(account_id, telegram_id, market_id, kind, "
                "payload_text) VALUES (?, ?, ?, ?, ?)",
                (winner, 3001, mid, "RESOLUTION", "duplicate"),
            )
        )
    assert _all("SELECT COUNT(*) FROM notifications") == [(3,)]


def test_postgres_notification_sender_statuses(pg_schema: str) -> None:
    _init_all()
    mid = _market("Will it rain?")
    aid = _acct(3101)
    db.run_tx(
        lambda c: notifications.enqueue_resolution_notification(
            c,
            account_id=aid,
            telegram_id=3101,
            market_id=mid,
            question="Will it rain?",
            resolution="NO",
            payout_mu=0,
        )
    )
    states: list[str] = []

    def fake(status: int):
        def _send(token: str, chat_id: int, text: str) -> int:
            states.append(f"{status}:{chat_id}")
            return status

        return _send

    assert notifications.drain_once("unused.db", "123:fake", send=fake(500)) == 1
    assert _all("SELECT status, attempts, sent_at FROM notifications") == [
        ("PENDING", 1, None)
    ]
    assert notifications.drain_once("unused.db", "123:fake", send=fake(200)) == 1
    assert _all("SELECT status, attempts FROM notifications") == [("SENT", 2)]
    sent_at = _all("SELECT sent_at FROM notifications")[0][0]
    assert sent_at is not None

    mid2 = _market("Will it snow?")
    aid2 = _acct(3102)
    db.run_tx(
        lambda c: notifications.enqueue_resolution_notification(
            c,
            account_id=aid2,
            telegram_id=3102,
            market_id=mid2,
            question="Will it snow?",
            resolution="VOID",
            payout_mu=500,
        )
    )
    assert notifications.drain_once("unused.db", "123:fake", send=fake(403)) == 1
    rows = _all(
        "SELECT status, attempts, payload_text FROM notifications WHERE market_id = ?",
        (mid2,),
    )
    assert rows == [
        (
            "FAILED",
            1,
            'enasiz: "Will it snow?" resolved VOID. Your payout: 0.5 points.',
        )
    ]
    assert notifications.drain_once("unused.db", "123:fake", send=fake(403)) == 0
    assert len(states) == 3
