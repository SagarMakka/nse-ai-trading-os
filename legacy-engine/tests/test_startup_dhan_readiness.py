from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone


def _jwt_with_exp(exp: int) -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).decode().rstrip("=")
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"{header}.{payload}.signature"


def test_websocket_dependency_is_declared_in_requirements():
    text = __import__("pathlib").Path("requirements.txt").read_text()

    assert "websocket-client" in text


def test_dhan_ws_status_reports_websocket_dependency(monkeypatch):
    from app.dhan_live_tick_adapter import DhanFeedCredentials, DhanLiveTickAdapter

    monkeypatch.setattr("app.dhan_live_tick_adapter.websocket_dependency_present", lambda: False)
    adapter = DhanLiveTickAdapter(
        enabled=True,
        credential_provider=lambda: DhanFeedCredentials(client_id="", access_token=""),
    )

    result = adapter.connect()

    assert result["status"] == "AUTH_MISSING"
    assert result["websocket_dependency_present"] is False


def test_token_expiry_status_classifies_fake_jwt_without_network():
    from app.dhan_auth import token_expiry_status

    now = datetime(2026, 6, 17, 4, 0, tzinfo=timezone.utc)

    assert token_expiry_status(_jwt_with_exp(int((now + timedelta(hours=2)).timestamp())), now=now)["status"] == "OK"
    assert token_expiry_status(_jwt_with_exp(int((now + timedelta(minutes=10)).timestamp())), now=now)["status"] == "EXPIRING_SOON"
    assert token_expiry_status(_jwt_with_exp(int((now - timedelta(seconds=1)).timestamp())), now=now)["status"] == "EXPIRED"
    assert token_expiry_status("not-a-jwt", now=now)["status"] == "UNKNOWN"


def test_dhan_auth_diagnostic_includes_expiry_status_without_token(monkeypatch):
    from app import dhan_market_data as dhan

    token = _jwt_with_exp(int((datetime.now(timezone.utc) + timedelta(hours=2)).timestamp()))
    cfg = type("Cfg", (), {"dhan_client_id": "client", "dhan_access_token": token})()
    monkeypatch.setattr(dhan, "load_dhan_auth_config", lambda reload_env=False: type("Auth", (), {"sanitized": lambda self: {"token_present": True, "client_id_present": True}})())
    monkeypatch.setattr(dhan, "_provider_state", lambda: {})
    monkeypatch.setattr(dhan, "provider_readiness_state", lambda _cfg: {})
    monkeypatch.setattr(dhan, "_token_changed_since_last_auth_failure", lambda _cfg: False)

    diag = dhan.dhan_auth_diagnostic(cfg)

    assert diag["token_expiry_status"] == "OK"
    assert token not in json.dumps(diag)


def test_daily_start_wait_after_restart_polls_runtime_health(monkeypatch):
    from scripts import daily_start

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return type("Proc", (), {"returncode": 0, "stdout": '{"runtime_status":"RUNTIME_OK"}', "stderr": ""})()

    monkeypatch.setattr(daily_start.subprocess, "run", fake_run)
    monkeypatch.setattr(daily_start.time, "sleep", lambda _seconds: None)

    assert daily_start._wait_after_restart(timeout_seconds=1) is True
    assert calls == [["curl", "-s", "http://127.0.0.1:8080/paperclip/runtime/health"]]
