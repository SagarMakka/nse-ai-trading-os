from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest

from app.final30_truth import _exact_final30_membership_matches
from app.paper_session_control import canonical_paper_session_evidence
from app.startup_coordinator import StartupEvidence, StartupState, decide_startup_state


def _symbols(count: int = 30) -> list[str]:
    return [f"SYM{index:02d}" for index in range(count)]


def _evidence(**overrides: object) -> StartupEvidence:
    values: dict[str, object] = {
        "trading_date": "2026-09-01",
        "market_phase": "OPEN",
        "market_open": True,
        "trading_mode": "PAPER",
        "live_not_allowed": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "provider_status": "OK",
        "provider_readiness_state": "CORE_DATA_READY",
        "fresh_ltp_count": 30,
        "fresh_candle_count": 30,
        "final30_lock_status": "LOCKED",
        "final30_freshness_class": "CURRENT",
        "final30_source_mode": "CURRENT_SNAPSHOT",
        "final30_current_vs_historical": "CURRENT_TRADING_DAY_TRUTH",
        "final30_can_greenlight_today": True,
        "final30_count": 30,
        "final30_symbols": _symbols(),
        "verified_snapshot_status": "FINAL30_TRADE_DATA_READY",
        "trade_data_status": "FINAL30_TRADE_DATA_READY",
        "trade_data_ready_count": 22,
        "threshold": 20,
        **canonical_paper_session_evidence(
            {"status": "RUNNING"}, session_process_active=True
        ),
    }
    values.update(overrides)
    return StartupEvidence(**values)


@pytest.mark.parametrize(
    ("gap", "updates"),
    [
        ("none", {}),
        ("ltp", {"fresh_ltp_count": 0, "missing_ltp_count": 30, "stale_ltp_count": 30, "trade_data_ready_count": 0, "trade_data_status": "FINAL30_NOT_TRADE_READY", "verified_snapshot_status": "FINAL30_NOT_TRADE_READY"}),
        ("candle", {"fresh_candle_count": 0, "missing_candle_count": 30, "stale_candle_count": 30, "trade_data_ready_count": 0, "trade_data_status": "FINAL30_NOT_TRADE_READY", "verified_snapshot_status": "FINAL30_NOT_TRADE_READY"}),
        ("both", {"fresh_ltp_count": 0, "missing_ltp_count": 30, "stale_ltp_count": 30, "fresh_candle_count": 0, "missing_candle_count": 30, "stale_candle_count": 30, "trade_data_ready_count": 0, "trade_data_status": "FINAL30_NOT_TRADE_READY", "verified_snapshot_status": "FINAL30_NOT_TRADE_READY"}),
    ],
)
@pytest.mark.parametrize(
    ("provider_state", "provider_status", "summary", "expected"),
    [
        ("PROVIDER_AUTH_FAILED", "AUTH_FAILED", None, "TRUE_EXTERNAL_DHAN_AUTH_BLOCKER"),
        ("PROVIDER_FAILED", "PROVIDER_ERROR", None, "TRUE_EXTERNAL_PROVIDER_BLOCKER"),
        ("PROVIDER_RATE_LIMITED", "RATE_LIMITED", None, "TRUE_EXTERNAL_DHAN_RATE_OR_COOLDOWN_BLOCKER"),
        ("PROVIDER_PARTIAL_READY", "OK", "TRANSPORT_CONNECTION_DOWN", "TRUE_EXTERNAL_PROVIDER_BLOCKER"),
    ],
)
def test_r21_8_hard_provider_failure_dominates_every_repair_gap(
    gap: str, updates: dict[str, object], provider_state: str, provider_status: str,
    summary: str | None, expected: str,
) -> None:
    decision = decide_startup_state(_evidence(
        provider_readiness_state=provider_state,
        provider_status=provider_status,
        provider_error_summary=summary,
        **updates,
    ))

    assert decision.state is StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER, gap
    assert decision.primary_blocker == expected
    assert decision.can_start_session is False
    assert decision.paper_entry_allowed is False
    assert decision.paper_runtime_allowed is False
    assert decision.repair_action.value == "REPORT_EXTERNAL_PROVIDER_BLOCKER"


