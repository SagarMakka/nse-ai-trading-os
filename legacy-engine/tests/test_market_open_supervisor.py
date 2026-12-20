from __future__ import annotations

from types import SimpleNamespace

from app.startup_coordinator import RepairAction, StartupDecision, StartupState


def test_market_open_supervisor_uses_startup_coordinator(monkeypatch):
    import scripts.market_open_supervisor as supervisor

    calls: dict[str, object] = {}

    def fake_orchestrate_until_stable(*, max_steps: int, dry_run: bool):
        calls["max_steps"] = max_steps
        calls["dry_run"] = dry_run
        return StartupDecision(
            state=StartupState.FINAL30_TRADE_DATA_REPAIR_REQUIRED,
            primary_blocker="NO_DATA_READY_CANDIDATES",
            next_action="RUN_FINAL30_LTP_REFRESH",
            repair_action=RepairAction.RUN_FINAL30_LTP_REFRESH,
        )

    monkeypatch.setattr(
        "app.startup_coordinator.orchestrate_until_stable",
        fake_orchestrate_until_stable,
    )

    out = supervisor._run_coordinator_once(SimpleNamespace(coordinator_max_steps=9))

    assert calls == {"max_steps": 3, "dry_run": False}
    assert out["state"] == "FINAL30_TRADE_DATA_REPAIR_REQUIRED"
    assert out["repair_action"] == "RUN_FINAL30_LTP_REFRESH"
    assert out["next_action"] == "RUN_FINAL30_LTP_REFRESH"


def _closed_cfg():
    return SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
    )


def test_premarket_preparation_reuses_active_plane_without_duplicate_start(monkeypatch):
    import scripts.market_open_supervisor as supervisor
    from app import canonical_market_data_plane
    from scripts import nse_market_data_plane

    monkeypatch.setattr(
        canonical_market_data_plane,
        "load_active_plane_status",
        lambda: {
            "active": True,
            "heartbeat_fresh": True,
            "market_data_plane_state": "MARKET_DATA_PLANE_RUNNING",
            "identity_registry_status": "IDENTITY_REGISTRY_READY",
            "active_subscription_symbol_count": 3,
            "ingestion_queue": {"writer_thread_alive": True, "queue_overflow_count": 0, "writer_error_count": 0},
            "providers": {"DHAN": {"client_connected": True, "reader_running": True, "subscribed": ["A", "B", "C"]}},
        },
    )
    monkeypatch.setattr(supervisor, "_active_plane_trading_date", lambda _status: "2026-07-28")
    monkeypatch.setattr(supervisor, "_current_identity_registry", lambda _date: (True, None))
    monkeypatch.setattr(nse_market_data_plane, "cmd_premarket", lambda _args: (_ for _ in ()).throw(AssertionError("duplicate prewarm")))
    monkeypatch.setattr(nse_market_data_plane, "cmd_start", lambda _args: (_ for _ in ()).throw(AssertionError("duplicate start")))

    out = supervisor.prepare_market_data_before_open({"calendar_status": "PRE_MARKET", "date_ist": "2026-07-28"})
    repeated = supervisor.prepare_market_data_before_open({"calendar_status": "PRE_MARKET", "date_ist": "2026-07-28"})

    assert out["status"] == "PREMARKET_PREPARED"
    assert out["action"] == "REUSED_ACTIVE_MARKET_DATA_PLANE"
    assert repeated["status"] == "PREMARKET_PREPARED"
    assert repeated["action"] == "REUSED_ACTIVE_MARKET_DATA_PLANE"
    assert out["starts_paper_runtime"] is False
    assert out["permit_consumed"] is False


def test_premarket_preparation_runs_existing_plane_lifecycle_only_once(monkeypatch):
    import scripts.market_open_supervisor as supervisor
    from app import canonical_market_data_plane
    from scripts import nse_market_data_plane

    active_calls = iter(
        [
            {"active": False, "heartbeat_fresh": False},
            {
                "active": True,
                "heartbeat_fresh": True,
                "market_data_plane_state": "WARMING_UP",
                "identity_registry_status": "IDENTITY_REGISTRY_READY",
                "active_subscription_symbol_count": 3,
                "ingestion_queue": {"writer_thread_alive": True, "queue_overflow_count": 0, "writer_error_count": 0},
                "providers": {"DHAN": {"client_connected": True, "reader_running": True, "subscribed": ["A", "B", "C"]}},
            },
        ]
    )
    calls = []
    monkeypatch.setattr(canonical_market_data_plane, "load_active_plane_status", lambda: next(active_calls))
    monkeypatch.setattr(supervisor, "_active_plane_trading_date", lambda status: "2026-07-28" if status.get("active") else None)
    monkeypatch.setattr(supervisor, "_current_identity_registry", lambda _date: (True, None))
    monkeypatch.setattr(
        nse_market_data_plane,
        "cmd_premarket",
        lambda args: calls.append(("premarket", args.date, args.dry_run))
        or {"status": "MARKET_DATA_PLANE_PREMARKET_READY", "identity_registry": {"status": "READY"}},
    )
    monkeypatch.setattr(
        nse_market_data_plane,
        "cmd_start",
        lambda args: calls.append(("start", args.paper)) or {"status": "MARKET_DATA_PLANE_RUNNING"},
    )

    out = supervisor.prepare_market_data_before_open({"calendar_status": "PRE_MARKET_PREP", "date_ist": "2026-07-28"})

    assert out["status"] == "PREMARKET_PREPARED"
    assert calls == [("premarket", "2026-07-28", False), ("start", True)]
    assert out["starts_paper_runtime"] is False
    assert out["permit_consumed"] is False


