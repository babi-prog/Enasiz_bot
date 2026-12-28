from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app import db, invariants
from app.auth import issue_token
from app.config import Settings
from app.ledger import create_account_tx
from app.main import create_app

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"


def _settings(db_path: str, debug: bool) -> Settings:
    return Settings(
        db_path=db_path,
        demo_deposits_enabled=False,
        demo_webhook_secret="",
        bot_token="",
        jwt_secret=JWT_SECRET,
        admin_key=ADMIN,
        debug_metrics=debug,
    )


def _bearer(account_id: int) -> dict[str, str]:
    token = issue_token(account_id, _settings("unused", False))
    return {"Authorization": f"Bearer {token}"}


def test_debug_metrics_route_is_absent_when_disabled(tmp_path) -> None:
    db_path = str(tmp_path / "off.db")
    app = create_app(_settings(db_path, debug=False), mm_enabled=False)
    with TestClient(app) as client:
        r = client.get("/debug/metrics")
        assert r.status_code == 404
    schema_paths = app.openapi()["paths"]
    assert "/debug/metrics" not in schema_paths


def test_debug_metrics_exposes_matcher_and_db_counters(tmp_path) -> None:
    db_path = str(tmp_path / "on.db")
    app = create_app(_settings(db_path, debug=True), mm_enabled=False)
    with TestClient(app) as client:
        aid = create_account_tx(7001, db_path=db_path).id
        headers = _bearer(aid)
        first = client.get("/debug/metrics")
        assert first.status_code == 200, first.text
        body = first.json()
        assert set(body) == {"matcher", "db"}
        assert body["db"] == {"busy_retries": 0, "busy_failures": 0}
        matcher = body["matcher"]
        assert set(matcher) == {
            "processed",
            "queue_size",
            "queue_maxsize",
            "pending_requotes",
            "worker_alive",
        }
        assert matcher["queue_maxsize"] == 1000
        assert matcher["worker_alive"] == 1
        assert matcher["queue_size"] == 0

        market = client.post(
            "/admin/markets",
            json={"question": "Metrics?", "resolution_source": "s1", "fallback_source": "s2"},
            headers={"X-Admin-Key": ADMIN},
        ).json()
        mid = market["id"]
        before = client.get("/debug/metrics").json()["matcher"]["processed"]
        r = client.post(
            f"/markets/{mid}/orders",
            json={
                "account_id": aid,
                "client_order_id": "metrics-1",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 300,
                "qty": 2,
            },
            headers=headers,
        )
        assert r.status_code == 200, r.text
        after = client.get("/debug/metrics").json()
        assert after["matcher"]["processed"] >= before + 1
        assert after["matcher"]["queue_size"] == 0
        assert after["matcher"]["worker_alive"] == 1

        # The route reports the live process-wide db snapshot.
        route_snap = client.get("/debug/metrics").json()["db"]
        assert route_snap == db.metrics_snapshot()
        time.sleep(0.05)
        assert client.get("/debug/metrics").status_code == 200
    db.reset_metrics()
    assert invariants.check(db_path) == []
