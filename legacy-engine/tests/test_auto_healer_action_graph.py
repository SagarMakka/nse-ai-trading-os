from __future__ import annotations

from typing import Any

from app.runtime_truth_graph import (
    BLOCKED_PROVIDER_FAILED,
    BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT,
    BLOCKED_FAST_MONITOR_STALE,
    BLOCKED_RUNTIME_CONTRADICTION,
    CLOSED_SESSION_NO_NEW_ENTRIES,
    GREEN_READY_PAPER_ENTRY_ALLOWED,
    UNKNOWN_NEEDS_OPERATOR_REVIEW,
    YELLOW_NO_VALID_SETUP,
    PaperSafetyFacts,
    ProviderFacts,
    Final30Facts,
    PaperSessionFacts,
    StrategyAgentFacts,
    RiskPaperEntryFacts,
    PositionMonitorFacts,
    EodFacts,
    RuntimeContradictionFacts,
    RuntimeTruthGraph,
    _compute_verdict,
)
from app.auto_healer_action_graph import (
    ActionVerdict,
    ActionType,
    check_safety,
    choose_action,
    calculate_action_recommendation,
)


def _make_graph(
    safety: dict[str, Any] | None = None,
    provider: dict[str, Any] | None = None,
    final30: dict[str, Any] | None = None,
    session: dict[str, Any] | None = None,
    strategy: dict[str, Any] | None = None,
    risk: dict[str, Any] | None = None,
    monitor: dict[str, Any] | None = None,
    eod: dict[str, Any] | None = None,
    contradictions: dict[str, Any] | None = None,
    verdict: str | None = None,
) -> RuntimeTruthGraph:
    s = PaperSafetyFacts(**(safety or {}))
    p = ProviderFacts(**(provider or {}))
    f = Final30Facts(**(final30 or {}))
    ses = PaperSessionFacts(**(session or {}))
    st = StrategyAgentFacts(**(strategy or {}))
    r = RiskPaperEntryFacts(**(risk or {}))
    m = PositionMonitorFacts(**(monitor or {}))
    e = EodFacts(**(eod or {}))
    c = RuntimeContradictionFacts(**(contradictions or {}))
    graph = RuntimeTruthGraph(
        safety=s, provider=p, final30=f, session=ses,
        strategy=st, risk=r, monitor=m, eod=e, contradictions=c,
    )
    if verdict:
        graph.verdict = verdict
        graph.verdict_reason = "test"
    else:
        v, reason = _compute_verdict(graph)
        graph.verdict = v
        graph.verdict_reason = reason
    return graph


# ===================================================================
# Test 1: Provider failed maps to provider action
# ===================================================================

def test_provider_failed_maps_to_provider_action():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "PROVIDER_FAILED"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    assert graph.verdict == BLOCKED_PROVIDER_FAILED
    action = choose_action(graph)
    assert action == ActionType.HEAL_PROVIDER_WARMUP.value


def test_provider_auth_failed_maps_to_auth_action():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "PROVIDER_AUTH_FAILED"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    assert graph.verdict == BLOCKED_PROVIDER_FAILED
    action = choose_action(graph)
    assert action == ActionType.HEAL_PROVIDER_AUTH.value


# ===================================================================
# Test 2: Final30 trade-data insufficient maps to hydration/replacement
# ===================================================================

def test_final30_trade_data_insufficient_maps_to_hydration():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "blocker": "NO_DATA_READY_CANDIDATES",
            "trade_data_status": "FINAL30_NOT_TRADE_READY",
            "trade_data_ready_count": 0,
            "missing_candle_count": 29,
            "stale_candle_count": 1,
            "min_trade_ready_final30": 20,
        },
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True},
    )
    assert graph.verdict == BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT
    action = choose_action(graph)
    assert action in (
        ActionType.HEAL_FINAL30_HYDRATION.value,
        ActionType.HEAL_FINAL30_REPLACEMENT.value,
        ActionType.HEAL_FINAL30_TRADE_DATA_PARTIAL.value,
    )


