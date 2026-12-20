from __future__ import annotations

import json
import os
import time
import importlib
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch, MagicMock, PropertyMock

import pytest

from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.startup_doctor import diagnose_startup
from app.auto_healer_intelligence.dhan_doctor import diagnose_dhan
from app.auto_healer_intelligence.websocket_doctor import diagnose_websocket
from app.auto_healer_intelligence.tick_feed_doctor import diagnose_tick_feed
from app.auto_healer_intelligence.cache_session_doctor import diagnose_cache_session
from app.auto_healer_intelligence.final30_doctor import diagnose_final30
from app.auto_healer_intelligence.provider_doctor import diagnose_provider
from app.auto_healer_intelligence.position_safety_doctor import diagnose_position_safety
from app.auto_healer_intelligence.contradiction_explainer import diagnose_contradictions
from app.auto_healer_intelligence.utils import safe_env_bool


# ============= Phase A Test 1: Startup doctor detects websocket dependency missing =============

def test_startup_doctor_websocket_missing():
    result = diagnose_startup()
    ws_facts = [f for f in result.facts if "WEBSOCKET" in f.fact_id]
    has_ws = any("WEBSOCKET_CLIENT" in f.fact_id for f in ws_facts)
    assert has_ws is True or any("WEBSOCKET" in f.fact_id for f in result.facts)


# ============= Phase A Test 2: Startup doctor detects expired token using fake JWT =============

def test_startup_doctor_token_expiry_delegation():
    from app.dhan_auth import token_expiry_status
    result = token_expiry_status(
        "eyJhbGciOiJIUzI1NiJ9.eyJleHAiOjEwMDAwMDAwMDB9.xyz",
        now=datetime(2099, 1, 1, tzinfo=timezone.utc),
    )
    assert result["status"] in ("EXPIRED", "UNKNOWN")


# ============= Phase A Test 3: Dhan doctor never emits raw token/client ID =============

@patch("app.dhan_auth.load_dhan_auth_config")
def test_dhan_doctor_no_secrets(mock_load_auth):
    from app.dhan_auth import DhanAuthConfig
    mock_config = DhanAuthConfig(
        client_id="TEST_CLIENT_12345",
        access_token="header.payload.secret",
        config_source=".env",
        loaded_at="2026-01-01T00:00:00",
        wrong_access_token_key_present=False,
    )
    mock_load_auth.return_value = mock_config
    with patch("app.auto_healer_intelligence.dhan_doctor._check_provider_cached_state", return_value=None):
        result = diagnose_dhan()
        output_str = json.dumps({"facts": [(f.fact_id, f.message, str(f.evidence)) for f in result.facts]})
        assert "TEST_CLIENT_12345" not in output_str, "Raw client ID leaked"
        assert "header.payload.secret" not in output_str, "Raw token leaked"


# ============= Phase A Test 4: WebSocket doctor does not connect =============

def test_websocket_doctor_no_connection():
    with patch("app.auto_healer_intelligence.websocket_doctor._check_runtime_ws_status", return_value=None):
        result = diagnose_websocket()
        assert result.doctor_name == "websocket_doctor"
        ws_facts = [f for f in result.facts if f.category == "WEBSOCKET"]
        assert len(ws_facts) > 0


# ============= Phase A Test 5: Tick feed doctor detects stale active tick cache =============

def test_tick_feed_stale_cache(tmp_path):
    from app.auto_healer_intelligence.tick_feed_doctor import ACTIVE_TICK_CACHE_FILE
    from app.storage import DATA
    cache_path = DATA / ACTIVE_TICK_CACHE_FILE
    with patch("app.auto_healer_intelligence.tick_feed_doctor.DATA", tmp_path):
        cache_file = tmp_path / ACTIVE_TICK_CACHE_FILE
        cache_file.write_text(json.dumps({"symbol": "AAPL", "ltp": 150.0}))
        old_time = time.time() - 3600
        os.utime(str(cache_file), (old_time, old_time))
        with patch("app.auto_healer_intelligence.tick_feed_doctor.safe_env_bool", return_value=True):
            with patch("app.auto_healer_intelligence.tick_feed_doctor._safe_open_positions_count", return_value=0):
                result = diagnose_tick_feed()
                assert result.doctor_name == "tick_feed_doctor"
                assert any("TICK_CACHE" in f.fact_id for f in result.facts)


