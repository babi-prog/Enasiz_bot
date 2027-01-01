from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import time
from urllib.parse import parse_qsl, urlencode

import jwt
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import invariants
from app.auth import (
    TOKEN_TTL_SECONDS,
    current_account_id,
    validate_init_data,
)
from app.config import Settings
from app.db import connect, init_schema
from app.demo.gateway import MockGateway
from app.ledger import create_account_tx, get_balance
from app.main import create_app

BOT_TOKEN = "123456:FAKE_BOT_TOKEN_FOR_TESTS_ONLY"
JWT_SECRET = "test-jwt-secret-0123456789abcdef"
ADMIN = "test-admin-key"


def sign_fields(fields: dict[str, str], bot_token: str = BOT_TOKEN) -> str:
    """Independent vector builder: Telegram initData signing per spec."""
    data_check_string = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    signature = hmac.new(
        secret, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    return urlencode({**fields, "hash": signature})


def build_init_data(
    user: dict,
    auth_date: int,
    bot_token: str = BOT_TOKEN,
    extra: dict[str, str] | None = None,
    omit: tuple[str, ...] = (),
) -> str:
    fields: dict[str, str] = {
        "auth_date": str(auth_date),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": json.dumps(user, separators=(",", ":")),
    }
    if extra:
        fields.update(extra)
    for key in omit:
        fields.pop(key, None)
    return sign_fields(fields, bot_token)


def _settings(db_path: str, demo: bool = False, **overrides) -> Settings:
    base = {
        "db_path": db_path,
        "demo_deposits_enabled": demo,
        "demo_webhook_secret": "test-demo-secret" if demo else "",
        "bot_token": BOT_TOKEN,
        "jwt_secret": JWT_SECRET,
        "admin_key": ADMIN,
        "debug_metrics": False,
    }
    base.update(overrides)
    return Settings(**base)


def _app(db_path: str, demo: bool = False):
    return create_app(
        _settings(db_path, demo),
        gateway=MockGateway(60_000, 120_000),
        mm_enabled=False,
    )


def _login(client: TestClient, telegram_id: int, auth_date: int | None = None) -> dict:
    ts = int(time.time()) - 5 if auth_date is None else auth_date
    init_data = build_init_data(
        {"id": telegram_id, "first_name": "Test", "username": f"u{telegram_id}"}, ts
    )
    r = client.post("/api/auth/telegram", json={"init_data": init_data})
    assert r.status_code == 200, r.text
    return r.json()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _expired_jwt(account_id: int) -> str:
    now = int(time.time())
    return jwt.encode(
        {"sub": str(account_id), "iat": now - 2000, "exp": now - 1000},
        JWT_SECRET,
        algorithm="HS256",
    )


def _make_db(tmp_path, name: str = "auth.db") -> str:
    path = str(tmp_path / name)
    init_schema(path)
    return path


# --------------------------------------------------------------------- initData / JWT


def test_init_data_builder_matches_valid_vector(tmp_path) -> None:
    now = int(time.time())
    for auth_date in (now, now - 100, now + 30, now - 86_400, now + 60):
        data = build_init_data({"id": 777, "first_name": "A"}, auth_date)
        result = validate_init_data(data, BOT_TOKEN, now_s=now)
        assert result.telegram_id == 777
        assert result.auth_date == auth_date


def test_auth_telegram_valid_creates_account_once_and_issues_15m_jwt(tmp_path) -> None:
    db = _make_db(tmp_path)
    app = _app(db)
    before = int(time.time())
    with TestClient(app) as client:
        first = _login(client, 9001)
        assert first["account_id"] >= 1
        assert first["token_type"] == "bearer"
        assert first["expires_in"] == 900
        payload = jwt.decode(first["token"], JWT_SECRET, algorithms=["HS256"])
        assert payload["sub"] == str(first["account_id"])
        assert payload["exp"] - payload["iat"] == TOKEN_TTL_SECONDS == 900
        assert before - 2 <= payload["iat"] <= int(time.time()) + 2

        second = _login(client, 9001)
        assert second["account_id"] == first["account_id"]
        second_payload = jwt.decode(second["token"], JWT_SECRET, algorithms=["HS256"])
        assert second_payload["sub"] == payload["sub"]
        assert second_payload["exp"] >= payload["exp"]

        conn = connect(db)
        try:
            assert conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0] == 1
            assert get_balance(conn, first["account_id"]) == 1_000_000
        finally:
            conn.close()
    assert invariants.check(db) == []