def test_premarket_preparation_does_not_run_outside_regular_premarket(monkeypatch):
    import scripts.market_open_supervisor as supervisor

    out = supervisor.prepare_market_data_before_open({"calendar_status": "WEEKEND_CLOSED"})

    assert out == {"status": "PREMARKET_PREP_NOT_DUE", "calendar_status": "WEEKEND_CLOSED"}


def _active_plane_status(*, trading_date="2026-07-28"):
    return {
        "active": True,
        "heartbeat_fresh": True,
        "trading_date": trading_date,
        "lifecycle_generation": 12,
        "owner_pid": 4321,
        "market_data_plane_state": "MARKET_DATA_PLANE_RUNNING",
        "identity_registry_status": "IDENTITY_REGISTRY_READY",
        "active_subscription_symbol_count": 3,
        "ingestion_queue": {"writer_thread_alive": True, "queue_overflow_count": 0, "writer_error_count": 0},
        "providers": {"DHAN": {"client_connected": True, "reader_running": True, "subscribed": ["A", "B", "C"]}},
    }


def test_premarket_preparation_blocks_healthy_previous_date_plane(monkeypatch):
    import scripts.market_open_supervisor as supervisor
    from app import canonical_market_data_plane
    from scripts import nse_market_data_plane

    monkeypatch.setattr(canonical_market_data_plane, "load_active_plane_status", lambda: _active_plane_status())
    monkeypatch.setattr(supervisor, "_active_plane_trading_date", lambda _status: "2026-07-27")
    monkeypatch.setattr(supervisor, "_current_identity_registry", lambda _date: (_ for _ in ()).throw(AssertionError("identity must wait for old owner release")))
    monkeypatch.setattr(nse_market_data_plane, "cmd_premarket", lambda _args: (_ for _ in ()).throw(AssertionError("must not rewrite identity under old active owner")))
    monkeypatch.setattr(nse_market_data_plane, "cmd_start", lambda _args: (_ for _ in ()).throw(AssertionError("must not start duplicate plane")))

    out = supervisor.prepare_market_data_before_open({"calendar_status": "PRE_MARKET", "date_ist": "2026-07-28"})

    assert out["status"] == "PREMARKET_WARMING"
    assert out["active_plane_trading_date"] == "2026-07-27"
    assert out["blockers"] == ["MARKET_DATA_PLANE_TRADING_DATE_MISMATCH"]
    assert out["starts_paper_runtime"] is False
    assert out["permit_consumed"] is False


def test_same_date_active_plane_requires_current_date_identity(monkeypatch):
    import scripts.market_open_supervisor as supervisor
    from app import canonical_market_data_plane
    from scripts import nse_market_data_plane

    monkeypatch.setattr(canonical_market_data_plane, "load_active_plane_status", lambda: _active_plane_status())
    monkeypatch.setattr(supervisor, "_active_plane_trading_date", lambda _status: "2026-07-28")
    monkeypatch.setattr(supervisor, "_current_identity_registry", lambda _date: (False, "IDENTITY_REGISTRY_TRADING_DATE_MISMATCH"))
    monkeypatch.setattr(nse_market_data_plane, "cmd_premarket", lambda _args: (_ for _ in ()).throw(AssertionError("do not mutate identity while active owner holds it")))
    monkeypatch.setattr(nse_market_data_plane, "cmd_start", lambda _args: (_ for _ in ()).throw(AssertionError("do not start duplicate plane")))

    out = supervisor.prepare_market_data_before_open({"calendar_status": "PRE_MARKET", "date_ist": "2026-07-28"})

    assert out["status"] == "PREMARKET_WARMING"
    assert out["action"] == "WAIT_FOR_CURRENT_DATE_IDENTITY_PREPARATION"
    assert out["blockers"] == ["IDENTITY_REGISTRY_TRADING_DATE_MISMATCH"]