def test_final30_ltp_gap_maps_to_final30_action_even_when_provider_failed():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "PROVIDER_FAILED"},
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "blocker": "NO_DATA_READY_CANDIDATES",
            "trade_data_status": "FINAL30_NOT_TRADE_READY",
            "trade_data_ready_count": 0,
            "missing_candle_count": 0,
            "stale_candle_count": 0,
            "min_trade_ready_final30": 20,
        },
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": False},
    )

    assert graph.verdict == BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT
    assert choose_action(graph) == ActionType.HEAL_FINAL30_TRADE_DATA_PARTIAL.value


# ===================================================================
# Test 3: Duplicate session with open_positions=0 → safe cleanup candidate
# ===================================================================

def test_duplicate_session_zero_positions_safe_cleanup():
    graph = _make_graph(
        safety={"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        risk={"paper_entry_allowed": False, "safety_blockers": ["DUPLICATE_PAPER_SESSION_BLOCKED"]},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        contradictions={
            "blocking_contradictions": [
                "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION:ENTRY_BLOCKING:test"
            ],
        },
    )
    action = choose_action(graph)
    safety = check_safety(action, graph)
    assert action == ActionType.HEAL_DUPLICATE_SESSION.value
    assert safety["safe_to_run"] is True
    assert "DUPLICATE_SESSION_WITH_OPEN_POSITIONS" not in safety["blockers"]


# ===================================================================
# Test 4: Duplicate session with open_positions>0 → NOT safe to auto-kill
# ===================================================================

def test_duplicate_session_with_open_positions_not_safe():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        risk={"paper_entry_allowed": False, "safety_blockers": ["DUPLICATE_PAPER_SESSION_BLOCKED"]},
        monitor={"open_positions_count": 3, "monitor_blocking_new_entries": False},
        contradictions={
            "blocking_contradictions": [
                "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION:ENTRY_BLOCKING:test"
            ],
        },
    )
    action = choose_action(graph)
    safety = check_safety(action, graph)
    assert action == ActionType.HEAL_DUPLICATE_SESSION.value
    assert safety["safe_to_run"] is False
    assert "DUPLICATE_SESSION_WITH_OPEN_POSITIONS" in safety["blockers"]


# ===================================================================
# Test 5: Fast monitor stale with open positions → monitor action
# ===================================================================

def test_fast_monitor_stale_with_open_positions():
    graph = _make_graph(
        safety={"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        final30={"lock_status": "LOCKED", "count": 30, "health": "OK"},
        monitor={
            "open_positions_count": 2,
            "monitor_blocking_new_entries": True,
            "monitor_block_reason": "FAST_MONITOR_STALE",
        },
        risk={"paper_entry_allowed": True},
    )
    assert graph.verdict == BLOCKED_FAST_MONITOR_STALE
    action = choose_action(graph)
    assert action == ActionType.HEAL_FAST_MONITOR_STALE.value
    safety = check_safety(action, graph)
    assert safety["safe_to_run"] is True


# ===================================================================
# Test 6: Closed session maps to closed-session action
# ===================================================================

def test_closed_session_maps_to_closed_session_action():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        eod={"session_closed_clean": True},
    )
    assert graph.verdict == CLOSED_SESSION_NO_NEW_ENTRIES
    action = choose_action(graph)
    assert action == ActionType.HEAL_CLOSED_SESSION_STATE.value


# ===================================================================
# Test 7: No valid setup maps to no action required
# ===================================================================

def test_no_valid_setup_maps_to_no_action():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "PROVIDER_NOT_READY"},
        final30={"lock_status": "NOT_LOCKED"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": False, "safety_blockers": ["PROVIDER_NOT_READY"]},
    )
    assert graph.verdict == YELLOW_NO_VALID_SETUP
    action = choose_action(graph)
    assert action == ActionType.NO_ACTION_REQUIRED.value


# ===================================================================
# Test 8: Dry-run never mutates state
# ===================================================================

def test_dry_run_never_mutates_state():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "blocker": "NO_DATA_READY_CANDIDATES",
            "trade_data_status": "FINAL30_NOT_TRADE_READY",
            "trade_data_ready_count": 0,
            "missing_candle_count": 29,
            "stale_candle_count": 1,
            "min_trade_ready_final30": 20,
        },
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True},
    )
    report = calculate_action_recommendation(truth_graph=graph, dry_run=True)
    assert report.dry_run is True
    assert report.state_changed is False


# ===================================================================
# Test 9: Unsafe live flags prevent action
# ===================================================================

