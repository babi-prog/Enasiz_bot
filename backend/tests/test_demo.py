from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from app import invariants
from app.auth import issue_token
from app.config import Settings
from app.db import connect, init_schema
from app.demo import schema as demo_schema
from app.demo import service
from app.demo.gateway import MockGateway
from app.ledger import create_account_tx, get_balance
from app.main import create_app

SECRET = "test-demo-secret"
BACKEND_DIR = Path(__file__).resolve().parents[1]
BANNED = re.compile(
    r"\b(bet|bets|wager|wagers|odds|stake|stakes|gamble|gambles|gambling|"
    r"payout|payouts|winnings)\b",
    re.IGNORECASE,
)


def _settings(db_path: str, enabled: bool = True, secret: str = SECRET) -> Settings:
    return Settings(
        db_path=db_path,
        demo_deposits_enabled=enabled,
        demo_webhook_secret=secret,
        bot_token="",
        jwt_secret="test-jwt-secret-0123456789abcdef",
        admin_key="",
        debug_metrics=False,
    )


def _auth(account_id: int) -> dict[str, str]:
    token = issue_token(account_id, _settings("unused"))
    return {"Authorization": f"Bearer {token}"}


def _app(db_path: str, enabled: bool = True, delay_ms: int = 60_000, ttl_ms: int = 120_000):
    return create_app(_settings(db_path, enabled), gateway=MockGateway(delay_ms, ttl_ms))


def _demo_db(tmp_path: Path, name: str = "demo.db") -> tuple[str, int]:
    path = str(tmp_path / name)
    init_schema(path)
    demo_schema.init_demo_schema(path)
    account = create_account_tx(5001, db_path=path)
    return path, account.id


def _balance(db_path: str, account_id: int) -> int:
    conn = connect(db_path)
    try:
        return get_balance(conn, account_id)
    finally:
        conn.close()


def _pending(db_path: str, account_id: int, amount: int = 5000, key: str = "k1") -> dict:
    gw = MockGateway(delay_ms=60_000, ttl_ms=120_000)
    record, _ = service.create_deposit(db_path, account_id, amount, key, gw)
    return record


def test_flag_off_routes_404_and_core_import_isolation(tmp_path: Path) -> None:
    db_path = str(tmp_path / "off.db")
    app = _app(db_path, enabled=False)
    with TestClient(app) as client:
        r = client.post(
            "/api/demo/deposit",
            json={"account_id": 1, "amount_mu": 1000, "idempotency_key": "k"},
        )
        assert r.status_code == 404
        r2 = client.post("/api/demo/webhook", json={"ref": "x", "status": "confirmed"})
        assert r2.status_code == 404
        paths = client.get("/openapi.json").json()["paths"]
        assert not any(p.startswith("/api/demo") for p in paths)

    conn = connect(db_path)
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    finally:
        conn.close()
    assert "demo_deposits" not in tables

    code = (
        "import sys\n"
        "import app.config, app.db, app.invariants, app.ledger, app.main\n"
        "bad = [m for m in sys.modules if m == 'app.demo' or m.startswith('app.demo.')]\n"
        "assert not bad, bad\n"
    )
    env = dict(os.environ)
    env["DEMO_DEPOSITS_ENABLED"] = "false"
    env["DB_PATH"] = str(tmp_path / "sub.db")
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=str(BACKEND_DIR), env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


