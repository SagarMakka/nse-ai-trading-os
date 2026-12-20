import json
import time
from types import SimpleNamespace

from app import storage


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_client_id="client",
        dhan_access_token="header.payload.signature",
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        data_provider="DHAN",
        symbols=["RELIANCE", "INFY"],
        data_warmup_core_symbols=["RELIANCE", "INFY"],
        data_warmup_max_symbols_startup=2,
        min_core_eligible_symbols=1,
        min_core_candle_ready_symbols=1,
        data_warmup_full_universe_enabled=False,
        candle_interval="5minute",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _preflight(**overrides):
    base = {
        "final_preflight_status": "PAPER_PREFLIGHT_READY",
        "risk_status": "PASS",
        "compliance_status": "PASS",
        "scope_status": "PASS",
        "calendar_status": "MARKET_OPEN",
        "data_freshness_status": "READY",
        "issue_runner_status": "OK",
    }
    base.update(overrides)
    return base


def _no_trade_board(**overrides):
    base = {
        "final_decision": "NO_TRADE",
        "blocking_rule": "META_SELECTOR_NO_TRADE",
        "selected_strategy": "NO_TRADE",
        "selected_symbol": None,
        "candidate_id": None,
        "no_trade_reason": "NO_CURRENT_STRATEGY_CANDIDATE",
        "risk_status": "PASS",
        "compliance_status": "PASS",
        "capital_verdict": "PASS",
        "active_position": False,
        "stale_data_status": "FRESH",
    }
    base.update(overrides)
    return base


def _freshness(**overrides):
    base = {
        "provider_status": "OK",
        "cooldown_active": False,
        "data_ready_for_strategy": True,
        "data_ready_for_paper_cycle": True,
        "eligible_symbols_count": 6,
        "missing_ltp_count": 0,
        "missing_candle_count": 0,
        "core_ltp_ready_count": 6,
        "core_candle_ready_count": 6,
        "candle_ready_symbols_count": 6,
        "total_symbols_loaded": 6,
        "min_core_eligible_symbols": 1,
        "min_core_candle_ready_symbols": 1,
        "required_candle_count": 1,
        "available_candle_count": 6,
        "candle_coverage_ratio": 1.0,
        "minimum_required_for_strategy": 1,
        "rejection_reasons": {},
    }
    base.update(overrides)
    return base


def test_market_open_data_ready_no_setup_is_not_technical_blocker(monkeypatch):
    import app.self_heal as sh
    import app.dhan_broker as dhan_broker

    calls = {"dhan_order": 0}

    def _fail_live_order(*args, **kwargs):
        calls["dhan_order"] += 1
        raise AssertionError("real broker order path must not be called")

    monkeypatch.setattr(dhan_broker, "place_order", _fail_live_order)
    monkeypatch.setattr(sh, "load_config", lambda: _cfg())
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: _preflight())
    monkeypatch.setattr(sh, "decision_board", lambda: _no_trade_board())
    monkeypatch.setattr(sh, "market_context", lambda cfg: {"freshness": _freshness()})
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": []})

    out = sh.trade_blockers()
    assert out["status"] == "NO_VALID_SETUP_BUT_SYSTEM_READY"
    assert out["provider_blockers"] == []
    assert out["data_blockers"] == []
    assert out["candle_blockers"] == []
    assert out["live_blockers"] == []
    assert calls["dhan_order"] == 0


def test_market_open_missing_required_candles_remains_technical_blocker(monkeypatch):
    import app.self_heal as sh

    monkeypatch.setattr(sh, "load_config", lambda: _cfg())
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: _preflight(data_freshness_status="BLOCKED"))
    monkeypatch.setattr(sh, "decision_board", lambda: _no_trade_board(no_trade_reason="CANDLES_MISSING"))
    monkeypatch.setattr(
        sh,
        "market_context",
        lambda cfg: {
            "freshness": _freshness(
                data_ready_for_strategy=False,
                data_ready_for_paper_cycle=False,
                eligible_symbols_count=0,
                missing_candle_count=2,
                core_ltp_ready_count=2,
                core_candle_ready_count=0,
                candle_ready_symbols_count=0,
                total_symbols_loaded=2,
                min_core_candle_ready_symbols=1,
                required_candle_count=1,
                available_candle_count=0,
                candle_coverage_ratio=0.0,
                minimum_required_for_strategy=1,
                rejection_reasons={"missing_candle": 2},
            )
        },
    )
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": []})

    out = sh.trade_blockers()
    assert out["status"] == "DATA_NOT_READY_CANDLES"
    assert "MISSING_CANDLES:2" in out["candle_blockers"]


