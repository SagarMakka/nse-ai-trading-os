from __future__ import annotations

import io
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


def _cfg(**overrides):
    base = {
        "zerodha_market_data_enabled": True,
        "zerodha_api_key": "kite-key",
        "zerodha_redirect_url": "http://127.0.0.1:18765/zerodha/callback",
        "zerodha_access_token": "",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_emit_windows_desktop_app_bundle_writes_assets_and_config(tmp_path) -> None:
    output = io.StringIO()

    rc = manager.emit_windows_desktop_app_bundle(
        cfg=_cfg(),
        options=manager.AuthRuntimeOptions(),
        destination=str(tmp_path),
        server_host="192.0.2.10",
        server_user="root",
        output=output,
    )

    assert rc == 0
    assert (tmp_path / "zerodha_daily_auth_app.py").exists()
    assert (tmp_path / "build_windows_app.ps1").exists()
    assert (tmp_path / "install_windows_app.ps1").exists()
    assert (tmp_path / "ZerodhaDailyAuth.spec").exists()
    assert (tmp_path / "config.json").exists()
    assert "ZERODHA_WINDOWS_DESKTOP_APP_WRITTEN=true" in output.getvalue()


def test_server_emit_windows_app_installer_command_creates_installer(tmp_path, monkeypatch, capsys) -> None:
    env_file = tmp_path / "zerodha.env"
    env_file.write_text(
        "ZERODHA_API_KEY=kite-key\n"
        "ZERODHA_REDIRECT_URL=http://127.0.0.1:18765/zerodha/callback\n",
        encoding="utf-8",
    )
    installer = tmp_path / "install_zerodha_desktop_auth_app.ps1"

    rc = manager.main(
        [
            "--env-file",
            str(env_file),
            "--emit-windows-app-installer",
            str(installer),
            "--server-host",
            "192.0.2.10",
            "--server-user",
            "root",
            "--port",
            "18765",
        ]
    )

    text = capsys.readouterr().out
    assert rc == 0
    assert installer.exists()
    assert "ZERODHA_WINDOWS_INSTALLER_WRITTEN=true" in text
    assert "installer_type: desktop_app" in text
    assert "api_secret_printed=false" in text
    assert "access_token_printed=false" in text


def test_doctor_recommends_desktop_app_when_auth_expired(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(manager, "DEFAULT_WINDOWS_DESKTOP_INSTALLER_PATH", str(tmp_path / "missing.ps1"))

    report = manager.build_doctor_report(
        _cfg(),
        options=manager.AuthRuntimeOptions(remote_ssh_target="root@server"),
        preflight_fn=lambda cfg: {
            "status": manager.ZERODHA_AUTH_EXPIRED,
            "token_profile_status": manager.ZERODHA_AUTH_REQUIRED,
        },
        port_checker=lambda host, port: manager.PortStatus(host, port, False, "PORT_AVAILABLE"),
        helper_installed=False,
    )

    assert report["next_action"] == manager.ZERODHA_AUTH_REQUIRED_ACTION
    assert report["desktop_app_next_action"] == manager.ZERODHA_DESKTOP_APP_ACTION
    assert report["auth_listen_port"] == 18765
    assert "WINDOWS_DESKTOP_APP_INSTALLER_NOT_GENERATED" in report["warnings"]


def test_windows_app_install_guide_points_to_desktop_app_installer() -> None:
    output = io.StringIO()

    manager.print_windows_install_guide(
        server_host="192.0.2.10",
        server_user="root",
        installer_path="/tmp/install_zerodha_desktop_auth_app.ps1",
        output=output,
    )

    text = output.getvalue()
    assert "ZERODHA_WINDOWS_DESKTOP_APP_INSTALL_GUIDE" in text
    assert "install_zerodha_desktop_auth_app.ps1" in text
    assert 'double-click Desktop shortcut "Zerodha Daily Auth"' in text
    assert "Fallback only" in text


def test_startup_ux_recommends_desktop_app_when_required_auth_expired() -> None:
    evidence = StartupEvidence(
        market_open=True,
        market_phase="MARKET_OPEN",
        provider_status="OK",
        provider_readiness_state="CORE_DATA_READY",
        fresh_ltp_count=30,
        fresh_candle_count=30,
        missing_ltp_count=0,
        missing_candle_count=0,
        final30_lock_status="LOCKED",
        final30_count=30,
        trade_data_ready_count=30,
        threshold=20,
        paper_session_state="STOPPED",
        zerodha_market_data_enabled=True,
        zerodha_provider_role="backup",
        zerodha_require_backup_ready=True,
        zerodha_auth_required=True,
        zerodha_auth_action=ZERODHA_DESKTOP_AUTH_BLOCKER,
    )

    decision = decide_startup_state(evidence)

    assert decision.state == StartupState.TRUE_EXTERNAL_PROVIDER_BLOCKER
    assert decision.primary_blocker == ZERODHA_DESKTOP_AUTH_BLOCKER
    assert decision.next_action == ZERODHA_AUTH_REQUIRED_ACTION
    assert "Double-click \"Zerodha Daily Auth\"" in decision.next_action
