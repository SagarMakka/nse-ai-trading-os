from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest as _pytest_containment

from app import storage


pytestmark = _pytest_containment.mark.allow_subprocess("multiprocessing")

MANDATORY_STATUS_FIELDS = {
    "runtime",
    "root",
    "mode",
    "live_flags",
    "paper_auto_approval",
    "final_verdict",
    "status_summary_bounded",
    "status_summary_collection_mode",
    "live_broker_calls_performed",
    "broker_order_paths_called",
}


def _paper_summary(monkeypatch, capsys) -> dict:
    import app.dhan_market_data as dhan
    import scripts.status_summary as summary

    monkeypatch.setattr(
        dhan.requests,
        "post",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("provider/network call attempted")
        ),
    )
    storage.write_json("mode_state.json", {"TRADING_MODE": "PAPER"})
    storage.write_json("war_room_paper_auto_approval.json", {"enabled": False})
    assert summary.main(["--compact"]) == 0
    return json.loads(capsys.readouterr().out)


def test_mode_remains_paper_after_api_executor_and_containment_activity(
    monkeypatch,
    capsys,
) -> None:
    import app.api_server as api
    import nse_test_containment as containment

    assert api._run_bounded_api_task(
        "status-ordering-proof",
        lambda: {"status": "OK"},
        timeout_seconds=0.2,
    ) == {"status": "OK"}
    api._shutdown_api_task_executor()
    with _pytest_containment.raises(
        containment.TestContainmentError,
        match="not allowlisted",
    ):
        subprocess.run(
            [sys.executable, "-c", "print('must-not-run')"],
            check=False,
        )

    payload = _paper_summary(monkeypatch, capsys)

    assert payload["mode"] == "PAPER"
    assert MANDATORY_STATUS_FIELDS.issubset(payload)
    assert payload["live_broker_calls_performed"] is False
    assert payload["broker_order_paths_called"] is False


def test_status_summary_resolves_two_sequential_state_roots_without_leak(
    monkeypatch,
    tmp_path: Path,
) -> None:
    import scripts.status_summary as summary

    monkeypatch.setattr(summary, "DATA", summary.DEFAULT_DATA)
    roots = (tmp_path / "first", tmp_path / "second")
    for index, root in enumerate(roots, start=1):
        with storage.state_root_context(root, purpose="status containment regression"):
            storage.write_json(
                "mode_state.json",
                {"TRADING_MODE": "PAPER", "root_sequence": index},
            )
            assert summary._data_root() == root.resolve()
            assert summary._read_json_value("mode_state.json", {}) == {
                "TRADING_MODE": "PAPER",
                "root_sequence": index,
            }

    assert summary.DATA == summary.DEFAULT_DATA
    assert summary._data_root() == storage.get_state_root()


def test_status_summary_error_payload_is_explicitly_incomplete(
    monkeypatch,
    capsys,
) -> None:
    import scripts.status_summary as summary

    monkeypatch.setattr(
        summary,
        "build_summary",
        lambda: (_ for _ in ()).throw(RuntimeError("deterministic-test-error")),
    )

    assert summary.main(["--compact"]) == 0
    payload = json.loads(capsys.readouterr().out)

    assert payload["final_verdict"] == "STATUS_SUMMARY_ERROR"
    assert payload["reason"] == "SECTION_ERROR"
    assert payload["error_type"] == "RuntimeError"
    assert payload["status_summary_collection_mode"] == "BOUNDED_FAIL_SOFT_ERROR"
    assert payload.get("paper_entry_allowed") is not True
    assert payload.get("can_greenlight_today") is not True
