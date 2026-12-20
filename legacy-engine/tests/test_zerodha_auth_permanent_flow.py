from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git')

import io
import subprocess
from pathlib import Path
from types import SimpleNamespace

from app.startup_coordinator import (
    StartupEvidence,
    StartupState,
    ZERODHA_AUTH_REQUIRED_ACTION,
    ZERODHA_DESKTOP_AUTH_BLOCKER,
    decide_startup_state,
)
from scripts import zerodha_auth_manager as manager


ROOT = Path("/root/nse-trading-engine")


def _cfg(**overrides):
    base = {
        "zerodha_market_data_enabled": True,
        "zerodha_api_key": "kite-key",
        "zerodha_api_secret": "kite-secret",
        "zerodha_access_token": "",
        "zerodha_redirect_url": "http://127.0.0.1:8000/zerodha/callback",
        "zerodha_use_websocket": True,
        "zerodha_use_rest_backup": True,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _ready_evidence(**overrides) -> StartupEvidence:
    base = {
        "market_open": True,
        "market_phase": "MARKET_OPEN",
        "provider_status": "OK",
        "provider_readiness_state": "CORE_DATA_READY",
        "fresh_ltp_count": 30,
        "fresh_candle_count": 30,
        "missing_ltp_count": 0,
        "missing_candle_count": 0,
        "final30_lock_status": "LOCKED",
        "final30_source_mode": "CURRENT_SNAPSHOT",
        "final30_freshness_class": "CURRENT",
        "final30_current_vs_historical": "CURRENT_TRADING_DAY_TRUTH",
        "final30_can_greenlight_today": True,
        "final30_count": 30,
        "trade_data_ready_count": 30,
        "threshold": 20,
        "trade_data_status": "FINAL30_TRADE_DATA_READY",
        "trade_data_blocker": None,
        "paper_session_state": "STOPPED",
        "zerodha_market_data_enabled": True,
        "zerodha_provider_role": "backup",
        "zerodha_auth_required": True,
        "zerodha_auth_action": ZERODHA_DESKTOP_AUTH_BLOCKER,
    }
    base.update(overrides)
    return StartupEvidence(**base)


def test_prepare_permanent_windows_flow_emits_installer_and_operator_steps(monkeypatch, tmp_path) -> None:
    output = io.StringIO()
    installer_path = tmp_path / "install_zerodha_desktop_auth_app.ps1"
    monkeypatch.setattr(manager, "DEFAULT_WINDOWS_INSTALLER_PATH", str(installer_path))
    monkeypatch.setattr(
        manager,
        "check_port",
        lambda _host, _port: manager.PortStatus(
            host="127.0.0.1",
            port=18765,
            occupied=False,
            status="PORT_AVAILABLE",
            detail="isolated test fixture",
        ),
    )

    rc = manager.prepare_permanent_windows_flow(
        cfg=_cfg(),
        options=manager.AuthRuntimeOptions(),
        server_host="192.0.2.10",
        server_user="root",
        output=output,
    )

    text = output.getvalue()
    assert rc == 0
    assert installer_path.exists()
    assert "ZERODHA_WINDOWS_INSTALLER_WRITTEN=true" in text
    assert "ACTION REQUIRED:" in text
    assert "http://127.0.0.1:18765/zerodha/callback" in text
    assert "scp root@192.0.2.10" in text
    assert "ZERODHA_AUTH_DOCTOR" in text
    assert "kite-secret" not in text


def test_startup_optional_backup_auth_suggests_desktop_shortcut_without_blocking() -> None:
    decision = decide_startup_state(_ready_evidence(zerodha_require_backup_ready=False))

    assert decision.state == StartupState.PAPER_SESSION_START_ALLOWED
    assert decision.can_start_session is True
    assert any("ZERODHA_AUTH_REQUIRED: next_action=" in warning for warning in decision.warnings)
    assert ZERODHA_AUTH_REQUIRED_ACTION in "; ".join(decision.warnings)


def test_startup_required_backup_auth_blocks_with_exact_operator_action() -> None:
    decision = decide_startup_state(_ready_evidence(zerodha_require_backup_ready=True))

    assert decision.state == StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER
    assert decision.primary_blocker == ZERODHA_DESKTOP_AUTH_BLOCKER
    assert "ZERODHA_AUTH_REQUIRED" in decision.blockers
    assert decision.next_action == ZERODHA_AUTH_REQUIRED_ACTION


def test_no_env_or_data_staged() -> None:
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )

    staged = result.stdout.splitlines()
    assert ".env" not in staged
    assert not any(path.startswith("data/") for path in staged)