def test_partial_candles_above_strategy_minimum_is_safe_no_trade(monkeypatch):
    import app.self_heal as sh
    import app.dhan_broker as dhan_broker

    calls = {"dhan_order": 0}
    monkeypatch.setattr(dhan_broker, "place_order", lambda *a, **k: calls.__setitem__("dhan_order", calls["dhan_order"] + 1))
    monkeypatch.setattr(sh, "load_config", lambda: _cfg(min_core_candle_ready_symbols=3))
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: _preflight(data_freshness_status="READY"))
    monkeypatch.setattr(sh, "decision_board", lambda: _no_trade_board(no_trade_reason="NO_STRATEGY_SETUP"))
    monkeypatch.setattr(
        sh,
        "market_context",
        lambda cfg, cache_only=False: {
            "freshness": _freshness(
                data_ready_for_strategy=True,
                data_ready_for_paper_cycle=True,
                eligible_symbols_count=44,
                missing_ltp_count=6,
                missing_candle_count=6,
                core_ltp_ready_count=10,
                core_candle_ready_count=44,
                candle_ready_symbols_count=44,
                total_symbols_loaded=50,
                min_core_eligible_symbols=3,
                min_core_candle_ready_symbols=3,
                required_candle_count=3,
                available_candle_count=44,
                candle_coverage_ratio=0.88,
                minimum_required_for_strategy=3,
                rejection_reasons={"missing_candle": 6, "missing_ltp": 6},
            )
        },
    )
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": []})

    out = sh.trade_blockers()
    assert out["status"] == "NO_VALID_SETUP_BUT_SYSTEM_READY"
    assert out["candle_blockers"] == []
    assert out["data_blockers"] == []
    assert out["available_candle_count"] == 44
    assert out["required_candle_count"] == 3
    assert calls["dhan_order"] == 0


def test_candle_classifier_partial_44_of_50_required_3_is_strategy_ready():
    from app.status_taxonomy import classify_candle_readiness

    out = classify_candle_readiness(
        {
            "available_candle_count": 44,
            "required_candle_count": 3,
            "total_symbols_loaded": 50,
            "missing_candle_count": 6,
        }
    )
    assert out["status"] in {"CANDLES_PARTIAL_STRATEGY_READY", "PARTIAL_CANDLES_OK", "PASS"}
    assert out["status"] != "CANDLES_MISSING"
    assert out["candle_strategy_ready"] is True
    assert "PARTIAL_CANDLE_COVERAGE" in out["warnings"]


def test_candle_classifier_exact_3_of_50_required_3_is_strategy_ready():
    from app.status_taxonomy import classify_candle_readiness

    out = classify_candle_readiness(
        {
            "available_candle_count": 3,
            "required_candle_count": 3,
            "total_symbols_loaded": 50,
            "missing_candle_count": 47,
        }
    )
    assert out["status"] in {"CANDLES_PARTIAL_STRATEGY_READY", "PARTIAL_CANDLES_OK", "PASS"}
    assert out["candle_strategy_ready"] is True
    assert "PARTIAL_CANDLE_COVERAGE" in out["warnings"]


def test_candle_classifier_2_of_50_required_3_blocks():
    from app.status_taxonomy import classify_candle_readiness

    out = classify_candle_readiness(
        {
            "available_candle_count": 2,
            "required_candle_count": 3,
            "total_symbols_loaded": 50,
            "missing_candle_count": 48,
        }
    )
    assert out["status"] == "DATA_NOT_READY_CANDLES"
    assert out["candle_strategy_ready"] is False


