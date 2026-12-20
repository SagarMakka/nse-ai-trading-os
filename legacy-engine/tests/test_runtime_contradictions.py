from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app import storage
from app.runtime_contradictions import (
    CRITICAL,
    ENTRY_BLOCKING,
    INFO,
    OK,
    WARNING,
    RuntimeContradiction,
    RuntimeFactSet,
    collect_runtime_facts,
    detect_runtime_contradictions,
    runtime_contradiction_blockers,
    runtime_contradiction_summary,
)


def test_runtime_contradiction_str():
    c = RuntimeContradiction(
        code="TEST",
        severity=WARNING,
        message="test message",
        source_a="a",
        source_b="b",
        detail="extra",
    )
    assert str(c) == "TEST:WARNING:test message"


def test_runtime_contradiction_eq_string():
    c = RuntimeContradiction(
        code="TEST_CODE",
        severity=WARNING,
        message="msg",
        source_a="a",
        source_b="b",
    )
    assert c == "TEST_CODE"


def test_runtime_contradiction_ne_different_string():
    c = RuntimeContradiction(
        code="TEST_CODE",
        severity=WARNING,
        message="msg",
        source_a="a",
        source_b="b",
    )
    assert not (c == "OTHER_CODE")


def test_runtime_contradiction_eq_self():
    c = RuntimeContradiction(
        code="TEST_CODE",
        severity=WARNING,
        message="msg",
        source_a="a",
        source_b="b",
    )
    d = RuntimeContradiction(
        code="TEST_CODE",
        severity=CRITICAL,
        message="other",
        source_a="x",
        source_b="y",
    )
    assert c == d


def test_collect_runtime_facts_from_report():
    report: dict[str, Any] = {
        "provider_readiness_state": "PROVIDER_READY",
        "provider_trading_ready": True,
        "provider_validation_usable": True,
        "provider_fresh_ltp_count": 30,
        "provider_fresh_candle_count": 25,
        "final30": {
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "final_30_symbols": ["RELIANCE", "TCS"],
            "final_30_health": "OK",
        },
        "tmux": {
            "tmux_session_state": "RUNNING",
            "legacy_tmux_sessions": [],
            "duplicate_session_blocked": False,
        },
        "paper_session_state": "PAPER_SESSION_RUNNING",
        "live_flags": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        "paper_auto_approval_policy": "STOPPED",
        "can_place_paper_order": False,
        "open_positions_count": 3,
        "day_state": "POSITION_OPEN",
        "market_open": True,
        "market_status": "MARKET_OPEN",
        "validation_status": "PASS",
        "new_entries_blocked": False,
        "new_entries_block_reasons": [],
        "exact_blocker": None,
        "paper_transaction_blocker": None,
        "war_room_health": {"status": "PASS"},
        "preflight_trading_blockers": [],
        "fast_monitor": {
            "fast_monitor_alive": True,
            "fast_monitor_status": "OK",
            "monitor_blocking_new_entries": False,
        },
    }
    facts = collect_runtime_facts(report)
    assert facts.provider_readiness_state == "PROVIDER_READY"
    assert facts.provider_trading_ready is True
    assert facts.final30_lock_status == "LOCKED"
    assert facts.final30_count == 30
    assert facts.canonical_session_active is True
    assert facts.live_not_allowed is True
    assert facts.open_positions_count == 3
    assert facts.day_state == "POSITION_OPEN"
    assert facts.validation_status == "PASS"
    assert facts.new_entries_blocked is False
    assert facts.new_entries_block_reasons == []
    assert facts.exact_blocker is None
    assert facts.transaction_blocker is None
    assert facts.fresh_ltp_count == 30
    assert facts.fresh_candle_count == 25
    assert facts.fast_monitor_status == "OK"
    assert facts.market_status == "MARKET_OPEN"
    assert facts.final30_health == "OK"