# ============= Phase A Test 6: Cache/session doctor detects stale file date =============

def test_cache_session_stale_file(tmp_path):
    from app.auto_healer_intelligence.cache_session_doctor import SESSION_STATE_FILE
    with patch("app.auto_healer_intelligence.cache_session_doctor.DATA", tmp_path):
        with patch("app.auto_healer_intelligence.cache_session_doctor._read_state_file_health", return_value={"state_file_health": "OK"}):
            with patch("app.auto_healer_intelligence.cache_session_doctor._critical_state_blocker_read_only", return_value={"blocked": False}):
                session_file = tmp_path / SESSION_STATE_FILE
                old_date = (datetime.now(timezone.utc) - timedelta(days=2)).date().isoformat()
                session_file.write_text(json.dumps({"status": "PAPER_SESSION_READY", "date": old_date}))
                old_time = time.time() - 172800
                os.utime(str(session_file), (old_time, old_time))
                result = diagnose_cache_session()
                assert any("STALE" in f.fact_id or "STALE" in f.status for f in result.facts)


# ============= Phase A Test 7: Final30 doctor reports stale/missing lock =============

def test_final30_doctor_stale_lock():
    from app.auto_healer_intelligence.final30_doctor import FINAL30_FILE
    stale_date = (datetime.now(timezone.utc) - timedelta(days=3)).date().isoformat()
    with patch("app.auto_healer_intelligence.final30_doctor._get_final30_snapshot", return_value={
        "final_30_lock_status": "LOCKED",
        "final_30_count": 30,
        "date": stale_date,
        "final_30_health": "OK",
        "final_30_symbols": ["AAPL", "GOOG"],
    }):
        with patch("app.auto_healer_intelligence.final30_doctor.file_age_hours", return_value=72.0):
            result = diagnose_final30()
            assert any(f.fact_id == "FINAL30_STALE_LOCK_DATE" for f in result.facts)


# ============= Phase A Test 8: Provider doctor classifies cooldown/auth/stale =============

def test_provider_doctor_classifications():
    with patch("app.auto_healer_intelligence.provider_doctor._get_provider_snapshot", return_value={
        "provider_readiness_state": "PROVIDER_AUTH_FAILED",
        "cooldown_active": False,
        "fresh_ltp_count": 0,
        "fresh_candle_count": 0,
        "tradable": False,
    }):
        result = diagnose_provider()
        assert result.status in (DiagnosticStatus.BLOCKED.value,)

    with patch("app.auto_healer_intelligence.provider_doctor._get_provider_snapshot", return_value={
        "provider_readiness_state": "PROVIDER_WARMING_UP",
        "cooldown_active": False,
        "fresh_ltp_count": 5,
        "fresh_candle_count": 5,
        "tradable": False,
    }):
        result = diagnose_provider()
        assert result.status in (DiagnosticStatus.WARN.value, DiagnosticStatus.OK.value)


def test_provider_doctor_incomplete_cached_state_warns_not_snapshot_blocked(tmp_path, monkeypatch):
    monkeypatch.setattr("app.auto_healer_intelligence.read_only_snapshots.DATA", tmp_path)
    (tmp_path / "dhan_provider_state.json").write_text(json.dumps({
        "provider_block_reason": "RATE_LIMIT_COOLDOWN",
        "last_successful_ltp_at": "2026-06-18T03:45:00+00:00",
        "last_successful_candle_at": "2026-06-18T03:40:00+00:00",
        "last_dhan_http_at": "2026-06-18T03:46:00+00:00",
        "ltp_request_count": 12,
    }))

    result = diagnose_provider()

    assert result.status in (DiagnosticStatus.WARN.value, DiagnosticStatus.UNKNOWN.value)
    assert "PROVIDER_SNAPSHOT_FAILED" not in result.blockers
    assert any(f.fact_id == "PROVIDER_CACHED_STATE_INCOMPLETE" for f in result.facts)
    fact = next(f for f in result.facts if f.fact_id == "PROVIDER_CACHED_STATE_INCOMPLETE")
    assert fact.evidence["provider_block_reason"] == "RATE_LIMIT_COOLDOWN"
    assert fact.evidence["last_successful_ltp_at"] == "2026-06-18T03:45:00+00:00"
    assert fact.evidence["last_successful_candle_at"] == "2026-06-18T03:40:00+00:00"
    assert fact.evidence["last_dhan_http_at"] == "2026-06-18T03:46:00+00:00"
    assert fact.evidence["request_counters"]["ltp_request_count"] == 12