def test_candle_classifier_zero_candles_blocks():
    from app.status_taxonomy import classify_candle_readiness

    out = classify_candle_readiness(
        {
            "available_candle_count": 0,
            "required_candle_count": 3,
            "total_symbols_loaded": 50,
            "missing_candle_count": 50,
        }
    )
    assert out["status"] == "DATA_NOT_READY_CANDLES"
    assert out["candle_strategy_ready"] is False


def test_exact_minimum_partial_candles_is_safe_no_trade(monkeypatch):
    import app.self_heal as sh

    monkeypatch.setattr(sh, "load_config", lambda: _cfg(min_core_candle_ready_symbols=3))
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: _preflight(data_freshness_status="READY"))
    monkeypatch.setattr(sh, "decision_board", lambda: _no_trade_board(no_trade_reason="NO_STRATEGY_SETUP"))
    monkeypatch.setattr(
        sh,
        "market_context",
        lambda cfg, cache_only=False: {
            "freshness": _freshness(
                data_ready_for_strategy=False,
                data_ready_for_paper_cycle=False,
                eligible_symbols_count=3,
                missing_ltp_count=0,
                missing_candle_count=47,
                core_ltp_ready_count=3,
                core_candle_ready_count=3,
                candle_ready_symbols_count=3,
                total_symbols_loaded=50,
                min_core_eligible_symbols=3,
                min_core_candle_ready_symbols=3,
                required_candle_count=3,
                available_candle_count=3,
                candle_coverage_ratio=0.06,
                minimum_required_for_strategy=3,
                rejection_reasons={"missing_candle": 47},
            )
        },
    )
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": []})

    out = sh.trade_blockers()
    assert out["status"] == "NO_VALID_SETUP_BUT_SYSTEM_READY"
    assert out["candle_blockers"] == []
    assert "PARTIAL_CANDLE_COVERAGE:47" in out["warnings"]


def test_stale_no_trade_board_with_ready_data_is_warning_not_runtime_blocker(monkeypatch):
    import app.self_heal as sh

    monkeypatch.setattr(sh, "load_config", lambda: _cfg(min_core_candle_ready_symbols=3))
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: _preflight(data_freshness_status="READY"))
    monkeypatch.setattr(sh, "decision_board", lambda: _no_trade_board(no_trade_reason="NO_STRATEGY_SETUP", stale_data_status="STALE"))
    monkeypatch.setattr(
        sh,
        "market_context",
        lambda cfg, cache_only=False: {
            "freshness": _freshness(
                data_ready_for_strategy=True,
                data_ready_for_paper_cycle=True,
                eligible_symbols_count=44,
                missing_candle_count=6,
                core_ltp_ready_count=10,
                core_candle_ready_count=44,
                candle_ready_symbols_count=44,
                total_symbols_loaded=50,
                min_core_eligible_symbols=3,
                min_core_candle_ready_symbols=3,
                required_candle_count=3,
                available_candle_count=44,
                candle_coverage_ratio=0.88,
                minimum_required_for_strategy=3,
                rejection_reasons={"missing_candle": 6},
            )
        },
    )
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": []})

    out = sh.trade_blockers()
    assert out["status"] == "NO_VALID_SETUP_BUT_SYSTEM_READY"
    assert out["stale_state_blockers"] == []
    assert "STALE_NO_TRADE_BOARD" in out["warnings"]