@pytest.mark.parametrize("provider_state", ["PROVIDER_PARTIAL_READY", "PROVIDER_DATA_STALE"])
def test_r21_8_r21_6_final30_threshold_override_remains_advisory(provider_state: str) -> None:
    decision = decide_startup_state(_evidence(provider_readiness_state=provider_state))

    assert decision.state is StartupState.PAPER_SESSION_RUNNING
    assert decision.paper_entry_allowed is True
    assert decision.paper_runtime_allowed is True


@pytest.mark.parametrize(
    ("evidence_symbols", "matches"),
    [
        (_symbols(), True),
        (list(reversed(_symbols())), True),
        (_symbols(29) + ["REPLACED"], False),
        (_symbols(29), False),
        (_symbols(30) + ["EXTRA"], False),
        (_symbols(29) + ["SYM00"], False),
    ],
)
def test_r21_8_final30_exact_membership_is_order_independent_but_duplicate_safe(
    evidence_symbols: list[str], matches: bool,
) -> None:
    assert _exact_final30_membership_matches(
        _symbols(), {"symbols": evidence_symbols}
    ) is matches


def test_r21_8_reconciliation_does_not_mutate_canonical_truth_for_permutation(monkeypatch) -> None:
    import app.final30_truth as truth

    canonical = {
        "trading_date": "2026-09-01", "lock_status": "LOCKED", "symbols": _symbols(),
        "invariant_warnings": [],
    }
    seen: dict[str, object] = {}
    monkeypatch.setattr(truth, "read_final30_truth", lambda **_kwargs: canonical)
    monkeypatch.setattr(
        truth, "best_current_final30_evidence",
        lambda _date: ("projection", {"symbols": list(reversed(_symbols()))}),
    )

    def fake_build(_lock, **kwargs):
        seen["warnings"] = kwargs["invariant_warnings"]
        return truth.Final30Truth(
            trading_date="2026-09-01", lock_status="LOCKED", symbols=_symbols(), count=30
        )

    monkeypatch.setattr(truth, "build_final30_truth", fake_build)
    result = truth.reconcile_final30_truth(trading_date="2026-09-01", repair=False)

    assert canonical["symbols"] == _symbols()
    assert "FINAL30_TRUTH_DIVERGENCE:canonical_symbols_differ_from_current_evidence" not in seen["warnings"]
    assert result["symbols"] == _symbols()


def test_r21_8_paper_broker_guard_accepts_canonical_permutation(monkeypatch) -> None:
    import app.final30_truth as truth
    import app.paper_broker as broker

    monkeypatch.setattr(truth, "reconcile_final30_truth", lambda **_kwargs: {
        "lock_status": "LOCKED", "freshness_class": "CURRENT", "symbols": list(reversed(_symbols())),
        "invariant_warnings": [], "trade_data_ready_count": 22,
        "min_trade_ready_final30": 20, "can_greenlight_entries": True,
        "trade_readiness_status": truth.FINAL30_TRADE_READY,
    })

    assert broker._canonical_final30_entry_status(SimpleNamespace(), "SYM00")["ok"] is True


def test_r21_8_session_tuple_running_is_current_and_active() -> None:
    evidence = canonical_paper_session_evidence(
        {"status": "RUNNING"}, session_process_active=True
    )

    assert evidence == {
        "paper_session_state": "RUNNING",
        "paper_session_source_mode": "CURRENT_SESSION_EVIDENCE",
        "paper_session_freshness_class": "CURRENT",
        "paper_session_current_vs_historical": "CURRENT_SESSION_EVIDENCE",
        "paper_session_stale_reason": None,
        "paper_session_process_active_now": True,
    }
    assert decide_startup_state(_evidence(**evidence)).state is StartupState.PAPER_SESSION_RUNNING


