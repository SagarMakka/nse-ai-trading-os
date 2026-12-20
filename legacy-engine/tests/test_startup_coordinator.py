from __future__ import annotations

from types import SimpleNamespace

from app.startup_coordinator import (
    RepairAction,
    StartupEvidence,
    StartupState,
    ZERODHA_DESKTOP_AUTH_BLOCKER,
    decide_startup_state,
    execute_repair_action,
    revalidate_after_repair,
)


def _symbols(n: int = 30) -> list[str]:
    return [f"SYM{i:02d}" for i in range(1, n + 1)]


def _base_evidence(**overrides) -> StartupEvidence:
    data = dict(
        trading_date="2026-07-03",
        market_phase="MARKET_OPEN",
        market_open=True,
        trading_mode="PAPER",
        live_not_allowed=True,
        live_order_enabled=False,
        allow_live_trading=False,
        real_broker_order_path_called=False,
        credentials_printed=False,
        provider_status="OK",
        provider_readiness_state="CORE_DATA_READY",
        fresh_ltp_count=30,
        missing_ltp_count=0,
        stale_ltp_count=0,
        fresh_candle_count=30,
        missing_candle_count=0,
        stale_candle_count=0,
        final30_lock_status="LOCKED",
        final30_freshness_class="CURRENT",
        final30_can_greenlight_today=True,
        final30_source_mode="CURRENT_SNAPSHOT",
        final30_current_vs_historical="CURRENT_TRADING_DAY_TRUTH",
        final30_count=30,
        final30_symbols=_symbols(),
        verified_snapshot_status="FINAL30_TRADE_DATA_READY",
        trade_data_ready_count=22,
        threshold=20,
        trade_data_status="FINAL30_TRADE_DATA_READY",
        paper_session_state="STOPPED",
        paper_session_freshness_class="CURRENT",
        paper_session_source_mode="CURRENT_SNAPSHOT",
        paper_session_process_active_now=False,
        paper_auto_approval_state="STOPPED",
        monitor_state="NO_OPEN_POSITIONS",
        open_positions=0,
    )
    data.update(overrides)
    return StartupEvidence(**data)


def test_20260703_locked_final30_ltp_stale_selects_specific_ltp_repair():
    evidence = _base_evidence(
        fresh_ltp_count=0,
        missing_ltp_count=30,
        stale_ltp_count=30,
        fresh_candle_count=30,
        verified_snapshot_status="FINAL30_NOT_TRADE_READY",
        verified_snapshot_blocker="DHAN_LTP_STALE_OR_MISSING",
        trade_data_ready_count=0,
        trade_data_status="FINAL30_NOT_TRADE_READY",
        trade_data_blocker="NO_DATA_READY_CANDIDATES",
        auto_healer_previous_result="PARTIAL",
        playbooks_attempted_today=0,
    )

    decision = decide_startup_state(evidence)

    assert decision.state == StartupState.FINAL30_TRADE_DATA_REPAIR_REQUIRED
    assert decision.primary_blocker in {"NO_DATA_READY_CANDIDATES", "DHAN_LTP_STALE_OR_MISSING"}
    assert decision.repair_action == RepairAction.RUN_FINAL30_LTP_REFRESH
    assert decision.next_action == "RUN_FINAL30_LTP_REFRESH"
    assert decision.next_action != "RUN_PROVIDER_WARMUP"
    assert decision.can_start_session is False
    assert decision.paper_runtime_allowed is False