def test_auth_telegram_rejects_bad_vectors(tmp_path) -> None:
    db = _make_db(tmp_path)
    now = int(time.time())
    app = _app(db)
    user = {"id": 9101, "first_name": "Bad"}
    valid = build_init_data(user, now)

    # Tamper with a signed field (no re-sign).
    pairs = dict(parse_qsl(valid, keep_blank_values=True))
    pairs["user"] = json.dumps({"id": 9102, "first_name": "Evil"}, separators=(",", ":"))
    tampered_field = urlencode(pairs)
    # Tamper with the hash itself.
    pairs2 = dict(parse_qsl(valid, keep_blank_values=True))
    h = pairs2["hash"]
    pairs2["hash"] = ("0" if h[0] != "0" else "1") + h[1:]
    tampered_hash = urlencode(pairs2)
    # Wrong bot token used for signing.
    wrong_token = build_init_data(user, now, bot_token="999:ANOTHER_FAKE_TOKEN")
    # Missing hash.
    missing_hash = urlencode(
        {
            "auth_date": str(now),
            "user": json.dumps(user, separators=(",", ":")),
        }
    )
    # Missing auth_date (signed correctly without it).
    no_auth_date = sign_fields(
        {"user": json.dumps(user, separators=(",", ":")), "query_id": "x"}
    )
    # Bad user JSON (signed correctly).
    bad_user = sign_fields({"auth_date": str(now), "user": "not-json"})
    # Missing user (signed correctly).
    no_user = sign_fields({"auth_date": str(now)})
    # Non-integer user id.
    bad_user_id = sign_fields(
        {"auth_date": str(now), "user": json.dumps({"id": "9101"}, separators=(",", ":"))}
    )
    # Stale (>24h) and too far in the future (>60s); margins keep these robust
    # against clock drift while the HTTP requests below execute.
    stale = build_init_data(user, now - 86_500)
    too_future = build_init_data(user, now + 120)
    # Invalid hash hex / garbage.
    garbage = "user=x&auth_date=1&hash=zzzz"
    no_hash_kw = "auth_date=1&user=%7B%22id%22%3A1%7D"

    bad_vectors = [
        tampered_field,
        tampered_hash,
        wrong_token,
        missing_hash,
        no_auth_date,
        bad_user,
        no_user,
        bad_user_id,
        stale,
        too_future,
        garbage,
        no_hash_kw,
    ]
    with TestClient(app) as client:
        for vec in bad_vectors:
            r = client.post("/api/auth/telegram", json={"init_data": vec})
            assert r.status_code == 401, (vec[:80], r.status_code, r.text)
        # Empty init_data is rejected by schema validation.
        assert client.post("/api/auth/telegram", json={"init_data": ""}).status_code == 422
        # Fresh-enough old / slightly future auth_date values are still accepted.
        ok_old = build_init_data({"id": 9103}, now - 86_300)
        r_old = client.post("/api/auth/telegram", json={"init_data": ok_old})
        assert r_old.status_code == 200, r_old.text
        ok_future = build_init_data({"id": 9104}, now + 30)
        r_future = client.post("/api/auth/telegram", json={"init_data": ok_future})
        assert r_future.status_code == 200, r_future.text
    assert invariants.check(db) == []


