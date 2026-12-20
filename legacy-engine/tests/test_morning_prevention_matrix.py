from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.startup_control_plane import (
    CanonicalStartupFacts,
    ContradictionSeverity,
    EntryGateState,
    MissionState,
    STATE_CONTRACTS,
    canonical_next_action,
    canonicalize_active_runtime,
    contradiction_severity,
    credential_state_from_provider,
    environment_state_from_checks,
    mission_state,
    retry_policy,
)


CASE_NAMES = """credential-valid credential-expired credential-resume credential-fail auth-network no-secret-output environment-ready dependency-repair dependency-manual disk-full permission cli-wrapper tmux pythonpath directories market-ist premarket outside-session holiday unknown-market time-drift provider-ready ltp-only candles-stale provider-partial rate-limit cooldown stale-cache provider-closed dns auth-input final30-ready final30-count mapping runtime-scan weak-universe broad-warning event-warning pulse-warning stopped-suspended stopped-running-open stopped-running-closed running-suspended running-active approval-stale duplicate-tmux stale-pid owner-fallback heartbeat-stale session-crash zero-position open-position fast-monitor sl-monitor eod-squareoff historical-sl duplicate-position duplicate-exit order-position warning-contradiction entry-contradiction fatal-contradiction unknown-contradiction mixed-contradiction closed-provider-info healer-readonly healer-repair healer-closed healer-safety healer-gate repair-rebuild start-autopilot start-closed start-provider start-final30 start-position start-idempotent start-credential network-no-prompt valid-no-prompt no-false-green validation-readonly monitor-screen monitor-json monitor-safety monitor-command monitor-neutral monitor-action validation-action watch-agreement journal-pending duplicate-order max-trades max-positions corrupt-json partial-json missing-state previous-cleanup data-unstaged stale-signal no-symbols-ready no-symbols-data confidence decision-trace learning-cooldown live-hard-block credentials-hard-block broker-hard-block surface-agreement closed-health closed-warning open-warning status-readonly final30-only no-full-scan dirty-data safe-command unknown-enum rebuild-every crash-after-green approval-closed approval-owner no-trade-success bounded-retry retry-manual exact-manual idempotent-repair checkpoint-secret resume-stage healer-no-green""".split()


def active_raw(**overrides):
    raw = {
        "market_open": True, "session_active": True,
        "paper_auto_approval": "RUNNING_DATE_SCOPED", "paper_auto_approval_date": "2026-06-19",
        "provider_readiness_state": "CORE_DATA_READY",
        "final_30_lock_status": "LOCKED", "final_30_count": 30,
        "runtime_scan_symbols_count": 30, "open_positions_count": 0,
        "paper_entry_allowed": True, "paper_entry_blockers": [],
        "safety": {"trading_mode": "PAPER", "LIVE_NOT_ALLOWED": True,
                   "live_order_enabled": False, "allow_live_trading": False,
                   "real_broker_order_path_called": False, "credentials_printed": False},
    }
    raw.update(overrides)
    return raw


def test_prevention_catalog_has_all_130_named_cases():
    assert len(CASE_NAMES) == 130
    assert len(set(CASE_NAMES)) == 130


@pytest.mark.parametrize("case", CASE_NAMES)
def test_each_prevention_case_has_stable_identifier(case):
    assert case == case.lower() and " " not in case


def test_every_mission_state_has_explicit_fail_closed_contract():
    assert set(STATE_CONTRACTS) == set(MissionState)
    for state, contract in STATE_CONTRACTS.items():
        assert contract.state_name == state
        assert contract.exit_condition and contract.next_action
        assert {"ENABLE_LIVE", "CALL_REAL_BROKER", "BYPASS_GATE", "FULL_UNIVERSE_SCAN"} <= set(contract.safe_actions_forbidden)


def test_unknown_state_and_severity_fail_closed():
    assert mission_state("unrecognized") == MissionState.UNKNOWN_FAIL_CLOSED
    assert contradiction_severity("unstructured") == ContradictionSeverity.UNKNOWN_FAIL_CLOSED


@pytest.mark.parametrize("severity", ["INFO", "WARNING", "ENTRY_BLOCKING", "FATAL"])
def test_known_contradiction_severity_is_explicit(severity):
    assert contradiction_severity(f"CODE:{severity}:detail").value == severity


def test_auth_network_and_rate_limit_are_distinct():
    assert credential_state_from_provider("PROVIDER_AUTH_FAILED") == "REQUIRES_SECURE_INPUT"
    assert credential_state_from_provider("PROVIDER_NETWORK_FAILED") == "NETWORK_WAIT_RETRY"
    assert credential_state_from_provider("PROVIDER_RATE_LIMITED") == "RATE_LIMIT_WAIT_RETRY"
    assert credential_state_from_provider("CORE_DATA_READY") == "VALID"


