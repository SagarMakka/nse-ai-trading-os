from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git')

from datetime import datetime, timedelta, timezone
import subprocess

import pytest

import app.provider_intelligence as provider_intelligence
from app.provider_intelligence import (
    BACKUP,
    CANDLE,
    DATA_PROVIDER_UNAVAILABLE,
    DISABLED,
    LTP,
    MONITOR,
    OPERATIONAL_BLOCKED,
    OPERATIONAL_DEGRADED,
    OPERATIONAL_READY,
    OPERATIONAL_RECOVERED,
    PRIMARY,
    PROVIDER_INTELLIGENCE_RECOVERED,
    WEBSOCKET,
    build_observation,
    build_provider_intelligence_report,
    build_provider_scores,
    build_provider_session_stats,
    decide_provider_selection,
    provider_intelligence_summary,
    validate_provider_intelligence_invariants,
)


FIXTURE_NOW = datetime(2026, 7, 10, 5, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _freeze_provider_intelligence_now(monkeypatch):
    monkeypatch.setattr(provider_intelligence, "_utc_now", lambda: FIXTURE_NOW)


def _ts(day: int) -> datetime:
    return datetime(2026, 7, day, 5, 0, tzinfo=timezone.utc)


def _obs(provider: str, data_type: str, day: int, *, success: bool = True, fresh: bool = True, **overrides):
    return build_observation(
        provider_name=provider,
        data_type=data_type,
        symbol="RELIANCE",
        success=success,
        fresh=fresh,
        stale=overrides.pop("stale", not fresh and not overrides.get("missing", False)),
        missing=overrides.pop("missing", False),
        latency_ms=overrides.pop("latency_ms", 25),
        timestamp=_ts(day),
        **overrides,
    )


def _score(scores, provider: str, data_type: str):
    return next(score for score in scores if score.provider_name == provider and score.data_type == data_type)


def _report_score(report, provider: str, data_type: str):
    return next(row for row in report.provider_scores if row["provider_name"] == provider and row["data_type"] == data_type)


def test_successful_ltp_observations_improve_provider_score() -> None:
    observations = [_obs("dhan", LTP, day) for day in (1, 1, 2, 2)]

    scores = build_provider_scores(observations, min_observations=4, min_sessions=2)
    score = _score(scores, "dhan", LTP)

    assert score.recommended_role == PRIMARY
    assert score.success_rate == 1.0
    assert score.final_score > 0.9


def test_stale_ltp_observations_reduce_ltp_score() -> None:
    observations = [_obs("dhan", LTP, day, success=False, fresh=False, stale=True) for day in (1, 1, 2, 2)]

    score = _score(build_provider_scores(observations, min_observations=4, min_sessions=2), "dhan", LTP)

    assert score.recommended_role == DISABLED
    assert score.stale_rate == 1.0
    assert score.final_score < 0.55


def test_missing_candles_reduce_candle_score() -> None:
    observations = [_obs("dhan", CANDLE, day, success=False, fresh=False, missing=True, stale=False) for day in (1, 1, 2, 2)]

    score = _score(build_provider_scores(observations, min_observations=4, min_sessions=2), "dhan", CANDLE)

    assert score.recommended_role == DISABLED
    assert score.missing_rate == 1.0


def test_websocket_disconnects_reduce_monitor_score() -> None:
    observations = [_obs("zerodha", WEBSOCKET, day, success=False, fresh=False, monitor_stale_event=True) for day in (1, 1, 2, 2)]

    score = _score(build_provider_scores(observations, min_observations=4, min_sessions=2), "zerodha", WEBSOCKET)

    assert score.recommended_role == DISABLED
    assert "MONITOR_STALE_EVENTS" in score.blockers


def test_auth_error_creates_external_blocker() -> None:
    observations = [_obs("dhan", LTP, 1, success=False, fresh=False, error_code="PROVIDER_AUTH_FAILED")]

    score = _score(build_provider_scores(observations, min_observations=10, min_sessions=5), "dhan", LTP)

    assert score.enough_evidence is True
    assert score.recommended_role == DISABLED
    assert "PROVIDER_AUTH_ERROR" in score.blockers


def test_historical_auth_error_followed_by_success_reports_recovered() -> None:
    observations = [
        _obs("zerodha", CANDLE, 1, success=False, fresh=False, missing=True, stale=False, error_code="PROVIDER_AUTH_FAILED"),
        *[_obs("zerodha", CANDLE, day) for day in (2, 2, 3, 3)],
    ]

    report = build_provider_intelligence_report(
        history={"observations": []},
        observations=observations,
        provider_names=["zerodha"],
        configured_primary_by_data_type={CANDLE: "zerodha"},
        min_observations=5,
        min_sessions=3,
    )
    score = next(row for row in report.provider_scores if row["provider_name"] == "zerodha" and row["data_type"] == CANDLE)
    summary = report.__dict__

    assert report.provider_intelligence_status == PROVIDER_INTELLIGENCE_RECOVERED
    assert score["recommended_role"] == PRIMARY
    assert score["blockers"] == []
    assert "PROVIDER_AUTH_ERROR" in score["historical_incidents"]
    assert "PROVIDER_AUTH_ERROR" in score["recovered_blockers"]
    assert "zerodha:PROVIDER_AUTH_ERROR" in summary["historical_incidents"]
    assert "zerodha:PROVIDER_AUTH_ERROR" in summary["recovered_providers"]
    assert report.external_blockers == []


def test_current_auth_error_still_reports_degraded() -> None:
    observations = [
        _obs("zerodha", CANDLE, 1),
        _obs("zerodha", CANDLE, 2, success=False, fresh=False, missing=True, stale=False, error_code="PROVIDER_AUTH_FAILED"),
    ]

    report = build_provider_intelligence_report(
        history={"observations": []},
        observations=observations,
        provider_names=["zerodha"],
        configured_primary_by_data_type={CANDLE: "zerodha"},
        min_observations=10,
        min_sessions=5,
    )
    score = next(row for row in report.provider_scores if row["provider_name"] == "zerodha" and row["data_type"] == CANDLE)

    assert report.provider_intelligence_status == "PROVIDER_INTELLIGENCE_DEGRADED"
    assert score["recommended_role"] == DISABLED
    assert "PROVIDER_AUTH_ERROR" in score["blockers"]
    assert "zerodha:PROVIDER_AUTH_ERROR" in report.active_external_blockers


def test_historical_incident_not_current_degraded_reason_after_recovery() -> None:
    observations = [
        _obs("zerodha", LTP, 1, success=False, fresh=False, missing=True, stale=False, error_code="PROVIDER_AUTH_FAILED"),
        _obs("zerodha", LTP, 2),
    ]

    report = build_provider_intelligence_report(
        history={"observations": []},
        observations=observations,
        provider_names=["zerodha"],
        configured_primary_by_data_type={LTP: "zerodha"},
        min_observations=20,
        min_sessions=5,
    )
    from app.provider_intelligence import provider_intelligence_summary

    summary = provider_intelligence_summary(report)

    assert summary["provider_intelligence_status"] == PROVIDER_INTELLIGENCE_RECOVERED
    assert summary["provider_degraded_reason"] is None
    assert "zerodha:PROVIDER_AUTH_ERROR" in summary["historical_incidents"]
    assert "zerodha:PROVIDER_AUTH_ERROR" in summary["recovered_providers"]


def test_historical_bad_score_current_zerodha_preflight_ready_is_operationally_available() -> None:
    observations = [
        _obs("zerodha", LTP, 1, success=False, fresh=False, missing=True, stale=False, error_code="PROVIDER_AUTH_FAILED"),
        *[_obs("zerodha", LTP, day, success=False, fresh=False, missing=True, stale=False) for day in (1, 1, 2, 2)],
        _obs("zerodha", CANDLE, 1, success=False, fresh=False, missing=True, stale=False, error_code="PROVIDER_AUTH_FAILED"),
        *[_obs("zerodha", CANDLE, day, success=False, fresh=False, missing=True, stale=False) for day in (1, 1, 2, 2)],
        _obs("zerodha", LTP, 8, success=True, fresh=True),
        _obs("zerodha", CANDLE, 8, success=True, fresh=True),
    ]

    report = build_provider_intelligence_report(
        history={"observations": []},
        observations=observations,
        provider_names=["zerodha"],
        configured_primary_by_data_type={LTP: "zerodha", CANDLE: "zerodha"},
        min_observations=6,
        min_sessions=3,
    )
    summary = provider_intelligence_summary(report)
    ltp = _report_score(report, "zerodha", LTP)
    candle = _report_score(report, "zerodha", CANDLE)

    assert report.current_active_incidents == []
    assert summary["provider_degraded_reason"] is None
    assert summary["recommended_operator_action"] != DATA_PROVIDER_UNAVAILABLE
    assert ltp["recommended_role"] != DISABLED
    assert candle["recommended_role"] != DISABLED
    assert ltp["reason"] == "LOW_PROVIDER_SCORE_HISTORICAL_ONLY"
    assert candle["reason"] == "LOW_PROVIDER_SCORE_HISTORICAL_ONLY"
    assert ltp["operational_availability"] in {OPERATIONAL_READY, OPERATIONAL_RECOVERED}
    assert candle["operational_availability"] in {OPERATIONAL_READY, OPERATIONAL_RECOVERED}
    assert ltp["low_score_is_historical_only"] is True
    assert candle["low_score_is_historical_only"] is True
    assert ltp["usable_as_backup_now"] is True
    assert candle["usable_for_router_now"] is True
    assert "zerodha:PROVIDER_AUTH_ERROR" in report.historical_incidents
    assert "zerodha:PROVIDER_AUTH_ERROR" in report.recovered_providers
    assert validate_provider_intelligence_invariants(report) == []


def test_current_zerodha_auth_error_blocks_and_recommends_auth() -> None:
    observations = [
        _obs("zerodha", LTP, 7),
        _obs("zerodha", LTP, 8, success=False, fresh=False, missing=True, stale=False, error_code="PROVIDER_AUTH_FAILED"),
    ]

    report = build_provider_intelligence_report(
        history={"observations": []},
        observations=observations,
        provider_names=["zerodha"],
        configured_primary_by_data_type={LTP: "zerodha"},
        min_observations=2,
        min_sessions=2,
    )
    score = _report_score(report, "zerodha", LTP)
    summary = provider_intelligence_summary(report)

    assert report.provider_intelligence_status == "PROVIDER_INTELLIGENCE_DEGRADED"
    assert "zerodha:PROVIDER_AUTH_ERROR" in report.current_active_incidents
    assert score["recommended_role"] == DISABLED
    assert score["operational_availability"] == OPERATIONAL_BLOCKED
    assert summary["recommended_operator_action"] == "RUN_NSE_ZERODHA_AUTH"
    assert score["recovered_blockers"] == []


def test_current_entitlement_error_blocks_and_is_not_overridden_by_old_success() -> None:
    observations = [
        _obs("zerodha", CANDLE, 7),
        _obs("zerodha", CANDLE, 8, success=False, fresh=False, missing=True, stale=False, error_code="PROVIDER_ENTITLEMENT_BLOCKED"),
    ]

    report = build_provider_intelligence_report(
        history={"observations": []},
        observations=observations,
        provider_names=["zerodha"],
        configured_primary_by_data_type={CANDLE: "zerodha"},
        min_observations=2,
        min_sessions=2,
    )
    score = _report_score(report, "zerodha", CANDLE)

    assert "zerodha:PROVIDER_ENTITLEMENT_ERROR" in report.current_active_incidents
    assert score["recommended_role"] == DISABLED
    assert score["operational_availability"] == OPERATIONAL_BLOCKED
    assert score["usable_for_router_now"] is False


def test_current_rate_limit_is_cooldown_not_ready() -> None:
    observations = [
        _obs("zerodha", LTP, 7),
        _obs("zerodha", LTP, 8, success=False, fresh=False, missing=True, stale=False, error_code="429_RATE_LIMIT"),
    ]

    score = _score(
        build_provider_scores(observations, min_observations=2, min_sessions=2),
        "zerodha",
        LTP,
    )

    assert score.recommended_role == DISABLED
    assert score.operational_availability == OPERATIONAL_DEGRADED
    assert score.usable_for_router_now is False
    assert "PROVIDER_RATE_LIMITED" in score.current_active_blockers


def test_advisory_low_historical_score_without_active_incidents_does_not_recommend_unavailable() -> None:
    observations = [
        *[_obs("dhan", LTP, day, success=False, fresh=False, stale=True) for day in (1, 1, 2, 2)],
        *[_obs("zerodha", LTP, day, success=False, fresh=False, stale=True) for day in (1, 1, 2, 2)],
    ]

    report = build_provider_intelligence_report(
        history={"observations": []},
        observations=observations,
        provider_names=["dhan", "zerodha"],
        configured_primary_by_data_type={LTP: "dhan"},
        configured_backup_by_data_type={LTP: "zerodha"},
        min_observations=4,
        min_sessions=2,
    )
    summary = provider_intelligence_summary(report)

    assert report.advisory_only is True
    assert report.current_active_incidents == []
    assert summary["recommended_operator_action"] != DATA_PROVIDER_UNAVAILABLE


def test_rate_limit_error_creates_degraded_cooldown_reason() -> None:
    observations = [
        _obs("dhan", LTP, day, success=False, fresh=False, error_code="429_RATE_LIMIT")
        for day in (1, 1, 2, 2)
    ]

    score = _score(build_provider_scores(observations, min_observations=4, min_sessions=2), "dhan", LTP)

    assert score.recommended_role == DISABLED
    assert score.reason == "PROVIDER_RATE_LIMITED"
    assert "PROVIDER_RATE_LIMITED" in score.blockers
    assert score.operational_availability == OPERATIONAL_DEGRADED
    assert score.disabled_due_to_current_blocker is True


def test_insufficient_evidence_keeps_configured_primary() -> None:
    observations = [_obs("zerodha", LTP, 1)]
    scores = build_provider_scores(observations, min_observations=10, min_sessions=3, provider_names=["dhan", "zerodha"])

    decision = decide_provider_selection(
        scores,
        LTP,
        provider_names=["dhan", "zerodha"],
        configured_primary="dhan",
        configured_backup="zerodha",
    )

    assert decision.selected_provider == "dhan"
    assert decision.enough_evidence is False
    assert decision.next_action == "COLLECT_MORE_PROVIDER_EVIDENCE"


def test_multiple_bad_sessions_demote_primary_provider() -> None:
    observations = [
        *[_obs("dhan", LTP, day, success=False, fresh=False, stale=True) for day in (1, 1, 2, 2)],
        *[_obs("zerodha", LTP, day) for day in (1, 1, 2, 2)],
    ]
    report = build_provider_intelligence_report(
        history={"observations": []},
        observations=observations,
        provider_names=["dhan", "zerodha"],
        configured_primary_by_data_type={LTP: "dhan"},
        configured_backup_by_data_type={LTP: "zerodha"},
        min_observations=4,
        min_sessions=2,
    )
    decision = next(row for row in report.selection_decisions if row["data_type"] == LTP)

    assert decision["selected_provider"] == "zerodha"
    assert decision["failover_allowed"] is True
    assert decision["demotion_reason"] in {"LOW_PROVIDER_SCORE", "PROVIDER_PARTIAL"}


def test_healthy_backup_gets_selected_when_primary_degraded() -> None:
    observations = [
        *[_obs("dhan", CANDLE, day, success=False, fresh=False, missing=True, stale=False) for day in (1, 1, 2, 2)],
        *[_obs("zerodha", CANDLE, day) for day in (1, 1, 2, 2)],
    ]
    report = build_provider_intelligence_report(
        history={"observations": []},
        observations=observations,
        provider_names=["dhan", "zerodha"],
        configured_primary_by_data_type={CANDLE: "dhan"},
        configured_backup_by_data_type={CANDLE: "zerodha"},
        min_observations=4,
        min_sessions=2,
    )
    decision = next(row for row in report.selection_decisions if row["data_type"] == CANDLE)

    assert decision["selected_provider"] == "zerodha"
    assert decision["next_action"] == "USE_BACKUP_PROVIDER"


def test_both_degraded_returns_data_provider_unavailable() -> None:
    observations = [
        *[_obs("dhan", LTP, day, success=False, fresh=False, stale=True) for day in (8, 8, 9, 9)],
        *[_obs("zerodha", LTP, day, success=False, fresh=False, stale=True) for day in (8, 8, 9, 9)],
    ]
    report = build_provider_intelligence_report(
        history={"observations": []},
        observations=observations,
        provider_names=["dhan", "zerodha"],
        configured_primary_by_data_type={LTP: "dhan"},
        configured_backup_by_data_type={LTP: "zerodha"},
        min_observations=4,
        min_sessions=2,
    )
    decision = next(row for row in report.selection_decisions if row["data_type"] == LTP)

    assert DATA_PROVIDER_UNAVAILABLE in decision["safety_blockers"]
    assert decision["next_action"] == "DATA_PROVIDER_UNAVAILABLE"


def test_backup_use_increments_backup_used_count() -> None:
    observations = [_obs("zerodha", LTP, 1, backup_used=True)]

    stats = build_provider_session_stats(observations)

    assert stats[0].backup_used_count == 1


def test_open_position_stale_event_strongly_penalizes_monitor_score() -> None:
    observations = [_obs("zerodha", MONITOR, day, success=False, fresh=False, monitor_stale_event=True) for day in (1, 1, 2, 2)]

    score = _score(build_provider_scores(observations, min_observations=4, min_sessions=2), "zerodha", MONITOR)

    assert score.monitor_safety_score == 0.0
    assert score.recommended_role == DISABLED


def test_invariant_catches_empty_active_incidents_with_unavailable_action() -> None:
    warnings = validate_provider_intelligence_invariants(
        {
            "provider_scores": [],
            "selection_decisions": [],
            "current_active_incidents": [],
            "active_external_blockers": [],
            "recommended_operator_actions": [DATA_PROVIDER_UNAVAILABLE],
            "provider_intelligence_status": "PROVIDER_INTELLIGENCE_DEGRADED",
        }
    )

    assert "INVARIANT_EMPTY_ACTIVE_INCIDENTS_WITH_DATA_PROVIDER_UNAVAILABLE" in warnings


def test_invariant_catches_current_ready_disabled_by_low_historical_score() -> None:
    warnings = validate_provider_intelligence_invariants(
        {
            "provider_scores": [
                {
                    "provider_name": "zerodha",
                    "data_type": LTP,
                    "current_readiness_status": "CURRENT_PREFLIGHT_READY",
                    "operational_availability": OPERATIONAL_READY,
                    "recommended_role": DISABLED,
                    "reason": "LOW_PROVIDER_SCORE",
                    "disabled_due_to_low_score_only": True,
                }
            ],
            "selection_decisions": [],
            "current_active_incidents": [],
            "active_external_blockers": [],
            "recommended_operator_actions": ["COLLECT_MORE_PROVIDER_EVIDENCE"],
        }
    )

    assert any(item.startswith("INVARIANT_CURRENT_READY_DISABLED_BY_LOW_PROVIDER_SCORE") for item in warnings)


def test_no_env_or_data_files_staged() -> None:
    proc = subprocess.run(["git", "diff", "--cached", "--name-only"], text=True, capture_output=True, check=False)
    assert proc.returncode == 0
    staged = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    assert ".env" not in staged
    assert not any(path.startswith("data/") for path in staged)
    assert not any("token" in path.lower() or "secret" in path.lower() for path in staged)


def test_no_live_order_path_in_provider_intelligence_source() -> None:
    import app.provider_intelligence as provider_intelligence

    source = provider_intelligence.__loader__.get_source(provider_intelligence.__name__)
    assert "/orders" not in source
    assert "place_order" not in source
    assert "live_order" not in source
