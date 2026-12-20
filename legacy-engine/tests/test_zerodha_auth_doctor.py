from __future__ import annotations

from types import SimpleNamespace

from scripts import zerodha_auth_manager as manager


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


def test_doctor_prints_sanitized_auth_state() -> None:
    report = manager.build_doctor_report(
        _cfg(),
        options=manager.AuthRuntimeOptions(),
        preflight_fn=lambda cfg: {
            "status": manager.ZERODHA_BACKUP_READY,
            "token_profile_status": "ZERODHA_PROFILE_OK",
            "instruments_status": "CURRENT",
            "ltp_check_status": "OK",
            "candle_check_status": "OK",
        },
        port_checker=lambda host, port: manager.PortStatus(host, port, False, "PORT_AVAILABLE"),
    )

    assert report["access_token_present"] is True
    assert report["profile_status"] == "ZERODHA_PROFILE_OK"
    assert report["ltp_status"] == "OK"
    assert report["candle_status"] == "OK"
    assert report["next_action"] == "NONE"
    assert "access-token-secret" not in str(report)
    assert "kite-secret" not in str(report)


def test_doctor_reports_exact_next_action_when_not_ready() -> None:
    report = manager.build_doctor_report(
        _cfg(),
        options=manager.AuthRuntimeOptions(callback_mode="manual"),
        preflight_fn=lambda cfg: {
            "status": manager.ZERODHA_AUTH_EXPIRED,
            "token_profile_status": manager.ZERODHA_AUTH_REQUIRED,
        },
        port_checker=lambda host, port: manager.PortStatus(host, port, True, manager.ZERODHA_AUTH_PORT_OCCUPIED),
    )

    assert report["status"] == manager.ZERODHA_BACKUP_NOT_READY
    assert report["port_status"] == manager.ZERODHA_AUTH_PORT_OCCUPIED
    assert report["next_action"] == manager.ZERODHA_AUTH_REQUIRED_ACTION