def test_amount_cap_and_strict_ints(tmp_path: Path) -> None:
    db_path, account_id = _demo_db(tmp_path)
    app = _app(db_path)
    with TestClient(app) as client:
        for bad in (0, -1, 10_000_001, 1.5, "100", True, None):
            r = client.post(
                "/api/demo/deposit",
                json={"account_id": account_id, "amount_mu": bad, "idempotency_key": "cap"},
                headers=_auth(account_id),
            )
            assert r.status_code == 422, (bad, r.status_code, r.text)
            body = r.json()
            assert body["demo"] is True and body["label"] == "DEMO"
        for good in (1, 10_000_000):
            r = client.post(
                "/api/demo/deposit",
                json={
                    "account_id": account_id,
                    "amount_mu": good,
                    "idempotency_key": f"ok-{good}",
                },
                headers=_auth(account_id),
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["demo"] is True and body["label"] == "DEMO"
            assert body["state"] == "pending"
            assert body["amount_mu"] == good
        # empty idempotency key is rejected
        r = client.post(
            "/api/demo/deposit",
            json={"account_id": account_id, "amount_mu": 100, "idempotency_key": ""},
            headers=_auth(account_id),
        )
        assert r.status_code == 422
        # unknown account
        r = client.post(
            "/api/demo/deposit",
            json={"account_id": 999999, "amount_mu": 100, "idempotency_key": "nobody"},
            headers=_auth(999999),
        )
        assert r.status_code == 404
        assert r.json()["demo"] is True and r.json()["label"] == "DEMO"
    assert invariants.check(db_path) == []


def test_idempotency_same_and_conflict(tmp_path: Path) -> None:
    db_path, account_id = _demo_db(tmp_path)
    app = _app(db_path)
    with TestClient(app) as client:
        payload = {"account_id": account_id, "amount_mu": 7000, "idempotency_key": "same"}
        first = client.post("/api/demo/deposit", json=payload, headers=_auth(account_id))
        second = client.post("/api/demo/deposit", json=payload, headers=_auth(account_id))
        assert first.status_code == second.status_code == 200
        assert first.json()["ref"] == second.json()["ref"]
        conflict = client.post(
            "/api/demo/deposit", json={**payload, "amount_mu": 7001}, headers=_auth(account_id)
        )
        assert conflict.status_code == 409
        body = conflict.json()
        assert body["demo"] is True and body["label"] == "DEMO"
    assert invariants.check(db_path) == []


def test_duplicate_key_concurrently(tmp_path: Path) -> None:
    db_path, account_id = _demo_db(tmp_path)
    gw = MockGateway(delay_ms=60_000, ttl_ms=120_000)

    def worker(_: int):
        return service.create_deposit(db_path, account_id, 12345, "race-key", gw)

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(worker, range(20)))

    refs = {r[0]["ref"] for r in results}
    assert len(refs) == 1
    assert sum(1 for r in results if r[1]) == 1
    conn = connect(db_path)
    try:
        count = conn.execute("SELECT COUNT(*) FROM demo_deposits").fetchone()[0]
    finally:
        conn.close()
    assert count == 1
    assert invariants.check(db_path) == []


def test_webhook_unknown_and_secret(tmp_path: Path) -> None:
    db_path, account_id = _demo_db(tmp_path)
    record = _pending(db_path, account_id)
    app = _app(db_path)
    with TestClient(app) as client:
        r = client.post(
            "/api/demo/webhook",
            json={"ref": "missing", "status": "confirmed"},
            headers={"X-Demo-Webhook-Secret": SECRET},
        )
        assert r.status_code == 404
        assert r.json()["demo"] is True and r.json()["label"] == "DEMO"
        for headers in ({}, {"X-Demo-Webhook-Secret": "wrong"}):
            r = client.post(
                "/api/demo/webhook",
                json={"ref": record["ref"], "status": "confirmed"},
                headers=headers,
            )
            assert r.status_code == 403
            assert r.json()["demo"] is True and r.json()["label"] == "DEMO"
        r = client.post(
            "/api/demo/webhook",
            json={"ref": record["ref"], "status": "bogus"},
            headers={"X-Demo-Webhook-Secret": SECRET},
        )
        assert r.status_code == 422
    assert _balance(db_path, account_id) == 1_000_000


def test_duplicate_webhooks_concurrently_credit_once(tmp_path: Path) -> None:
    db_path, account_id = _demo_db(tmp_path)
    record = _pending(db_path, account_id, amount=250_000)
    ref = str(record["ref"])

    def worker(_: int):
        return service.handle_webhook(db_path, ref, "confirmed")

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(worker, range(20)))

    assert all(r["state"] == "confirmed" for r in results)
    assert _balance(db_path, account_id) == 1_250_000
    conn = connect(db_path)
    try:
        entries = conn.execute(
            "SELECT COUNT(*) FROM ledger_entries WHERE ref = ?", (f"demo:{ref}",)
        ).fetchone()[0]
    finally:
        conn.close()
    assert entries == 1
    assert invariants.check(db_path) == []


def test_failed_then_confirmed_stays_failed(tmp_path: Path) -> None:
    db_path, account_id = _demo_db(tmp_path)
    record = _pending(db_path, account_id, amount=99_000)
    ref = str(record["ref"])
    r1 = service.handle_webhook(db_path, ref, "failed")
    assert r1["state"] == "failed"
    r2 = service.handle_webhook(db_path, ref, "confirmed")
    assert r2["state"] == "failed"
    assert _balance(db_path, account_id) == 1_000_000
    assert invariants.check(db_path) == []


def test_confirmed_then_failed_stays_confirmed(tmp_path: Path) -> None:
    db_path, account_id = _demo_db(tmp_path)
    record = _pending(db_path, account_id, amount=99_000)
    ref = str(record["ref"])
    r1 = service.handle_webhook(db_path, ref, "confirmed")
    assert r1["state"] == "confirmed"
    r2 = service.handle_webhook(db_path, ref, "failed")
    assert r2["state"] == "confirmed"
    r3 = service.handle_webhook(db_path, ref, "expired")
    assert r3["state"] == "confirmed"
    assert _balance(db_path, account_id) == 1_099_000
    assert invariants.check(db_path) == []


