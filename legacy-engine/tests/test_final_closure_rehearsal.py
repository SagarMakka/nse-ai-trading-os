from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app import storage
from app.decision_schemas import paper_order_decision_from_order_result
from app.ltp_derived_candles import LtpDerivedCandle
from app.morning_acceptance import (
    OPEN_POSITION_ATTENTION_REQUIRED,
    READY_TO_RUN_PAPER,
    SESSION_ALREADY_RUNNING,
    SESSION_CLOSED_CLEAN,
    UNSAFE,
    WAITING_FOR_DHAN_AUTH,
    WAITING_FOR_FINAL30,
    WAITING_FOR_PROVIDER_DATA,
    collect_morning_acceptance_report,
)
from app.paper_execution_lifecycle import (
    EXIT_EOD_EXIT_REQUIRED,
    EXIT_SL_HIT,
    EXIT_TARGET_HIT,
    LIFECYCLE_EXIT_REQUIRED,
    build_paper_execution_lifecycle_report,
)
from app.provider_fallback_integration import build_provider_fallback_integration_report
from app.runtime_integration_control_plane import (
    BLOCKED,
    PARTIAL,
    READY,
    READY_FOR_PAPER_RUNTIME,
    SESSION_CLOSED_CLEAN as RI_SESSION_CLOSED,
    UNSAFE as RI_UNSAFE,
    IntegrationComponentStatus,
    RuntimeIntegrationReport,
)
from app.startup_resume_planner import (
    FINAL_BLOCKED_NEEDS_ACTION,
    FINAL_READY_TO_START,
    FINAL_SESSION_ALREADY_RUNNING,
    FINAL_SESSION_CLOSED_CLEAN,
    StartupResumePlan,
    StartupResumeStep,
)


NOW = datetime(2026, 6, 24, 4, 0, tzinfo=timezone.utc)


def _comp(
    name: str,
    status: str = READY,
    allowed: bool = True,
    blocker: str | None = None,
    reason: str | None = None,
    evidence: dict | None = None,
    next_action: str = "CHECK_RUNTIME_INTEGRATION",
) -> IntegrationComponentStatus:
    return IntegrationComponentStatus(
        component_name=name,
        status=status,
        allowed=allowed,
        blocker_code=blocker,
        reason_code=reason,
        human_message=f"{name} {status}",
        evidence=evidence or {},
        next_safe_action=next_action,
    )


def _lifecycle_summary(**overrides) -> dict:
    base = {
        "lifecycle_status": "NO_POSITION",
        "open_positions_count": 0,
        "paper_exit_attention_required": False,
        "should_block_due_to_execution_lifecycle": False,
        "next_safe_action": "CHECK_PAPER_SESSION",
    }
    base.update(overrides)
    return base


def _components(**overrides) -> dict[str, IntegrationComponentStatus]:
    summary = _lifecycle_summary()
    comps = {
        "runtime_truth_graph": _comp("runtime_truth_graph"),
        "provider_data_contract": _comp("provider_data_contract"),
        "verified_final30_snapshot": _comp("verified_final30_snapshot"),
        "runtime_checkpoint": _comp("runtime_checkpoint"),
        "paper_execution_lifecycle": _comp(
            "paper_execution_lifecycle",
            evidence={"open_positions_count": 0, "paper_execution_lifecycle": summary},
        ),
        "decision_schemas": _comp("decision_schemas"),
        "decision_journal": _comp("decision_journal"),
        "provider_fallback_integration": _comp(
            "provider_fallback_integration",
            status=PARTIAL,
            allowed=False,
            blocker="FALLBACK_INSUFFICIENT",
        ),
    }
    comps.update(overrides)
    return comps


def _integration(
    *,
    final_status: str = READY_FOR_PAPER_RUNTIME,
    paper_entry_allowed: bool = True,
    paper_runtime_allowed: bool = True,
    blocker: str | None = None,
    components: dict[str, IntegrationComponentStatus] | None = None,
) -> RuntimeIntegrationReport:
    return RuntimeIntegrationReport(
        generated_at=NOW.isoformat(),
        trading_date="2026-06-24",
        final_status=final_status,
        paper_entry_allowed=paper_entry_allowed,
        paper_runtime_allowed=paper_runtime_allowed,
        can_start_new_session=paper_entry_allowed,
        can_resume_existing_session=False,
        primary_blocker=blocker,
        blockers=[blocker] if blocker else [],
        next_safe_action="CHECK_RUNTIME_INTEGRATION",
        components=components or _components(),
    )


