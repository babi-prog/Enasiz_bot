from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app import invariants
from app.config import Settings
from app.db import connect
from app.main import create_app

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"
BACKEND_DIR = Path(__file__).resolve().parents[1]
BANNED = re.compile(
    r"\b(bet|bets|wager|wagers|odds|stake|stakes|gamble|gambles|gambling|"
    r"payout|payouts|winnings)\b",
    re.IGNORECASE,
)


def _settings(db_path: str, **overrides) -> Settings:
    values = {
        "db_path": db_path,
        "demo_deposits_enabled": False,
        "demo_webhook_secret": "",
        "bot_token": "",
        "jwt_secret": JWT_SECRET,
        "admin_key": ADMIN,
        "debug_metrics": False,
    }
    values.update(overrides)
    return Settings(**values)


def _wait_until(fn, timeout: float = 5.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(0.02)
    return last


def test_health_sync_mode_reflects_settings_without_writing(tmp_path: Path) -> None:
    db_path = str(tmp_path / "normal.db")
    app = create_app(
        _settings(db_path, sqlite_synchronous="NORMAL"), mm_enabled=False
    )
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "db_path": "normal.db",
            "sync_mode": "NORMAL",
            "db_mode": "sqlite",
            "db_ok": True,
        }
    conn = connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0
    finally:
        conn.close()


def test_root_returns_clear_json_when_dist_missing(tmp_path: Path) -> None:
    db_path = str(tmp_path / "nodist.db")
    app = create_app(
        _settings(db_path),
        mm_enabled=False,
        frontend_dist=tmp_path / "missing-dist",
    )
    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert root.headers["content-type"].startswith("application/json")
        assert "dist" in root.json()["message"]
        assert "npm run build" in root.json()["message"]

        assert client.get("/api/markets").status_code == 200
        assert client.get("/api/unknown").status_code == 404
        assert client.get("/api/unknown").json() == {"detail": "Not Found"}
        deep = client.get("/some/client/route")
        assert deep.status_code == 404
        assert "npm run build" in deep.json()["message"]


def test_dist_served_with_spa_fallback_and_api_precedence(tmp_path: Path) -> None:
    db_path = str(tmp_path / "dist.db")
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "api").mkdir()
    (dist / "index.html").write_text(
        "<!doctype html><div id=\"root\">built-shell</div>", encoding="utf-8"
    )
    (dist / "assets" / "app.js").write_text("console.log('asset-ok')", encoding="utf-8")
    (dist / "api" / "shadow.txt").write_text("shadow", encoding="utf-8")

    app = create_app(_settings(db_path), mm_enabled=False, frontend_dist=dist)
    with TestClient(app) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert "built-shell" in root.text
        assert root.headers["content-type"].startswith("text/html")

        asset = client.get("/assets/app.js")
        assert asset.status_code == 200
        assert "asset-ok" in asset.text

        spa = client.get("/some/deep/spa/route")
        assert spa.status_code == 200
        assert "built-shell" in spa.text

        # API routes take precedence over static files and SPA fallback.
        markets = client.get("/api/markets")
        assert markets.status_code == 200
        assert markets.json() == []
        assert client.get("/api/does-not-exist").status_code == 404
        assert client.get("/api/does-not-exist").json() == {"detail": "Not Found"}

        head = client.head("/")
        assert head.status_code == 200


def test_admin_seed_is_idempotent_and_mm_bot_quotes_seeded_markets(
    tmp_path: Path,
) -> None:
    db_path = str(tmp_path / "seed-api.db")
    app = create_app(_settings(db_path), mm_enabled=True)
    with TestClient(app) as client:
        assert client.post("/api/admin/seed").status_code == 403
        first = client.post("/api/admin/seed", headers={"X-Admin-Key": ADMIN})
        assert first.status_code == 200, first.text
        body1 = first.json()
        assert len(body1["created_market_ids"]) == 4
        assert body1["existing_market_ids"] == []
        assert len(body1["markets"]) == 4
        assert body1["mm_quoting"] is True
        assert body1["created_count"] == 11
        assert body1["skipped_count"] == 1
        assert body1["slate_created_count"] == 7
        assert body1["slate_skipped_count"] == 1
        assert not BANNED.search(first.text)

        second = client.post("/api/admin/seed", headers={"X-Admin-Key": ADMIN})
        assert second.status_code == 200, second.text
        body2 = second.json()
        assert body2["created_market_ids"] == []
        assert body2["existing_market_ids"] == body1["created_market_ids"]
        assert body2["created_count"] == 0
        assert body2["skipped_count"] == 12
        assert body2["slate_created_count"] == 0
        assert body2["slate_skipped_count"] == 8
        assert [m["id"] for m in body2["markets"]] == [
            m["id"] for m in body1["markets"]
        ]
        assert [m["id"] for m in body2["slate_markets"]] == [
            m["id"] for m in body1["slate_markets"]
        ]

        listed = client.get("/api/markets")
        assert listed.status_code == 200
        assert len(listed.json()) == 11
        assert not BANNED.search(listed.text)

        def all_bot_quoted():
            books = [
                client.get(f"/api/markets/{m['id']}/book").json()
                for m in listed.json()
            ]
            for book in books:
                if book["last_trade_yes_price_mu"] is not None:
                    return None
                bid_bot = any(
                    o["is_bot"]
                    for level in book["bids"]
                    for o in level["orders"]
                )
                ask_bot = any(
                    o["is_bot"]
                    for level in book["asks"]
                    for o in level["orders"]
                )
                if not (bid_bot and ask_bot):
                    return None
            return books

        books = _wait_until(all_bot_quoted)
        assert books, "mm_bot did not quote all seeded markets"
        for book in books:
            assert book["bids"][0]["price_mu"] == 460
            assert book["asks"][0]["price_mu"] == 540

    assert invariants.check(db_path) == []


def test_seed_cli_is_idempotent(tmp_path: Path) -> None:
    db_path = str(tmp_path / "seed-cli.db")
    cmd = [sys.executable, "-m", "app.seed", "--db-path", db_path]
    first = subprocess.run(
        cmd, cwd=str(BACKEND_DIR), capture_output=True, text=True
    )
    assert first.returncode == 0, first.stderr
    body1 = json.loads(first.stdout)
    assert len(body1["created_market_ids"]) == 4
    assert body1["existing_market_ids"] == []
    assert body1["created_count"] == 11
    assert body1["slate_created_count"] == 7
    assert not BANNED.search(first.stdout)

    second = subprocess.run(
        cmd, cwd=str(BACKEND_DIR), capture_output=True, text=True
    )
    assert second.returncode == 0, second.stderr
    body2 = json.loads(second.stdout)
    assert body2["created_market_ids"] == []
    assert body2["existing_market_ids"] == body1["created_market_ids"]
    assert body2["created_count"] == 0
    assert body2["skipped_count"] == 12

    conn = connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM markets").fetchone()[0] == 11
        assert conn.execute("SELECT COUNT(*) FROM seed_markers").fetchone()[0] == 4
    finally:
        conn.close()
    assert invariants.check(db_path) == []