def test_not_scanned_by_design_is_warning_when_final30_ready(monkeypatch):
    import app.self_heal as sh

    cfg = SimpleNamespace(trading_mode="PAPER", allow_live_trading=False, dhan_live_order_enabled=False)
    freshness = {
        "provider_status": "OK",
        "cooldown_active": False,
        "data_ready_for_strategy": True,
        "eligible_symbols_count": 30,
        "missing_ltp_count": 50,
        "missing_candle_count": 0,
        "total_symbols_loaded": 80,
        "required_candle_count": 3,
        "available_candle_count": 30,
        "minimum_required_for_strategy": 3,
        "candle_ready_symbols_count": 30,
        "ltp_count": 30,
        "rejection_reasons": {"NOT_SCANNED_BY_DESIGN": 50},
    }
    monkeypatch.setattr(sh, "load_config", lambda: cfg)
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: {"calendar_status": "MARKET_OPEN", "final_preflight_status": "PAPER_PREFLIGHT_READY", "issue_runner_status": "OK"})
    monkeypatch.setattr(sh, "decision_board", lambda: {"final_decision": "NO_TRADE", "blocking_rule": "META_SELECTOR_NO_TRADE", "selected_strategy": "NO_TRADE", "no_trade_reason": "NO_CURRENT_STRATEGY_CANDIDATE", "risk_status": "PASS", "compliance_status": "PASS", "capital_verdict": "PASS", "active_position": False, "stale_data_status": "FRESH"})
    monkeypatch.setattr(sh, "market_context", lambda cfg: {"freshness": freshness})
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": []})
    monkeypatch.setattr(
        sh,
        "final_30_lock_status",
        lambda: {"final_30_lock_status": "LOCKED", "final_30_health": "HEALTHY", "final_30_count": 30, "final_30_symbols": [f"SYM{i}" for i in range(30)]},
    )

    out = sh.trade_blockers()

    assert out["broad_universe_diagnostics"]["status"] == "NOT_SCANNED_BY_DESIGN"
    assert out["final30_runtime_readiness"]["trading_ready"] is True
    assert not any("NOT_SCANNED_BY_DESIGN" in item for item in out["data_blockers"])


def test_collect_runtime_facts_from_report_prefers_runtime_schema_blockers():
    report: dict[str, Any] = {
        "provider_readiness_state": "PROVIDER_READY",
        "runtime_schema_blockers": ["RUNTIME_SCHEMA_MISSING_CRITICAL_FILE:final_30_today.json"],
        "preflight_trading_blockers": [],
        "live_flags": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
        },
    }

    facts = collect_runtime_facts(report)

    assert facts.schema_blockers == ["RUNTIME_SCHEMA_MISSING_CRITICAL_FILE:final_30_today.json"]


def test_collect_runtime_facts_from_session():
    facts = collect_runtime_facts({
        "session": {
            "canonical_paper_session_active": True,
            "legacy_sessions_detected": ["tradingengine"],
            "duplicate_sessions_detected": False,
            "paper_session_status": "PAPER_SESSION_RUNNING",
        },
        "open_positions_count": 5,
    })
    assert facts.canonical_session_active is True
    assert facts.legacy_sessions_detected == ["tradingengine"]
    assert facts.duplicate_session_blocked is False
    assert facts.paper_session_status == "PAPER_SESSION_RUNNING"
    assert facts.open_positions_count == 5


def test_collect_runtime_facts_flat_session():
    facts = collect_runtime_facts({
        "canonical_paper_session_active": True,
        "paper_session_status": "PAPER_ORDER_READY",
    })
    assert facts.canonical_session_active is True
    assert facts.paper_session_status == "PAPER_ORDER_READY"


def test_detect_empty_facts():
    facts = RuntimeFactSet()
    out = detect_runtime_contradictions(facts)
    assert out == []


def test_detect_provider_ready_without_final30():
    facts = RuntimeFactSet(
        provider_trading_ready=True,
        provider_readiness_state="PROVIDER_READY",
        final30_lock_status="MISSING",
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_PROVIDER_READY_WITHOUT_FINAL30_LOCK" in codes


def test_final30_partial_warning_replaces_locked_without_provider_contradiction():
    facts = RuntimeFactSet(
        provider_trading_ready=True,
        provider_readiness_state="CORE_DATA_READY",
        final30_lock_status="LOCKED",
        final30_count=30,
        final30_trade_data_status="FINAL30_NOT_TRADE_READY",
        trade_data_ready_count=0,
        missing_candle_count=29,
        stale_candle_count=1,
        exact_blocker="NO_DATA_READY_CANDIDATES",
    )

    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]

    assert "FINAL30_LOCKED_BUT_TRADE_DATA_PARTIAL" in codes
    assert "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER" not in codes