def test_unsafe_live_flags_prevent_action():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": False, "live_order_enabled": True, "allow_live_trading": False},
        provider={"provider_readiness_state": "PROVIDER_FAILED"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    safety = check_safety(ActionType.HEAL_PROVIDER_WARMUP.value, graph)
    assert safety["safe_to_run"] is False
    assert "LIVE_NOT_ALLOWED_FALSE" in safety["blockers"] or "LIVE_ORDER_ENABLED" in safety["blockers"]


def test_credentials_printed_prevent_action():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "credentials_printed": True},
        provider={"provider_readiness_state": "PROVIDER_FAILED"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    safety = check_safety(ActionType.HEAL_PROVIDER_WARMUP.value, graph)
    assert safety["safe_to_run"] is False
    assert "CREDENTIALS_PRINTED" in safety["blockers"]


# ===================================================================
# Test 10: Action graph returns proper verdicts (not NOT_RUN)
# ===================================================================

def test_action_verdict_not_not_run_for_available_action():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "PROVIDER_FAILED"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    report = calculate_action_recommendation(truth_graph=graph, dry_run=True)
    assert report.action_verdict != "NOT_RUN"
    assert report.action_verdict in (
        ActionVerdict.DRY_RUN_ONLY.value,
        ActionVerdict.NOT_SAFE_TO_RUN.value,
        ActionVerdict.NO_ACTION_AVAILABLE.value,
    )


# ===================================================================
# Test 11: Action report contains exact verdict and next safe action
# ===================================================================

def test_action_report_contains_required_fields():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        final30={"lock_status": "LOCKED"},
        risk={"paper_entry_allowed": True},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    report = calculate_action_recommendation(truth_graph=graph, dry_run=True)
    d = report.to_dict()
    assert "action_name" in d
    assert "action_verdict" in d
    assert "started_at" in d
    assert "completed_at" in d
    assert "dry_run" in d
    assert "safe_to_run" in d
    assert "preconditions" in d
    assert "blockers" in d
    assert "actions_attempted" in d
    assert "actions_succeeded" in d
    assert "actions_failed" in d
    assert "state_changed" in d
    assert "next_safe_action" in d
    assert "operator_message" in d


# ===================================================================
# Test 12: No full NSE scan in action graph decisions
# ===================================================================

def test_action_graph_does_not_scan_nse():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "PROVIDER_FAILED"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    action = choose_action(graph)
    assert action in (
        ActionType.HEAL_PROVIDER_WARMUP.value,
        ActionType.HEAL_PROVIDER_AUTH.value,
    )
    safety = check_safety(action, graph)
    scan_blockers = [b for b in safety["blockers"] if "FULL_SCAN" in b or "NSE" in b]
    assert not scan_blockers


# ===================================================================
# Test 13: No broker/risk/live files changed (safety preconditions)
# ===================================================================

def test_safety_preconditions_check_live_flags():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False},
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        final30={"lock_status": "LOCKED", "count": 30},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True},
    )
    safety = check_safety(ActionType.NO_ACTION_REQUIRED.value, graph)
    assert "trading_mode" in safety["preconditions"]
    assert "LIVE_NOT_ALLOWED" in safety["preconditions"]
    assert "live_order_enabled" in safety["preconditions"]
    assert "allow_live_trading" in safety["preconditions"]
    assert "real_broker_order_path_called" in safety["preconditions"]
    assert "credentials_printed" in safety["preconditions"]


# ===================================================================
# Test 14: Existing auto-healer tests still pass (basic sanity)
# ===================================================================

def test_green_ready_no_action_required():
    graph = _make_graph(
        safety={
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        provider={"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY"},
        final30={"lock_status": "LOCKED", "count": 30, "health": "OK"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True, "safety_blockers": []},
        eod={"session_closed_clean": False},
    )
    assert graph.verdict == GREEN_READY_PAPER_ENTRY_ALLOWED
    action = choose_action(graph)
    assert action == ActionType.NO_ACTION_REQUIRED.value
    report = calculate_action_recommendation(truth_graph=graph, dry_run=True)
    assert report.action_verdict == ActionVerdict.NOT_APPLICABLE.value


# ===================================================================
# Test 15: Runtime Truth Graph integration used, not duplicated local truth
# ===================================================================

def test_action_graph_uses_runtime_truth_graph():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "PROVIDER_NOT_READY"},
        final30={"lock_status": "NOT_LOCKED"},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )
    assert graph.verdict == YELLOW_NO_VALID_SETUP
    assert graph.verdict_reason != ""
    action = choose_action(graph)
    assert action is not None


