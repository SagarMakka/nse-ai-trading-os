from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git', 'multiprocessing', 'python')

import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from scripts import daily_start, status_summary
from app.canonical_execution_store import NO_SQLITE_CONFIGURED


ROOT = Path(__file__).resolve().parents[1]


def _use_tmp_data(monkeypatch, tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(status_summary, "DATA", data)
    return data


def test_status_summary_completes_with_large_provider_history(monkeypatch, tmp_path) -> None:
    data = _use_tmp_data(monkeypatch, tmp_path)
    observations = [
        {
            "provider_name": "zerodha" if idx % 2 else "dhan_cache",
            "data_type": "LTP",
            "symbol": f"SYM{idx}",
            "timestamp": datetime(2026, 7, 8, 5, 0, tzinfo=timezone.utc).isoformat(),
            "session_date": "2026-07-08",
            "success": True,
            "fresh": True,
        }
        for idx in range(9000)
    ]
    (data / "provider_intelligence_history.json").write_text(json.dumps({"version": 1, "observations": observations}))

    started = time.monotonic()
    summary = status_summary.build_summary()

    assert time.monotonic() - started < 10
    assert summary["status_summary_bounded"] is True
    assert summary["market_data_router"]["provider_intelligence_status"]
    assert summary["market_data_router"]["provider_intelligence_summary"]["history_bounded"] is True


def test_status_summary_section_timeout_returns_section_timeout(monkeypatch) -> None:
    def slow_section():
        time.sleep(5)
        return {"status": "late"}

    result = status_summary._run_section("slow_test", slow_section, 0.05)

    assert result["section_status"] == "SECTION_TIMEOUT"
    assert result["error"] == "SECTION_TIMEOUT"


def test_status_summary_preflight_timeout_fails_soft(monkeypatch, tmp_path) -> None:
    _use_tmp_data(monkeypatch, tmp_path)

    def slow_preflight():
        time.sleep(5)
        return {"trading_mode": "PAPER"}

    monkeypatch.setattr(status_summary, "_collect_preflight_snapshot", slow_preflight)
    monkeypatch.setitem(status_summary.SECTION_TIMEOUT_OVERRIDES, "preflight", 0.05)

    summary = status_summary.build_summary()

    assert "preflight" in summary["timed_out_sections"]
    assert summary["section_statuses"]["preflight"]["status"] == "SECTION_TIMEOUT"
    assert summary["status_summary_bounded"] is True


def test_status_summary_does_not_call_live_broker_order_endpoint(monkeypatch, tmp_path) -> None:
    _use_tmp_data(monkeypatch, tmp_path)
    import app.dhan_broker as dhan_broker

    monkeypatch.setattr(
        dhan_broker,
        "place_order",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("live broker order function called")
        ),
    )

    summary = status_summary.build_summary()

    assert summary["broker_order_paths_called"] is False
    assert summary["live_broker_calls_performed"] is False


def test_provider_intelligence_fields_appear_when_available(monkeypatch, tmp_path) -> None:
    data = _use_tmp_data(monkeypatch, tmp_path)
    observation = {
        "provider_name": "zerodha",
        "data_type": "LTP",
        "symbol": "INFY",
        "timestamp": datetime(2026, 7, 8, 5, 0, tzinfo=timezone.utc).isoformat(),
        "session_date": "2026-07-08",
        "success": True,
        "fresh": True,
    }
    (data / "provider_intelligence_history.json").write_text(json.dumps({"version": 1, "observations": [observation]}))

    summary = status_summary._provider_intelligence_summary_bounded()

    assert "provider_intelligence_status" in summary
    assert "selected_ltp_provider" in summary
    assert summary["history_bounded"] is True


def test_missing_and_corrupt_data_files_fail_soft(monkeypatch, tmp_path) -> None:
    data = _use_tmp_data(monkeypatch, tmp_path)
    (data / "paper_session_state.json").write_text("{not json")

    summary = status_summary.build_summary()

    assert summary["status_summary_bounded"] is True
    assert summary["paper_session"]["status"] == "NOT_RUNNING"


def test_status_summary_reports_explicit_execution_store_contract(monkeypatch, tmp_path) -> None:
    _use_tmp_data(monkeypatch, tmp_path)

    section = status_summary._collect_execution_store_snapshot()

    assert section["contract_version"] == "canonical-execution-store-status.v1"
    assert section["state"] == NO_SQLITE_CONFIGURED
    assert section["active"] is False
    assert section["sqlite_authority"] == "NONE"


def test_daily_start_status_summary_wrapper_does_not_wait_unbounded(monkeypatch) -> None:
    monkeypatch.setattr(
        daily_start,
        "_run",
        lambda _cmd, timeout=120: {
            "returncode": 124,
            "stdout": "",
            "stderr": "timeout after 19 seconds",
            "timeout_seconds": timeout,
        },
    )

    out = daily_start.run_status_summary()

    assert out["returncode"] == 124
    assert out["final_verdict"] == "STATUS_SUMMARY_TIMEOUT"
    assert out["reason"] == "SECTION_TIMEOUT"
    assert out["status_summary_bounded"] is True


def test_status_summary_cli_outputs_bounded_runtime(production_data_hash) -> None:
    before = production_data_hash()
    proc = subprocess.run(
        ["env", "PYTHONPATH=.", sys.executable, "scripts/status_summary.py", "--compact"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30,
    )

    assert proc.returncode == 0
    out = json.loads(proc.stdout)
    assert out["status_summary_bounded"] is True
    assert out["status_summary_runtime_seconds"] < 20
    assert production_data_hash() == before


def test_no_env_or_data_staged() -> None:
    proc = subprocess.run(
        ["git", "diff", "--cached", "--name-only"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    staged = proc.stdout.splitlines()
    forbidden = [name for name in staged if name == ".env" or name.startswith("data/") or "token" in name.lower() or "secret" in name.lower()]

    assert forbidden == []