def test_auth_unconfigured_returns_503(tmp_path) -> None:
    db = _make_db(tmp_path)
    app = _app(db)
    app.state.settings = _settings(db, bot_token="", jwt_secret="")
    with TestClient(app) as client:
        r = client.post(
            "/api/auth/telegram",
            json={"init_data": build_init_data({"id": 1}, int(time.time()))},
        )
        assert r.status_code == 503
        assert client.post("/api/auth/renew").status_code == 503
        assert client.get("/api/me/balance").status_code == 503


def test_jwt_expiry_tamper_and_renew(tmp_path) -> None:
    db = _make_db(tmp_path)
    app = _app(db)
    with TestClient(app) as client:
        login = _login(client, 9201)
        token = login["token"]
        aid = login["account_id"]

        # Valid token works.
        r = client.get("/api/me/balance", headers=_bearer(token))
        assert r.status_code == 200 and r.json()["account_id"] == aid
        assert r.json()["balance_mu"] == 1_000_000

        # Renew renews a still-valid token.
        renewed = client.post("/api/auth/renew", headers=_bearer(token))
        assert renewed.status_code == 200
        new_token = renewed.json()["token"]
        payload = jwt.decode(new_token, JWT_SECRET, algorithms=["HS256"])
        assert payload["sub"] == str(aid)
        assert payload["exp"] - payload["iat"] == 900
        assert client.get("/api/me/balance", headers=_bearer(new_token)).status_code == 200

        # Renew requires a valid token.
        assert client.post("/api/auth/renew").status_code == 401
        assert client.post("/api/auth/renew", headers=_bearer("garbage")).status_code == 401

        # Expired token is rejected on both renew and user routes.
        expired = _expired_jwt(aid)
        assert client.post("/api/auth/renew", headers=_bearer(expired)).status_code == 401
        r_exp = client.get("/api/me/balance", headers=_bearer(expired))
        assert r_exp.status_code == 401

        # Token signed with a different secret is rejected.
        wrong = jwt.encode(
            {"sub": str(aid), "iat": int(time.time()), "exp": int(time.time()) + 900},
            "other-secret-0123456789abcdefghij",
            algorithm="HS256",
        )
        assert client.get("/api/me/balance", headers=_bearer(wrong)).status_code == 401

        # Token for a non-existent account cannot renew.
        ghost = jwt.encode(
            {"sub": "999999", "iat": int(time.time()), "exp": int(time.time()) + 900},
            JWT_SECRET,
            algorithm="HS256",
        )
        assert client.post("/api/auth/renew", headers=_bearer(ghost)).status_code == 401

        # Malformed Authorization header.
        basic = client.get(
            "/api/me/balance", headers={"Authorization": "Basic abc"}
        )
        assert basic.status_code == 401
        empty_bearer = client.get(
            "/api/me/balance", headers={"Authorization": "Bearer "}
        )
        assert empty_bearer.status_code == 401


# --------------------------------------------------------------------- route matrix