# ===================================================================
# Additional: check closed session report behavior
# ===================================================================

def test_closed_session_action_report():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        eod={"session_closed_clean": True},
    )
    report = calculate_action_recommendation(truth_graph=graph, dry_run=True)
    assert report.action_name == ActionType.HEAL_CLOSED_SESSION_STATE.value
    assert report.dry_run is True


def test_fast_monitor_not_stale_no_open_positions():
    graph = _make_graph(
        safety={"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        provider={"provider_readiness_state": "CORE_DATA_READY"},
        final30={"lock_status": "LOCKED", "count": 30},
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
        risk={"paper_entry_allowed": True},
    )
    safety = check_safety(ActionType.HEAL_FAST_MONITOR_STALE.value, graph)
    assert safety["safe_to_run"] is False
    assert "NO_OPEN_POSITIONS_MONITOR_NOT_NEEDED" in safety["blockers"]


def test_unity_check_unknown_verdict_no_action_available():
    default_graph = RuntimeTruthGraph(
        safety=PaperSafetyFacts(LIVE_NOT_ALLOWED=True),
    )
    default_graph.verdict = UNKNOWN_NEEDS_OPERATOR_REVIEW
    action = choose_action(default_graph)
    assert action == ActionType.NO_ACTION_AVAILABLE.value


def test_calculate_uses_supplied_telemetry_for_action_selection():
    telemetry = {
        "provider": {"provider_readiness_state": "PROVIDER_FAILED"},
        "final30": {"final_30_lock_status": "LOCKED", "final_30_count": 30},
        "session": {"canonical_paper_session_active": True, "duplicate_sessions_detected": False},
        "fast_monitor": {"monitor_blocking_new_entries": False},
        "open_positions_count": 0,
        "safety": {
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    }

    report = calculate_action_recommendation(telemetry=telemetry, dry_run=True)

    assert report.action_name == ActionType.HEAL_PROVIDER_WARMUP.value
    assert report.action_verdict == ActionVerdict.DRY_RUN_ONLY.value


def test_auto_healer_executes_final30_ltp_repair_for_locked_ltp_gap(monkeypatch):
    class Result:
        def as_dict(self):
            return {
                "name": "HEAL_FINAL30_TRADE_DATA_PARTIAL",
                "status": "SUCCESS",
                "action": "FINAL30_BOUNDED_LTP_REFRESH",
                "reason": "FINAL30_TRADE_DATA_READY",
                "details": {"full_scan_used": False},
            }

    calls = []

    def fake_run_playbook(name, telemetry, no_heal=False):
        calls.append((name, no_heal))
        return Result()

    monkeypatch.setattr("app.auto_healer_action_graph.run_playbook", fake_run_playbook)
    graph = _make_graph(
        safety={
            "trading_mode": "PAPER",
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        provider={
            "provider_status": "NO_DATA",
            "provider_readiness_state": "PROVIDER_FAILED",
            "ltp_count": 0,
            "ltp_missing_count": 30,
            "candle_count": 30,
            "candle_missing_count": 0,
            "candle_stale_count": 0,
        },
        final30={
            "lock_status": "LOCKED",
            "count": 30,
            "trade_data_status": "FINAL30_NOT_TRADE_READY",
            "trade_data_ready_count": 0,
            "min_trade_ready_final30": 20,
            "missing_candle_count": 0,
            "stale_candle_count": 0,
            "blocker": "NO_DATA_READY_CANDIDATES",
        },
        monitor={"open_positions_count": 0, "monitor_blocking_new_entries": False},
    )

    report = calculate_action_recommendation(truth_graph=graph, dry_run=False)

    assert graph.verdict == BLOCKED_FINAL30_TRADE_DATA_INSUFFICIENT
    assert calls == [("HEAL_FINAL30_TRADE_DATA_PARTIAL", False)]
    assert report.action_name == "HEAL_FINAL30_TRADE_DATA_PARTIAL"
    assert report.action_verdict == ActionVerdict.SUCCESS.value
    assert report.playbook_result["action"] == "FINAL30_BOUNDED_LTP_REFRESH"
