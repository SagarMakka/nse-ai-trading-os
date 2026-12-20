from __future__ import annotations


def test_choose_playbook_premarket_arms_supervisor(monkeypatch):
    from app import recovery_playbooks

    monkeypatch.setattr(recovery_playbooks, "safety_blockers", lambda: [])

    out = recovery_playbooks.choose_playbook(
        {
            "market_open": False,
            "session": {"legacy_sessions_detected": [], "duplicate_sessions_detected": False},
            "provider": {"provider_readiness_state": "PROVIDER_NOT_READY"},
            "final30": {"final_30_lock_status": "MISSING"},
            "fast_monitor": {},
        }
    )

    assert out == "HEAL_PREMARKET_ARMING"


def test_choose_playbook_provider_cache_quarantines(monkeypatch):
    from app import recovery_playbooks

    monkeypatch.setattr(recovery_playbooks, "safety_blockers", lambda: [])

    out = recovery_playbooks.choose_playbook(
        {
            "market_open": True,
            "session": {"legacy_sessions_detected": [], "duplicate_sessions_detected": False},
            "provider": {"provider_readiness_state": "PROVIDER_STALE_CACHE_ONLY"},
            "final30": {"final_30_lock_status": "MISSING"},
            "fast_monitor": {},
        }
    )

    assert out == "HEAL_STALE_MARKET_CACHE"


def test_choose_playbook_prefers_final30_trade_data_repair_for_locked_gap(monkeypatch):
    from app import recovery_playbooks

    monkeypatch.setattr(recovery_playbooks, "safety_blockers", lambda: [])

    out = recovery_playbooks.choose_playbook(
        {
            "market_open": True,
            "session": {"legacy_sessions_detected": [], "duplicate_sessions_detected": False},
            "provider": {"provider_readiness_state": "PROVIDER_FAILED", "provider_status": "NO_DATA"},
            "final30": {
                "final_30_lock_status": "LOCKED",
                "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
                "exact_blocker": "NO_DATA_READY_CANDIDATES",
            },
            "fast_monitor": {},
        }
    )

    assert out == "HEAL_FINAL30_TRADE_DATA_PARTIAL"


def test_choose_playbook_keeps_true_external_provider_blocker_first(monkeypatch):
    from app import recovery_playbooks

    monkeypatch.setattr(recovery_playbooks, "safety_blockers", lambda: [])

    out = recovery_playbooks.choose_playbook(
        {
            "market_open": True,
            "session": {"legacy_sessions_detected": [], "duplicate_sessions_detected": False},
            "provider": {
                "provider_readiness_state": "PROVIDER_AUTH_FAILED",
                "provider_status": "DHAN_TOKEN_UNAUTHORIZED",
            },
            "final30": {
                "final_30_lock_status": "LOCKED",
                "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
                "exact_blocker": "NO_DATA_READY_CANDIDATES",
            },
            "fast_monitor": {},
        }
    )

    assert out == "HEAL_PROVIDER_WARMUP"