def test_below_minimum_candles_blocks(monkeypatch):
    import app.self_heal as sh

    monkeypatch.setattr(sh, "load_config", lambda: _cfg(min_core_candle_ready_symbols=3))
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: _preflight(data_freshness_status="BLOCKED"))
    monkeypatch.setattr(sh, "decision_board", lambda: _no_trade_board(no_trade_reason="CANDLES_MISSING"))
    monkeypatch.setattr(
        sh,
        "market_context",
        lambda cfg, cache_only=False: {
            "freshness": _freshness(
                data_ready_for_strategy=False,
                data_ready_for_paper_cycle=False,
                eligible_symbols_count=2,
                missing_candle_count=48,
                core_ltp_ready_count=10,
                core_candle_ready_count=2,
                candle_ready_symbols_count=2,
                total_symbols_loaded=50,
                min_core_candle_ready_symbols=3,
                required_candle_count=3,
                available_candle_count=2,
                candle_coverage_ratio=0.04,
                minimum_required_for_strategy=3,
                rejection_reasons={"missing_candle": 48},
            )
        },
    )
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": []})
    assert sh.trade_blockers()["status"] == "DATA_NOT_READY_CANDLES"


def test_unsafe_live_flags_remain_technical_blocker(monkeypatch):
    import app.self_heal as sh

    monkeypatch.setattr(sh, "load_config", lambda: _cfg(allow_live_trading=True))
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: _preflight())
    monkeypatch.setattr(sh, "decision_board", lambda: _no_trade_board())
    monkeypatch.setattr(sh, "market_context", lambda cfg: {"freshness": _freshness()})
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": []})

    out = sh.trade_blockers()
    assert out["status"] == "SAFETY_BLOCKER_LIVE_FLAGS"
    assert out["live_blockers"] == ["LIVE_FLAGS_NOT_BLOCKED"]


def test_status_summary_readiness_fallback_uses_self_heal_classifier(monkeypatch):
    import app.self_heal as sh
    import scripts.status_summary as summary

    monkeypatch.setattr(sh, "paper_readiness", lambda: {"paper_readiness_status": "NO_VALID_SETUP_BUT_SYSTEM_READY"})
    out = summary._local_fallback("/paperclip/paper-readiness", "api unavailable")
    assert out["paper_readiness_status"] == "NO_VALID_SETUP_BUT_SYSTEM_READY"


def test_paper_readiness_cached_path_is_bounded_and_skips_universe_scan(monkeypatch):
    import app.self_heal as sh
    import app.universe as universe

    def _fail_scan():
        raise AssertionError("readiness must not scan master CSV")

    monkeypatch.setattr(universe, "_read_master_rows", _fail_scan)
    monkeypatch.setattr(sh, "load_config", lambda: _cfg())
    monkeypatch.setattr(sh, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "MARKET_OPEN", "market_session_status": "MARKET_OPEN"})
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": [], "final_agent_consensus": "NO_TRADE"})
    monkeypatch.setattr(sh, "read_json", lambda name, default=None: {"enabled": False, "status": "STOPPED"} if name == "war_room_paper_auto_approval.json" else _no_trade_board() if name == "war_room_decision_board.json" else default)
    monkeypatch.setattr(
        sh,
        "market_context",
        lambda cfg, cache_only=False: {
            "freshness": _freshness(provider_status="OK", cache_age_seconds=1),
        },
    )
    started = time.monotonic()
    out = sh.paper_readiness()
    assert int((time.monotonic() - started) * 1000) < 2000
    assert out["paper_readiness_status"] == "NO_VALID_SETUP_BUT_SYSTEM_READY"
    assert out["data_source"] == "cached_readiness"


def test_missing_ltp_maps_precisely(monkeypatch):
    import app.self_heal as sh

    monkeypatch.setattr(sh, "load_config", lambda: _cfg())
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: _preflight(data_freshness_status="BLOCKED"))
    monkeypatch.setattr(sh, "decision_board", lambda: _no_trade_board(no_trade_reason="MISSING_LTP"))
    monkeypatch.setattr(
        sh,
        "market_context",
        lambda cfg, cache_only=False: {
            "freshness": _freshness(
                data_ready_for_strategy=False,
                data_ready_for_paper_cycle=False,
                eligible_symbols_count=0,
                missing_ltp_count=2,
                core_ltp_ready_count=0,
                fresh_symbols_count=0,
                min_core_eligible_symbols=1,
                rejection_reasons={"missing_ltp": 2},
            )
        },
    )
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": []})
    assert sh.trade_blockers()["status"] == "DATA_NOT_READY_LTP"


