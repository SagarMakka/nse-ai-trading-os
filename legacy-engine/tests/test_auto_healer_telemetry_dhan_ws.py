from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace


def _fake_jwt(exp: int | None = None) -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "none"}).encode()).decode().rstrip("=")
    payload = {} if exp is None else {"exp": exp}
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{header}.{body}.sig"


def test_dhan_runtime_dependencies_report_token_and_ws_without_network(monkeypatch):
    import app.telemetry as telemetry

    now = datetime.now(timezone.utc)
    cfg = SimpleNamespace(dhan_access_token=_fake_jwt(int((now + timedelta(hours=2)).timestamp())))
    monkeypatch.setattr(telemetry, "websocket_dependency_present", lambda: True)

    out = telemetry._dhan_runtime_dependencies(cfg)

    assert out["token_expiry_status"] == "OK"
    assert out["websocket_dependency_present"] is True
    assert "token" not in out


def test_dhan_runtime_dependencies_unknown_for_non_jwt(monkeypatch):
    import app.telemetry as telemetry

    monkeypatch.setattr(telemetry, "websocket_dependency_present", lambda: False)

    out = telemetry._dhan_runtime_dependencies(SimpleNamespace(dhan_access_token="not-a-jwt"))

    assert out["token_expiry_status"] == "UNKNOWN"
    assert out["websocket_dependency_present"] is False


def test_auto_healer_status_surfaces_dhan_dependency_fields(monkeypatch, tmp_path):
    from app import storage
    import app.auto_healer as healer

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(healer, "safety_blockers", lambda: [])
    monkeypatch.setattr("app.recovery_playbooks.safety_blockers", lambda: [])
    monkeypatch.setattr(healer, "paper_entry_allowed", lambda: {"safe": True, "blockers": []})

    telemetry = {
        "market_open": False,
        "day_state": "WAIT_FOR_MARKET_OPEN",
        "market": {"calendar_status": "MARKET_CLOSED"},
        "provider": {"provider_readiness_state": "PROVIDER_NOT_READY"},
        "final30": {"final_30_lock_status": "MISSING"},
        "adaptive_universe": {},
        "session": {"canonical_paper_session_active": False, "legacy_sessions_detected": [], "duplicate_sessions_detected": False},
        "fast_monitor": {},
        "paper_auto_approval": {},
        "open_positions_count": 0,
        "dhan_runtime_dependencies": {"token_expiry_status": "UNKNOWN", "websocket_dependency_present": True},
    }

    out = healer.build_status(no_heal=True, telemetry=telemetry)

    assert out["token_expiry_status"] == "UNKNOWN"
    assert out["websocket_dependency_present"] is True

