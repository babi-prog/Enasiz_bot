from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import db, mm_bot, notifications
from app.config import Settings
from app.db import connect, init_schema, run_tx
from app.ledger import create_account_tx
from app.main import create_app
from app.markets import create_market_tx, init_markets_schema
from app.matcher import place_order_tx, resolve_market_tx

ADMIN = "test-admin-key"


def _settings(db_path: str, bot_token: str = "") -> Settings:
    return Settings(
        db_path=db_path,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token=bot_token,
        jwt_secret="test-jwt-secret-0123456789abcdef",
        admin_key=ADMIN,
        debug_metrics=False,
    )


def _db(tmp_path, name: str = "n.db") -> str:
    path = str(tmp_path / name)
    init_schema(path)
    init_markets_schema(path)
    return path


def _acct(db_path: str, tid: int) -> int:
    return create_account_tx(tid, db_path=db_path).id


def _market(db_path: str, question: str = "Will it rain?") -> int:
    market = run_tx(
        lambda c: create_market_tx(c, question, "station data", "manual fallback"),
        db_path=db_path,
    )
    return int(market["id"])


def _place(
    db_path: str,
    aid: int,
    mid: int,
    cid: str,
    outcome: str,
    action: str,
    price: int,
    qty: int,
):
    return run_tx(
        lambda c: place_order_tx(c, aid, mid, cid, outcome, action, price, qty),
        db_path=db_path,
    )


def _mint(
    db_path: str,
    mid: int,
    yes_account: int,
    no_account: int,
    qty: int,
    price: int,
    tag: str,
) -> None:
    _place(db_path, yes_account, mid, f"{tag}-yes", "YES", "BUY", price, qty)
    _place(db_path, no_account, mid, f"{tag}-no", "NO", "BUY", 1000 - price, qty)


def _rows(db_path: str) -> list[dict[str, object]]:
    conn = connect(db_path)
    try:
        rows = conn.execute("SELECT * FROM notifications ORDER BY id").fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def test_resolution_notifies_holders_including_losers_excluding_bots(tmp_path) -> None:
    db_path = _db(tmp_path)
    mid = _market(db_path, "Will it rain?")
    winner = _acct(db_path, 2001)
    loser = _acct(db_path, 2002)
    _mint(db_path, mid, winner, loser, 3, 400, "holders")

    # Create the disclosed bot and a human counterparty that both hold shares.
    bot_id = mm_bot.ensure_bot_account(db_path)
    holder3 = _acct(db_path, 2003)
    _place(db_path, bot_id, mid, "bot-yes", "YES", "BUY", 400, 2)
    _place(db_path, holder3, mid, "h3-no", "NO", "BUY", 600, 2)

    result = run_tx(lambda c: resolve_market_tx(c, mid, "YES"), db_path=db_path)
    assert result["resolved"] is True
    rows = _rows(db_path)
    assert len(rows) == 3
    by_account = {int(r["account_id"]): r for r in rows}
    assert set(by_account) == {winner, loser, holder3}
    assert bot_id not in by_account
    assert by_account[winner]["kind"] == "RESOLUTION"
    assert by_account[winner]["status"] == "PENDING"
    assert by_account[winner]["attempts"] == 0
    assert by_account[winner]["sent_at"] is None
    assert int(by_account[winner]["telegram_id"]) == 2001
    assert by_account[winner]["payload_text"] == (
        'enasiz: "Will it rain?" resolved YES. Your payout: 3 points.'
    )
    assert by_account[loser]["payload_text"] == (
        'enasiz: "Will it rain?" resolved YES. Your payout: 0 points.'
    )
    assert by_account[holder3]["payload_text"] == (
        'enasiz: "Will it rain?" resolved YES. Your payout: 0 points.'
    )

    # Re-resolution is a no-op and never adds duplicate rows.
    again = run_tx(lambda c: resolve_market_tx(c, mid, "NO"), db_path=db_path)
    assert again["resolved"] is False
    assert len(_rows(db_path)) == 3


def test_notification_unique_constraint_blocks_duplicate(tmp_path) -> None:
    db_path = _db(tmp_path)
    mid = _market(db_path)
    aid = _acct(db_path, 2101)
    run_tx(
        lambda c: notifications.enqueue_resolution_notification(
            c,
            account_id=aid,
            telegram_id=2101,
            market_id=mid,
            question="Will it rain?",
            resolution="NO",
            payout_mu=0,
        ),
        db_path=db_path,
    )
    with pytest.raises(sqlite3.IntegrityError):
        run_tx(
            lambda c: c.execute(
                "INSERT INTO notifications(account_id, telegram_id, market_id, kind, "
                "payload_text) VALUES (?, ?, ?, ?, ?)",
                (aid, 2101, mid, "RESOLUTION", "duplicate"),
            ),
            db_path=db_path,
        )
    assert len(_rows(db_path)) == 1


def _notification(db_path: str, mid: int, aid: int) -> int:
    run_tx(
        lambda c: notifications.enqueue_resolution_notification(
            c,
            account_id=aid,
            telegram_id=2201,
            market_id=mid,
            question="Will it rain?",
            resolution="NO",
            payout_mu=0,
        ),
        db_path=db_path,
    )
    return int(_rows(db_path)[-1]["id"])


def _row_by_id(db_path: str, nid: int) -> dict[str, object]:
    conn = connect(db_path)
    try:
        row = conn.execute("SELECT * FROM notifications WHERE id = ?", (nid,)).fetchone()
        assert row is not None
        return dict(row)
    finally:
        conn.close()


