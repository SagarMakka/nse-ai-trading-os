from __future__ import annotations

import io
from pathlib import Path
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


def test_valid_token_status_exits_backup_ready() -> None:
    status = manager.build_auth_status(
        _cfg(),
        preflight_fn=lambda cfg: {
            "status": manager.ZERODHA_BACKUP_READY,
            "token_profile_status": "ZERODHA_PROFILE_OK",
        },
        record_observation=False,
    )

    assert status["status"] == manager.ZERODHA_TOKEN_VALID
    assert status["token_valid"] is True
    assert status["next_action"] == "NONE"


def test_renew_valid_token_prints_backup_ready() -> None:
    output = io.StringIO()

    rc = manager.run_renew_flow(
        cfg=_cfg(),
        env_file=Path("/tmp/unused-zerodha-auth.env"),
        options=manager.AuthRuntimeOptions(),
        mode="auto",
        output=output,
        preflight_fn=lambda cfg: {
            "status": manager.ZERODHA_BACKUP_READY,
            "token_profile_status": "ZERODHA_PROFILE_OK",
        },
    )

    assert rc == 0
    assert manager.ZERODHA_BACKUP_READY in output.getvalue()
    assert "access-token-secret" not in output.getvalue()
    assert "kite-secret" not in output.getvalue()


def test_expired_token_returns_auth_required_next_action() -> None:
    status = manager.build_auth_status(
        _cfg(),
        preflight_fn=lambda cfg: {
            "status": manager.ZERODHA_AUTH_EXPIRED,
            "token_profile_status": manager.ZERODHA_AUTH_REQUIRED,
        },
        record_observation=False,
    )

    assert status["status"] == manager.ZERODHA_AUTH_EXPIRED
    assert status["token_valid"] is False
    assert status["next_action"] == manager.ZERODHA_AUTH_REQUIRED_ACTION


def test_login_url_generated_exact_official_format() -> None:
    assert manager.build_login_url("kite-key") == "https://kite.zerodha.com/connect/login?v=3&api_key=kite-key"


def test_redirect_params_absent_by_default() -> None:
    assert "redirect_params" not in manager.build_login_url("kite-key")


def test_redirect_params_included_only_when_explicitly_enabled() -> None:
    url = manager.build_login_url("kite-key", use_redirect_params=True, state="nonce")

    assert url == "https://kite.zerodha.com/connect/login?v=3&api_key=kite-key&redirect_params=state%3Dnonce"


def test_auto_mode_under_ssh_vscode_uses_server_local_callback() -> None:
    env = manager.detect_auth_environment({
        "SSH_CONNECTION": "192.0.2.10 5555 192.0.2.10 22",
        "TERM_PROGRAM": "vscode",
        "VSCODE_PROXY_URI": "http://127.0.0.1:8000",
    })

    selected = manager.select_capture_mode(_cfg(), manager.AuthRuntimeOptions(), "auto", environment=env)

    assert selected == "server-local"


def test_explicit_server_local_mode_still_works_under_remote_context() -> None:
    env = manager.detect_auth_environment({"SSH_CONNECTION": "remote"})

    selected = manager.select_capture_mode(_cfg(), manager.AuthRuntimeOptions(), "server-local", environment=env)

    assert selected == "server-local"


def test_manual_request_token_exchange_calls_safe_complete_flow() -> None:
    output = io.StringIO()
    calls: list[str] = []

    rc, status = manager.complete_request_token_flow(
        cfg=_cfg(),
        request_token="request-token",
        env_file=Path("/tmp/unused-zerodha-manager.env"),
        no_store=True,
        output=output,
        exchange_fn=lambda **kwargs: calls.append(kwargs["request_token"]) or {
            "status": "ZERODHA_TOKEN_READY",
            "access_token": "abcdef1234567890",
        },
        refresh_fn=lambda cfg: {"status": "ZERODHA_INSTRUMENTS_REFRESHED"},
        preflight_fn=lambda cfg: {
            "status": manager.ZERODHA_BACKUP_READY,
            "token_profile_status": "ZERODHA_PROFILE_OK",
            "ltp_check_status": "OK",
            "candle_check_status": "OK",
        },
        record_fn=lambda report: calls.append(str(report["status"])),
    )

    text = output.getvalue()
    assert rc == 0
    assert status == manager.ZERODHA_BACKUP_READY
    assert calls == ["request-token", manager.ZERODHA_BACKUP_READY]
    assert manager.ZERODHA_REQUEST_TOKEN_EXCHANGED in text
    assert "abcdef1234567890" not in text
    assert "kite-secret" not in text


def test_callback_timeout_prints_authorize_no_redirect_and_clean_browser_command(monkeypatch) -> None:
    class FakeServer:
        def server_close(self) -> None:
            pass

    monkeypatch.setattr(manager, "check_port", lambda host, port: manager.PortStatus(host, port, False, "PORT_AVAILABLE"))
    monkeypatch.setattr(manager, "build_callback_server", lambda *args, **kwargs: FakeServer())
    monkeypatch.setattr(
        manager,
        "serve_one_callback",
        lambda *args, **kwargs: {"status": manager.ZERODHA_CALLBACK_TIMEOUT, "request_token": "", "request_token_present": False},
    )
    output = io.StringIO()

    rc, status = manager.run_callback_only(cfg=_cfg(), options=manager.AuthRuntimeOptions(timeout_seconds=1), output=output)

    text = output.getvalue()
    assert rc == 2
    assert status == manager.ZERODHA_AUTHORIZE_NO_REDIRECT
    assert manager.ZERODHA_AUTHORIZE_NO_REDIRECT in text
    assert "nse-zerodha-auth --paste-redirect" in text
    assert "kite-secret" not in text


def test_callback_receives_request_token_and_renew_exchanges(monkeypatch) -> None:
    output = io.StringIO()
    calls: list[str] = []

    monkeypatch.setattr(
        manager,
        "capture_callback_request_token",
        lambda **kwargs: (0, manager.ZERODHA_CALLBACK_TOKEN_READY, "request-token"),
    )
    monkeypatch.setattr(
        manager,
        "complete_request_token_flow",
        lambda **kwargs: calls.append(kwargs["request_token"]) or (0, manager.ZERODHA_BACKUP_READY),
    )

    rc = manager.run_renew_flow(
        cfg=_cfg(),
        env_file=Path("/tmp/unused-zerodha-auth.env"),
        options=manager.AuthRuntimeOptions(),
        mode="server-local",
        output=output,
        preflight_fn=lambda cfg: {
            "status": manager.ZERODHA_AUTH_EXPIRED,
            "token_profile_status": manager.ZERODHA_AUTH_REQUIRED,
        },
    )

    assert rc == 0
    assert calls == ["request-token"]
    assert "selected_mode: server-local" in output.getvalue()


def test_manual_mode_prints_minimal_url_and_safe_request_token_instructions() -> None:
    output = io.StringIO()

    rc = manager.print_manual_flow(_cfg(), options=manager.AuthRuntimeOptions(), output=output)

    text = output.getvalue()
    assert rc == 2
    assert "login_url_type: minimal" in text
    assert "https://kite.zerodha.com/connect/login?v=3&api_key=kite-key" in text
    assert "redirect_params" not in text
    assert "fallback_command: nse-zerodha-auth --paste-redirect --complete" in text
    assert "kite-secret" not in text
