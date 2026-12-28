from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

from app.auth import validate_init_data

LOAD_DIR = Path(__file__).resolve().parent.parent / "load"
if str(LOAD_DIR) not in sys.path:
    sys.path.insert(0, str(LOAD_DIR))

import crash_test  # noqa: E402
import run_load  # noqa: E402


def test_run_load_init_data_helper_is_accepted_by_auth() -> None:
    init_data = run_load.sign_init_data(123456789)
    result = validate_init_data(init_data, run_load.BOT_TOKEN)
    assert result.telegram_id == 123456789


@pytest.mark.parametrize(
    ("mode", "writer_mode"),
    [
        ("FULL", "long-lived"),
        ("FULL", "per-tx"),
        ("NORMAL", "long-lived"),
    ],
)
def test_run_load_smoke(tmp_path: Path, mode: str, writer_mode: str) -> None:
    args = argparse.Namespace(
        duration=0.6,
        workers=2,
        seed=1,
        sync_mode=mode,
        writer_mode=writer_mode,
        db=str(tmp_path / f"smoke_load_{mode}_{writer_mode}.db"),
        port=0,
    )
    summary = run_load.run_load(args)
    assert summary["ok"] is True, summary
    assert summary["db"]["integrity_check"] == "ok"
    assert summary["db"]["journal_mode"] == "wal"
    assert summary["db"]["invariant_problems"] == []
    assert summary["throughput"]["total_requests"] > 0
    assert summary["config"]["sync_mode"] == mode
    assert summary["config"]["sqlite_synchronous_requested"] == mode
    assert summary["config"]["writer_mode_requested"] == writer_mode
    assert summary["config"]["writer_mode"] == writer_mode
    timing = summary["timing_window"]
    assert timing["matcher_queue_wait_ms"]["count"] > 0
    assert timing["matcher_exec_ms"]["count"] > 0
    assert timing["db_tx_exec_ms"]["count"] > 0
    assert timing["db_tx_commit_ms"]["count"] > 0
    assert timing["db_tx_close_ms"]["count"] > 0
    writer = summary["debug_metrics"]["final_matcher"]["writer"]
    if writer_mode == "long-lived":
        assert writer["connected"] == 1
        assert writer["opens"] >= 1
        assert writer["reopens"] == 0
    else:
        assert writer["connected"] == 0
        assert writer["opens"] == 0


def test_crash_test_smoke(tmp_path: Path) -> None:
    args = argparse.Namespace(
        workers=2,
        crash_after=0.4,
        seed=2,
        db=str(tmp_path / "smoke_crash.db"),
        port=0,
    )
    summary = crash_test.run_crash(args)
    assert summary["ok"] is True, summary
    assert summary["crash"]["attempts_recorded"] > 0
    recovery = summary["recovery"]
    acked = summary["crash"]["acknowledged_before_crash"]
    assert recovery["acked_checked_in_db_before_retry"] == acked
    assert recovery["acked_present_in_db_before_retry"] == acked
    assert recovery["acked_missing_in_db_before_retry"] == []
    assert recovery["acked_mismatched_in_db_before_retry"] == []
    assert recovery["retry_200"] == recovery["retried_attempts"]
    assert recovery["replay_exactly_matched_ack"] == acked
    assert summary["db"]["integrity_check"] == "ok"
    assert summary["db"]["invariant_problems"] == []