def test_final30_ltp_repair_invokes_bounded_locked_universe(monkeypatch):
    evidence = _base_evidence(
        fresh_ltp_count=0,
        missing_ltp_count=30,
        stale_ltp_count=30,
        trade_data_ready_count=0,
        verified_snapshot_status="FINAL30_NOT_TRADE_READY",
        verified_snapshot_blocker="DHAN_LTP_STALE_OR_MISSING",
    )
    calls: dict[str, object] = {}

    monkeypatch.setattr(
        "app.startup_coordinator._load_config_for_repair",
        lambda: SimpleNamespace(dhan_exchange_segment="NSE_EQ"),
    )

    def fake_ltp(symbols, cfg):
        calls["symbols"] = list(symbols)
        return {"provider_status": "OK", "returned_symbols_count": len(symbols)}

    monkeypatch.setattr("app.market_data_router.router_bounded_ltp_refresh", fake_ltp)
    monkeypatch.setattr(
        "app.final30_hydration.final30_trade_data_preflight",
        lambda symbols, cfg: {
            "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
            "trade_data_ready_count": 22,
            "min_trade_ready_final30": 20,
        },
    )

    from app.verified_final30_snapshot import VerifiedFinal30Snapshot

    monkeypatch.setattr(
        "app.verified_final30_snapshot.build_verified_final30_snapshot",
        lambda: VerifiedFinal30Snapshot(
            snapshot_status="FINAL30_TRADE_DATA_READY",
            final30_lock_status="LOCKED",
            final30_count=30,
            trade_data_ready_count=22,
            min_trade_ready_final30=20,
        ),
    )

    out = execute_repair_action(RepairAction.RUN_FINAL30_LTP_REFRESH, evidence)

    assert calls["symbols"] == evidence.final30_symbols
    assert out["full_scan_used"] is False
    assert out["bounded_scope"] == "FINAL30_LOCKED_OR_ACTIVE_UNIVERSE"
    assert out["status"] == "FINAL30_LTP_REFRESH_OK"
    assert out["external_blocker"] is None


def test_successful_ltp_refresh_transitions_to_session_start_allowed():
    repaired = _base_evidence(
        fresh_ltp_count=30,
        missing_ltp_count=0,
        stale_ltp_count=0,
        fresh_candle_count=30,
        trade_data_ready_count=22,
        verified_snapshot_status="FINAL30_TRADE_DATA_READY",
        trade_data_status="FINAL30_TRADE_DATA_READY",
        paper_session_state="STOPPED",
    )

    decision = decide_startup_state(repaired)

    assert decision.state in {
        StartupState.PAPER_SESSION_START_ALLOWED,
        StartupState.READY_FOR_PAPER_RUNTIME,
    }
    assert decision.can_start_session is True
    assert decision.paper_entry_allowed is False
    assert decision.paper_runtime_allowed is False
    assert decision.primary_blocker == "SESSION_NOT_RUNNING"
    assert decision.repair_action == RepairAction.START_PAPER_SESSION


def test_partial_provider_allows_running_paper_session_at_final30_threshold_with_warning():
    decision = decide_startup_state(
        _base_evidence(
            provider_readiness_state="PROVIDER_PARTIAL_READY",
            paper_session_state="RUNNING",
            paper_session_process_active_now=True,
            last_cycle_final_decision="NO_TRADE",
        )
    )

    assert decision.state == StartupState.SYSTEM_READY_NO_VALID_SETUP
    assert decision.paper_entry_allowed is True
    assert decision.paper_runtime_allowed is True
    assert "PROVIDER_PARTIAL_READY_FINAL30_THRESHOLD_SATISFIED" in decision.warnings


def test_partial_provider_remains_blocked_below_final30_threshold():
    decision = decide_startup_state(
        _base_evidence(
            provider_readiness_state="PROVIDER_PARTIAL_READY",
            final30_can_greenlight_today=False,
            trade_data_ready_count=19,
            trade_data_status="FINAL30_DATA_PARTIAL",
            trade_data_blocker="FINAL30_TRADE_DATA_INSUFFICIENT",
        )
    )

    assert decision.state == StartupState.FINAL30_TRADE_DATA_REPAIR_REQUIRED
    assert decision.paper_entry_allowed is False


def test_partial_provider_transport_failure_is_external_blocker():
    decision = decide_startup_state(
        _base_evidence(
            provider_readiness_state="PROVIDER_PARTIAL_READY",
            provider_error_summary="TRANSPORT_CONNECTION_DOWN",
        )
    )

    assert decision.state == StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER
    assert decision.primary_blocker == "TRUE_EXTERNAL_PROVIDER_BLOCKER"


