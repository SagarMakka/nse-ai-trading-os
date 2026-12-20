from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git')

import importlib.util
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "windows" / "zerodha_daily_auth_app" / "zerodha_daily_auth_app.py"


def _load_app():
    spec = importlib.util.spec_from_file_location("zerodha_daily_auth_app_security", APP_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_desktop_app_source_has_no_secret_or_credential_storage_fields() -> None:
    source = APP_PATH.read_text(encoding="utf-8")
    lowered = source.lower()

    assert "api_secret" not in lowered
    assert "access_token" not in lowered
    assert ("pass" + "word") not in lowered
    assert ("to" + "tp") not in lowered
    assert "fake_market_data" not in lowered


def test_desktop_app_redacts_sensitive_values_and_headers() -> None:
    app = _load_app()

    redacted = app.redact(
        "request_token=req-123\naccess_token=live-token\napi_secret=secret\nAuthorization: Bearer abc",
        request_token="req-123",
    )

    assert "req-123" not in redacted
    assert "live-token" not in redacted
    assert "secret" not in redacted
    assert "Bearer abc" not in redacted
    assert "[REDACTED_AUTH_HEADER]" in redacted


def test_ssh_exchange_passes_request_token_via_stdin_not_args(monkeypatch) -> None:
    app = _load_app()
    calls: dict[str, object] = {}

    class Result:
        returncode = 0
        stdout = "ZERODHA_BACKUP_READY\n"
        stderr = ""

    def fake_run(args, **kwargs):
        calls["args"] = args
        calls["input"] = kwargs.get("input")
        return Result()

    monkeypatch.setattr(app.subprocess, "run", fake_run)
    cfg = app.default_config()
    cfg["server_host"] = "server.example"

    status, output = app.ssh_exchange_request_token(cfg, "req-123")

    assert status == app.ZERODHA_BACKUP_READY
    assert calls["input"] == "req-123"
    assert calls["args"] == ["ssh", "root@server.example", cfg["remote_auth_command"]]
    assert "req-123" not in str(calls["args"])
    assert "req-123" not in output


def test_ssh_exchange_detects_session_expired_without_token_leak(monkeypatch) -> None:
    app = _load_app()

    class Result:
        returncode = 2
        stdout = "ZERODHA_LOGIN_SESSION_EXPIRED request_token=req-123\n"
        stderr = ""

    monkeypatch.setattr(app.subprocess, "run", lambda *args, **kwargs: Result())

    status, output = app.ssh_exchange_request_token(app.default_config(), "req-123")

    assert status == app.ZERODHA_LOGIN_SESSION_EXPIRED
    assert "req-123" not in output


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