def _step(name: str, status: str = "READY", blocker: str | None = None) -> StartupResumeStep:
    return StartupResumeStep(
        step_name=name,
        status=status,
        can_run_now=status == "READY",
        can_skip=status in {"READY", "ALREADY_DONE", "SKIPPED"},
        blocker_code=blocker,
        next_safe_action="CHECK_RUNTIME_INTEGRATION",
    )


def _startup(
    *,
    final_status: str = FINAL_READY_TO_START,
    can_start: bool = True,
    can_resume: bool = False,
    should_not_start: bool = False,
    blocker: str | None = None,
) -> StartupResumePlan:
    return StartupResumePlan(
        generated_at=NOW.isoformat(),
        trading_date="2026-06-24",
        final_status=final_status,
        can_start=can_start,
        can_resume=can_resume,
        should_not_start_new_session=should_not_start,
        primary_blocker=blocker,
        blockers=[blocker] if blocker else [],
        next_safe_action="CHECK_RUNTIME_INTEGRATION",
        steps=[
            _step("VERIFY_ENVIRONMENT", "ALREADY_DONE"),
            _step("VERIFY_DHAN_AUTH", "ALREADY_DONE"),
            _step("CHECK_PAPER_SESSION", "READY"),
            _step("CHECK_FAST_MONITOR", "READY"),
            _step("CHECK_AUTO_APPROVAL", "READY"),
        ],
    )


def _morning(integration=None, startup=None):
    return collect_morning_acceptance_report(
        now=NOW,
        runtime_integration_report=integration or _integration(),
        startup_resume_plan=startup or _startup(),
    )