def test_old_date_plane_release_then_current_date_identity_is_prepared(monkeypatch):
    import scripts.market_open_supervisor as supervisor
    from app import canonical_market_data_plane
    from scripts import nse_market_data_plane

    states = iter([_active_plane_status(), {"active": False, "heartbeat_fresh": False}, _active_plane_status() | {"owner_pid": 5678}])
    monkeypatch.setattr(canonical_market_data_plane, "load_active_plane_status", lambda: next(states))
    monkeypatch.setattr(supervisor, "_active_plane_trading_date", lambda status: "2026-07-27" if status.get("owner_pid") == 4321 else "2026-07-28")
    monkeypatch.setattr(supervisor, "_current_identity_registry", lambda _date: (True, None))
    calls = []
    monkeypatch.setattr(
        nse_market_data_plane,
        "cmd_premarket",
        lambda args: calls.append(("premarket", args.date))
        or {"status": "MARKET_DATA_PLANE_PREMARKET_READY", "identity_registry": {"status": "READY"}},
    )
    monkeypatch.setattr(
        nse_market_data_plane,
        "cmd_start",
        lambda args: calls.append(("start", args.paper)) or {"status": "MARKET_DATA_PLANE_RUNNING"},
    )

    first = supervisor.prepare_market_data_before_open({"calendar_status": "PRE_MARKET", "date_ist": "2026-07-28"})
    second = supervisor.prepare_market_data_before_open({"calendar_status": "PRE_MARKET", "date_ist": "2026-07-28"})

    assert first["status"] == "PREMARKET_WARMING"
    assert second["status"] == "PREMARKET_PREPARED"
    assert calls == [("premarket", "2026-07-28"), ("start", True)]


def test_premarket_rejects_invalid_target_date_and_skips_weekend_holiday(monkeypatch):
    import scripts.market_open_supervisor as supervisor
    from app import canonical_market_data_plane

    monkeypatch.setattr(
        canonical_market_data_plane,
        "load_active_plane_status",
        lambda: (_ for _ in ()).throw(AssertionError("calendar exclusion must return before plane inspection")),
    )

    invalid = supervisor.prepare_market_data_before_open({"calendar_status": "PRE_MARKET", "date_ist": "not-a-date"})
    weekend = supervisor.prepare_market_data_before_open({"calendar_status": "WEEKEND_CLOSED", "date_ist": "2026-07-25"})
    holiday = supervisor.prepare_market_data_before_open({"calendar_status": "EXCHANGE_HOLIDAY", "date_ist": "2026-07-27"})

    assert invalid["status"] == "PREMARKET_PREPARATION_BLOCKED"
    assert invalid["blocker"] == "TARGET_TRADING_DATE_INVALID"
    assert weekend["status"] == "PREMARKET_PREP_NOT_DUE"
    assert holiday["status"] == "PREMARKET_PREP_NOT_DUE"


def test_active_plane_date_comes_from_matching_read_only_worker_lease(monkeypatch, tmp_path):
    import scripts.market_open_supervisor as supervisor
    from app import canonical_market_data_plane

    store = canonical_market_data_plane.CanonicalMarketDataStore(tmp_path / "plane.sqlite")
    store.initialize()
    with store.connect() as conn:
        conn.execute(
            """INSERT INTO market_data_worker_authority(
                authority_key, trading_date, generation, lease_revision, status, pid,
                process_identity, process_start_time, executable, command_identity,
                heartbeat_at, expires_at, stop_intent, stop_reason, start_token, updated_at
            ) VALUES(1, ?, 12, 4, 'ACTIVE', 4321, 'identity', 'start', 'python', 'command',
                     '2026-07-28T03:00:00+00:00', '2026-07-28T03:01:00+00:00', 0, NULL, NULL,
                     '2026-07-28T03:00:00+00:00')""",
            ("2026-07-28",),
        )
    monkeypatch.setattr(canonical_market_data_plane, "CanonicalMarketDataStore", lambda: store)
    status = {"owner_pid": 4321, "lifecycle_generation": 12}

    assert supervisor._active_plane_trading_date(status) == "2026-07-28"
    assert supervisor._active_plane_trading_date({**status, "lifecycle_generation": 11}) is None


def test_supervisor_coordinates_clean_child_shutdown_at_session_close(monkeypatch):
    import scripts.market_open_supervisor as supervisor

    calls = {"shutdown": 0}
    monkeypatch.setattr(supervisor, "load_config", _closed_cfg)
    monkeypatch.setattr(
        supervisor,
        "calendar_status",
        lambda _segment: {"market_open": False, "calendar_status": "POST_MARKET"},
    )
    monkeypatch.setattr(
        supervisor,
        "_paper_child_shutdown_state",
        lambda: {
            "open_positions_count": 0,
            "active_exposure_count": 0,
            "pending_exit_count": 0,
            "paper_exit_attention_required": False,
            "clean_close_shutdown_allowed": True,
        },
    )
    monkeypatch.setattr(
        supervisor,
        "_coordinate_paper_child_shutdown",
        lambda: calls.__setitem__("shutdown", calls["shutdown"] + 1)
        or {"status": "PAPER_SESSION_STOP_REQUESTED_SESSION_CLOSED", "shutdown_requested": True},
    )
    monkeypatch.setattr(supervisor, "_emit", lambda phase, **fields: {"phase": phase, **fields})

    out = supervisor.supervisor_once(SimpleNamespace())

    assert out["phase"] == "SESSION_CLOSED_CLEAN"
    assert out["next_safe_command"] == "NO_NEW_ENTRIES_SESSION_CLOSED"
    assert out["open_positions_count"] == 0
    assert calls["shutdown"] == 1


