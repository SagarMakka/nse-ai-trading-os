from __future__ import annotations

from datetime import datetime, timedelta, timezone
from threading import Barrier, Thread
from zoneinfo import ZoneInfo
import pytest

from app import storage


def _tmp_state(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def _permit(digest: str, **overrides):
    value = {
        "permit_id": "PERMIT-1",
        "authorization": "OPERATOR_AUTHORIZATION: RUN_SUPERVISED_PAPER_SESSION_1",
        "operator_confirmation": "OPERATOR_CONFIRMATION: PRESENT_AND_MONITORING",
        "emergency_stop_ready": "OPERATOR_EMERGENCY_STOP_READY: YES",
        "session_date_ist": datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat(),
        "expected_runtime_source_digest": digest,
        "controller_id": "controller-1",
        "hard_deadline_utc": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    }
    value.update(overrides)
    return value


def test_burn_in_permit_is_one_use_and_digest_bound(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.burn_in_controller as burn

    monkeypatch.setattr(burn, "runtime_source_digest", lambda: "digest-a")

    accepted = burn.validate_burn_in_start_permit(_permit("digest-a"))
    replay = burn.validate_burn_in_start_permit(_permit("digest-a"))
    mismatch = burn.validate_burn_in_start_permit(_permit("digest-b", permit_id="PERMIT-2"))

    assert accepted["ok"] is True
    assert accepted["permit"]["runtime_source_digest"] == "digest-a"
    assert replay["ok"] is False
    assert "BURN_IN_PERMIT_ALREADY_CONSUMED" in replay["blockers"]
    assert mismatch["ok"] is False
    assert "BURN_IN_RUNTIME_DIGEST_MISMATCH" in mismatch["blockers"]


def test_burn_in_permit_requires_operator_lines_and_deadline(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.burn_in_controller as burn

    monkeypatch.setattr(burn, "runtime_source_digest", lambda: "digest-a")
    expired = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()

    out = burn.validate_burn_in_start_permit(
        _permit(
            "digest-a",
            permit_id="PERMIT-3",
            operator_confirmation="",
            emergency_stop_ready="",
            hard_deadline_utc=expired,
        )
    )

    assert out["ok"] is False
    assert "BURN_IN_OPERATOR_CONFIRMATION_MISSING" in out["blockers"]
    assert "BURN_IN_EMERGENCY_STOP_NOT_CONFIRMED" in out["blockers"]
    assert "BURN_IN_HARD_DEADLINE_EXPIRED" in out["blockers"]


def test_lifecycle_start_rejects_invalid_burn_in_permit_before_launch(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.burn_in_controller as burn
    import app.runtime_lifecycle_coordinator as coord

    monkeypatch.setattr(burn, "runtime_source_digest", lambda: "digest-a")
    monkeypatch.setattr(
        coord,
        "_start_tmux",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("tmux must not start")),
    )

    out = coord.start_paper_session(
        reason="BURN_IN_TEST",
        burn_in_permit=_permit("wrong-digest", permit_id="PERMIT-4"),
    )

    assert out["status"] == "PAPER_SESSION_NOT_STARTED_BURN_IN_PERMIT_REJECTED"
    assert out["launched"] is False
    assert out["burn_in_permit"]["ok"] is False


@pytest.mark.parametrize("reason", [
    "WARMING_UP", "OWNER_DEAD", "HEARTBEAT_STALE", "GENERATION_CHANGED", "FOREIGN_OWNER",
])
def test_lifecycle_final_plane_gate_blocks_before_permit_consumption(monkeypatch, tmp_path, reason):
    _tmp_state(monkeypatch, tmp_path)
    import app.burn_in_controller as burn
    import app.runtime_lifecycle_coordinator as coord

    monkeypatch.setattr(burn, "runtime_source_digest", lambda: "digest-a")
    monkeypatch.setattr(coord, "_active_or_blocking_processes", lambda: {"blocked": False})
    monkeypatch.setattr(coord, "_market_data_plane_permit_gate", lambda: {
        "ok": False, "blockers": [reason], "status": {"market_data_plane_state": reason}
    })
    monkeypatch.setattr(coord, "_start_tmux", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("must not launch")))

    out = coord.start_paper_session(reason="TOCTOU", burn_in_permit=_permit("digest-a", permit_id=f"{reason}-permit"))

    assert out["status"] == "PAPER_SESSION_NOT_STARTED_MARKET_DATA_PLANE_GATE_BLOCKED"
    assert out["launched"] is False
    assert not (tmp_path / "burn_in_permit_ledger.json").exists()


def test_lifecycle_final_plane_gate_allows_healthy_plane_to_reach_permit(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.burn_in_controller as burn
    import app.runtime_lifecycle_coordinator as coord

    monkeypatch.setattr(burn, "runtime_source_digest", lambda: "digest-a")
    monkeypatch.setattr(coord, "_active_or_blocking_processes", lambda: {"blocked": False})
    monkeypatch.setattr(coord, "_market_data_plane_permit_gate", lambda: {"ok": True, "blockers": [], "status": {}})
    monkeypatch.setattr(coord, "_start_tmux", lambda *_a, **_k: __import__("subprocess").CompletedProcess(["tmux"], 1, "", "test"))
    out = coord.start_paper_session(reason="TOCTOU_OK", burn_in_permit=_permit("digest-a", permit_id="healthy-permit"))
    assert out["status"] == "PAPER_SESSION_START_FAILED" or out["status"] == "PAPER_SESSION_START_UNBOUND"
    assert out["burn_in_permit"]["ok"] is True


def test_burn_in_permit_rejects_wrong_ist_session_date(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.burn_in_controller as burn

    now = datetime.now(timezone.utc)
    monkeypatch.setattr(burn, "runtime_source_digest", lambda: "digest-a")
    wrong_date = (now.astimezone(ZoneInfo("Asia/Kolkata")).date() - timedelta(days=1)).isoformat()

    out = burn.validate_burn_in_start_permit(
        _permit("digest-a", session_date_ist=wrong_date),
        consume=False,
        now=now,
    )

    assert out["ok"] is False
    assert "BURN_IN_SESSION_DATE_MISMATCH" in out["blockers"]
    assert not (tmp_path / "burn_in_permit_ledger.json").exists()


def test_corrupt_burn_in_permit_ledger_fails_closed_without_repair(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.burn_in_controller as burn

    monkeypatch.setattr(burn, "runtime_source_digest", lambda: "digest-a")
    ledger = tmp_path / "burn_in_permit_ledger.json"
    ledger.write_text("{corrupt", encoding="utf-8")

    out = burn.validate_burn_in_start_permit(_permit("digest-a"))

    assert out["ok"] is False
    assert "BURN_IN_PERMIT_LEDGER_UNAVAILABLE" in out["blockers"]
    assert ledger.read_text(encoding="utf-8") == "{corrupt"


def test_concurrent_consumption_accepts_exactly_one_permit(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.burn_in_controller as burn

    monkeypatch.setattr(burn, "runtime_source_digest", lambda: "digest-a")
    barrier = Barrier(3)
    results: list[dict] = []

    def consume() -> None:
        barrier.wait()
        results.append(burn.validate_burn_in_start_permit(_permit("digest-a")))

    threads = [Thread(target=consume), Thread(target=consume)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join(timeout=5)

    assert all(not thread.is_alive() for thread in threads)
    assert sum(result["ok"] is True for result in results) == 1
    assert sum("BURN_IN_PERMIT_ALREADY_CONSUMED" in result.get("blockers", []) for result in results) == 1
    assert len(storage.read_json("burn_in_permit_ledger.json", [])) == 1


def test_read_only_permit_validation_creates_no_ledger_or_consume_lock(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    import app.burn_in_controller as burn

    monkeypatch.setattr(burn, "runtime_source_digest", lambda: "digest-a")
    before = {
        path.relative_to(tmp_path).as_posix()
        for path in tmp_path.rglob("*")
    }

    out = burn.validate_burn_in_start_permit(_permit("digest-a"), consume=False)
    after = {
        path.relative_to(tmp_path).as_posix()
        for path in tmp_path.rglob("*")
    }

    assert out["ok"] is True
    assert after == before
    assert not (tmp_path / "burn_in_permit_ledger.json").exists()
    assert not (tmp_path / ".locks" / "burn-in-permit-consume.lock").exists()