def test_failed_ltp_endpoint_becomes_true_external_dhan_ltp_blocker(monkeypatch):
    evidence = _base_evidence(
        fresh_ltp_count=0,
        missing_ltp_count=30,
        stale_ltp_count=30,
        trade_data_ready_count=0,
        verified_snapshot_status="FINAL30_NOT_TRADE_READY",
        verified_snapshot_blocker="DHAN_LTP_STALE_OR_MISSING",
    )

    monkeypatch.setattr(
        "app.startup_coordinator._load_config_for_repair",
        lambda: SimpleNamespace(dhan_exchange_segment="NSE_EQ"),
    )
    monkeypatch.setattr(
        "app.market_data_router.router_bounded_ltp_refresh",
        lambda symbols, cfg: {
            "provider_status": "PROVIDER_ERROR",
            "provider_failure_reason": "sanitized endpoint failure",
            "returned_symbols_count": 0,
        },
    )
    monkeypatch.setattr(
        "app.final30_hydration.final30_trade_data_preflight",
        lambda symbols, cfg: {
            "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
            "trade_data_ready_count": 0,
            "min_trade_ready_final30": 20,
            "exact_blocker": "NO_DATA_READY_CANDIDATES",
        },
    )

    from app.verified_final30_snapshot import VerifiedFinal30Snapshot

    monkeypatch.setattr(
        "app.verified_final30_snapshot.build_verified_final30_snapshot",
        lambda: VerifiedFinal30Snapshot(
            snapshot_status="FINAL30_NOT_TRADE_READY",
            final30_lock_status="LOCKED",
            final30_count=30,
            trade_data_ready_count=0,
            min_trade_ready_final30=20,
            blocker="DHAN_LTP_STALE_OR_MISSING",
        ),
    )

    repair = execute_repair_action(RepairAction.RUN_FINAL30_LTP_REFRESH, evidence)
    decision = revalidate_after_repair(repair_result=repair, previous_evidence=evidence)

    assert repair["external_blocker"] == "TRUE_EXTERNAL_DHAN_LTP_BLOCKER"
    assert decision.state == StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER
    assert decision.primary_blocker == "TRUE_EXTERNAL_DHAN_LTP_BLOCKER"
    assert decision.repair_action == RepairAction.REPORT_EXTERNAL_PROVIDER_BLOCKER
    assert decision.can_start_session is False


def test_ltp_fresh_candles_missing_selects_candle_hydration():
    evidence = _base_evidence(
        fresh_ltp_count=30,
        fresh_candle_count=0,
        missing_candle_count=30,
        trade_data_ready_count=0,
        verified_snapshot_status="FINAL30_NOT_TRADE_READY",
        verified_snapshot_blocker="DHAN_LTP_OK_CANDLE_MISSING",
    )

    decision = decide_startup_state(evidence)

    assert decision.state == StartupState.FINAL30_TRADE_DATA_REPAIR_REQUIRED
    assert decision.primary_blocker == "DHAN_LTP_OK_CANDLE_MISSING"
    assert decision.repair_action == RepairAction.RUN_FINAL30_CANDLE_HYDRATION


def test_premarket_not_open_is_armed_terminal_when_supervisor_running():
    evidence = _base_evidence(
        market_open=False,
        market_phase="PRE_MARKET",
        final30_lock_status="MISSING",
        final30_count=0,
        market_open_supervisor_active=True,
    )

    decision = decide_startup_state(evidence)

    assert decision.state == StartupState.PREMARKET_ARMED
    assert decision.allowed is True
    assert decision.repair_action == RepairAction.WAIT_FOR_MARKET_OPEN


def test_open_position_blocks_new_entries_but_allows_runtime_monitoring():
    evidence = _base_evidence(open_positions=1, monitor_state="FAST_MONITOR_READY")

    decision = decide_startup_state(evidence)

    assert decision.state == StartupState.POSITION_OPEN_MONITORED
    assert decision.paper_entry_allowed is False
    assert decision.paper_runtime_allowed is True
    assert decision.repair_action == RepairAction.BLOCK_NEW_ENTRIES_POSITION_OPEN