def test_final30_trade_data_playbook_executes_coordinator_ltp_refresh(monkeypatch):
    from app import recovery_playbooks
    from app.startup_coordinator import RepairAction, StartupDecision, StartupEvidence, StartupState

    evidence = StartupEvidence(
        trading_date="2026-07-03",
        market_open=True,
        market_phase="OPEN",
        provider_status="OK",
        provider_readiness_state="CORE_DATA_READY",
        final30_lock_status="LOCKED",
        final30_count=30,
        final30_symbols=[f"SYM{i:02d}" for i in range(30)],
        fresh_ltp_count=0,
        missing_ltp_count=30,
        stale_ltp_count=30,
        fresh_candle_count=30,
        trade_data_ready_count=0,
        trade_data_blocker="NO_DATA_READY_CANDIDATES",
    )
    before = StartupDecision(
        state=StartupState.FINAL30_TRADE_DATA_REPAIR_REQUIRED,
        primary_blocker="NO_DATA_READY_CANDIDATES",
        next_action="RUN_FINAL30_LTP_REFRESH",
        repair_action=RepairAction.RUN_FINAL30_LTP_REFRESH,
    )
    after = StartupDecision(
        state=StartupState.PAPER_SESSION_START_ALLOWED,
        allowed=True,
        paper_runtime_allowed=True,
        can_start_session=True,
        next_action="START_PAPER_SESSION",
        repair_action=RepairAction.START_PAPER_SESSION,
    )
    calls: dict[str, object] = {}

    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr("app.config.load_config", lambda: object())
    monkeypatch.setattr("app.startup_coordinator.collect_startup_evidence", lambda cfg=None: evidence)
    monkeypatch.setattr("app.startup_coordinator.decide_startup_state", lambda row: before)
    monkeypatch.setattr("app.startup_coordinator.select_repair_action", lambda decision: RepairAction.RUN_FINAL30_LTP_REFRESH)

    def fake_execute(action, row, dry_run=False):
        calls["action"] = action
        calls["symbols"] = list(row.final30_symbols)
        return {"status": "FINAL30_LTP_REFRESH_OK"}

    monkeypatch.setattr("app.startup_coordinator.execute_repair_action", fake_execute)
    monkeypatch.setattr("app.startup_coordinator.revalidate_after_repair", lambda repair_result=None, previous_evidence=None: after)

    out = recovery_playbooks.heal_final30_trade_data_partial(
        {
            "provider": {"provider_status": "OK", "provider_readiness_state": "CORE_DATA_READY"},
            "final30": {
                "final_30_lock_status": "LOCKED",
                "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
                "exact_blocker": "NO_DATA_READY_CANDIDATES",
            },
        },
        no_heal=False,
    )

    assert calls["action"] == RepairAction.RUN_FINAL30_LTP_REFRESH
    assert len(calls["symbols"]) == 30
    assert out.status == "SUCCESS"
    assert out.action == "RUN_FINAL30_LTP_REFRESH"


def test_final30_playbook_retries_when_provider_not_fresh():
    from app.recovery_playbooks import heal_final30_missing

    out = heal_final30_missing({"provider": {"provider_readiness_state": "PROVIDER_PARTIAL_FRESH", "next_retry_time": "later"}}, no_heal=False)

    assert out.status == "WAIT_RETRY"
    assert out.action == "WAIT_FOR_PROVIDER_FRESH_DATA"


def test_final30_trade_data_playbook_runs_bounded_ltp_repair_when_provider_failed(monkeypatch):
    from types import SimpleNamespace
    from app import recovery_playbooks
    import app.config as config
    import app.final30_hydration as hydration

    monkeypatch.setattr(recovery_playbooks, "safety_blockers", lambda: [])
    monkeypatch.setattr(config, "load_config", lambda: SimpleNamespace())
    monkeypatch.setattr(
        hydration,
        "hydrate_or_replace_final30",
        lambda cfg, no_heal=False: {
            "status": "FINAL30_TRADE_DATA_READY",
            "action": "FINAL30_BOUNDED_LTP_REFRESH",
            "full_scan_used": False,
        },
    )

    out = recovery_playbooks.heal_final30_trade_data_partial(
        {
            "provider": {"provider_readiness_state": "PROVIDER_FAILED", "provider_status": "NO_DATA"},
            "final30": {
                "final_30_lock_status": "LOCKED",
                "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
                "exact_blocker": "NO_DATA_READY_CANDIDATES",
            },
        },
        no_heal=False,
    )

    assert out.status == "SUCCESS"
    assert out.action == "FINAL30_BOUNDED_LTP_REFRESH"
    assert out.details["full_scan_used"] is False


def test_final30_trade_data_playbook_waits_for_auth_or_rate_limit():
    from app.recovery_playbooks import heal_final30_trade_data_partial

    out = heal_final30_trade_data_partial(
        {
            "provider": {
                "provider_readiness_state": "PROVIDER_AUTH_FAILED",
                "provider_status": "DHAN_TOKEN_UNAUTHORIZED",
                "next_retry_time": "later",
            },
            "final30": {
                "final_30_lock_status": "LOCKED",
                "final30_trade_data_status": "FINAL30_NOT_TRADE_READY",
            },
        },
        no_heal=False,
    )

    assert out.status == "WAIT_RETRY"
    assert out.action == "WAIT_FOR_PROVIDER_GLOBAL_READY"


def test_auto_approval_false_is_explicit_blocker():
    from app.recovery_playbooks import heal_paper_auto_approval_ambiguity

    out = heal_paper_auto_approval_ambiguity({"paper_auto_approval": {"configured": False}}, no_heal=False)

    assert out.action == "WAIT_FOR_SAFE_DAILY_STARTUP"
    assert out.reason == "PAPER_AUTO_APPROVAL_MANAGED_BY_NSE_START"