def test_confirm_after_expiry_expires_without_credit(tmp_path: Path) -> None:
    db_path, account_id = _demo_db(tmp_path)
    gw = MockGateway(delay_ms=1000, ttl_ms=100)
    record, _ = service.create_deposit(
        db_path, account_id, 50_000, "late", gw, at_ms=1_000
    )
    ref = str(record["ref"])
    assert record["confirm_after"] == 2_000 and record["expires_at"] == 1_100
    late = service.handle_webhook(db_path, ref, "confirmed", at_ms=1_101)
    assert late["state"] == "expired"
    assert _balance(db_path, account_id) == 1_000_000
    assert invariants.check(db_path) == []
    # Terminal stays expired even for subsequent webhooks.
    again = service.handle_webhook(db_path, ref, "confirmed", at_ms=1_102)
    assert again["state"] == "expired"


def test_process_due_confirm_expire_and_idempotent(tmp_path: Path) -> None:
    db_path, account_id = _demo_db(tmp_path)
    gw = MockGateway(delay_ms=50, ttl_ms=5000)
    record, _ = service.create_deposit(db_path, account_id, 40_000, "k-due", gw, at_ms=1_000)
    ref = str(record["ref"])
    assert service.process_due(db_path, at_ms=1_020) == 1_050
    assert service.get_deposit(db_path, ref)["state"] == "pending"
    assert service.process_due(db_path, at_ms=1_050) is None
    assert service.get_deposit(db_path, ref)["state"] == "confirmed"
    # Running again never double credits.
    service.process_due(db_path, at_ms=1_100)
    service.process_due(db_path, at_ms=1_200)
    assert service.get_deposit(db_path, ref)["state"] == "confirmed"
    assert _balance(db_path, account_id) == 1_040_000
    assert invariants.check(db_path) == []

    # Overdue pending row expires.
    gw2 = MockGateway(delay_ms=10_000, ttl_ms=100)
    overdue, _ = service.create_deposit(db_path, account_id, 77_000, "k-over", gw2, at_ms=2_000)
    service.process_due(db_path, at_ms=2_200)
    assert service.get_deposit(db_path, str(overdue["ref"]))["state"] == "expired"
    assert _balance(db_path, account_id) == 1_040_000
    assert invariants.check(db_path) == []


def test_restart_recovery_and_scheduler(tmp_path: Path) -> None:
    db_path, account_id = _demo_db(tmp_path)
    # Simulate a crash while deposit is pending: no scheduler running, row left pending.
    gw_slow = MockGateway(delay_ms=60_000, ttl_ms=120_000)
    pending_rec, _ = service.create_deposit(
        db_path, account_id, 30_000, "restart-key", gw_slow
    )
    # Restart with scheduler: the short-delay deposit auto-confirms once.
    app = _app(db_path, delay_ms=40, ttl_ms=5_000)
    with TestClient(app) as client:
        r = client.post(
            "/api/demo/deposit",
            json={"account_id": account_id, "amount_mu": 20_000, "idempotency_key": "boot"},
            headers=_auth(account_id),
        )
        assert r.status_code == 200
        ref = r.json()["ref"]
        deadline = time.time() + 5
        state = "pending"
        while time.time() < deadline:
            state = service.get_deposit(db_path, ref)["state"]
            if state == "confirmed":
                break
            time.sleep(0.02)
        assert state == "confirmed"
    # The old pending row (still pending, not due) must have survived restart untouched.
    assert service.get_deposit(db_path, str(pending_rec["ref"]))["state"] == "pending"
    assert _balance(db_path, account_id) == 1_020_000
    assert invariants.check(db_path) == []

    # Restart recovery on startup confirms a deposit whose confirm_after passed while down.
    gw_fast = MockGateway(delay_ms=50, ttl_ms=5_000)
    down, _ = service.create_deposit(db_path, account_id, 10_000, "down-key", gw_fast, at_ms=1_000)
    service.process_due(db_path, at_ms=1_050)
    assert service.get_deposit(db_path, str(down["ref"]))["state"] == "confirmed"
    assert _balance(db_path, account_id) == 1_030_000

    # Overdue at startup -> expired, no credit.
    gw_dead = MockGateway(delay_ms=10_000, ttl_ms=100)
    dead, _ = service.create_deposit(db_path, account_id, 90_000, "dead-key", gw_dead, at_ms=1_000)
    service.process_due(db_path, at_ms=2_000)
    assert service.get_deposit(db_path, str(dead["ref"]))["state"] == "expired"
    assert _balance(db_path, account_id) == 1_030_000
    assert invariants.check(db_path) == []