def test_provider_timeout_maps_precisely():
    from app.self_heal import classify_paper_status

    groups = {k: [] for k in ["market_blockers", "provider_blockers", "data_blockers", "liquidity_blockers", "candle_blockers", "strategy_blockers", "agent_blockers", "risk_blockers", "compliance_blockers", "capital_blockers", "execution_blockers", "stale_state_blockers", "paperclip_blockers", "live_blockers", "warnings"]}
    groups["provider_blockers"] = ["PROVIDER_TIMEOUT"]
    assert classify_paper_status(groups, {}, {}) == "PROVIDER_TIMEOUT"


def test_self_heal_wrong_root_blocks():
    from app.self_heal import check_project_root

    out = check_project_root("/opt/paperclipai")
    assert out["status"] == "BLOCKED"
    assert "BLOCKED_WRONG_PROJECT_ROOT_OPT_PAPERCLIPAI" in out["blockers"]


def test_self_heal_status_structured(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.self_heal as sh

    monkeypatch.setattr(sh, "load_config", lambda: _cfg())
    monkeypatch.setattr(sh, "runtime_health", lambda route_paths=None: {"runtime_status": "RUNTIME_OK", "missing_routes": [], "blockers": []})
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: {"final_preflight_status": "PAPER_PREFLIGHT_READY", "risk_status": "PASS", "compliance_status": "PASS", "scope_status": "PASS", "calendar_status": "MARKET_OPEN", "data_freshness_status": "READY"})
    monkeypatch.setattr(sh, "readiness_matrix", lambda: {"final_status": "PAPER_ONLY_SAFE"})
    monkeypatch.setattr(sh, "loophole_report", lambda: {"loophole_report_status": "OK"})
    storage.write_json("dhan_market_snapshot.json", {"data_ready_for_strategy": True, "reason": "CORE_DATA_READY", "candle_count": 2})
    out = sh.run_total_audit()
    assert "self_heal_status" in out
    assert out["can_consider_live_readiness"] is False
    assert out["can_start_paper_auto_approval"] is False