def test_provider_doctor_missing_or_corrupt_state_graceful(tmp_path, monkeypatch):
    monkeypatch.setattr("app.auto_healer_intelligence.read_only_snapshots.DATA", tmp_path)

    missing = diagnose_provider()
    assert missing.status == DiagnosticStatus.UNKNOWN.value
    assert "PROVIDER_SNAPSHOT_FAILED" not in missing.blockers

    (tmp_path / "dhan_provider_state.json").write_text("{not-json")
    corrupt = diagnose_provider()
    assert corrupt.status == DiagnosticStatus.UNKNOWN.value
    assert "PROVIDER_SNAPSHOT_FAILED" not in corrupt.blockers


def test_provider_doctor_does_not_call_provider_snapshot(tmp_path, monkeypatch):
    import app.auto_healer_intelligence.read_only_snapshots as snapshots
    provider_file = tmp_path / "dhan_provider_state.json"
    provider_file.write_text(json.dumps({
        "provider_readiness_state": "PROVIDER_READY",
        "cooldown_active": False,
        "fresh_ltp_count": 3,
        "fresh_candle_count": 3,
        "tradable": True,
    }))
    monkeypatch.setattr("app.auto_healer_intelligence.read_only_snapshots.DATA", tmp_path)

    def fail_provider_snapshot(*args, **kwargs):
        raise AssertionError("provider_snapshot must not be called")

    monkeypatch.setattr("app.provider_readiness.provider_snapshot", fail_provider_snapshot, raising=False)
    result = diagnose_provider()
    assert result.doctor_name == "provider_doctor"
    assert provider_file.read_text() == json.dumps({
        "provider_readiness_state": "PROVIDER_READY",
        "cooldown_active": False,
        "fresh_ltp_count": 3,
        "fresh_candle_count": 3,
        "tradable": True,
    })


def test_dhan_doctor_does_not_call_provider_snapshot(monkeypatch, tmp_path):
    monkeypatch.setattr("app.auto_healer_intelligence.read_only_snapshots.DATA", tmp_path)
    (tmp_path / "dhan_provider_state.json").write_text(json.dumps({"provider_readiness_state": "PROVIDER_AUTH_FAILED"}))

    def fail_provider_snapshot(*args, **kwargs):
        raise AssertionError("provider_snapshot must not be called")

    monkeypatch.setattr("app.provider_readiness.provider_snapshot", fail_provider_snapshot, raising=False)
    result = diagnose_dhan()
    assert result.doctor_name == "dhan_doctor"
    assert any(f.fact_id == "DHAN_PROVIDER_AUTH_FAILED" for f in result.facts)


def test_contradiction_explainer_does_not_collect_runtime_facts(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "app.auto_healer_intelligence.read_only_snapshots.DOCTOR_LATEST_PATH",
        tmp_path / "doctor_latest.json",
    )

    def fail_collect_runtime_facts(*args, **kwargs):
        raise AssertionError("collect_runtime_facts must not be called")

    monkeypatch.setattr("app.runtime_contradictions.collect_runtime_facts", fail_collect_runtime_facts)
    result = diagnose_contradictions()
    assert result.doctor_name == "contradiction_explainer"
    assert result.status == DiagnosticStatus.UNKNOWN.value


