from __future__ import annotations

import io
from types import SimpleNamespace

from scripts import zerodha_auth_manager as manager
from scripts import zerodha_local_callback_listener as callback


def _cfg(**overrides):
    base = {
        "zerodha_market_data_enabled": True,
        "zerodha_api_key": "kite-key",
        "zerodha_api_secret": "kite-secret",
        "zerodha_access_token": "access-token-secret",
        "zerodha_redirect_url": "http://127.0.0.1:18765/zerodha/callback",
        "zerodha_use_websocket": True,
        "zerodha_use_rest_backup": True,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _ready_preflight(cfg):
    return {
        "status": manager.ZERODHA_BACKUP_READY,
        "token_profile_status": "ZERODHA_PROFILE_OK",
        "instruments_status": "CURRENT",
        "ltp_check_status": "OK",
        "candle_check_status": "OK",
    }


def test_default_recommended_port_is_18765() -> None:
    options = manager.AuthRuntimeOptions()

    assert manager.DEFAULT_AUTH_PORT == 18765
    assert callback.DEFAULT_PORT == 18765
    assert options.listen_port == 18765
    assert manager.recommended_redirect_url() == "http://127.0.0.1:18765/zerodha/callback"


def test_redirect_setup_prints_exact_recommended_url() -> None:
    output = io.StringIO()
    report = manager.build_redirect_setup_report(
        _cfg(zerodha_redirect_url="http://127.0.0.1:8000/zerodha/callback"),
        options=manager.AuthRuntimeOptions(),
        port_checker=lambda host, port: manager.PortStatus(host, port, False, "PORT_AVAILABLE"),
    )

    manager.print_redirect_setup_report(report, output=output)

    text = output.getvalue()
    assert "recommended_redirect_url: http://127.0.0.1:18765/zerodha/callback" in text
    assert "ACTION REQUIRED:" in text
    assert "Update Zerodha Developer Console redirect URL to: http://127.0.0.1:18765/zerodha/callback" in text
    assert "ZERODHA_REDIRECT_URL=http://127.0.0.1:18765/zerodha/callback" in text
    assert "kite-secret" not in text


def test_doctor_warns_when_redirect_url_still_uses_8000() -> None:
    report = manager.build_doctor_report(
        _cfg(zerodha_redirect_url="http://127.0.0.1:8000/zerodha/callback"),
        options=manager.AuthRuntimeOptions(remote_ssh_target="root@server"),
        preflight_fn=_ready_preflight,
        port_checker=lambda host, port: manager.PortStatus(host, port, False, "PORT_AVAILABLE"),
        helper_installed=True,
    )

    assert "ZERODHA_REDIRECT_URL_USES_PORT_8000" in report["warnings"]
    assert "ZERODHA_PORT_8000_CONFLICT_PRONE_USE_18765" in report["warnings"]
    assert report["redirect_setup_status"] == "ACTION_REQUIRED"


def test_doctor_passes_redirect_setup_when_url_port_and_path_match() -> None:
    report = manager.build_doctor_report(
        _cfg(),
        options=manager.AuthRuntimeOptions(remote_ssh_target="root@server"),
        preflight_fn=_ready_preflight,
        port_checker=lambda host, port: manager.PortStatus(host, port, False, "PORT_AVAILABLE"),
        helper_installed=True,
    )

    assert report["redirect_setup_status"] == "PASS"
    assert report["listen_port_matches_redirect"] is True
    assert report["redirect_path_matches"] is True
    assert "ZERODHA_AUTH_LISTEN_PORT_MISMATCH" not in report["warnings"]
    assert "ZERODHA_AUTH_CALLBACK_PATH_MISMATCH" not in report["warnings"]


def test_doctor_warns_for_port_and_path_mismatch() -> None:
    report = manager.build_doctor_report(
        _cfg(zerodha_redirect_url="http://127.0.0.1:18765/wrong/path"),
        options=manager.AuthRuntimeOptions(listen_port=18766, remote_ssh_target="root@server"),
        preflight_fn=_ready_preflight,
        port_checker=lambda host, port: manager.PortStatus(host, port, False, "PORT_AVAILABLE"),
        helper_installed=True,
    )

    assert "ZERODHA_AUTH_LISTEN_PORT_MISMATCH" in report["warnings"]
    assert "ZERODHA_AUTH_CALLBACK_PATH_MISMATCH" in report["warnings"]
    assert report["redirect_setup_status"] == "ACTION_REQUIRED"
