from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace

from scripts import zerodha_auth_manager as manager


ZERODHA_ENV_KEYS = [
    "ZERODHA_MARKET_DATA_ENABLED",
    "ZERODHA_API_KEY",
    "ZERODHA_API_SECRET",
    "ZERODHA_ACCESS_TOKEN",
    "ZERODHA_REDIRECT_URL",
    "ZERODHA_AUTH_LISTEN_PORT",
    "ZERODHA_AUTH_CALLBACK_PATH",
]


def _clear_zerodha_env(monkeypatch) -> None:
    for key in ZERODHA_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _write_env(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "ZERODHA_MARKET_DATA_ENABLED=true",
                "ZERODHA_API_KEY=kite-key",
                "ZERODHA_API_SECRET=kite-secret",
                "ZERODHA_REDIRECT_URL=http://127.0.0.1:18765/zerodha/callback",
                "ZERODHA_AUTH_LISTEN_PORT=18765",
                "ZERODHA_AUTH_CALLBACK_PATH=/zerodha/callback",
            ]
        )
        + "\n"
    )


def _cfg(**overrides):
    base = {
        "zerodha_market_data_enabled": True,
        "zerodha_api_key": "kite-key",
        "zerodha_api_secret": "kite-secret",
        "zerodha_access_token": "",
        "zerodha_redirect_url": "http://127.0.0.1:18765/zerodha/callback",
        "zerodha_use_websocket": True,
        "zerodha_use_rest_backup": True,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_request_token_stdin_strips_whitespace() -> None:
    assert manager.request_token_from_stdin(io.StringIO("  req-token\n")) == "req-token"


def test_cli_request_token_stdin_calls_complete_flow_without_printing_token(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    _write_env(env_file)
    calls: list[str] = []

    def fake_complete(**kwargs):
        calls.append(kwargs["request_token"])
        print(manager.ZERODHA_BACKUP_READY)
        return 0, manager.ZERODHA_BACKUP_READY

    monkeypatch.setattr(manager.sys, "stdin", io.StringIO("stdin-secret-token\n"))
    monkeypatch.setattr(manager, "complete_request_token_flow", fake_complete)

    rc = manager.main(["--env-file", str(env_file), "--request-token-stdin", "--complete"])

    out = capsys.readouterr().out
    assert rc == 0
    assert calls == ["stdin-secret-token"]
    assert manager.ZERODHA_BACKUP_READY in out
    assert "stdin-secret-token" not in out


def test_empty_stdin_fails_safely(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    _write_env(env_file)
    monkeypatch.setattr(manager.sys, "stdin", io.StringIO(""))

    rc = manager.main(["--env-file", str(env_file), "--request-token-stdin", "--complete"])

    out = capsys.readouterr().out
    assert rc == 2
    assert "ZERODHA_REQUEST_TOKEN_REQUIRED" in out
    assert "Traceback" not in out


def test_expired_request_token_returns_session_expired_without_echoing_token() -> None:
    output = io.StringIO()

    rc, status = manager.complete_request_token_flow(
        cfg=_cfg(),
        request_token="expired-request-token",
        env_file=Path("/tmp/unused-zerodha-stdin.env"),
        no_store=True,
        output=output,
        exchange_fn=lambda **kwargs: {
            "status": "ZERODHA_LOGIN_SESSION_EXPIRED",
            "access_token": None,
        },
    )

    text = output.getvalue()
    assert rc == 2
    assert status == "ZERODHA_LOGIN_SESSION_EXPIRED"
    assert "ZERODHA_LOGIN_SESSION_EXPIRED" in text
    assert "expired-request-token" not in text
    assert "kite-secret" not in text


def test_successful_stdin_path_returns_backup_ready_without_token_output() -> None:
    output = io.StringIO()

    rc, status = manager.complete_request_token_flow(
        cfg=_cfg(),
        request_token="fresh-request-token",
        env_file=Path("/tmp/unused-zerodha-stdin.env"),
        no_store=True,
        output=output,
        exchange_fn=lambda **kwargs: {
            "status": "ZERODHA_TOKEN_READY",
            "access_token": "abcdef1234567890",
        },
        refresh_fn=lambda cfg: {"status": "ZERODHA_INSTRUMENTS_REFRESHED"},
        preflight_fn=lambda cfg: {
            "status": manager.ZERODHA_BACKUP_READY,
            "token_profile_status": "ZERODHA_PROFILE_OK",
        },
        record_fn=lambda report: None,
    )

    text = output.getvalue()
    assert rc == 0
    assert status == manager.ZERODHA_BACKUP_READY
    assert manager.ZERODHA_BACKUP_READY in text
    assert "fresh-request-token" not in text
    assert "abcdef1234567890" not in text