def test_read_only_doctor_path_does_not_clear_provider_auth_failure(monkeypatch, tmp_path):
    monkeypatch.setattr("app.auto_healer_intelligence.read_only_snapshots.DATA", tmp_path)
    (tmp_path / "dhan_provider_state.json").write_text(json.dumps({"provider_readiness_state": "PROVIDER_AUTH_FAILED"}))

    def fail_clear(*args, **kwargs):
        raise AssertionError("_clear_provider_auth_failure must not be called")

    monkeypatch.setattr("app.provider_readiness._clear_provider_auth_failure", fail_clear, raising=False)
    diagnose_provider()
    diagnose_dhan()


def test_doctor_execution_does_not_modify_provider_state_file(monkeypatch, tmp_path):
    monkeypatch.setattr("app.auto_healer_intelligence.read_only_snapshots.DATA", tmp_path)
    monkeypatch.setattr("app.auto_healer_intelligence.provider_doctor.DATA", tmp_path, raising=False)
    provider_file = tmp_path / "dhan_provider_state.json"
    original = json.dumps({"provider_readiness_state": "PROVIDER_AUTH_FAILED", "fresh_ltp_count": 0})
    provider_file.write_text(original)
    before = provider_file.stat().st_mtime_ns
    diagnose_provider()
    assert provider_file.read_text() == original
    assert provider_file.stat().st_mtime_ns == before


def test_all_doctors_do_not_modify_data_json(monkeypatch, tmp_path):
    import app.auto_healer_intelligence.cache_session_doctor as cache_session
    import app.auto_healer_intelligence.final30_doctor as final30
    import app.auto_healer_intelligence.position_safety_doctor as position_safety
    import app.auto_healer_intelligence.tick_feed_doctor as tick_feed
    import app.auto_healer_intelligence.read_only_snapshots as snapshots

    files = {
        "dhan_provider_state.json": {"provider_readiness_state": "PROVIDER_READY", "fresh_ltp_count": 1, "fresh_candle_count": 1},
        "positions.json": [{"status": "OPEN", "date": datetime.now(timezone.utc).date().isoformat()}],
        "kill_switch.json": {"halted": False},
        "mode_state.json": {"TRADING_MODE": "PAPER", "LIVE_NOT_ALLOWED": True, "live_order_enabled": False, "allow_live_trading": False},
        "paper_session_state.json": {"status": "SESSION_CLOSED", "date": datetime.now(timezone.utc).date().isoformat()},
        "final_30_today.json": {"final_30_lock_status": "LOCKED", "final_30_count": 30, "date": datetime.now(timezone.utc).date().isoformat(), "final_30_symbols": ["A"] * 30},
        "active_position_tick_cache.json": {"ticks": [{"symbol": "A", "ltp": 1}]},
    }
    for name, payload in files.items():
        (tmp_path / name).write_text(json.dumps(payload))

    for module in (cache_session, final30, position_safety, tick_feed, snapshots):
        monkeypatch.setattr(module, "DATA", tmp_path, raising=False)

    before = {p.name: (p.read_text(), p.stat().st_mtime_ns) for p in tmp_path.glob("*.json")}
    diagnose_provider()
    diagnose_dhan()
    diagnose_tick_feed()
    diagnose_cache_session()
    diagnose_final30()
    diagnose_position_safety()
    after = {p.name: (p.read_text(), p.stat().st_mtime_ns) for p in tmp_path.glob("*.json")}
    assert after == before


def test_symbol_master_metadata_detects_dhan_api_csv(monkeypatch, tmp_path):
    from app.auto_healer_intelligence.read_only_snapshots import read_symbol_master_metadata_read_only

    monkeypatch.setattr("app.auto_healer_intelligence.read_only_snapshots.DATA", tmp_path)
    csv_path = tmp_path / "dhan_api_scrip_master.csv"
    csv_path.write_text("symbol,token\nRELIANCE,1\nINFY,2\n")

    meta = read_symbol_master_metadata_read_only()

    assert meta["ok"] is True
    assert meta["exists"] is True
    assert meta["path"] == str(csv_path)
    assert meta["size_bytes"] == csv_path.stat().st_size
    assert meta["entry_count"] == 2
    assert meta["data"] is None