def test_detect_provider_ready_with_partial_final30_ok():
    facts = RuntimeFactSet(
        provider_trading_ready=True,
        provider_readiness_state="PROVIDER_READY",
        final30_lock_status="PARTIAL_FINAL_LOCK",
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_PROVIDER_READY_WITHOUT_FINAL30_LOCK" not in codes


def test_provider_ready_with_intentional_final30_block_is_not_contradiction():
    facts = RuntimeFactSet(
        provider_trading_ready=True,
        provider_readiness_state="CORE_DATA_READY",
        final30_lock_status="BLOCK_NEW_ORDERS",
        final30_count=30,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_PROVIDER_READY_WITHOUT_FINAL30_LOCK" not in codes


def test_detect_final30_locked_without_provider():
    facts = RuntimeFactSet(
        final30_lock_status="LOCKED",
        final30_count=30,
        provider_readiness_state="PROVIDER_NOT_READY",
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_FINAL30_LOCKED_WITHOUT_PROVIDER" in codes


def test_detect_final30_locked_with_empty_symbols():
    facts = RuntimeFactSet(
        final30_lock_status="LOCKED",
        final30_count=-1,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_FINAL30_LOCKED_WITH_EMPTY_SYMBOLS" in codes


def test_detect_final30_locked_with_zero_count():
    facts = RuntimeFactSet(
        final30_lock_status="LOCKED",
        final30_count=0,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_FINAL30_LOCKED_WITH_ZERO_COUNT" in codes


def test_detect_final30_locked_with_zero_count_not_triggered_when_count_positive():
    facts = RuntimeFactSet(
        final30_lock_status="LOCKED",
        final30_count=5,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_FINAL30_LOCKED_WITH_ZERO_COUNT" not in codes


def test_runtime_contradiction_blockers_includes_final30_locked_with_zero_count():
    c = RuntimeContradiction(
        code="CONTRADICTION_FINAL30_LOCKED_WITH_ZERO_COUNT",
        severity=CRITICAL,
        message="Final30 is locked but symbol count is zero",
        source_a="final30_lock_status=LOCKED",
        source_b="final30_count=0",
    )
    blockers = runtime_contradiction_blockers([c])
    assert "RUNTIME_CONTRADICTION:CONTRADICTION_FINAL30_LOCKED_WITH_ZERO_COUNT" in blockers


def test_detect_session_active_without_tmux():
    facts = RuntimeFactSet(
        paper_session_status="PAPER_ORDER_READY",
        canonical_session_active=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_SESSION_ACTIVE_WITHOUT_TMUX" in codes


def test_detect_session_active_with_tmux_ok():
    facts = RuntimeFactSet(
        paper_session_status="PAPER_SESSION_RUNNING",
        canonical_session_active=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_SESSION_ACTIVE_WITHOUT_TMUX" not in codes


def test_detect_legacy_session_with_canonical():
    facts = RuntimeFactSet(
        legacy_sessions_detected=["tradingengine"],
        duplicate_session_blocked=False,
        canonical_session_active=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_LEGACY_SESSION_WITH_CANONICAL" in codes


def test_detect_legacy_session_duplicate_blocked_no_contradiction():
    facts = RuntimeFactSet(
        legacy_sessions_detected=["tradingengine"],
        duplicate_session_blocked=True,
        canonical_session_active=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_LEGACY_SESSION_WITH_CANONICAL" not in codes


def test_detect_positions_open_with_zero_count():
    facts = RuntimeFactSet(
        open_positions_count=0,
        day_state="POSITION_OPEN",
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_POSITIONS_OPEN_WITH_ZERO_COUNT" in codes


def test_detect_positions_open_with_nonzero_count_ok():
    facts = RuntimeFactSet(
        open_positions_count=3,
        day_state="POSITION_OPEN",
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_POSITIONS_OPEN_WITH_ZERO_COUNT" not in codes


def test_detect_auto_approval_running_without_session():
    facts = RuntimeFactSet(
        can_place_paper_order=True,
        canonical_session_active=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION" in codes


def test_suspended_closed_session_auto_approval_no_running_without_session_contradiction():
    facts = RuntimeFactSet(
        can_place_paper_order=True,
        auto_approval_policy="SUSPENDED_CLOSED_SESSION",
        canonical_session_active=False,
        open_positions_count=0,
        day_state="SESSION_CLOSED_CLEAN",
        new_entries_blocked=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION" not in codes


def test_session_closed_clean_no_open_positions_no_auto_approval_contradiction():
    facts = RuntimeFactSet(
        can_place_paper_order=True,
        canonical_session_active=False,
        open_positions_count=0,
        day_state="SESSION_CLOSED_CLEAN",
        new_entries_blocked=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION" not in codes


def test_eod_force_squareoff_suspended_auto_approval_no_contradiction():
    facts = RuntimeFactSet(
        can_place_paper_order=True,
        auto_approval_policy="SUSPENDED_CLOSED_SESSION",
        canonical_session_active=False,
        open_positions_count=0,
        day_state="EOD_FORCE_SQUAREOFF",
        new_entries_blocked=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION" not in codes


def test_eod_no_new_entries_suppresses_auto_approval_without_session_contradiction():
    facts = RuntimeFactSet(
        can_place_paper_order=True,
        canonical_session_active=False,
        day_state="EOD_NO_NEW_ENTRIES",
        new_entries_blocked=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION" not in codes


def test_collect_runtime_facts_market_closed_running_raw_auto_approval_is_suspended(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    today = "2026-06-23"
    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        paper_auto_approval=True,
    )
    storage.write_json("positions.json", [])
    storage.write_json("paper_session_state.json", {"status": "PAPER_SESSION_NO_VALID_SETUP"})
    storage.write_json("war_room_paper_auto_approval.json", {"enabled": True, "status": "RUNNING", "date": today})
    monkeypatch.setattr("app.paper_auto_approval_state._today_ist", lambda: today)
    monkeypatch.setattr("app.provider_readiness.provider_snapshot", lambda _cfg: {"provider_readiness_state": "PROVIDER_FAILED", "tradable": False, "blocker": "MARKET_CLOSED"})
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment="NSE_EQ": {"market_open": False, "calendar_status": "POST_MARKET", "market_session_status": "POST_MARKET"})
    monkeypatch.setattr("app.final30_guard.final30_snapshot", lambda: {})
    monkeypatch.setattr("app.adaptive_universe.adaptive_status", lambda _cfg: {})
    monkeypatch.setattr("app.position_monitor.fast_monitor_health", lambda: {"fast_monitor_status": "NO_OPEN_POSITIONS", "monitor_blocking_new_entries": False})
    monkeypatch.setattr("app.state_guard.live_safety_flags", lambda _cfg: {"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False})
    monkeypatch.setattr("app.runtime_guard.legacy_tmux_session_names", lambda: [])
    monkeypatch.setattr("app.paper_session_control.canonical_paper_session_active", lambda: False)
    monkeypatch.setattr("app.runtime_schema.runtime_schema_blockers", lambda: [])
    monkeypatch.setattr("app.paper_broker.paper_transaction_status", lambda: {"blocker": None})

    facts = collect_runtime_facts(cfg=cfg)
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]

    assert facts.auto_approval_policy == "SUSPENDED_CLOSED_SESSION"
    assert facts.can_place_paper_order is False
    assert "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION" not in codes


def test_collect_runtime_facts_scopes_provider_to_locked_final30(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        paper_auto_approval=False,
    )
    captured = {}

    def fake_provider_snapshot(_cfg, symbols=None):
        captured["symbols"] = symbols
        return {"provider_readiness_state": "CORE_DATA_READY", "tradable": True, "blocker": None}

    monkeypatch.setattr("app.provider_readiness.provider_snapshot", fake_provider_snapshot)
    monkeypatch.setattr("app.exchange_calendar.calendar_status", lambda _segment="NSE_EQ": {"market_open": True})
    monkeypatch.setattr(
        "app.final30_guard.final30_snapshot",
        lambda: {
            "final_30_lock_status": "LOCKED",
            "final_30_count": 2,
            "final_30_symbols": ["INFY", "TCS"],
        },
    )
    monkeypatch.setattr(
        "app.final30_hydration.final30_trade_data_preflight",
        lambda symbols, _cfg: {
            "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
            "trade_data_ready_count": 2,
            "missing_candle_count": 0,
            "stale_candle_count": 0,
            "exact_blocker": None,
        },
    )
    monkeypatch.setattr("app.adaptive_universe.adaptive_status", lambda _cfg: {})
    monkeypatch.setattr("app.position_monitor.fast_monitor_health", lambda: {"fast_monitor_status": "NO_OPEN_POSITIONS", "monitor_blocking_new_entries": False})
    monkeypatch.setattr("app.state_guard.live_safety_flags", lambda _cfg: {"LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False, "credentials_printed": False})
    monkeypatch.setattr("app.runtime_guard.legacy_tmux_session_names", lambda: [])
    monkeypatch.setattr("app.paper_session_control.canonical_paper_session_active", lambda: True)
    monkeypatch.setattr("app.runtime_schema.runtime_schema_blockers", lambda: [])
    monkeypatch.setattr("app.paper_broker.paper_transaction_status", lambda: {"blocker": None})
    storage.write_json("positions.json", [])
    storage.write_json("paper_session_state.json", {"status": "PAPER_SESSION_NO_VALID_SETUP"})

    facts = collect_runtime_facts(cfg=cfg)

    assert captured["symbols"] == ["INFY", "TCS"]
    assert facts.provider_readiness_state == "CORE_DATA_READY"


def test_detect_auto_approval_with_session_ok():
    facts = RuntimeFactSet(
        can_place_paper_order=True,
        canonical_session_active=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_AUTO_APPROVAL_RUNNING_WITHOUT_SESSION" not in codes


def test_detect_auto_approval_safe_with_live_flags():
    facts = RuntimeFactSet(
        auto_approval_policy="RUNNING_DATE_SCOPED",
        live_not_allowed=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_AUTO_APPROVAL_SAFE_WITH_LIVE_FLAGS" in codes


def test_detect_auto_approval_stopped_ok():
    facts = RuntimeFactSet(
        auto_approval_policy="STOPPED",
        live_not_allowed=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_AUTO_APPROVAL_SAFE_WITH_LIVE_FLAGS" not in codes


def test_detect_schema_blockers_with_tmux_active():
    facts = RuntimeFactSet(
        schema_blockers=["RUNTIME_SCHEMA_MISSING_CRITICAL_FILE:final_30_today.json"],
        canonical_session_active=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_SCHEMA_BLOCKERS_WITH_TMUX_ACTIVE" in codes


def test_detect_schema_blockers_without_tmux_ok():
    facts = RuntimeFactSet(
        schema_blockers=["RUNTIME_SCHEMA_MISSING_CRITICAL_FILE:final_30_today.json"],
        canonical_session_active=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_SCHEMA_BLOCKERS_WITH_TMUX_ACTIVE" not in codes


def test_blockers_filters_only_entry_blocking_and_critical():
    contradictions = [
        RuntimeContradiction("C1", WARNING, "w", "a", "b"),
        RuntimeContradiction("C2", ENTRY_BLOCKING, "eb", "a", "b"),
        RuntimeContradiction("C3", CRITICAL, "c", "a", "b"),
        RuntimeContradiction("C4", INFO, "i", "a", "b"),
    ]
    blockers = runtime_contradiction_blockers(contradictions)
    assert "RUNTIME_CONTRADICTION:C2" in blockers
    assert "RUNTIME_CONTRADICTION:C3" in blockers
    assert "RUNTIME_CONTRADICTION:C1" not in blockers
    assert "RUNTIME_CONTRADICTION:C4" not in blockers


def test_blockers_empty_for_warning_only():
    contradictions = [
        RuntimeContradiction("C1", WARNING, "w", "a", "b"),
    ]
    assert runtime_contradiction_blockers(contradictions) == []


def test_summary_structure():
    contradictions = [
        RuntimeContradiction("C1", WARNING, "w1", "a", "b"),
        RuntimeContradiction("C2", ENTRY_BLOCKING, "eb1", "a", "b"),
    ]
    summary = runtime_contradiction_summary(contradictions)
    assert summary["total"] == 2
    assert summary["by_severity"] == {WARNING: 1, ENTRY_BLOCKING: 1}
    assert len(summary["contradictions"]) == 2
    assert "RUNTIME_CONTRADICTION:C2" in summary["blocking"]


def test_summary_empty():
    summary = runtime_contradiction_summary([])
    assert summary["total"] == 0
    assert summary["by_severity"] == {}
    assert summary["contradictions"] == []
    assert summary["blocking"] == []


def test_collect_runtime_facts_no_report(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [])
    storage.write_json("paper_session_state.json", {"status": "STOPPED"})
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("final_30_today.json", {"date": today, "status": "FINAL30_LOCKED", "final_30_lock_status": "LOCKED"})

    facts = collect_runtime_facts()
    assert facts.open_positions_count == 0


def test_collect_runtime_facts_no_report_reads_current_schema_and_transaction_blockers(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("orders.json", [{"order_id": "ORPHAN", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [])
    (tmp_path / "paper_transaction_journal.json").unlink(missing_ok=True)
    (tmp_path / "final_30_today.json").write_text("{{bad")

    facts = collect_runtime_facts()

    assert any("RUNTIME_SCHEMA" in blocker for blocker in (facts.schema_blockers or []))
    assert facts.transaction_blocker is not None


def test_multiple_contradictions_together():
    facts = RuntimeFactSet(
        provider_trading_ready=True,
        provider_readiness_state="PROVIDER_READY",
        final30_lock_status="MISSING",
        final30_count=0,
        paper_session_status="PAPER_ORDER_READY",
        canonical_session_active=True,
        legacy_sessions_detected=["tradingengine"],
        duplicate_session_blocked=False,
        open_positions_count=0,
        day_state="POSITION_OPEN",
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_PROVIDER_READY_WITHOUT_FINAL30_LOCK" in codes
    assert "CONTRADICTION_LEGACY_SESSION_WITH_CANONICAL" in codes
    assert "CONTRADICTION_POSITIONS_OPEN_WITH_ZERO_COUNT" in codes


def test_detect_validation_pass_with_entry_blockers():
    facts = RuntimeFactSet(
        validation_status="PASS",
        schema_blockers=["RUNTIME_SCHEMA_MISSING_CRITICAL_FILE:final_30_today.json"],
        live_not_allowed=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_VALIDATION_PASS_WITH_ENTRY_BLOCKERS" in codes


def test_detect_validation_pass_no_entry_blockers_ok():
    facts = RuntimeFactSet(
        validation_status="PASS",
        schema_blockers=[],
        live_not_allowed=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_VALIDATION_PASS_WITH_ENTRY_BLOCKERS" not in codes


def test_detect_schema_blocker_but_entries_allowed():
    facts = RuntimeFactSet(
        schema_blockers=["RUNTIME_SCHEMA_MISSING_CRITICAL_FILE:final_30_today.json"],
        new_entries_blocked=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_SCHEMA_BLOCKER_BUT_ENTRIES_ALLOWED" in codes


def test_detect_schema_blocker_entries_blocked_ok():
    facts = RuntimeFactSet(
        schema_blockers=["RUNTIME_SCHEMA_MISSING_CRITICAL_FILE:final_30_today.json"],
        new_entries_blocked=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_SCHEMA_BLOCKER_BUT_ENTRIES_ALLOWED" not in codes


def test_detect_transaction_blocker_but_entries_allowed():
    facts = RuntimeFactSet(
        transaction_blocker="PAPER_TRANSACTION_PENDING",
        new_entries_blocked=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_TRANSACTION_BLOCKER_BUT_ENTRIES_ALLOWED" in codes


def test_detect_transaction_blocker_entries_blocked_ok():
    facts = RuntimeFactSet(
        transaction_blocker="PAPER_TRANSACTION_PENDING",
        new_entries_blocked=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_TRANSACTION_BLOCKER_BUT_ENTRIES_ALLOWED" not in codes


def test_detect_final30_ok_but_no_validated_lock():
    facts = RuntimeFactSet(
        final30_health="OK",
        exact_blocker="NO_VALIDATED_LOCK",
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_FINAL30_OK_BUT_NO_VALIDATED_LOCK" in codes


def test_detect_final30_healthy_but_no_validated_lock():
    facts = RuntimeFactSet(
        final30_health="HEALTHY",
        exact_blocker="NO_VALIDATED_LOCK",
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_FINAL30_OK_BUT_NO_VALIDATED_LOCK" in codes


def test_detect_final30_ok_with_valid_lock_ok():
    facts = RuntimeFactSet(
        final30_health="OK",
        exact_blocker="FINAL30_LOCKED",
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_FINAL30_OK_BUT_NO_VALIDATED_LOCK" not in codes


def test_detect_provider_ready_but_validation_unusable():
    facts = RuntimeFactSet(
        provider_trading_ready=True,
        provider_validation_usable=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_PROVIDER_READY_BUT_VALIDATION_UNUSABLE" in codes


def test_detect_provider_ready_validation_usable_ok():
    facts = RuntimeFactSet(
        provider_trading_ready=True,
        provider_validation_usable=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_PROVIDER_READY_BUT_VALIDATION_UNUSABLE" not in codes


def test_detect_provider_ready_with_zero_fresh_data():
    facts = RuntimeFactSet(
        provider_trading_ready=True,
        fresh_ltp_count=0,
        fresh_candle_count=0,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_PROVIDER_READY_WITH_ZERO_FRESH_DATA" in codes


def test_detect_provider_ready_with_fresh_data_ok():
    facts = RuntimeFactSet(
        provider_trading_ready=True,
        fresh_ltp_count=30,
        fresh_candle_count=25,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_PROVIDER_READY_WITH_ZERO_FRESH_DATA" not in codes


def test_detect_outside_session_but_entries_allowed():
    facts = RuntimeFactSet(
        market_open=False,
        new_entries_blocked=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_OUTSIDE_SESSION_BUT_ENTRIES_ALLOWED" in codes


def test_detect_outside_session_entries_blocked_ok():
    facts = RuntimeFactSet(
        market_open=False,
        new_entries_blocked=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_OUTSIDE_SESSION_BUT_ENTRIES_ALLOWED" not in codes


def test_detect_validation_pass_with_blocked_entries():
    facts = RuntimeFactSet(
        validation_status="PASS",
        new_entries_blocked=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_VALIDATION_PASS_WITH_BLOCKED_ENTRIES" in codes


def test_detect_validation_pass_entries_allowed_ok():
    facts = RuntimeFactSet(
        validation_status="PASS",
        new_entries_blocked=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_VALIDATION_PASS_WITH_BLOCKED_ENTRIES" not in codes


def test_detect_exact_blocker_null_but_blocked():
    facts = RuntimeFactSet(
        new_entries_blocked=True,
        exact_blocker=None,
        new_entries_block_reasons=None,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_EXACT_BLOCKER_NULL_BUT_BLOCKED" in codes


def test_detect_exact_blocker_null_but_blocked_with_reasons_ok():
    facts = RuntimeFactSet(
        new_entries_blocked=True,
        exact_blocker=None,
        new_entries_block_reasons=["PROVIDER_NOT_READY"],
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_EXACT_BLOCKER_NULL_BUT_BLOCKED" not in codes


def test_detect_exact_blocker_present_but_not_blocked():
    facts = RuntimeFactSet(
        exact_blocker="NO_VALIDATED_LOCK",
        new_entries_blocked=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_EXACT_BLOCKER_PRESENT_BUT_NOT_BLOCKED" in codes


def test_detect_exact_blocker_present_entries_blocked_ok():
    facts = RuntimeFactSet(
        exact_blocker="NO_VALIDATED_LOCK",
        new_entries_blocked=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_EXACT_BLOCKER_PRESENT_BUT_NOT_BLOCKED" not in codes


def test_detect_fast_monitor_no_open_but_open_positions():
    facts = RuntimeFactSet(
        fast_monitor_status="NO_OPEN_POSITIONS",
        open_positions_count=3,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_FAST_MONITOR_NO_OPEN_BUT_OPEN_POSITIONS" in codes


def test_detect_fast_monitor_no_open_zero_positions_ok():
    facts = RuntimeFactSet(
        fast_monitor_status="NO_OPEN_POSITIONS",
        open_positions_count=0,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_FAST_MONITOR_NO_OPEN_BUT_OPEN_POSITIONS" not in codes


def test_detect_no_open_positions_but_positions_json_open():
    facts = RuntimeFactSet(
        open_positions_count=0,
        actual_open_positions_count=2,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_NO_OPEN_POSITIONS_BUT_POSITIONS_JSON_OPEN" in codes


def test_detect_no_open_positions_consistent_ok():
    facts = RuntimeFactSet(
        open_positions_count=0,
        actual_open_positions_count=0,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_NO_OPEN_POSITIONS_BUT_POSITIONS_JSON_OPEN" not in codes


def test_detect_stale_open_positions_but_entries_allowed():
    facts = RuntimeFactSet(
        stale_open_positions_count=2,
        new_entries_blocked=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_STALE_OPEN_POSITIONS_BUT_ENTRIES_ALLOWED" in codes


def test_detect_stale_open_positions_entries_blocked_ok():
    facts = RuntimeFactSet(
        stale_open_positions_count=2,
        new_entries_blocked=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_STALE_OPEN_POSITIONS_BUT_ENTRIES_ALLOWED" not in codes


def test_detect_live_flags_unsafe_but_paper_ready():
    facts = RuntimeFactSet(
        live_not_allowed=False,
        live_order_enabled=False,
        allow_live_trading=False,
        new_entries_blocked=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_LIVE_FLAGS_UNSAFE_BUT_PAPER_READY" in codes


def test_detect_live_flags_unsafe_entries_blocked_ok():
    facts = RuntimeFactSet(
        live_not_allowed=False,
        live_order_enabled=False,
        allow_live_trading=False,
        new_entries_blocked=True,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_LIVE_FLAGS_UNSAFE_BUT_PAPER_READY" not in codes


def test_detect_live_flags_safe_ok():
    facts = RuntimeFactSet(
        live_not_allowed=True,
        live_order_enabled=False,
        allow_live_trading=False,
        new_entries_blocked=False,
    )
    out = detect_runtime_contradictions(facts)
    codes = [c.code for c in out]
    assert "CONTRADICTION_LIVE_FLAGS_UNSAFE_BUT_PAPER_READY" not in codes


def test_clean_report_no_contradictions():
    facts = RuntimeFactSet(
        provider_readiness_state="PROVIDER_READY",
        provider_trading_ready=True,
        provider_validation_usable=True,
        final30_lock_status="LOCKED",
        final30_count=30,
        final30_health="OK",
        canonical_session_active=True,
        legacy_sessions_detected=[],
        duplicate_session_blocked=False,
        paper_session_status="PAPER_SESSION_RUNNING",
        live_not_allowed=True,
        live_order_enabled=False,
        allow_live_trading=False,
        auto_approval_policy="STOPPED",
        can_place_paper_order=False,
        open_positions_count=3,
        day_state="MONITORING",
        schema_blockers=[],
        fast_monitor_status="OK",
        new_entries_blocked=False,
        validation_status="PASS",
        fresh_ltp_count=30,
        fresh_candle_count=25,
        stale_open_positions_count=0,
        market_open=True,
        market_status="MARKET_OPEN",
    )
    out = detect_runtime_contradictions(facts)
    assert out == []