def test_startup_does_not_block_on_old_zerodha_low_score_when_current_ready():
    evidence = _base_evidence(
        zerodha_require_backup_ready=True,
        provider_intelligence_summary={
            "provider_intelligence_status": "PROVIDER_INTELLIGENCE_RECOVERED",
            "provider_degraded_reason": None,
            "recommended_operator_action": "HISTORICAL_SCORE_LOW_BUT_CURRENT_READY",
            "current_active_incidents": [],
            "active_external_blockers": [],
            "external_blockers": [],
            "operational_availability": "RECOVERED",
            "low_score_is_historical_only": True,
            "usable_as_backup_now": True,
            "usable_for_router_now": True,
        },
    )

    decision = decide_startup_state(evidence)

    assert decision.state in {
        StartupState.PAPER_SESSION_START_ALLOWED,
        StartupState.READY_FOR_PAPER_RUNTIME,
    }
    assert decision.can_start_session is True
    assert decision.primary_blocker == "SESSION_NOT_RUNNING"


def test_trade_ready_active_session_allows_runtime_entry():
    evidence = _base_evidence(
        paper_session_state="PAPER_SESSION_RUNNING",
        paper_session_process_active_now=True,
        paper_session_freshness_class="CURRENT",
    )

    decision = decide_startup_state(evidence)

    assert decision.state == StartupState.PAPER_SESSION_RUNNING
    assert decision.paper_entry_allowed is True
    assert decision.paper_runtime_allowed is True
    assert decision.primary_blocker is None


def test_startup_blocks_when_required_zerodha_auth_is_currently_expired():
    evidence = _base_evidence(
        zerodha_require_backup_ready=True,
        provider_intelligence_summary={
            "provider_intelligence_status": "PROVIDER_INTELLIGENCE_DEGRADED",
            "provider_degraded_reason": "zerodha:PROVIDER_AUTH_ERROR",
            "recommended_operator_action": "RUN_NSE_ZERODHA_AUTH",
            "current_active_incidents": ["zerodha:PROVIDER_AUTH_ERROR"],
            "active_external_blockers": ["zerodha:PROVIDER_AUTH_ERROR"],
            "external_blockers": ["zerodha:PROVIDER_AUTH_ERROR"],
            "operational_availability": "BLOCKED",
        },
    )

    decision = decide_startup_state(evidence)

    assert decision.state == StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER
    assert decision.primary_blocker == ZERODHA_DESKTOP_AUTH_BLOCKER
    assert ZERODHA_DESKTOP_AUTH_BLOCKER in decision.blockers
    assert decision.can_start_session is False


# ----------------------------------------------------------------------
# R21.4 — canonical partial-provider / Final30 threshold authority
# ----------------------------------------------------------------------

def test_r21_4_partial_provider_direct_final30_authority_ignores_shadow_greenlight():
    decision = decide_startup_state(
        _base_evidence(
            provider_readiness_state="PROVIDER_PARTIAL_READY",
            paper_session_state="RUNNING",
            paper_session_process_active_now=True,
            final30_lock_status="LOCKED",
            final30_freshness_class="CURRENT",
            final30_count=30,
            final30_can_greenlight_today=False,
            trade_data_status="FINAL30_TRADE_DATA_READY",
            trade_data_ready_count=23,
            threshold=20,
            trade_data_blocker=None,
            last_cycle_final_decision="NO_TRADE",
        )
    )

    assert decision.state == StartupState.SYSTEM_READY_NO_VALID_SETUP
    assert decision.paper_entry_allowed is True
    assert decision.paper_runtime_allowed is True
    assert decision.primary_blocker != "PROVIDER_PARTIAL_READY"
    assert decision.repair_action != RepairAction.RUN_PROVIDER_WARMUP
    assert "PROVIDER_PARTIAL_READY_FINAL30_THRESHOLD_SATISFIED" in decision.warnings