def test_ltp_derived_good_fallback_does_not_enter_native_strategy_path(monkeypatch, tmp_path):
    import app.strategy_intelligence as strategy

    monkeypatch.setattr(storage, "DATA", tmp_path / "data")
    storage.ensure()
    storage.write_json("dhan_candle_cache.json", {})
    storage.write_json("dhan_ltp_cache.json", {"prices": {"SBIN": 100.2}, "quotes": {"SBIN": {"bid": 100.1, "ask": 100.2}}})
    storage.write_json("daily_state.json", {"trades": 0, "realized_pnl": 0})
    storage.write_json("ltp_derived_cache.json", {
        "SBIN": {
            "symbol": "SBIN",
            "quality_status": "GOOD",
            "sample_count": 3,
            "latest_sample_age_seconds": 10,
            "can_use_for_paper_strategy": True,
            "can_use_for_live_strategy": False,
            "source": "LTP_DERIVED",
        }
    })

    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        data_provider="LOCAL",
    )
    registry = [
        {
            "strategy_id": "INTRADAY_MOMENTUM_CONTINUATION",
            "status": "PAPER_TRADABLE",
            "executable": True,
            "allowed_for_candidate_creation": True,
        }
    ]
    universe = {
        "source": "test-final30",
        "symbols": ["SBIN"],
        "meta": [
            {
                "symbol": "SBIN",
                "ltp": 100.2,
                "ltp_available": True,
                "ltp_timestamp": NOW.isoformat(),
                "data_freshness_status": "FRESH",
                "security_id": "3045",
            }
        ],
    }
    monkeypatch.setattr(strategy, "load_config", lambda: cfg)
    monkeypatch.setattr(strategy, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(strategy, "provider_snapshot", lambda: {"provider_readiness_state": "CORE_DATA_READY", "cache_fallback": False})
    monkeypatch.setattr(strategy, "strategy_registry", lambda: {"strategies": registry})
    monkeypatch.setattr(strategy, "scanner_enabled", lambda _cfg: False)
    monkeypatch.setattr(strategy, "resolve_dynamic_universe", lambda _cfg: universe)
    monkeypatch.setattr(strategy, "freshness_metrics", lambda _universe: {"status": "FRESH"})
    monkeypatch.setattr(strategy, "risk_report", lambda: {"risk_status": "PASS"})

    fallback = build_provider_fallback_integration_report(
        ["SBIN"],
        native_candles_by_symbol={},
        ltp_derived_by_symbol={
            "SBIN": {
                "quality_status": "GOOD",
                "sample_count": 3,
                "latest_sample_age_seconds": 10,
                "can_use_for_paper_strategy": True,
            }
        },
        min_required_count=1,
        now=NOW,
    )
    assert fallback.fallback_available is True

    decision = strategy.evaluate({"refresh_market_data": False})
    assert decision["final_strategy_decision"] == "NO_TRADE"
    assert decision.get("selected_symbol") is None
    assert "NO_CANDLES" in json.dumps(decision.get("rejection_summary", {}))


def test_all_twenty_next_session_rehearsal_scenarios_are_deterministic(monkeypatch, tmp_path):
    import app.risk_engine as risk

    scenarios: dict[str, str] = {}

    scenarios["01_happy_native_data_path"] = _morning().final_verdict
    scenarios["02_valid_token_inactive_entitlement"] = _morning(
        _integration(
            paper_entry_allowed=False,
            paper_runtime_allowed=False,
            blocker="DATA_PLAN_INACTIVE",
            components=_components(provider_data_contract=_comp("provider_data_contract", BLOCKED, False, "DATA_PLAN_INACTIVE")),
        )
    ).final_verdict
    scenarios["03_auth_failure"] = _morning(
        _integration(
            paper_entry_allowed=False,
            paper_runtime_allowed=False,
            blocker="DHAN_AUTH_FAILED",
            components=_components(provider_data_contract=_comp("provider_data_contract", BLOCKED, False, "DHAN_AUTH_FAILED")),
        )
    ).final_verdict
    scenarios["04_good_ltp_fallback_advisory_native_strategy_still_waits"] = _morning(
        _integration(
            paper_entry_allowed=False,
            paper_runtime_allowed=False,
            blocker="PROVIDER_FAILED",
            components=_components(
                provider_data_contract=_comp("provider_data_contract", BLOCKED, False, "PROVIDER_FAILED"),
                provider_fallback_integration=_comp("provider_fallback_integration", READY, True),
            ),
        )
    ).final_verdict
    scenarios["05_ltp_fallback_insufficient"] = _morning(
        _integration(
            paper_entry_allowed=False,
            paper_runtime_allowed=False,
            blocker="PROVIDER_FAILED",
            components=_components(
                provider_data_contract=_comp("provider_data_contract", BLOCKED, False, "PROVIDER_FAILED"),
                provider_fallback_integration=_comp("provider_fallback_integration", PARTIAL, False, "FALLBACK_INSUFFICIENT"),
            ),
        )
    ).final_verdict
    scenarios["06_previous_day_stale_state_rollover"] = _morning(
        _integration(
            paper_entry_allowed=False,
            paper_runtime_allowed=False,
            blocker="FINAL30_LOCK_STALE_PREVIOUS_DATE",
            components=_components(
                verified_final30_snapshot=_comp("verified_final30_snapshot", BLOCKED, False, "FINAL30_LOCK_STALE_PREVIOUS_DATE", "final30_lock_not_locked"),
            ),
        )
    ).final_verdict
    scenarios["07_final30_missing"] = _morning(
        _integration(
            paper_entry_allowed=False,
            paper_runtime_allowed=False,
            blocker="FINAL30_LOCK_MISSING",
            components=_components(verified_final30_snapshot=_comp("verified_final30_snapshot", BLOCKED, False, "FINAL30_LOCK_MISSING", "final30_not_locked")),
        )
    ).final_verdict
    scenarios["08_final30_twenty_ready"] = _morning().final_verdict
    scenarios["09_duplicate_session"] = _morning(
        _integration(paper_entry_allowed=False, paper_runtime_allowed=False),
        _startup(final_status=FINAL_SESSION_ALREADY_RUNNING, can_start=False, should_not_start=True, blocker="SESSION_ALREADY_RUNNING"),
    ).final_verdict
    lifecycle = _lifecycle_summary(
        lifecycle_status="MONITOR_STALE",
        open_positions_count=1,
        should_block_due_to_execution_lifecycle=True,
        next_safe_action="CHECK_FAST_MONITOR",
    )
    scenarios["10_open_position_stale_monitor"] = _morning(
        _integration(
            paper_entry_allowed=False,
            paper_runtime_allowed=False,
            components=_components(
                paper_execution_lifecycle=_comp(
                    "paper_execution_lifecycle",
                    BLOCKED,
                    False,
                    "MONITOR_STALE",
                    evidence={"open_positions_count": 1, "paper_execution_lifecycle": lifecycle},
                )
            ),
        ),
        _startup(final_status=FINAL_BLOCKED_NEEDS_ACTION, can_start=False, should_not_start=True),
    ).final_verdict

    monkeypatch.setattr(risk, "critical_state_blocker", lambda: {"blocked": False})
    monkeypatch.setattr(risk, "is_halted", lambda: False)
    monkeypatch.setattr(risk, "daily_state", lambda: {"date": "2026-06-24", "trades": 0, "realized_pnl": 0})
    monkeypatch.setattr(risk, "paper_trades_today", lambda current_state=None: 0)
    monkeypatch.setattr(risk, "paper_stop_loss_breach", lambda current_state=None, **kwargs: {"blocked": False})
    monkeypatch.setattr(risk, "_symbol_allowed_by_current_validated_lock", lambda symbol: (True, None))
    monkeypatch.setattr(risk, "read_json", lambda name, default: [] if name == "positions.json" else default)
    risk_decision = risk.validate(
        {"symbol": "SBIN", "direction": "BUY", "entry_price": 100.0, "stop_loss": 99.0, "target": 103.0, "confidence": 80, "rr": 2.0},
        {"market_open": True, "session": "OPEN"},
        SimpleNamespace(
            trading_mode="PAPER",
            allow_live_trading=False,
            dhan_live_order_enabled=False,
            paper_max_open_positions=10,
            max_open_positions=10,
            paper_max_trades_per_day=10,
            max_trades_per_day=10,
            max_daily_loss=1500.0,
            max_risk_per_trade=100.0,
            min_confidence=70,
            min_rr=1.2,
            paper_capital=100000.0,
            max_total_exposure=100000.0,
            max_notional_per_trade=5000.0,
            max_strategy_open_positions=10,
            nse_no_new_entries_after_ist="15:10",
        ),
    )
    scenarios["11_oversized_notional_quantity"] = "RISK_NORMALIZED" if risk_decision.get("quantity") == 50 else "RISK_FAILED"

    order_decision = paper_order_decision_from_order_result(
        {"order_id": "PAPER-DRY", "symbol": "SBIN", "quantity": 1, "entry_price": 100.0, "status": "FILLED", "real_broker_order_path_called": False}
    )
    scenarios["12_paper_order_null_adapter_only"] = "PAPER_ORDER_DECISION_ONLY" if order_decision.allowed and not order_decision.is_live_path_touched else "UNSAFE"

    base_position = {
        "position_id": "pos-1",
        "symbol": "SBIN",
        "side": "BUY",
        "quantity": 1,
        "entry_price": 100.0,
        "stop_loss": 95.0,
        "target": 110.0,
        "status": "OPEN",
    }
    scenarios["13_sl_hit"] = build_paper_execution_lifecycle_report(
        positions=[base_position],
        monitor_status={"fast_monitor_status": "FAST_MONITOR_READY", "fast_monitor_heartbeat_age_seconds": 1, "open_positions_count": 1},
        ltp_map={"SBIN": 94.5},
        now=NOW,
    ).exit_lifecycles[0].exit_status
    scenarios["14_target_hit"] = build_paper_execution_lifecycle_report(
        positions=[base_position],
        monitor_status={"fast_monitor_status": "FAST_MONITOR_READY", "fast_monitor_heartbeat_age_seconds": 1, "open_positions_count": 1},
        ltp_map={"SBIN": 110.5},
        now=NOW,
    ).exit_lifecycles[0].exit_status
    scenarios["15_eod_force_exit"] = build_paper_execution_lifecycle_report(
        positions=[base_position],
        monitor_status={"fast_monitor_status": "FAST_MONITOR_READY", "fast_monitor_heartbeat_age_seconds": 1, "open_positions_count": 1},
        ltp_map={"SBIN": 100.5},
        eod_required=True,
        now=NOW,
    ).exit_lifecycles[0].exit_status
    scenarios["16_market_closed"] = _morning(
        _integration(final_status=RI_SESSION_CLOSED, paper_entry_allowed=False, paper_runtime_allowed=False, blocker="SESSION_CLOSED"),
        _startup(final_status=FINAL_SESSION_CLOSED_CLEAN, can_start=False, should_not_start=True, blocker="SESSION_CLOSED"),
    ).final_verdict
    scenarios["17_nse_holiday_weekend"] = _morning(
        _integration(final_status=RI_SESSION_CLOSED, paper_entry_allowed=False, paper_runtime_allowed=False, blocker="SESSION_CLOSED"),
        _startup(final_status=FINAL_SESSION_CLOSED_CLEAN, can_start=False, should_not_start=True, blocker="SESSION_CLOSED"),
    ).final_verdict

    monkeypatch.setattr("app.paper_execution_integration.DATA", tmp_path / "corrupt-data")
    (tmp_path / "corrupt-data").mkdir()
    (tmp_path / "corrupt-data" / "positions.json").write_text("{bad json")
    from app.paper_execution_integration import build_read_only_paper_execution_lifecycle_report, paper_execution_lifecycle_summary

    corrupt_summary = paper_execution_lifecycle_summary(build_read_only_paper_execution_lifecycle_report())
    scenarios["18_corrupt_json_state"] = "SAFE_NOT_GREEN" if corrupt_summary["paper_entry_allowed"] is False else "FALSE_GREEN"

    monkeypatch.setattr(storage, "DATA", tmp_path / "storage-data")
    storage.ensure()
    storage.write_json("oversized_rehearsal.json", [{"seed": "x" * 64}])
    storage.append_json("oversized_rehearsal.json", {"scenario": 19})
    scenarios["19_oversized_audit_logs"] = "APPEND_OK" if len(storage.read_json("oversized_rehearsal.json", [])) == 2 else "APPEND_FAILED"

    scenarios["20_provider_rate_limit"] = _morning(
        _integration(
            paper_entry_allowed=False,
            paper_runtime_allowed=False,
            blocker="DHAN_RATE_LIMITED",
            components=_components(provider_data_contract=_comp("provider_data_contract", BLOCKED, False, "DHAN_RATE_LIMITED")),
        )
    ).final_verdict

    assert list(scenarios) == [
        "01_happy_native_data_path",
        "02_valid_token_inactive_entitlement",
        "03_auth_failure",
        "04_good_ltp_fallback_advisory_native_strategy_still_waits",
        "05_ltp_fallback_insufficient",
        "06_previous_day_stale_state_rollover",
        "07_final30_missing",
        "08_final30_twenty_ready",
        "09_duplicate_session",
        "10_open_position_stale_monitor",
        "11_oversized_notional_quantity",
        "12_paper_order_null_adapter_only",
        "13_sl_hit",
        "14_target_hit",
        "15_eod_force_exit",
        "16_market_closed",
        "17_nse_holiday_weekend",
        "18_corrupt_json_state",
        "19_oversized_audit_logs",
        "20_provider_rate_limit",
    ]
    assert scenarios == {
        "01_happy_native_data_path": READY_TO_RUN_PAPER,
        "02_valid_token_inactive_entitlement": WAITING_FOR_PROVIDER_DATA,
        "03_auth_failure": WAITING_FOR_DHAN_AUTH,
        "04_good_ltp_fallback_advisory_native_strategy_still_waits": WAITING_FOR_PROVIDER_DATA,
        "05_ltp_fallback_insufficient": WAITING_FOR_PROVIDER_DATA,
        "06_previous_day_stale_state_rollover": WAITING_FOR_FINAL30,
        "07_final30_missing": WAITING_FOR_FINAL30,
        "08_final30_twenty_ready": READY_TO_RUN_PAPER,
        "09_duplicate_session": SESSION_ALREADY_RUNNING,
        "10_open_position_stale_monitor": OPEN_POSITION_ATTENTION_REQUIRED,
        "11_oversized_notional_quantity": "RISK_NORMALIZED",
        "12_paper_order_null_adapter_only": "PAPER_ORDER_DECISION_ONLY",
        "13_sl_hit": EXIT_SL_HIT,
        "14_target_hit": EXIT_TARGET_HIT,
        "15_eod_force_exit": EXIT_EOD_EXIT_REQUIRED,
        "16_market_closed": SESSION_CLOSED_CLEAN,
        "17_nse_holiday_weekend": SESSION_CLOSED_CLEAN,
        "18_corrupt_json_state": "SAFE_NOT_GREEN",
        "19_oversized_audit_logs": "APPEND_OK",
        "20_provider_rate_limit": WAITING_FOR_PROVIDER_DATA,
    }


@pytest.mark.parametrize(
    ("verdict", "expected"),
    [
        (RI_UNSAFE, UNSAFE),
        (READY_FOR_PAPER_RUNTIME, READY_TO_RUN_PAPER),
    ],
)
def test_rehearsal_verdicts_remain_json_serializable(verdict, expected):
    integration = _integration(final_status=verdict, paper_entry_allowed=verdict != RI_UNSAFE, paper_runtime_allowed=verdict != RI_UNSAFE, blocker="UNSAFE" if verdict == RI_UNSAFE else None)
    report = _morning(integration)
    assert report.final_verdict == expected
    json.dumps({"final_verdict": report.final_verdict, "gates": [g.gate_name for g in report.gates]})
