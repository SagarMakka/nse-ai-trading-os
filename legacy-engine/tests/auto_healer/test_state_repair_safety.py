from __future__ import annotations

from app.auto_healer_v2.io import read_state, write_state
from app.auto_healer_v2.recovery_policy import RecoveryPolicy
from app.auto_healer_v2.severity import HealingMode
from app.auto_healer_v2.state_repair import HealCleanEodState, HealStateFileCorrupt


def test_state_repair_denied_under_observe_only(context_factory):
    decision = RecoveryPolicy().is_allowed("HEAL_STATE_FILE_CORRUPT", context_factory(), HealingMode.OBSERVE_ONLY)

    assert decision.allowed is False
    assert "observe-only" in decision.reason


def test_state_repair_denied_under_block_and_escalate(context_factory):
    decision = RecoveryPolicy().is_allowed("HEAL_STATE_FILE_CORRUPT", context_factory(), HealingMode.BLOCK_AND_ESCALATE)

    assert decision.allowed is False
    assert "state repair writes denied" in decision.reason


def test_state_repair_denied_with_open_positions(context_factory, tmp_path):
    positions = tmp_path / "positions.json"
    write_state(positions, [{"symbol": "INFY", "status": "OPEN"}])
    ctx = context_factory(state_files={"positions": positions})

    decision = RecoveryPolicy().is_allowed("HEAL_STATE_FILE_CORRUPT", ctx, HealingMode.SAFE_AUTONOMOUS)

    assert decision.allowed is False
    assert "open positions" in decision.reason


def test_state_repair_allowed_with_no_open_positions_and_safe_flags(context_factory, tmp_path):
    positions = tmp_path / "positions.json"
    write_state(positions, [])
    ctx = context_factory(state_files={"positions": positions})

    decision = RecoveryPolicy().is_allowed("HEAL_STATE_FILE_CORRUPT", ctx, HealingMode.SAFE_AUTONOMOUS)

    assert decision.allowed is True


def test_corrupt_non_critical_file_can_be_repaired_with_backup(context_factory, tmp_path):
    bad = tmp_path / "scanner_state.json"
    bad.write_text("{bad")
    ctx = context_factory(state_files={"scanner": bad})

    out = HealStateFileCorrupt(5).execute(ctx)

    assert out.status == "SUCCESS"
    assert out.verification_result and out.verification_result.passed is True


def test_corrupt_critical_positions_blocks_when_open_positions_unknown(context_factory, tmp_path):
    positions = tmp_path / "positions.json"
    positions.write_text("{bad")
    ctx = context_factory(state_files={"positions": positions})

    out = HealStateFileCorrupt(5).execute(ctx)

    assert out.status == "FAILURE"
    assert "operator action" in out.message


def test_eod_cleanup_does_not_remove_active_position_state(context_factory, tmp_path):
    positions = tmp_path / "positions.json"
    risk = tmp_path / "risk_state.json"
    eod = tmp_path / "eod_state.json"
    write_state(positions, [{"symbol": "INFY", "status": "OPEN"}])
    write_state(risk, {"sl_breach_detected": True, "blocked_new_entries_due_to_sl_breach": True})
    write_state(eod, {"eod_reconciled_ok": True, "open_positions_count": 0, "pending_exits_count": 0, "stale_positions_count": 0, "duplicate_risk_count": 0, "risk_pass": True})
    ctx = context_factory(state_files={"positions": positions, "risk": risk, "eod": eod})

    out = HealCleanEodState(5).execute(ctx)

    assert out.status == "FAILURE"
    assert read_state(positions, [])[0]["status"] == "OPEN"
    assert read_state(risk, {})["sl_breach_detected"] is True