@pytest.mark.parametrize("status", ["RUNNING", "PAPER_SESSION_RUNNING", "PAPER_SESSION_EOD_RECONCILED"])
def test_r21_8_inactive_or_historical_session_tuple_cannot_authorize_runtime(status: str) -> None:
    evidence = canonical_paper_session_evidence(
        {"status": status, "date": "2026-08-31"}, session_process_active=False
    )

    assert evidence["paper_session_process_active_now"] is False
    assert evidence["paper_session_freshness_class"] != "CURRENT"
    assert evidence["paper_session_current_vs_historical"] == "HISTORICAL_DIAGNOSTIC"
    assert evidence["paper_session_stale_reason"]
    decision = decide_startup_state(_evidence(**evidence))
    assert decision.state is StartupState.PAPER_SESSION_START_ALLOWED
    assert decision.paper_runtime_allowed is False


def test_r21_8_paper_watch_adapter_propagates_complete_tuple(monkeypatch) -> None:
    import scripts.paper_watch as watch

    captured: dict[str, StartupEvidence] = {}
    monkeypatch.setattr(watch, "align_startup_evidence_with_canonical_final30", lambda value: value)
    monkeypatch.setattr(watch, "decide_startup_state", lambda value: captured.setdefault("evidence", value))
    monkeypatch.setattr(watch, "startup_decision_to_dict", lambda value: {"state": value.paper_session_state})
    snapshot = {
        "scanner": {"final_30_count": 30, "final_30_symbols": _symbols(), "fresh_ltp_count": 30, "fresh_candle_count": 30, "final_30_lock_status": "LOCKED", "final30_trade_data_status": "FINAL30_TRADE_DATA_READY", "trade_data_ready_count": 22},
        "positions": {"open_positions_count": 0}, "safety": {"live_not_allowed": True},
        "current": {"current_status": "RUNNING"},
        "runtime": canonical_paper_session_evidence({"status": "RUNNING"}, session_process_active=False) | {"market_open": True},
    }

    watch._startup_coordinator_for_watch(snapshot)
    assert captured["evidence"].paper_session_process_active_now is False
    assert captured["evidence"].paper_session_freshness_class != "CURRENT"


def test_r21_8_auto_healer_adapter_propagates_complete_tuple(monkeypatch) -> None:
    import app.auto_healer as healer
    import app.startup_coordinator as coordinator

    captured: dict[str, StartupEvidence] = {}
    monkeypatch.setattr(coordinator, "decide_startup_state", lambda value: captured.setdefault("evidence", value))
    monkeypatch.setattr(coordinator, "startup_decision_to_dict", lambda value: {"state": value.paper_session_state})
    telemetry = {
        "market_open": True, "provider": {}, "final30": {}, "fast_monitor": {}, "safety": {},
        "session": {"canonical_paper_session_active": False, "paper_session_status": "RUNNING"},
    }

    healer._startup_coordinator_decision_from_telemetry(telemetry)
    assert captured["evidence"].paper_session_state == "STOPPED"
    assert captured["evidence"].paper_session_freshness_class != "CURRENT"
    assert captured["evidence"].paper_session_process_active_now is False


def test_r21_8_market_validation_adapter_reports_complete_tuple(monkeypatch, tmp_path) -> None:
    from tests.test_market_open_validation import _setup

    val = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(val, "canonical_paper_session_active", lambda: False)
    from app import storage

    storage.write_json("paper_session_state.json", {"status": "RUNNING", "date": "2026-08-31"})
    report = val.build_report()

    tuple_keys = (
        "paper_session_state", "paper_session_source_mode", "paper_session_freshness_class",
        "paper_session_current_vs_historical", "paper_session_stale_reason",
        "paper_session_process_active_now",
    )
    assert set(tuple_keys).issubset(report)
    assert report["paper_session_state"] == "STOPPED"
    assert report["paper_session_freshness_class"] != "CURRENT"
    assert report["paper_session_process_active_now"] is False
