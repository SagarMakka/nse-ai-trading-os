from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git')

import builtins
import io
import subprocess
from pathlib import Path
from types import SimpleNamespace

from scripts import zerodha_guided_auth as guided
from scripts import zerodha_local_callback_listener as callback


ROOT = Path("/root/nse-trading-engine")
ZERODHA_ENV_KEYS = [
    "ZERODHA_MARKET_DATA_ENABLED",
    "ZERODHA_API_KEY",
    "ZERODHA_API_SECRET",
    "ZERODHA_ACCESS_TOKEN",
    "ZERODHA_REDIRECT_URL",
]


def _clear_zerodha_env(monkeypatch) -> None:
    for key in ZERODHA_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _write_env(path: Path, *, access_token: str = "") -> None:
    lines = [
        "ZERODHA_MARKET_DATA_ENABLED=true",
        "ZERODHA_API_KEY=kite-key",
        "ZERODHA_API_SECRET=kite-secret",
        "ZERODHA_REDIRECT_URL=http://127.0.0.1:18765/zerodha/callback",
    ]
    if access_token:
        lines.append(f"ZERODHA_ACCESS_TOKEN={access_token}")
    path.write_text("\n".join(lines) + "\n")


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


def test_guided_official_url_has_no_redirect_url() -> None:
    login_url = guided.kite_login_url("kite-key")

    assert login_url == "https://kite.zerodha.com/connect/login?v=3&api_key=kite-key"
    assert guided.official_login_url_ok(login_url, "kite-key") is True
    assert "redirect_url" not in login_url


