from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_runtime_gate_policy import (
    RuntimeGatePolicyMode,
    resolve_runtime_gate_policy,
    RuntimeGatePolicyDecision,
    _extract_context_ids,
    _extract_safety,
    _check_safety_flags,
    _check_non_disabled_completeness,
)


def test_extract_context_ids_empty():
    assert _extract_context_ids(None) == {}
    ids = _extract_context_ids({})
    assert isinstance(ids, dict)
    assert ids["run_id"] == ""
    assert ids["candidate_id"] == ""


def test_extract_context_ids_full():
    ctx = {
        "run_id": "R1",
        "session_id": "S1",
        "cycle_id": "C1",
        "fact_id": "F1",
        "fact_hash": "H1",
        "final30_lock_id": "L1",
        "candidate_id": "C1",
        "symbol": "TCS",
        "strategy": "STRAT1",
        "direction": "BUY",
    }
    ids = _extract_context_ids(ctx)
    assert ids["run_id"] == "R1"
    assert ids["session_id"] == "S1"
    assert ids["cycle_id"] == "C1"
    assert ids["fact_id"] == "F1"
    assert ids["fact_hash"] == "H1"
    assert ids["final30_lock_id"] == "L1"
    assert ids["candidate_id"] == "C1"
    assert ids["symbol"] == "TCS"
    assert ids["strategy_id"] == "STRAT1"
    assert ids["direction"] == "BUY"


def test_extract_context_ids_falls_back_to_strategy():
    ctx = {"strategy_id": "S2"}
    ids = _extract_context_ids(ctx)
    assert ids["strategy_id"] == "S2"


def test_extract_context_ids_no_candidate():
    ctx = {"run_id": "R1"}
    ids = _extract_context_ids(ctx)
    assert ids["run_id"] == "R1"
    assert ids["candidate_id"] == ""


def test_extract_safety_empty():
    assert _extract_safety(None) == {}
    safety = _extract_safety({})
    assert safety.get("trading_mode") is None
    assert safety.get("LIVE_NOT_ALLOWED") is None


def test_extract_safety_does_not_invent_defaults():
    safety = _extract_safety({"trading_mode": "PAPER"})
    assert safety["trading_mode"] == "PAPER"
    assert safety["LIVE_NOT_ALLOWED"] is None
    assert safety["live_order_enabled"] is None
    assert safety["allow_live_trading"] is None
    assert safety["real_broker_order_path_called"] is None
    assert safety["credentials_printed"] is None


def test_extract_safety_non_defaults():
    safety = _extract_safety({
        "trading_mode": "PAPER",
        "LIVE_NOT_ALLOWED": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
    })
    assert safety["trading_mode"] == "PAPER"
    assert safety["live_order_enabled"] is False


def test_check_non_disabled_completeness_pass():
    dec = RuntimeGatePolicyDecision()
    candidate = {"candidate_id": "C1", "symbol": "TCS", "strategy": "S1", "direction": "BUY", "entry_price": 100, "quantity": 1, "stop_loss": 95, "target": 110}
    fact = {"run_id": "R1", "session_id": "S1", "cycle_id": "C1", "fact_id": "F1", "fact_hash": "H1", "final30_lock_id": "L1", "final30_symbols": ["TCS"]}
    ctx = {"candidate_record": candidate,
           "run_id": "R1", "session_id": "S1", "cycle_id": "C1", "fact_id": "F1", "fact_hash": "H1",
           "final30_lock_id": "L1", "final30_symbols": ["TCS"]}
    _check_non_disabled_completeness(dec, ctx, {"candidate_id": "C1"}, fact, ["TCS"])
    assert "missing_candidate" not in dec.blockers


def test_check_non_disabled_completeness_missing_verdict():
    dec = RuntimeGatePolicyDecision()
    _check_non_disabled_completeness(dec, {}, None, {}, [])
    assert "missing_verdict_envelope" in dec.blockers


def test_check_non_disabled_completeness_missing_fact():
    dec = RuntimeGatePolicyDecision()
    _check_non_disabled_completeness(dec, {}, {}, None, [])
    assert "missing_fact_packet" in dec.blockers


def test_check_non_disabled_completeness_missing_final30():
    dec = RuntimeGatePolicyDecision()
    _check_non_disabled_completeness(dec, {}, {}, {}, None)
    assert "missing_final30_symbols" in dec.blockers


def test_check_non_disabled_completeness_invalid_types():
    dec = RuntimeGatePolicyDecision()
    _check_non_disabled_completeness(dec, {}, "not-a-dict", "not-a-dict", "not-a-list")
    blockers = dec.blockers
    assert "invalid_verdict_envelope_type" in blockers or "missing_verdict_envelope" in blockers
    assert "invalid_fact_packet_type" in blockers or "missing_fact_packet" in blockers
    assert "invalid_final30_symbols_type" in blockers or "missing_final30_symbols" in blockers


def test_safety_check_blocks_on_wrong_mode():
    reasons, blockers, warnings = [], [], []
    safety = {"trading_mode": "LIVE", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False}
    result = _check_safety_flags(safety, reasons, blockers, warnings)
    assert result is False
    assert "trading_mode_not_paper" in blockers


def test_safety_check_blocks_on_live_not_allowed_false():
    reasons, blockers, warnings = [], [], []
    safety = {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": False, "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False}
    result = _check_safety_flags(safety, reasons, blockers, warnings)
    assert result is False
    assert "live_not_allowed_false" in blockers


def test_required_test_only_needs_complete_context():
    ctx = {"candidate_record": {"candidate_id": "C1"}, "final30_symbols": []}
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.REQUIRED_TEST_ONLY, context=ctx, fixture_mode=True)
    assert dec.status == "BLOCKED"
    assert any(b for b in dec.blockers if "missing" in b)


def test_context_missing_fields_is_blocked():
    from app.paperclip_fact_packet import compute_fact_hash
    fp = {"fact_id": "F1", "run_id": "R1", "session_id": "S1", "cycle_id": "C1", "final30_lock_id": "L1"}
    fp["fact_hash"] = compute_fact_hash(fp)
    ctx = {"candidate_record": {"candidate_id": "C1", "symbol": "TCS"}, "verdict_envelope": {"candidate_id": "C1", "symbol": "TCS", "strategy_id": "S1", "direction": "BUY"}, "fact_packet": fp, "final30_symbols": ["TCS"], "trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False}
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
    assert dec.status == "BLOCKED"

def test_context_missing_candidate_id_is_blocked():
    from app.paperclip_fact_packet import compute_fact_hash
    fp = {"fact_id": "F1", "run_id": "R1", "session_id": "S1", "cycle_id": "C1", "final30_lock_id": "L1"}
    fp["fact_hash"] = compute_fact_hash(fp)
    ctx = {"run_id": "R1", "session_id": "S1", "cycle_id": "C1", "fact_id": "F1", "fact_hash": fp["fact_hash"], "final30_lock_id": "L1", "verdict_envelope": {"candidate_id": "C1", "symbol": "TCS", "strategy_id": "S1", "direction": "BUY"}, "fact_packet": fp, "final30_symbols": ["TCS"], "trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False}
    dec = resolve_runtime_gate_policy(RuntimeGatePolicyMode.SHADOW_VALIDATE, context=ctx, fixture_mode=True)
    assert dec.status == "BLOCKED"
    assert "missing_candidate" in " ".join(dec.blockers)