def test_self_heal_endpoint_exists(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.api_server as api

    monkeypatch.setattr(api, "run_total_audit", lambda: {"self_heal_status": "PASS", "critical_blockers": [], "warnings": []})
    resp = api.paperclip_self_heal_status()
    body = json.loads(resp.body.decode())
    assert body["self_heal_status"] == "PASS"


def test_codex_launcher_docs_exist():
    from pathlib import Path

    assert Path("scripts/nse_codex_launcher.sh").exists()
    assert Path("docs/CODEX_LAUNCH_RUNBOOK.md").exists()
    assert "codex --cd /root/nse-trading-engine" in Path("docs/CODEX_LAUNCH_RUNBOOK.md").read_text()


def test_corrupt_json_state_is_safe_blocker(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    from app.self_heal import check_state_files

    (tmp_path / "orders.json").write_text("{bad json")
    out = check_state_files()
    assert out["status"] == "BLOCKED"
    assert any("orders.json:CORRUPT_JSON" in blocker for blocker in out["blockers"])


def test_dhan_force_does_not_bypass_cooldown(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import app.dhan_market_data as dhan
    from datetime import datetime, timedelta, timezone

    dhan.reset_dhan_ltp_runtime_state()
    storage.write_json("dhan_provider_state.json", {"cooldown_until": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()})
    calls = {"count": 0}

    def _post(*args, **kwargs):
        calls["count"] += 1
        raise AssertionError("Dhan should not be called during cooldown")

    monkeypatch.setattr(dhan.requests, "post", _post)
    monkeypatch.setattr(dhan, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "MARKET_OPEN", "market_session_status": "MARKET_OPEN", "market_open": True})
    out = dhan.get_dhan_ltp_snapshot(["RELIANCE"], _cfg(), force_refresh=True)
    assert calls["count"] == 0
    assert out["provider_failure_reason"] == "PROVIDER_COOLDOWN_ACTIVE"


def test_trade_blockers_has_broad_universe_diagnostics_section(monkeypatch):
    """trade_blockers() output includes broad_universe_diagnostics, active_universe_validation, final30_runtime_readiness."""
    import app.self_heal as sh

    monkeypatch.setattr(sh, "load_config", lambda: _cfg())
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: _preflight())
    monkeypatch.setattr(sh, "decision_board", lambda: _no_trade_board())
    monkeypatch.setattr(sh, "market_context", lambda cfg: {"freshness": _freshness()})
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": []})
    monkeypatch.setattr(sh, "final_30_lock_status", lambda: {
        "final_30_lock_status": "LOCKED",
        "final_30_health": "HEALTHY",
        "final_30_count": 30,
        "final_30_symbols": ["STOCK001", "STOCK002"],
    })

    out = sh.trade_blockers()

    assert "broad_universe_diagnostics" in out
    assert out["broad_universe_diagnostics"]["status"] == "NOT_SCANNED_BY_DESIGN"
    assert "active_universe_validation" in out
    assert "final30_runtime_readiness" in out
    assert out["final30_runtime_readiness"]["locked"] is True
    assert out["final30_runtime_readiness"]["healthy"] is True
    assert out["final30_runtime_readiness"]["trading_ready"] is True
    assert out["final30_runtime_readiness"]["status"] == "TRADING_READY"


def test_trade_blockers_final30_not_locked_not_trading_ready(monkeypatch):
    """When Final30 is not locked, final30_runtime_readiness shows NOT_TRADING_READY."""
    import app.self_heal as sh

    monkeypatch.setattr(sh, "load_config", lambda: _cfg())
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: _preflight())
    monkeypatch.setattr(sh, "decision_board", lambda: _no_trade_board())
    monkeypatch.setattr(sh, "market_context", lambda cfg: {"freshness": _freshness()})
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": []})
    monkeypatch.setattr(sh, "final_30_lock_status", lambda: {
        "final_30_lock_status": "MISSING",
        "final_30_health": "UNHEALTHY",
        "final_30_count": 0,
        "final_30_symbols": [],
    })

    out = sh.trade_blockers()

    assert out["final30_runtime_readiness"]["locked"] is False
    assert out["final30_runtime_readiness"]["healthy"] is False
    assert out["final30_runtime_readiness"]["trading_ready"] is False
    assert out["final30_runtime_readiness"]["status"] == "NOT_TRADING_READY"


def test_trade_blockers_broad_universe_missing_ltp_is_warning_when_final30_ready(monkeypatch):
    """When Final30 is ready and locked, broad universe missing LTP goes to warnings not data_blockers."""
    import app.self_heal as sh

    monkeypatch.setattr(sh, "load_config", lambda: _cfg())
    monkeypatch.setattr(sh, "preflight_matrix", lambda include_live=False: _preflight())
    monkeypatch.setattr(sh, "decision_board", lambda: _no_trade_board())
    monkeypatch.setattr(
        sh,
        "market_context",
        lambda cfg: {
            "freshness": _freshness(
                data_ready_for_strategy=True,
                missing_ltp_count=10,
                fresh_symbols_count=20,
            )
        },
    )
    monkeypatch.setattr(sh, "agent_decision_board", lambda pre: {"blockers": []})
    monkeypatch.setattr(sh, "final_30_lock_status", lambda: {
        "final_30_lock_status": "LOCKED",
        "final_30_health": "HEALTHY",
        "final_30_count": 30,
        "final_30_symbols": ["STOCK001", "STOCK002"],
    })

    out = sh.trade_blockers()

    assert out["data_blockers"] == []
    assert any("BROAD_UNIVERSE_NOT_SCANNED" in w for w in out["warnings"])


def test_api_invalid_body_handler_shape():
    import app.api_server as api

    # Handler returns the normalized safety contract used by FastAPI at runtime.
    import asyncio

    resp = asyncio.run(api.validation_exception_handler(None, Exception("bad")))
    body = json.loads(resp.body.decode())
    assert body["status"] == "INVALID_REQUEST"
    assert body["trading_action_allowed"] is False