def test_every_user_route_requires_jwt_and_rejects_mismatched_account(tmp_path) -> None:
    db = _make_db(tmp_path, "matrix.db")
    app = _app(db, demo=True)
    with TestClient(app) as client:
        login_a = _login(client, 9301)
        login_b = _login(client, 9302)
        token_a, aid = login_a["token"], login_a["account_id"]
        token_b, bid = login_b["token"], login_b["account_id"]
        assert aid != bid

        market = client.post(
            "/api/admin/markets",
            json={"question": "Matrix?", "resolution_source": "s1", "fallback_source": "s2"},
            headers={"X-Admin-Key": ADMIN},
        )
        assert market.status_code == 200
        mid = market.json()["id"]

        order_resp = client.post(
            f"/api/markets/{mid}/orders",
            json={
                "account_id": aid,
                "client_order_id": "matrix-order",
                "outcome": "YES",
                "action": "BUY",
                "price_mu": 300,
                "qty": 2,
            },
            headers=_bearer(token_a),
        )
        assert order_resp.status_code == 200, order_resp.text
        oid = order_resp.json()["order"]["id"]

        endpoints = [
            (
                "POST",
                "/api/demo/deposit",
                {"account_id": aid, "amount_mu": 5000, "idempotency_key": "matrix-dep"},
                {"account_id": bid, "amount_mu": 5000, "idempotency_key": "matrix-dep-b"},
                {"account_id": aid, "amount_mu": 5000, "idempotency_key": "matrix-dep"},
            ),
            (
                "POST",
                f"/api/markets/{mid}/orders",
                {
                    "account_id": aid,
                    "client_order_id": "matrix-ord-2",
                    "outcome": "YES",
                    "action": "BUY",
                    "price_mu": 200,
                    "qty": 1,
                },
                {
                    "account_id": bid,
                    "client_order_id": "matrix-ord-b",
                    "outcome": "YES",
                    "action": "BUY",
                    "price_mu": 200,
                    "qty": 1,
                },
                {
                    "account_id": aid,
                    "client_order_id": "matrix-ord-2",
                    "outcome": "YES",
                    "action": "BUY",
                    "price_mu": 200,
                    "qty": 1,
                },
            ),
            (
                "POST",
                f"/api/markets/{mid}/orders/{oid}/cancel",
                {"account_id": aid},
                {"account_id": bid},
                {"account_id": aid},
            ),
            ("GET", "/api/me/portfolio", None, None, None),
            ("GET", "/api/me/positions", None, None, None),
            ("GET", "/api/me/balance", None, None, None),
        ]

        def call(method: str, url: str, body, headers, params=None):
            if method == "GET":
                return client.get(url, headers=headers, params=params)
            return client.post(url, json=body, headers=headers)

        expired_a = _expired_jwt(aid)
        for method, url, body, mismatched_body, ok_body in endpoints:
            # 1. Missing JWT -> 401
            r = call(method, url, body, {})
            assert r.status_code == 401, (method, url, r.status_code, r.text)
            # 2. Invalid JWT -> 401
            r = call(method, url, body, _bearer("not.a.valid.jwt"))
            assert r.status_code == 401, (method, url, r.status_code, r.text)
            # 3. Expired JWT -> 401
            r = call(method, url, body, _bearer(expired_a))
            assert r.status_code == 401, (method, url, r.status_code, r.text)

            # 4. Valid token A but account_id belongs to B -> 403
            if method == "GET":
                r = call(method, url, None, _bearer(token_a), params={"account_id": bid})
            else:
                r = call(method, url, mismatched_body, _bearer(token_a))
            assert r.status_code == 403, (method, url, r.status_code, r.text)

            # 5. Valid token A with matching account_id -> 200
            if method == "GET":
                current_tok = token_b if url == "/api/me/balance" else token_a
                query_aid = bid if current_tok == token_b else aid
                r = call(
                    method, url, None, _bearer(current_tok), params={"account_id": query_aid}
                )
                assert r.status_code == 200, (method, url, r.status_code, r.text)
                assert r.json()["account_id"] == query_aid
            else:
                r = call(method, url, ok_body, _bearer(token_a))
                assert r.status_code == 200, (method, url, r.status_code, r.text)

        # Identity on /me routes derives from the token, never from the query.
        r_b = client.get("/api/me/balance", headers=_bearer(token_b))
        assert r_b.status_code == 200 and r_b.json()["account_id"] == bid
        r_a = client.get("/api/me/portfolio", headers=_bearer(token_a))
        assert r_a.json()["account_id"] == aid
        # 600 reserved for the first order was released on cancel; 200 stays reserved.
        assert r_a.json()["balance_mu"] == 1_000_000 - 200
        assert any(o["id"] == oid for o in r_a.json()["orders"])
        r_pos = client.get("/api/me/positions", headers=_bearer(token_a))
        assert r_pos.json()["account_id"] == aid

        # Mismatched attempts wrote nothing for B.
        conn = sqlite3.connect(db)
        try:
            n_b_orders = conn.execute(
                "SELECT COUNT(*) FROM orders WHERE account_id = ?", (bid,)
            ).fetchone()[0]
            n_b_deposits = conn.execute(
                "SELECT COUNT(*) FROM demo_deposits WHERE account_id = ?", (bid,)
            ).fetchone()[0]
        finally:
            conn.close()
        assert n_b_orders == 0 and n_b_deposits == 0
    assert invariants.check(db) == []