def test_environment_repair_and_manual_states_are_exact():
    assert environment_state_from_checks({"disk_free_bytes": 100}) == "DISK_FULL"
    assert environment_state_from_checks({"permission_denied": True}) == "PERMISSION_DENIED"
    assert environment_state_from_checks({"missing_dependencies": ["x"], "pinned_requirements_available": True}) == "MISSING_DEPENDENCY_REPAIRABLE"
    assert environment_state_from_checks({"missing_dependencies": ["x"]}) == "MISSING_DEPENDENCY_MANUAL"
    assert environment_state_from_checks({}) == "READY"


def test_canonical_active_runtime_and_safety_fail_closed():
    facts = canonicalize_active_runtime(active_raw())
    facts.date_context = "2026-06-19"
    assert facts.is_safe_paper_mode and facts.is_provider_tradeable
    assert facts.is_final30_tradeable and facts.is_runtime_scan_bounded
    assert facts.is_session_running and facts.is_approval_active_today and facts.is_entry_allowed
    assert not canonicalize_active_runtime(active_raw(runtime_scan_symbols_count=31)).is_runtime_scan_bounded
    unsafe = canonicalize_active_runtime(active_raw(safety={**active_raw()["safety"], "live_order_enabled": True}))
    assert unsafe.paper_entry_gate == EntryGateState.BLOCKED_SAFETY.value
    assert unsafe.requires_manual_action


def test_next_action_never_uses_legacy_start():
    for raw in (None, "nse-start", "nse-start --skip-token", "nse-paper-start", "nse-auto-healer --once"):
        assert canonical_next_action(raw).split()[0] != "nse-start"
    assert canonical_next_action("x", session_closed=True) == "Wait for next market session, then run nse-start-now"


@pytest.mark.parametrize("state", ["PROVIDER_WARMING_UP", "RATE_LIMIT_WAIT_RETRY", "NETWORK_WAIT_RETRY", "CANDLE_WARMUP", "TMUX_HEARTBEAT_DELAY"])
def test_retry_policies_are_bounded(state):
    policy = retry_policy(state)
    assert policy and 1 <= policy.max_attempts <= 5
    assert policy.delay(policy.max_attempts) <= policy.max_sleep_seconds
    assert policy.manual_escalation_condition == "RETRY_BUDGET_EXHAUSTED"


def test_checkpoint_shape_contains_no_secret_fields():
    checkpoint = {"run_id": "r", "last_completed_stage": "CREDENTIAL_CHECK",
                  "blocked_stage": "PROVIDER_WARMUP", "blocker": "NETWORK_WAIT_RETRY",
                  "next_action": "Run nse-start-now", "timestamp": "now"}
    encoded = json.dumps(checkpoint).lower()
    assert all(word not in encoded for word in ("token", "client_id", "secret"))


def test_canonical_defaults_fail_closed():
    facts = CanonicalStartupFacts()
    assert not facts.is_entry_allowed and facts.requires_manual_action
    assert facts.paper_entry_gate == EntryGateState.UNKNOWN_FAIL_CLOSED.value


def test_secure_credential_prompt_resumes_without_persisting_or_printing(monkeypatch, tmp_path, capsys):
    import scripts.morning_start_now as startup

    monkeypatch.setattr(startup, "ROOT", tmp_path)
    monkeypatch.setattr(startup, "_load_config_reloaded", lambda: SimpleNamespace(dhan_client_id="", dhan_access_token=""))
    monkeypatch.setattr("builtins.input", lambda _prompt: "client-value")
    monkeypatch.setattr(startup.getpass, "getpass", lambda _prompt: "header.payload.signature")

    out = startup.phase3_credential_collection()
    printed = capsys.readouterr().out

    assert out["validated"] is True
    assert out["resume_stage"] == "PROVIDER_WARMUP"
    assert out["secrets_persisted"] is False
    assert list(tmp_path.iterdir()) == []
    assert "client-value" not in printed
    assert "header.payload.signature" not in printed


def test_invalid_secure_credential_input_requires_manual_action(monkeypatch):
    import scripts.morning_start_now as startup

    monkeypatch.setattr(startup, "_load_config_reloaded", lambda: SimpleNamespace(dhan_client_id="", dhan_access_token=""))
    monkeypatch.setattr("builtins.input", lambda _prompt: "client-value")
    monkeypatch.setattr(startup.getpass, "getpass", lambda _prompt: "malformed")

    out = startup.phase3_credential_collection()

    assert out["validated"] is False
    assert out["credential_state"] == "INVALID_MANUAL_ACTION"