def test_sender_marks_sent_on_200(tmp_path) -> None:
    db_path = _db(tmp_path)
    mid = _market(db_path)
    aid = _acct(db_path, 2201)
    nid = _notification(db_path, mid, aid)
    calls: list[tuple[str, int, str]] = []

    def fake_send(token: str, chat_id: int, text: str) -> int:
        calls.append((token, chat_id, text))
        return 200

    processed = notifications.drain_once(db_path, "123:fake", send=fake_send)
    assert processed == 1
    row = _row_by_id(db_path, nid)
    assert row["status"] == "SENT"
    assert int(row["attempts"]) == 1
    assert row["sent_at"] is not None
    assert calls == [
        ("123:fake", 2201, 'enasiz: "Will it rain?" resolved NO. Your payout: 0 points.')
    ]


def test_sender_retries_500_then_marks_failed(tmp_path) -> None:
    db_path = _db(tmp_path)
    mid = _market(db_path)
    aid = _acct(db_path, 2301)
    nid = _notification(db_path, mid, aid)
    calls: list[int] = []

    def fake_send(token: str, chat_id: int, text: str) -> int:
        calls.append(chat_id)
        return 500

    assert notifications.drain_once(db_path, "123:fake", send=fake_send) == 1
    row = _row_by_id(db_path, nid)
    assert (row["status"], int(row["attempts"]), row["sent_at"]) == ("PENDING", 1, None)
    assert notifications.drain_once(db_path, "123:fake", send=fake_send) == 1
    row = _row_by_id(db_path, nid)
    assert (row["status"], int(row["attempts"])) == ("PENDING", 2)
    assert notifications.drain_once(db_path, "123:fake", send=fake_send) == 1
    row = _row_by_id(db_path, nid)
    assert (row["status"], int(row["attempts"]), row["sent_at"]) == ("FAILED", 3, None)
    assert notifications.drain_once(db_path, "123:fake", send=fake_send) == 0
    assert len(calls) == 3


def test_sender_marks_failed_immediately_on_403(tmp_path) -> None:
    db_path = _db(tmp_path)
    mid = _market(db_path)
    aid = _acct(db_path, 2401)
    nid = _notification(db_path, mid, aid)
    calls: list[int] = []

    def fake_send(token: str, chat_id: int, text: str) -> int:
        calls.append(chat_id)
        return 403

    assert notifications.drain_once(db_path, "123:fake", send=fake_send) == 1
    row = _row_by_id(db_path, nid)
    assert (row["status"], int(row["attempts"]), row["sent_at"]) == ("FAILED", 1, None)
    assert notifications.drain_once(db_path, "123:fake", send=fake_send) == 0
    assert len(calls) == 1


def test_resolution_succeeds_with_sender_disabled_or_telegram_down(tmp_path) -> None:
    db_path = _db(tmp_path)
    mid = _market(db_path, "Will it rain?")
    winner = _acct(db_path, 2501)
    loser = _acct(db_path, 2502)
    _mint(db_path, mid, winner, loser, 2, 400, "down")

    # Sender disabled (BOT_TOKEN unset): resolution works over HTTP, rows stay PENDING.
    app = create_app(_settings(db_path, bot_token=""), mm_enabled=False)
    with TestClient(app) as client:
        response = client.post(
            f"/api/admin/markets/{mid}/resolve",
            json={"resolution": "YES"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert response.status_code == 200, response.text
        assert response.json()["resolved"] is True
    rows = _rows(db_path)
    assert len(rows) == 2
    assert {r["status"] for r in rows} == {"PENDING"}
    assert {int(r["attempts"]) for r in rows} == {0}

    # Telegram down during drain: error is contained, row stays PENDING for retry.
    mid2 = _market(db_path, "Will the sun rise?")
    a2 = _acct(db_path, 2503)
    nid = _notification(db_path, mid2, a2)

    def down_send(token: str, chat_id: int, text: str) -> int:
        raise TimeoutError("network down")

    assert notifications.drain_once(db_path, "123:fake", send=down_send) == 3
    row = _row_by_id(db_path, nid)
    assert (row["status"], int(row["attempts"])) == ("PENDING", 1)

    # A resolution with a failing sender still commits and notifies holders later.
    mid3 = _market(db_path, "Will it snow?")
    winner3 = _acct(db_path, 2504)
    loser3 = _acct(db_path, 2505)
    _mint(db_path, mid3, winner3, loser3, 1, 400, "down3")
    result = run_tx(lambda c: resolve_market_tx(c, mid3, "NO"), db_path=db_path)
    assert result["resolved"] is True
    statuses = [
        r["status"]
        for r in db.run_read(
            lambda c: c.execute(
                "SELECT status FROM notifications WHERE market_id = ?", (mid3,)
            ).fetchall(),
            db_path=db_path,
        )
    ]
    assert statuses == ["PENDING", "PENDING"]


def test_payout_points_formatting() -> None:
    assert notifications.format_points(0) == "0"
    assert notifications.format_points(500) == "0.5"
    assert notifications.format_points(1000) == "1"
    assert notifications.format_points(1250) == "1.25"
    assert notifications.format_points(1500) == "1.5"
    assert notifications.format_points(3000) == "3"
    assert notifications.build_resolution_text("Q?", "VOID", 0) == (
        'enasiz: "Q?" resolved VOID. Your payout: 0 points.'
    )


def test_notifications_schema_migration_is_idempotent(tmp_path) -> None:
    db_path = _db(tmp_path)
    init_markets_schema(db_path)
    init_markets_schema(db_path)
    conn = connect(db_path)
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
    finally:
        conn.close()
    assert "notifications" in tables
    assert "idx_notifications_status_created" in indexes