def test_r21_4_partial_provider_never_greenlights_non_exact_final30():
    decision = decide_startup_state(
        _base_evidence(
            provider_readiness_state="PROVIDER_PARTIAL_READY",
            paper_session_state="RUNNING",
            paper_session_process_active_now=True,
            final30_lock_status="LOCKED",
            final30_freshness_class="CURRENT",
            final30_count=29,
            final30_can_greenlight_today=True,
            trade_data_status="FINAL30_TRADE_DATA_READY",
            trade_data_ready_count=23,
            threshold=20,
            trade_data_blocker=None,
            last_cycle_final_decision="NO_TRADE",
        )
    )

    assert decision.paper_entry_allowed is False
    assert "PROVIDER_PARTIAL_READY_FINAL30_THRESHOLD_SATISFIED" not in decision.warnings


def test_r21_4_partial_provider_preserves_explicit_final30_blocker():
    decision = decide_startup_state(
        _base_evidence(
            provider_readiness_state="PROVIDER_PARTIAL_READY",
            paper_session_state="RUNNING",
            paper_session_process_active_now=True,
            final30_lock_status="LOCKED",
            final30_freshness_class="CURRENT",
            final30_count=30,
            final30_can_greenlight_today=True,
            trade_data_status="FINAL30_TRADE_DATA_READY",
            trade_data_ready_count=23,
            threshold=20,
            trade_data_blocker="FINAL30_TRADE_DATA_INSUFFICIENT",
            last_cycle_final_decision="NO_TRADE",
        )
    )

    assert decision.paper_entry_allowed is False
    assert "PROVIDER_PARTIAL_READY_FINAL30_THRESHOLD_SATISFIED" not in decision.warnings


# ---------------------------------------------------------------------------
# R21.5 — canonical Final30 entry-authority regression
# ---------------------------------------------------------------------------

def _r21_5_canonical_truth(
    evidence,
    *,
    ready_count=27,
    count=30,
    blocker=None,
    can_greenlight=True,
    freshness="CURRENT",
):
    date = str(getattr(evidence, "trading_date", "") or "2026-08-13")
    symbols = [f"R21_5_{i:02d}" for i in range(count)]
    return {
        "trading_date": date,
        "lock_status": "LOCKED",
        "final30_lock_status": "LOCKED",
        "freshness_class": freshness,
        "count": count,
        "final30_count": count,
        "symbols": symbols,
        "trade_data_ready_count": ready_count,
        "min_trade_ready_final30": 20,
        "final30_trade_data_status": (
            "FINAL30_TRADE_DATA_READY"
            if ready_count >= 20 and blocker is None
            else "FINAL30_LOCKED_TRADE_DATA_PARTIAL"
        ),
        "can_greenlight_entries": can_greenlight,
        "exact_blocker": blocker,
        "missing_ltp_count": max(0, count - ready_count),
        "stale_ltp_count": 0,
        "missing_candle_count": 0,
        "stale_candle_count": 0,
        "generation": 91,
        "state_hash": "r21-5-test-state",
    }


def test_r21_5_canonical_truth_overrides_shadow_final30_fields():
    from app.startup_coordinator import (
        _trade_data_ready,
        align_startup_evidence_with_canonical_final30,
    )

    evidence = _base_evidence(
        final30_lock_status="LOCKED",
        final30_freshness_class="UNKNOWN_DATE",
        final30_can_greenlight_today=False,
        final30_count=30,
        trade_data_status="FINAL30_LOCKED_TRADE_DATA_PARTIAL",
        trade_data_ready_count=1,
        threshold=20,
        trade_data_blocker="READINESS_NOT_PROVEN",
    )

    aligned = align_startup_evidence_with_canonical_final30(
        evidence,
        truth=_r21_5_canonical_truth(evidence),
    )

    assert aligned.final30_lock_status == "LOCKED"
    assert aligned.final30_freshness_class == "CURRENT"
    assert aligned.final30_count == 30
    assert aligned.final30_can_greenlight_today is True
    assert aligned.trade_data_status == "FINAL30_TRADE_DATA_READY"
    assert aligned.trade_data_ready_count == 27
    assert aligned.threshold == 20
    assert aligned.trade_data_blocker is None
    assert _trade_data_ready(aligned) is True