def test_supervisor_keeps_child_protective_with_open_or_pending_exit_attention(monkeypatch):
    import scripts.market_open_supervisor as supervisor

    monkeypatch.setattr(supervisor, "load_config", _closed_cfg)
    monkeypatch.setattr(
        supervisor,
        "calendar_status",
        lambda _segment: {"market_open": False, "calendar_status": "POST_MARKET"},
    )
    monkeypatch.setattr(
        supervisor,
        "_paper_child_shutdown_state",
        lambda: {
            "open_positions_count": 1,
            "active_exposure_count": 1,
            "pending_exit_count": 1,
            "paper_exit_attention_required": True,
            "clean_close_shutdown_allowed": False,
        },
    )
    monkeypatch.setattr(
        supervisor,
        "_coordinate_paper_child_shutdown",
        lambda: (_ for _ in ()).throw(AssertionError("protective child must not be stopped")),
    )
    monkeypatch.setattr(supervisor, "_emit", lambda phase, **fields: {"phase": phase, **fields})

    out = supervisor.supervisor_once(SimpleNamespace())

    assert out["phase"] == "SESSION_CLOSE_PROTECTION_ACTIVE"
    assert out["paper_child_shutdown"]["shutdown_requested"] is False
    assert out["paper_exit_attention_required"] is True


def test_r21_7_supervisor_running_session_evidence_is_current_and_active(monkeypatch):
    import scripts.market_open_supervisor as supervisor

    monkeypatch.setattr(
        supervisor,
        "canonical_paper_session_active",
        lambda: True,
    )

    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
    )

    symbols = [f"SYM{i:02d}" for i in range(30)]

    out = supervisor._coordinator_from_supervisor_context(
        cfg=cfg,
        cal={
            "market_open": True,
            "calendar_status": "OPEN",
        },
        provider={
            "provider_status": "PARTIAL",
            "provider_readiness_state": "PROVIDER_DATA_STALE",
            "fresh_ltp_count": 25,
            "missing_ltp_count": 5,
            "stale_ltp_count": 0,
            "fresh_candle_count": 25,
            "missing_candle_count": 5,
            "stale_candle_count": 0,
            "cooldown_active": False,
        },
        lock={
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "final_30_symbols": symbols,
        },
        final30_trade_data={
            "postflight": {
                "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
                "trade_data_ready_count": 25,
                "min_trade_ready_final30": 20,
                "exact_blocker": None,
            }
        },
        open_positions_count=0,
    )

    assert out["primary_blocker"] is None
    assert out["paper_entry_allowed"] is True
    assert out["paper_runtime_allowed"] is True
    assert out["can_start_session"] is False
    assert out["state"] != "PAPER_SESSION_START_ALLOWED"


def test_r21_7_supervisor_stopped_session_still_fails_closed(monkeypatch):
    import scripts.market_open_supervisor as supervisor

    monkeypatch.setattr(
        supervisor,
        "canonical_paper_session_active",
        lambda: False,
    )

    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
    )

    symbols = [f"SYM{i:02d}" for i in range(30)]

    out = supervisor._coordinator_from_supervisor_context(
        cfg=cfg,
        cal={
            "market_open": True,
            "calendar_status": "OPEN",
        },
        provider={
            "provider_status": "PARTIAL",
            "provider_readiness_state": "PROVIDER_DATA_STALE",
            "fresh_ltp_count": 25,
            "missing_ltp_count": 5,
            "stale_ltp_count": 0,
            "fresh_candle_count": 25,
            "missing_candle_count": 5,
            "stale_candle_count": 0,
            "cooldown_active": False,
        },
        lock={
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "final_30_symbols": symbols,
        },
        final30_trade_data={
            "postflight": {
                "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
                "trade_data_ready_count": 25,
                "min_trade_ready_final30": 20,
                "exact_blocker": None,
            }
        },
        open_positions_count=0,
    )

    assert out["paper_entry_allowed"] is False
    assert out["paper_runtime_allowed"] is False
    assert out["can_start_session"] is True
    assert out["primary_blocker"] == "SESSION_NOT_RUNNING"