def test_webhook_http_confirms_and_is_idempotent(tmp_path: Path) -> None:
    db_path, account_id = _demo_db(tmp_path)
    record = _pending(db_path, account_id, amount=20_000)
    app = _app(db_path)
    with TestClient(app) as client:
        payload = {"ref": record["ref"], "status": "confirmed"}
        headers = {"X-Demo-Webhook-Secret": SECRET}
        r1 = client.post("/api/demo/webhook", json=payload, headers=headers)
        r2 = client.post("/api/demo/webhook", json={**payload, "status": "failed"}, headers=headers)
        assert r1.status_code == r2.status_code == 200
        assert r1.json()["state"] == "confirmed"
        assert r2.json()["state"] == "confirmed"
        assert r1.json()["demo"] is True and r1.json()["label"] == "DEMO"
    assert _balance(db_path, account_id) == 1_020_000
    assert invariants.check(db_path) == []


def test_checker_demo_cross_checks(tmp_path: Path) -> None:
    # Case 1: confirmed deposit with its ledger entry removed must be detected.
    db_path, account_id = _demo_db(tmp_path, "c1.db")
    record = _pending(db_path, account_id, amount=25_000)
    ref = str(record["ref"])
    service.handle_webhook(db_path, ref, "confirmed")
    assert invariants.check(db_path) == []
    raw = sqlite3.connect(db_path)
    try:
        raw.execute("DROP TRIGGER ledger_entries_no_delete")
        raw.execute("DELETE FROM ledger_entries WHERE ref = ?", (f"demo:{ref}",))
        raw.execute(
            "UPDATE accounts SET balance_mu = balance_mu - ? WHERE id = ?",
            (25_000, account_id),
        )
        raw.commit()
    finally:
        raw.close()
    violations = invariants.check(db_path)
    assert any("confirmed demo deposit" in v for v in violations), violations

    # Case 2: pending deposit that already has a ledger entry must be detected.
    db_path2, account_id2 = _demo_db(tmp_path, "c2.db")
    pending = _pending(db_path2, account_id2, amount=15_000)
    ref2 = str(pending["ref"])
    raw = sqlite3.connect(db_path2)
    try:
        raw.execute(
            "INSERT INTO ledger_entries(account_id, delta_mu, kind, ref) VALUES (?, ?, ?, ?)",
            (account_id2, 15_000, "DEMO_DEPOSIT", f"demo:{ref2}"),
        )
        raw.execute(
            "UPDATE accounts SET balance_mu = balance_mu + 15000 WHERE id = ?", (account_id2,)
        )
        raw.commit()
    finally:
        raw.close()
    violations2 = invariants.check(db_path2)
    assert any("must not have ledger entries" in v for v in violations2), violations2


def test_api_text_never_uses_banned_terms(tmp_path: Path) -> None:
    db_path, account_id = _demo_db(tmp_path)
    app = _app(db_path)
    texts: list[str] = []
    with TestClient(app) as client:
        texts.append(client.get("/openapi.json").text)
        ok = client.post(
            "/api/demo/deposit",
            json={"account_id": account_id, "amount_mu": 1000, "idempotency_key": "scan"},
            headers=_auth(account_id),
        ).json()
        ref = ok["ref"]
        texts.append(
            client.post(
                "/api/demo/deposit",
                json={"account_id": account_id, "amount_mu": "x", "idempotency_key": "scan"},
                headers=_auth(account_id),
            ).text
        )
        texts.append(
            client.post(
                "/api/demo/deposit",
                json={"account_id": account_id, "amount_mu": 1000, "idempotency_key": "other"},
                headers=_auth(account_id),
            ).text
        )
        # conflict 409
        texts.append(
            client.post(
                "/api/demo/deposit",
                json={"account_id": account_id, "amount_mu": 1001, "idempotency_key": "scan"},
                headers=_auth(account_id),
            ).text
        )
        # auth failures on user route
        texts.append(
            client.post(
                "/api/demo/deposit",
                json={"account_id": account_id, "amount_mu": 1000, "idempotency_key": "noauth"},
            ).text
        )
        texts.append(
            client.post(
                "/api/demo/webhook",
                json={"ref": ref, "status": "confirmed"},
                headers={"X-Demo-Webhook-Secret": "nope"},
            ).text
        )
        texts.append(
            client.post(
                "/api/demo/webhook",
                json={"ref": "nope", "status": "confirmed"},
                headers={"X-Demo-Webhook-Secret": SECRET},
            ).text
        )
        texts.append(client.get("/api/demo/unknown").text)
    for text in texts:
        match = BANNED.search(text)
        assert match is None, f"banned term {match.group(0)!r} in API text"
