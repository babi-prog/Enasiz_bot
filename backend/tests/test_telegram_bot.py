from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db, telegram_bot
from app.config import Settings
from app.db import connect, init_schema, run_tx
from app.ledger import create_account_tx
from app.main import create_app
from app.markets import create_market_tx, init_markets_schema
from app.matcher import place_order_tx, resolve_market_tx

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"
BOT_TOKEN = "123456:FAKE_BOT_TOKEN_FOR_TESTS_ONLY"
WEBHOOK_SECRET = "test-webhook-secret-0123456789"
PUBLIC_BASE_URL = "https://enasiz-bot.ethiodeploy.app"


def _settings(db_path: str, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "db_path": db_path,
        "demo_deposits_enabled": False,
        "demo_webhook_secret": "",
        "bot_token": BOT_TOKEN,
        "jwt_secret": JWT_SECRET,
        "admin_key": ADMIN,
        "debug_metrics": False,
        "telegram_webhook_secret": WEBHOOK_SECRET,
        "public_base_url": PUBLIC_BASE_URL,
    }
    values.update(overrides)
    return Settings(**values)


def _db(tmp_path, name: str = "bot.db") -> str:
    path = str(tmp_path / name)
    init_schema(path)
    init_markets_schema(path)
    return path


def _capture_sends(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_send(
        bot_token: str,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> int:
        calls.append(
            {
                "token": bot_token,
                "chat_id": chat_id,
                "text": text,
                "reply_markup": reply_markup,
            }
        )
        return 200

    monkeypatch.setattr(telegram_bot, "send_message", fake_send)
    monkeypatch.setattr(telegram_bot, "_post_telegram", lambda *a, **k: 200)
    return calls


def _client(db_path: str, **overrides: Any) -> TestClient:
    return TestClient(create_app(_settings(db_path, **overrides), mm_enabled=False))


def _private_update(
    text: Any, telegram_id: int = 9001, chat_type: str = "private"
) -> dict[str, Any]:
    message: dict[str, Any] = {
        "message_id": 10,
        "from": {"id": telegram_id},
        "chat": {"id": telegram_id, "type": chat_type},
        "date": 1,
    }
    if text is not None:
        message["text"] = text
    return {"update_id": 1, "message": message}


def _post(client: TestClient, update: Any, secret: str | None = WEBHOOK_SECRET):
    headers = {} if secret is None else {"X-Telegram-Bot-Api-Secret-Token": secret}
    return client.post("/api/telegram/webhook", json=update, headers=headers)


def _acct(db_path: str, tid: int) -> int:
    return create_account_tx(tid, db_path=db_path).id


def _market(db_path: str, question: str) -> int:
    market = run_tx(
        lambda c: create_market_tx(c, question, "source data", "manual fallback"),
        db_path=db_path,
    )
    return int(market["id"])


def _place(
    db_path: str,
    aid: int,
    mid: int,
    cid: str,
    outcome: str,
    price: int,
    qty: int = 1,
) -> None:
    run_tx(
        lambda c: place_order_tx(c, aid, mid, cid, outcome, "BUY", price, qty),
        db_path=db_path,
    )


def _seed_trade_yes_price(db_path: str, mid: int, price: int) -> None:
    yes_aid = _acct(db_path, 10_001)
    no_aid = _acct(db_path, 10_002)
    _place(db_path, yes_aid, mid, f"yes-{mid}", "YES", price)
    _place(db_path, no_aid, mid, f"no-{mid}", "NO", 1000 - price)


def test_webhook_secret_auth_403_and_200(tmp_path, monkeypatch) -> None:
    calls = _capture_sends(monkeypatch)
    db_path = _db(tmp_path)

    with _client(db_path) as client:
        update = _private_update("/start")
        assert _post(client, update, secret="wrong-secret").status_code == 403
        assert _post(client, update, secret=None).status_code == 403
        assert _post(client, update, secret="").status_code == 403
        assert calls == []
        assert _post(client, update).status_code == 200
        assert len(calls) == 1

    # Unset configured secret always rejects, even with a matching header value.
    with _client(db_path, telegram_webhook_secret="") as client:
        assert _post(client, _private_update("/start"), secret="").status_code == 403
        assert (
            _post(client, _private_update("/start"), secret="anything").status_code == 403
        )
    assert len(calls) == 1


def test_start_reply_text_and_web_app_button(tmp_path, monkeypatch) -> None:
    calls = _capture_sends(monkeypatch)
    db_path = _db(tmp_path)

    with _client(db_path) as client:
        update = _private_update("/start")
        first = _post(client, update)
        second = _post(client, update)

    assert first.status_code == 200 and second.status_code == 200
    assert len(calls) == 2
    assert calls[0] == calls[1]
    call = calls[0]
    assert call["token"] == BOT_TOKEN
    assert call["chat_id"] == 9001
    text = call["text"]
    assert "Welcome to enasiz!" in text
    assert "free points" in text
    assert "1,000" in text
    assert call["reply_markup"] == {
        "inline_keyboard": [
            [{"text": "Open enasiz", "web_app": {"url": PUBLIC_BASE_URL}}]
        ]
    }


def test_markets_lists_open_only_cap_five_and_empty(tmp_path, monkeypatch) -> None:
    calls = _capture_sends(monkeypatch)
    db_path = _db(tmp_path)

    with _client(db_path) as client:
        empty = _post(client, _private_update("/markets"))
        assert empty.status_code == 200
    assert len(calls) == 1
    assert calls[0]["text"] == "No open markets right now."
    assert calls[0]["reply_markup"] is None

    calls.clear()
    resolved_id = _market(db_path, "Resolved market?")
    run_tx(lambda c: resolve_market_tx(c, resolved_id, "YES"), db_path=db_path)
    open_ids = []
    for index in range(1, 8):
        open_ids.append(_market(db_path, f"Open market {index}?"))
    _seed_trade_yes_price(db_path, open_ids[0], 460)

    with _client(db_path) as client:
        response = _post(client, _private_update("/markets"))
        assert response.status_code == 200
    assert len(calls) == 1
    reply = calls[0]["text"]
    lines = reply.split("\n")
    assert len(lines) == 5
    assert lines[0] == "Open market 1? - YES 46%"
    for line in lines:
        assert "YES" in line and line.endswith("%")
    assert "Resolved market?" not in reply
    assert "Open market 6?" not in reply
    assert "Open market 7?" not in reply


def test_balance_found_and_not_found(tmp_path, monkeypatch) -> None:
    calls = _capture_sends(monkeypatch)
    db_path = _db(tmp_path)
    aid = _acct(db_path, 5555)
    run_tx(
        lambda c: c.execute(
            "UPDATE accounts SET balance_mu = ? WHERE id = ?", (1_000_500, aid)
        ),
        db_path=db_path,
    )

    with _client(db_path) as client:
        found = _post(client, _private_update("/balance", telegram_id=5555))
        missing = _post(client, _private_update("/balance", telegram_id=7777))
        assert found.status_code == 200 and missing.status_code == 200

    assert len(calls) == 2
    assert calls[0]["text"] == "Your balance: 1000.5 points."
    assert calls[1]["text"] == "Open enasiz once to create your account."

    conn = connect(db_path)
    try:
        count = conn.execute(
            "SELECT COUNT(*) FROM accounts WHERE telegram_id = ?", (7777,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert count == 0


def test_help_and_unknown_text_pointer(tmp_path, monkeypatch) -> None:
    calls = _capture_sends(monkeypatch)
    db_path = _db(tmp_path)

    with _client(db_path) as client:
        assert _post(client, _private_update("/help")).status_code == 200
        assert _post(client, _private_update("hello there")).status_code == 200
        assert _post(client, _private_update("/unknown")).status_code == 200
        assert _post(client, _private_update("plain /start")).status_code == 200

    texts = [call["text"] for call in calls]
    assert len(texts) == 4
    help_text = texts[0]
    for expected in ("1. ", "2. ", "3. ", "4. ", "Commands:", "/start", "/markets"):
        assert expected in help_text
    assert "/balance" in help_text and "/help" in help_text
    assert texts[1:] == ["Send /help to see what I can do."] * 3


def test_group_chat_ignored_and_botname_suffix_handled(tmp_path, monkeypatch) -> None:
    calls = _capture_sends(monkeypatch)
    db_path = _db(tmp_path)

    with _client(db_path) as client:
        assert (
            _post(client, _private_update("/start", chat_type="group")).status_code
            == 200
        )
        assert (
            _post(client, _private_update("/start", chat_type="supergroup")).status_code
            == 200
        )
        assert _post(client, {"update_id": 2, "edited_message": {}}).status_code == 200
        assert _post(client, {"update_id": 3, "callback_query": {"id": "1"}}).status_code == 200
        assert _post(client, _private_update(None)).status_code == 200
        assert calls == []

        assert (
            _post(client, _private_update("/start@enasiz_bot")).status_code == 200
        )
        assert (
            _post(client, _private_update("/help@enasiz_bot")).status_code == 200
        )

    assert len(calls) == 2
    assert calls[0]["text"] == telegram_bot.TEXT_START
    assert calls[1]["text"] == telegram_bot.TEXT_HELP


def test_webhook_send_failure_still_returns_200(tmp_path, monkeypatch) -> None:
    db_path = _db(tmp_path)
    monkeypatch.setattr(telegram_bot, "_post_telegram", lambda *a, **k: 200)

    def failing_send(*args, **kwargs):
        raise RuntimeError("telegram down")

    monkeypatch.setattr(telegram_bot, "send_message", failing_send)

    with _client(db_path) as client:
        response = _post(client, _private_update("/start"))
        assert response.status_code == 200


def test_startup_registration_env_guard_leader_and_failure(tmp_path, monkeypatch) -> None:
    capture: list[tuple[str, str, dict[str, Any]]] = []

    def fake_post(bot_token: str, method: str, payload: dict[str, Any]) -> int:
        capture.append((bot_token, method, payload))
        return 200

    monkeypatch.setattr(telegram_bot, "_post_telegram", fake_post)
    db_path = _db(tmp_path)

    for overrides in (
        {"public_base_url": ""},
        {"telegram_webhook_secret": ""},
        {"bot_token": ""},
    ):
        with _client(db_path, **overrides) as client:
            assert client.get("/health").status_code == 200
        assert capture == []

    with _client(db_path) as client:
        assert client.get("/health").status_code == 200
    assert len(capture) == 2
    token, method, payload = capture[0]
    assert token == BOT_TOKEN
    assert method == "setWebhook"
    assert payload == {
        "url": PUBLIC_BASE_URL + "/api/telegram/webhook",
        "secret_token": WEBHOOK_SECRET,
        "allowed_updates": ["message"],
    }
    token, method, payload = capture[1]
    assert token == BOT_TOKEN
    assert method == "setMyCommands"
    assert payload == {
        "commands": [
            {"command": "start", "description": "Open enasiz"},
            {"command": "markets", "description": "See open markets"},
            {"command": "balance", "description": "Your points balance"},
            {"command": "help", "description": "How enasiz works"},
        ]
    }

    capture.clear()
    original_ensure_leader = db.LeaderGuard.ensure_leader
    monkeypatch.setattr(db.LeaderGuard, "ensure_leader", lambda self: False)
    with _client(db_path) as client:
        assert client.get("/health").status_code == 200
    assert capture == []
    monkeypatch.setattr(db.LeaderGuard, "ensure_leader", original_ensure_leader)

    def failing_post(*args, **kwargs):
        raise RuntimeError("telegram down")

    monkeypatch.setattr(telegram_bot, "_post_telegram", failing_post)
    with _client(db_path) as client:
        assert client.get("/health").status_code == 200


def test_postgres_telegram_commands(pg_schema: str, tmp_path, monkeypatch) -> None:
    calls = _capture_sends(monkeypatch)
    init_schema()
    init_markets_schema()
    mid = int(
        db.run_tx(
            lambda c: create_market_tx(c, "PG market?", "source data", "manual fallback")
        )["id"]
    )
    yes_aid = create_account_tx(20_001).id
    no_aid = create_account_tx(20_002).id
    db.run_tx(lambda c: place_order_tx(c, yes_aid, mid, "pg-yes", "YES", "BUY", 460, 1))
    db.run_tx(
        lambda c: place_order_tx(c, no_aid, mid, "pg-no", "NO", "BUY", 540, 1)
    )

    with TestClient(
        create_app(_settings("unused.db"), mm_enabled=False)
    ) as client:
        assert _post(client, _private_update("/markets")).status_code == 200
        assert (
            _post(client, _private_update("/balance", telegram_id=20_001)).status_code
            == 200
        )
        assert (
            _post(client, _private_update("/balance", telegram_id=99_999)).status_code
            == 200
        )

    texts = [call["text"] for call in calls]
    assert texts[0] == "PG market? - YES 46%"
    assert texts[1] == "Your balance: 999.54 points."
    assert texts[2] == "Open enasiz once to create your account."
    rows = db.run_read(
        lambda c: c.execute(
            "SELECT COUNT(*) FROM accounts WHERE telegram_id = ?", (99_999,)
        ).fetchone()[0]
    )
    assert int(rows) == 0