def test_guided_auth_never_asks_for_login_credentials(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    _write_env(env_file)

    def fail_input(*args, **kwargs):
        raise AssertionError("guided auth must not call input()")

    monkeypatch.setattr(builtins, "input", fail_input)

    rc = guided.main(["--env-file", str(env_file), "--manual"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "Enter Zerodha login credentials only on official kite.zerodha.com" in out
    assert "This script never sees those credentials" in out
    assert "credential_storage=false" in out
    assert "credential_automation=false" in out
    assert "kite-secret" not in out


def test_guided_auth_source_has_no_interactive_credential_prompt() -> None:
    source = (ROOT / "scripts/zerodha_guided_auth.py").read_text()

    assert "input(" not in source
    assert "getpass" not in source


def test_windows_powershell_helper_exists_and_has_safe_boundary() -> None:
    helper = ROOT / "scripts/zerodha_callback_listener_windows.ps1"

    assert helper.exists()
    source = helper.read_text()
    assert "http://$HostName`:$Port$ExpectedPath" in source
    assert "request_token" in source
    assert "Enter Zerodha login credentials only on official kite.zerodha.com" in source
    assert "Read-Host" not in source


def test_callback_parser_extracts_request_token() -> None:
    out = callback.parse_callback_path("/zerodha/callback?request_token=req-token-123")

    assert out["status"] == callback.ZERODHA_CALLBACK_TOKEN_READY
    assert out["request_token"] == "req-token-123"


def test_callback_parser_missing_query_does_not_crash() -> None:
    out = callback.parse_callback_path("/zerodha/callback")

    assert out["status"] == callback.ZERODHA_CALLBACK_REQUEST_TOKEN_MISSING
    assert out["request_token_present"] is False


def test_guided_non_interactive_without_token_returns_clean_status(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    _write_env(env_file)

    rc = guided.main(["--env-file", str(env_file)])

    out = capsys.readouterr().out
    assert rc == 2
    assert guided.ZERODHA_REQUEST_TOKEN_REQUIRED in out
    assert "Traceback" not in out
    assert "EOFError" not in out
    assert "kite-secret" not in out


def test_guided_request_token_avoids_input(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    _write_env(env_file)

    def fail_input(*args, **kwargs):
        raise AssertionError("input() must not be called")

    monkeypatch.setattr(builtins, "input", fail_input)
    monkeypatch.setattr(
        guided,
        "exchange_request_token",
        lambda **kwargs: {
            "status": guided.ZERODHA_TOKEN_READY,
            "access_token": "abcdef1234567890",
            "masked_access_token": "abcd...7890",
        },
    )

    rc = guided.main(["--env-file", str(env_file), "--request-token", "request-token"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "status: ZERODHA_ACCESS_TOKEN_UPDATED" in out
    assert "abcdef1234567890" not in out
    assert "kite-secret" not in out


def test_guided_token_exchange_masks_output_and_updates_env(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    _write_env(env_file)
    monkeypatch.setattr(
        guided,
        "exchange_request_token",
        lambda **kwargs: {
            "status": guided.ZERODHA_TOKEN_READY,
            "access_token": "abcdef1234567890",
            "masked_access_token": "abcd...7890",
        },
    )

    rc = guided.main(["--env-file", str(env_file), "--request-token", "request-token"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "access_token_masked: abcd...7890" in out
    assert "abcdef1234567890" not in out
    assert "ZERODHA_ACCESS_TOKEN=abcdef1234567890" in env_file.read_text()


def test_guided_complete_runs_refresh_and_preflight(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    _write_env(env_file)
    monkeypatch.setattr(
        guided,
        "exchange_request_token",
        lambda **kwargs: {
            "status": guided.ZERODHA_TOKEN_READY,
            "access_token": "abcdef1234567890",
        },
    )
    monkeypatch.setattr(guided, "run_complete_steps", lambda cfg, output: (0, guided.ZERODHA_BACKUP_READY))

    rc = guided.main(["--env-file", str(env_file), "--request-token", "request-token", "--complete"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "ZERODHA_ACCESS_TOKEN_UPDATED=true" in out


def test_guided_diagnostics_detect_windows_browser_callback_boundary() -> None:
    out = guided.build_guided_diagnostics(_cfg(), instrument_cache_checker=lambda: False)

    assert out["status"] == guided.ZERODHA_CALLBACK_NOT_LOCAL_TO_BROWSER
    assert out["callback_must_run_on_operator_machine"] is True
    assert out["server_side_callback_can_catch_windows_browser"] is False
    assert out["redirect_url_matches_expected"] is True
    assert out["login_url_official"] is True


def test_guided_diagnostics_maps_expired_access_token() -> None:
    out = guided.build_guided_diagnostics(
        _cfg(zerodha_access_token="access-token-secret"),
        profile_validator=lambda api_key, access_token: {"status": guided.ZERODHA_AUTH_REQUIRED},
        instrument_cache_checker=lambda: True,
    )

    assert out["status"] == guided.ZERODHA_LOGIN_SESSION_EXPIRED
    assert out["access_token_status"] == guided.ZERODHA_LOGIN_SESSION_EXPIRED
    assert out["instruments_cache_current"] is True
    assert "access-token-secret" not in str(out)


def test_guided_missing_config_maps_auth_required() -> None:
    out = guided.build_guided_diagnostics(_cfg(zerodha_api_secret=""), instrument_cache_checker=lambda: False)

    assert out["status"] == guided.ZERODHA_AUTH_REQUIRED
    assert "ZERODHA_API_SECRET" in out["missing_config"]


def test_guided_auth_prints_no_raw_access_token() -> None:
    output = io.StringIO()
    rc, status = guided.exchange_and_store(
        cfg=_cfg(),
        request_token="request-token",
        env_file=Path("/tmp/unused-guided-auth-test.env"),
        no_store=True,
        output=output,
        exchange_fn=lambda **kwargs: {
            "status": guided.ZERODHA_TOKEN_READY,
            "access_token": "abcdef1234567890",
        },
    )

    assert rc == 0
    assert status == guided.ZERODHA_ACCESS_TOKEN_UPDATED
    assert "abcdef1234567890" not in output.getvalue()
    assert "abcd...7890" in output.getvalue()


def test_no_env_staged() -> None:
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--", ".env", ".env.*"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == ""


def test_no_data_staged() -> None:
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--", "data/"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == ""


def test_no_live_order_path_in_guided_auth_sources() -> None:
    paths = [
        ROOT / "scripts/zerodha_guided_auth.py",
        ROOT / "scripts/zerodha_callback_listener_windows.ps1",
        ROOT / "scripts/zerodha_token_setup.py",
    ]
    forbidden = ["place_order", "/orders", "broker_order", "live_order_enabled=true", "allow_live_trading=true"]
    source = "\n".join(path.read_text() for path in paths)

    for term in forbidden:
        assert term not in source