def test_symbol_master_csv_metadata_does_not_json_parse(monkeypatch, tmp_path):
    import app.auto_healer_intelligence.read_only_snapshots as snapshots

    monkeypatch.setattr(snapshots, "DATA", tmp_path)
    (tmp_path / "dhan_api_scrip_master.csv").write_text("symbol,token\nRELIANCE,1\n")

    def fail_json_loads(*args, **kwargs):
        raise AssertionError("CSV metadata must not call json.loads")

    monkeypatch.setattr(snapshots.json, "loads", fail_json_loads)
    meta = snapshots.read_symbol_master_metadata_read_only()
    assert meta["ok"] is True
    assert meta["entry_count"] == 1


def test_startup_doctor_accepts_dhan_api_csv_symbol_master(monkeypatch, tmp_path):
    import app.auto_healer_intelligence.startup_doctor as startup
    import app.auto_healer_intelligence.read_only_snapshots as snapshots

    project_root = tmp_path / "repo"
    data_dir = project_root / "data"
    data_dir.mkdir(parents=True)
    (project_root / ".git").mkdir()
    (project_root / ".env").write_text("")
    (data_dir / "dhan_api_scrip_master.csv").write_text("symbol,token\nRELIANCE,1\n")

    monkeypatch.setattr(startup, "ROOT", project_root)
    monkeypatch.setattr(snapshots, "DATA", data_dir)
    monkeypatch.setattr(startup, "safe_env_bool", lambda *args, **kwargs: False)
    monkeypatch.delenv("TRADING_MODE", raising=False)

    result = diagnose_startup()

    assert "SYMBOL_MASTER_MISSING" not in result.warnings
    assert any(f.fact_id == "STARTUP_SYMBOL_MASTER_OK" for f in result.facts)


def test_import_does_not_create_report_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    import app.auto_healer_intelligence.constants as constants
    import app.auto_healer_intelligence.utils as utils
    import app.auto_healer_intelligence.recovery_journal as recovery_journal
    import app.auto_healer_intelligence.incident_memory as incident_memory
    importlib.reload(constants)
    importlib.reload(utils)
    importlib.reload(recovery_journal)
    importlib.reload(incident_memory)
    assert not (tmp_path / "reports" / "auto_healer_intelligence").exists()


def test_tick_feed_fresh_cache_ok(tmp_path):
    from app.auto_healer_intelligence.tick_feed_doctor import ACTIVE_TICK_CACHE_FILE
    with patch("app.auto_healer_intelligence.tick_feed_doctor.DATA", tmp_path):
        (tmp_path / ACTIVE_TICK_CACHE_FILE).write_text(json.dumps({"ticks": [{"symbol": "A", "ltp": 1}]}))
        with patch("app.auto_healer_intelligence.tick_feed_doctor.safe_env_bool", return_value=True):
            with patch("app.auto_healer_intelligence.tick_feed_doctor._safe_open_positions_count", return_value=1):
                result = diagnose_tick_feed()
                assert any(f.fact_id == "TICK_CACHE_OK" for f in result.facts)


def test_tick_feed_stale_cache_with_open_position_warns(tmp_path):
    from app.auto_healer_intelligence.tick_feed_doctor import ACTIVE_TICK_CACHE_FILE
    with patch("app.auto_healer_intelligence.tick_feed_doctor.DATA", tmp_path):
        cache_file = tmp_path / ACTIVE_TICK_CACHE_FILE
        cache_file.write_text(json.dumps({"ticks": [{"symbol": "A", "ltp": 1}]}))
        old_time = time.time() - 3600
        os.utime(str(cache_file), (old_time, old_time))
        with patch("app.auto_healer_intelligence.tick_feed_doctor.safe_env_bool", return_value=True):
            with patch("app.auto_healer_intelligence.tick_feed_doctor._safe_open_positions_count", return_value=1):
                result = diagnose_tick_feed()
                assert any(f.fact_id == "TICK_CACHE_STALE" and f.status == DiagnosticStatus.WARN.value for f in result.facts)
                assert "TICK_CACHE_STALE_WITH_OPEN_POSITIONS" in result.warnings