# --------------------------------------------------------------------- gate meta-test


def _resolve_schema(schema: dict, node: dict) -> dict:
    if "$ref" in node:
        name = node["$ref"].rsplit("/", 1)[-1]
        return schema["components"]["schemas"][name]
    return node


def _all_routes(routes) -> list[APIRoute]:
    out: list[APIRoute] = []
    for route in routes:
        if isinstance(route, APIRoute):
            out.append(route)
        elif hasattr(route, "original_router"):
            out.extend(_all_routes(route.original_router.routes))
    return out


def test_route_inspection_every_account_scoped_route_has_jwt_identity_dependency(
    tmp_path,
) -> None:
    db = _make_db(tmp_path, "inspect.db")
    app = _app(db, demo=True)
    schema = app.openapi()
    routes = _all_routes(app.routes)
    checked: set[tuple[str, str]] = set()

    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                continue
            rb = operation.get("requestBody", {}).get("content", {}).get("application/json", {})
            body_schema = _resolve_schema(schema, rb.get("schema", {})) if rb else {}
            props = set(body_schema.get("properties", {}))
            is_account_scoped = "account_id" in props or path.startswith("/api/me/")
            if not is_account_scoped:
                continue
            matching = [
                r for r in routes if r.path == path and method.upper() in r.methods
            ]
            assert len(matching) == 1, (method, path, len(matching))
            route = matching[0]
            dep_calls = {d.call for d in route.dependant.dependencies}
            assert current_account_id in dep_calls, (
                f"{method.upper()} {path} lacks JWT identity dependency"
            )
            checked.add((method.upper(), path))

    assert checked == {
        ("POST", "/api/demo/deposit"),
        ("POST", "/api/markets/{market_id}/orders"),
        ("POST", "/api/markets/{market_id}/orders/{order_id}/cancel"),
        ("GET", "/api/me/portfolio"),
        ("GET", "/api/me/positions"),
        ("GET", "/api/me/balance"),
        ("GET", "/api/me/dashboard"),
        ("GET", "/api/me/history"),
        ("GET", "/api/me/ledger"),
    }


def test_public_and_admin_routes_have_no_account_scoped_body_acceptance(tmp_path) -> None:
    db = _make_db(tmp_path, "inspect2.db")
    app = _app(db, demo=True)
    schema = app.openapi()
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            rb = operation.get("requestBody", {}).get("content", {}).get("application/json", {})
            if not rb:
                continue
            body_schema = _resolve_schema(schema, rb.get("schema", {}))
            props = set(body_schema.get("properties", {}))
            if "account_id" in props:
                assert path.startswith("/api/me/") or any(
                    path == p
                    for p in (
                        "/api/demo/deposit",
                        "/api/markets/{market_id}/orders",
                        "/api/markets/{market_id}/orders/{order_id}/cancel",
                    )
                ), f"unexpected account_id body on {method.upper()} {path}"
            else:
                # Admin/auth/webhook/suggestion bodies never carry account_id;
                # the suggestion submitter comes from the JWT session.
                allowed_without_account = (
                    path.startswith("/api/admin/")
                    or path in (
                        "/api/auth/telegram",
                        "/api/demo/webhook",
                        "/api/suggestions",
                    )
                )
                assert allowed_without_account, (
                    f"unexpected body route {method.upper()} {path}"
                )
    assert app.state.settings.admin_key == ADMIN
    assert isinstance(create_account_tx(1, db_path=db).id, int)
