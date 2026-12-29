from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from app.auth import validate_init_data

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import local_proof  # noqa: E402


def test_local_proof_sign_init_data_helper_is_accepted_by_auth() -> None:
    init_data = local_proof.sign_init_data(987_654_321)
    result = validate_init_data(init_data, local_proof.BOT_TOKEN)
    assert result.telegram_id == 987_654_321


@pytest.mark.parametrize(
    "raw",
    [
        "https://example.com",
        "http://example.com:8000",
        "http://192.168.1.25:8000",
        "http://0.0.0.0:8000",
        "http://localhost.evil.test:8000",
        "http://localhost@evil.test:8000",
        "http://user@localhost:8000",
        "ftp://localhost:8000",
        "http://127.0.0.1:8000/path",
        "http://127.0.0.1:8000?x=1",
        "http://127.0.0.1:8000#fragment",
        "http://127.0.0.1:99999",
    ],
)
def test_validate_local_base_url_refuses_non_localhost(raw: str) -> None:
    with pytest.raises(ValueError, match="refusing non-localhost URL"):
        local_proof.validate_local_base_url(raw)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://127.0.0.1:8000", "http://127.0.0.1:8000"),
        ("http://localhost:4173/", "http://localhost:4173"),
        ("  HTTP://LOCALHOST:9000  ", "http://localhost:9000"),
        ("http://localhost", "http://localhost"),
    ],
)
def test_validate_local_base_url_accepts_local_http_only(raw: str, expected: str) -> None:
    # urlsplit lowercases the scheme in our normalized output; hostnames are lowercased too.
    assert local_proof.validate_local_base_url(raw) == expected


def test_local_proof_main_refuses_non_localhost_before_starting_server(capsys) -> None:
    code = local_proof.main(["--base-url", "https://example.com"])
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert "refusing non-localhost URL" in payload["error"]