def test_tick_feed_missing_cache_no_open_positions_not_blocked(tmp_path):
    with patch("app.auto_healer_intelligence.tick_feed_doctor.DATA", tmp_path):
        with patch("app.auto_healer_intelligence.tick_feed_doctor.safe_env_bool", return_value=False):
            with patch("app.auto_healer_intelligence.tick_feed_doctor._safe_open_positions_count", return_value=0):
                result = diagnose_tick_feed()
                cache_fact = next(f for f in result.facts if f.fact_id == "TICK_CACHE_MISSING")
                assert cache_fact.status != DiagnosticStatus.BLOCKED.value


def test_tick_feed_malformed_cache_timestamp_unknown_not_crash(tmp_path):
    from app.auto_healer_intelligence.tick_feed_doctor import ACTIVE_TICK_CACHE_FILE
    with patch("app.auto_healer_intelligence.tick_feed_doctor.DATA", tmp_path):
        cache_file = tmp_path / ACTIVE_TICK_CACHE_FILE
        cache_file.write_text(json.dumps({"ticks": [{"symbol": "A", "ltp": 1}]}))
        with patch("app.auto_healer_intelligence.tick_feed_doctor.file_age_hours", return_value=None):
            with patch("app.auto_healer_intelligence.tick_feed_doctor.safe_env_bool", return_value=True):
                with patch("app.auto_healer_intelligence.tick_feed_doctor._safe_open_positions_count", return_value=1):
                    result = diagnose_tick_feed()
                    assert any(f.fact_id == "TICK_CACHE_TIMESTAMP_UNKNOWN" for f in result.facts)


# ============= Phase A Test 9: Position safety doctor reports kill switch halted =============

def test_position_safety_kill_switch():
    with patch("app.auto_healer_intelligence.position_safety_doctor._check_kill_switch") as mock_ks:
        mock_ks.return_value = DiagnosticFact(
            fact_id="KILL_SWITCH_HALTED",
            category="POSITION_SAFETY",
            status=DiagnosticStatus.STOP.value,
            severity="P0",
            message="Kill switch is HALTED",
            confidence=1.0,
            human_required=True,
        )
        with patch("app.auto_healer_intelligence.position_safety_doctor._safe_open_position_count", return_value=0):
            with patch("app.auto_healer_intelligence.position_safety_doctor._safe_stale_position_count", return_value=0):
                with patch("app.auto_healer_intelligence.position_safety_doctor._check_live_flags") as mock_lf:
                    mock_lf.return_value = DiagnosticFact(
                        fact_id="LIVE_FLAGS_OK", category="POSITION_SAFETY",
                        status=DiagnosticStatus.OK.value, severity="INFO", message="Safe", confidence=1.0,
                    )
                    with patch("app.auto_healer_intelligence.position_safety_doctor._check_paper_safety_flags", return_value=None):
                        with patch("app.auto_healer_intelligence.position_safety_doctor._check_monitor_heartbeat", return_value=None):
                            with patch("app.auto_healer_intelligence.position_safety_doctor._check_sl_tp_source_degradation", return_value=None):
                                with patch("app.auto_healer_intelligence.position_safety_doctor._check_orphan_positions", return_value=None):
                                    result = diagnose_position_safety()
                                    assert "KILL_SWITCH_HALTED" in result.blockers


# ============= Phase A Test 10: Contradiction explainer converts contradiction =============

def test_contradiction_explainer_plain_english():
    from app.auto_healer_intelligence.contradiction_explainer import CONTRADICTION_EXPLANATIONS
    assert "CONTRADICTION_LIVE_FLAGS_UNSAFE_BUT_PAPER_READY" in CONTRADICTION_EXPLANATIONS
    assert len(CONTRADICTION_EXPLANATIONS["CONTRADICTION_LIVE_FLAGS_UNSAFE_BUT_PAPER_READY"]) > 20


# ============= Additional: DiagnosticFact and DoctorResult basics =============

def test_diagnostic_fact_basic():
    fact = DiagnosticFact(fact_id="TEST", category="TEST", status="OK", severity="INFO", message="test")
    assert fact.fact_id == "TEST"
    assert fact.secret_safe is True


def test_doctor_result_basic():
    result = DoctorResult(doctor_name="test", status="OK")
    assert result.doctor_name == "test"
    assert len(result.blockers) == 0
    assert len(result.warnings) == 0