def test_r21_5_canonical_ready_count_below_threshold_stays_blocked():
    from app.startup_coordinator import (
        _trade_data_ready,
        align_startup_evidence_with_canonical_final30,
    )

    evidence = _base_evidence(
        final30_lock_status="LOCKED",
        final30_freshness_class="CURRENT",
        final30_can_greenlight_today=True,
        final30_count=30,
        trade_data_status="FINAL30_TRADE_DATA_READY",
        trade_data_ready_count=30,
        threshold=20,
        trade_data_blocker=None,
    )

    aligned = align_startup_evidence_with_canonical_final30(
        evidence,
        truth=_r21_5_canonical_truth(
            evidence,
            ready_count=19,
            can_greenlight=False,
        ),
    )

    assert aligned.trade_data_ready_count == 19
    assert aligned.final30_can_greenlight_today is False
    assert aligned.trade_data_blocker == "FINAL30_LOCKED_TRADE_DATA_PARTIAL"
    assert _trade_data_ready(aligned) is False


def test_r21_5_non_exact_final30_never_greenlights_even_if_truth_claims_green():
    from app.startup_coordinator import (
        _trade_data_ready,
        align_startup_evidence_with_canonical_final30,
    )

    evidence = _base_evidence(
        final30_lock_status="LOCKED",
        final30_freshness_class="CURRENT",
        final30_can_greenlight_today=True,
        final30_count=30,
        trade_data_status="FINAL30_TRADE_DATA_READY",
        trade_data_ready_count=30,
        threshold=20,
        trade_data_blocker=None,
    )

    aligned = align_startup_evidence_with_canonical_final30(
        evidence,
        truth=_r21_5_canonical_truth(
            evidence,
            ready_count=29,
            count=29,
            can_greenlight=True,
        ),
    )

    assert aligned.final30_count == 29
    assert aligned.final30_can_greenlight_today is False
    assert aligned.trade_data_blocker == "FINAL30_EXACT30_REQUIRED"
    assert _trade_data_ready(aligned) is False


def test_r21_5_explicit_canonical_blocker_cannot_be_overridden():
    from app.startup_coordinator import (
        _trade_data_ready,
        align_startup_evidence_with_canonical_final30,
    )

    evidence = _base_evidence(
        final30_lock_status="LOCKED",
        final30_freshness_class="CURRENT",
        final30_can_greenlight_today=True,
        final30_count=30,
        trade_data_status="FINAL30_TRADE_DATA_READY",
        trade_data_ready_count=30,
        threshold=20,
        trade_data_blocker=None,
    )

    aligned = align_startup_evidence_with_canonical_final30(
        evidence,
        truth=_r21_5_canonical_truth(
            evidence,
            ready_count=27,
            blocker="FINAL30_TRUTH_DIVERGENCE",
            can_greenlight=True,
        ),
    )

    assert aligned.final30_can_greenlight_today is False
    assert aligned.trade_data_blocker == "FINAL30_TRUTH_DIVERGENCE"
    assert _trade_data_ready(aligned) is False


def test_r21_5_canonical_evidence_id_is_content_stable():
    from app.startup_coordinator import _canonical_startup_final30_view

    evidence = _base_evidence()
    truth = _r21_5_canonical_truth(evidence, ready_count=27)

    first = _canonical_startup_final30_view(
        {},
        truth,
        expected_trading_date=truth["trading_date"],
    )

    same = dict(truth)
    same["updated_at"] = "2099-01-01T00:00:00+00:00"

    second = _canonical_startup_final30_view(
        {},
        same,
        expected_trading_date=truth["trading_date"],
    )

    changed = dict(truth)
    changed["trade_data_ready_count"] = 28

    third = _canonical_startup_final30_view(
        {},
        changed,
        expected_trading_date=truth["trading_date"],
    )

    assert first["canonical_final30_evidence_id"] == second[
        "canonical_final30_evidence_id"
    ]
    assert first["canonical_final30_evidence_id"] != third[
        "canonical_final30_evidence_id"
    ]
