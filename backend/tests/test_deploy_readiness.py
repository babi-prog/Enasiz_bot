from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import (
    DEFAULT_CORS_ORIGINS,
    Settings,
    load_settings,
    parse_cors_origins,
)
from app.db import connect
from app.main import create_app

ADMIN = "test-admin-key"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"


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


def test_health_is_public_and_does_not_write_database(tmp_path: Path) -> None:
    db_path = str(tmp_path / "health.db")
    app = create_app(_settings(db_path), mm_enabled=False)
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "db_path": "health.db",
            "sync_mode": "FULL",
            "db_mode": "sqlite",
            "db_ok": True,
        }
        assert client.get("/health", headers={"Origin": "https://evil.example"}).status_code == 200

    conn = connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0
    finally:
        conn.close()


def test_cors_allows_only_configured_origins(tmp_path: Path) -> None:
    db_path = str(tmp_path / "cors.db")
    app = create_app(_settings(db_path), mm_enabled=False)
    with TestClient(app) as client:
        allowed = client.get("/health", headers={"Origin": "http://localhost:5173"})
        assert allowed.status_code == 200
        assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
        assert allowed.headers["access-control-allow-origin"] != "*"

        preflight = client.options(
            "/api/markets",
            headers={
                "Origin": "http://127.0.0.1:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"

        rejected = client.get("/health", headers={"Origin": "https://evil.example"})
        assert rejected.status_code == 200
        assert "access-control-allow-origin" not in rejected.headers

        rejected_preflight = client.options(
            "/api/markets",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert "access-control-allow-origin" not in rejected_preflight.headers


def test_cors_ethiodeploy_origin_is_configured_exactly(tmp_path: Path) -> None:
    db_path = str(tmp_path / "ethiodeploy.db")
    settings = _settings(
        db_path,
        cors_origins=parse_cors_origins("https://enasiz.ethiodeploy.app,http://localhost:5173"),
    )
    app = create_app(settings, mm_enabled=False)
    with TestClient(app) as client:
        response = client.get("/health", headers={"Origin": "https://enasiz.ethiodeploy.app"})
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == "https://enasiz.ethiodeploy.app"
        assert "Retry-After" in response.headers["access-control-expose-headers"]

        preflight = client.options(
            "/api/markets/1/orders",
            headers={
                "Origin": "https://enasiz.ethiodeploy.app",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization, Content-Type",
            },
        )
        assert preflight.status_code == 200
        assert "Authorization" in preflight.headers["access-control-allow-headers"]


def test_parse_cors_origins_validation() -> None:
    assert parse_cors_origins(None) == DEFAULT_CORS_ORIGINS
    assert parse_cors_origins("") == DEFAULT_CORS_ORIGINS
    assert parse_cors_origins("https://enasiz.ethiodeploy.app") == (
        "https://enasiz.ethiodeploy.app",
    )
    assert parse_cors_origins("http://localhost:5173/,http://localhost:5173") == (
        "http://localhost:5173",
    )
    for bad in (
        "*",
        "https://*.ethiodeploy.app",
        "https://evil.example",
        "http://enasiz.ethiodeploy.app",
        "https://a.b.ethiodeploy.app",
        "https://ethiodeploy.app",
        "https://enasiz.ethiodeploy.app/path",
        "https://user:pass@enasiz.ethiodeploy.app",
        "http://localhost:5173,https://evil.example",
        ",",
    ):
        with pytest.raises(ValueError):
            parse_cors_origins(bad)


def test_env_cors_origins_and_db_path_are_configurable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    monkeypatch.delenv("DB_PATH", raising=False)
    defaults = load_settings()
    assert defaults.cors_origins == DEFAULT_CORS_ORIGINS
    assert defaults.db_path == "enasiz.db"

    monkeypatch.setenv("CORS_ORIGINS", "https://enasiz.ethiodeploy.app,http://localhost:5173")
    monkeypatch.setenv("DB_PATH", "/data/enasiz.db")
    configured = load_settings()
    assert configured.cors_origins == (
        "https://enasiz.ethiodeploy.app",
        "http://localhost:5173",
    )
    assert configured.db_path == "/data/enasiz.db"

    monkeypatch.setenv("CORS_ORIGINS", "*")
    with pytest.raises(ValueError):
        load_settings()


def test_env_example_documents_ephemeral_db_and_flags_off() -> None:
    env_example = (Path(__file__).resolve().parents[1] / ".env.example").read_text(
        encoding="utf-8"
    )
    assert "DEMO_DEPOSITS_ENABLED=false" in env_example
    assert "CORS_ORIGINS=" in env_example
    assert "ephemeral" in env_example.lower()
    assert "wiped" in env_example.lower()
    assert "*" not in env_example.split("CORS_ORIGINS=", 1)[1].splitlines()[0]
