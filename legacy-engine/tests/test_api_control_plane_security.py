from __future__ import annotations

import hashlib
import asyncio
import json
import threading
import time

from fastapi.responses import JSONResponse
from starlette.requests import Request

import app.api_server as api
from app import storage


TOKEN = "unit-test-control-token"


def _hash(token: str = TOKEN) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _auth_headers(token: str = TOKEN, *, origin: str | None = "http://127.0.0.1:8080") -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if origin:
        headers["Origin"] = origin
    return headers


def _request(method: str, path: str, *, headers: dict[str, str] | None = None, client_host: str = "127.0.0.1") -> Request:
    raw_headers = [
        (key.lower().encode("latin-1"), value.encode("latin-1"))
        for key, value in (headers or {}).items()
    ]
    return Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "raw_path": path.encode("ascii"),
            "headers": raw_headers,
            "client": (client_host, 12345),
            "server": ("127.0.0.1", 8080),
            "scheme": "http",
            "query_string": b"",
        }
    )


def _guard_response(request: Request) -> JSONResponse:
    async def reached(_request):
        return JSONResponse({"status": "HANDLER_REACHED"})

    return asyncio.run(api.api_control_plane_guard(request, reached))


def _payload(response: JSONResponse) -> dict:
    return json.loads(response.body.decode("utf-8"))


def test_unauthenticated_mutation_rejected_before_handler(monkeypatch):
    monkeypatch.setenv("NSE_API_CONTROL_TOKEN_SHA256", _hash())
    monkeypatch.setenv("NSE_API_CONTROL_SCOPES", "admin")
    monkeypatch.setattr(api, "emergency_halt", lambda _reason: (_ for _ in ()).throw(AssertionError("handler reached")))

    response = _guard_response(_request("POST", "/paperclip/war-room/emergency-halt"))

    assert response.status_code == 401
    assert _payload(response)["status"] == "API_AUTH_REQUIRED"


def test_mutation_with_wrong_scope_is_forbidden(monkeypatch):
    monkeypatch.setenv("NSE_API_CONTROL_TOKEN_SHA256", _hash())
    monkeypatch.setenv("NSE_API_CONTROL_SCOPES", "provider:refresh")
    monkeypatch.setattr(api, "emergency_halt", lambda _reason: (_ for _ in ()).throw(AssertionError("handler reached")))

    response = _guard_response(_request("POST", "/paperclip/war-room/emergency-halt", headers=_auth_headers()))

    assert response.status_code == 403
    assert _payload(response)["status"] == "API_SCOPE_FORBIDDEN"


def test_authorized_mutation_with_mock_handler(monkeypatch):
    monkeypatch.setenv("NSE_API_CONTROL_TOKEN_SHA256", _hash())
    monkeypatch.setenv("NSE_API_CONTROL_SCOPES", "admin")
    monkeypatch.setattr(api, "emergency_halt", lambda reason: {"status": "HALTED", "reason": reason})

    response = _guard_response(_request("POST", "/paperclip/war-room/emergency-halt", headers=_auth_headers()))
    handler = api.paperclip_war_room_emergency_halt(api.HaltBody(reason="authorized-test"))

    assert response.status_code == 200
    assert _payload(response) == {"status": "HANDLER_REACHED"}
    assert handler == {"status": "HALTED", "reason": "authorized-test"}


def test_browser_origin_must_be_loopback(monkeypatch):
    monkeypatch.setenv("NSE_API_CONTROL_TOKEN_SHA256", _hash())
    monkeypatch.setenv("NSE_API_CONTROL_SCOPES", "admin")

    response = _guard_response(_request("POST", "/paperclip/war-room/emergency-halt", headers=_auth_headers(origin="https://example.com")))

    assert response.status_code == 403
    assert _payload(response)["status"] == "API_ORIGIN_FORBIDDEN"


def test_forwarded_non_loopback_client_is_blocked():
    response = _guard_response(_request("GET", "/health", headers={"X-Forwarded-For": "203.0.113.10"}))

    assert response.status_code == 403
    assert _payload(response)["status"] == "API_LOOPBACK_REQUIRED"


def test_positions_get_is_passive_and_does_not_bootstrap_state(tmp_path):
    with storage.state_root_context(tmp_path, purpose="api-get-purity"):
        (tmp_path / "positions.json").write_text('[{"symbol":"INFY","status":"OPEN"}]')
        before = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))

        payload = api.positions()
        after = sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*"))

    assert payload == [{"symbol": "INFY", "status": "OPEN"}]
    assert after == before


def test_future_unsafe_method_defaults_to_admin_auth(monkeypatch):
    monkeypatch.setenv("NSE_API_CONTROL_TOKEN_SHA256", _hash())
    monkeypatch.setenv("NSE_API_CONTROL_SCOPES", "read")

    response = _guard_response(_request("DELETE", "/paperclip/future-unsafe-route"))

    assert response.status_code == 401
    assert _payload(response)["status"] == "API_AUTH_REQUIRED"


def test_malformed_auth_configuration_fails_closed(monkeypatch):
    monkeypatch.setenv("NSE_API_CONTROL_TOKEN_SHA256", "not-a-sha256")
    monkeypatch.setenv("NSE_API_CONTROL_SCOPES", "admin")

    response = _guard_response(_request("POST", "/paperclip/war-room/emergency-halt", headers=_auth_headers()))

    assert response.status_code == 503
    assert _payload(response)["status"] == "API_AUTH_NOT_CONFIGURED"


def test_health_get_uses_no_file_network_or_broker_calls(monkeypatch):
    monkeypatch.setattr(api, "read_json", lambda *a, **k: (_ for _ in ()).throw(AssertionError("file read")))
    monkeypatch.setattr(api, "dhan_health", lambda *a, **k: (_ for _ in ()).throw(AssertionError("broker health")))

    payload = api.health()

    assert payload["provider_refresh_performed"] is False
    assert payload["network_call_performed"] is False


def test_dhan_diagnostic_get_is_cached_and_post_is_explicit_authenticated(monkeypatch):
    calls = {"refresh": 0}

    def refresh(*_args, **_kwargs):
        calls["refresh"] += 1
        return {"status": "REFRESHED"}

    monkeypatch.setattr(api, "dhan_ltp_forced_refresh_diagnostic", refresh)
    monkeypatch.setattr(api, "load_config", lambda: type("Cfg", (), {"symbols": ["INFY"]})())
    monkeypatch.setenv("NSE_API_CONTROL_TOKEN_SHA256", _hash())
    monkeypatch.setenv("NSE_API_CONTROL_SCOPES", "provider:refresh")

    get_payload = api.paperclip_agent_brain_dhan_ltp_diagnostic(force=True)
    post_guard = _guard_response(_request("POST", "/paperclip/agent-brain/dhan-ltp-diagnostic", headers=_auth_headers()))
    post_response = api.paperclip_agent_brain_dhan_ltp_diagnostic_refresh(api.DataWarmupBody(force=True, dry_run=True))

    assert get_payload["provider_refresh_performed"] is False
    assert post_guard.status_code == 200
    assert post_response.status_code == 200
    assert json.loads(post_response.body.decode("utf-8"))["status"] == "REFRESHED"
    assert calls["refresh"] == 1


def test_data_status_get_is_cached_and_does_not_call_provider_status(monkeypatch, tmp_path):
    monkeypatch.setattr(
        api,
        "dhan_data_status",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("provider status called from GET")),
    )
    with storage.state_root_context(tmp_path, purpose="api-data-status-get-purity"):
        storage.write_json(
            "dhan_market_snapshot.json",
            {
                "provider_status": "OK",
                "data_ready_for_strategy": True,
                "symbols_requested": ["INFY"],
                "cache_age_seconds": 2,
            },
        )
        storage.write_json("dhan_provider_state.json", {"cooldown_active": False})

        response = api.paperclip_data_status()

    payload = json.loads(response.body.decode("utf-8"))
    assert payload["provider_status"] == "OK"
    assert payload["provider_refresh_performed"] is False


def test_paper_readiness_get_executes_under_read_only_state(monkeypatch):
    observed = {}

    def readiness():
        observed["read_only"] = storage.state_is_read_only()
        return {"paper_readiness_status": "NO_VALID_SETUP_BUT_SYSTEM_READY"}

    monkeypatch.setattr(api, "paper_readiness", readiness)

    response = api.paperclip_paper_readiness()

    payload = json.loads(response.body.decode("utf-8"))
    assert payload["paper_readiness_status"] == "NO_VALID_SETUP_BUT_SYSTEM_READY"
    assert observed["read_only"] is True


def test_decision_board_get_is_cached_and_does_not_hydrate(monkeypatch, tmp_path):
    monkeypatch.setattr(
        api,
        "decision_board",
        lambda: (_ for _ in ()).throw(AssertionError("decision board hydration reached from GET")),
    )
    with storage.state_root_context(tmp_path, purpose="api-decision-board-get-purity"):
        storage.write_json("war_room_decision_board.json", {"final_decision": "NO_TRADE", "cached": True})

        payload = api.paperclip_war_room_decision_board()

    assert payload == {"final_decision": "NO_TRADE", "cached": True}


def test_diagnostic_gets_execute_under_read_only_state(monkeypatch):
    observed: list[tuple[str, bool]] = []

    def record(name, payload):
        def inner(*_args, **_kwargs):
            observed.append((name, storage.state_is_read_only()))
            return payload

        return inner

    monkeypatch.setattr(api, "run_total_audit", record("audit", {"state_status": "OK", "sections": {"state_files": {}, "orders_positions": {}}, "safe_next_action": "WAIT"}))
    monkeypatch.setattr(api, "preflight_matrix", record("preflight", {"final_preflight_status": "PAPER_PREFLIGHT_READY"}))
    monkeypatch.setattr(api, "trade_blockers", record("trade_blockers", {"status": "NO_VALID_SETUP_BUT_SYSTEM_READY"}))

    api.paperclip_self_heal_status()
    api.paperclip_preflight()
    api.paperclip_trade_blockers()

    assert observed == [
        ("audit", True),
        ("preflight", True),
        ("trade_blockers", True),
    ]


def test_strategy_registry_read_only_does_not_bootstrap_default_file(tmp_path):
    import app.strategy_intelligence as strategy_intelligence

    with storage.state_root_context(tmp_path, purpose="api-strategy-registry-read-only"):
        with storage.read_only_state_context():
            payload = strategy_intelligence.strategy_registry()

        registry_path = tmp_path / "strategy_registry.json"

    assert payload["strategies"]
    assert not registry_path.exists()


def test_unauthorized_order_capable_route_does_not_reach_handler(monkeypatch):
    monkeypatch.setenv("NSE_API_CONTROL_TOKEN_SHA256", _hash())
    monkeypatch.setenv("NSE_API_CONTROL_SCOPES", "order:approve")
    monkeypatch.setattr(
        api,
        "approve_candidate_and_execute",
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError("order capable handler reached")),
    )

    response = _guard_response(_request("POST", "/paperclip/agent-bridge/candidates/C1/approve"))

    assert response.status_code == 401
    assert _payload(response)["status"] == "API_AUTH_REQUIRED"


def test_bounded_worker_saturation_and_recovery(monkeypatch):
    monkeypatch.setattr(api, "_API_POOL_IN_FLIGHT", api._API_POOL_MAX_WORKERS)

    saturated = api._run_bounded_api_task("unit", lambda: {"status": "SHOULD_NOT_RUN"}, timeout_seconds=0.1)

    monkeypatch.setattr(api, "_API_POOL_IN_FLIGHT", 0)
    recovered = api._run_bounded_api_task("unit-recovered", lambda: {"status": "OK"}, timeout_seconds=0.1)

    assert saturated["status"] == "API_WORKER_POOL_SATURATED"
    assert recovered["status"] == "OK"


def test_bounded_worker_timeout_opens_circuit_and_can_recover(monkeypatch):
    api._API_CIRCUITS.pop("unit-timeout", None)
    started = threading.Event()
    release = threading.Event()

    def blocked_task():
        started.set()
        release.wait()

    try:
        timed_out = api._run_bounded_api_task(
            "unit-timeout",
            blocked_task,
            timeout_seconds=0.01,
            circuit_seconds=1,
        )
        assert started.is_set()
    finally:
        release.set()
    circuit = api._run_bounded_api_task("unit-timeout", lambda: {"status": "SHOULD_NOT_RUN"}, timeout_seconds=0.1)
    api._clear_api_task_circuit("unit-timeout")
    recovered = api._run_bounded_api_task("unit-timeout", lambda: {"status": "OK"}, timeout_seconds=0.1)

    assert timed_out["status"] == "API_TASK_TIMEOUT"
    assert circuit["status"] == "API_CIRCUIT_OPEN"
    assert recovered["status"] == "OK"


def test_bounded_worker_cooperative_task_stops_after_timeout(tmp_path):
    api._API_CIRCUITS.pop("unit-cooperative-timeout", None)
    marker = tmp_path / "post-timeout-write.txt"
    started = threading.Event()
    released = threading.Event()

    def cooperative_task():
        started.set()
        while not api.api_task_cancelled():
            time.sleep(0.001)
        released.set()
        if not api.api_task_cancelled():
            marker.write_text("mutated")
        return {"status": "SHOULD_NOT_RETURN"}

    timed_out = api._run_bounded_api_task(
        "unit-cooperative-timeout",
        cooperative_task,
        timeout_seconds=0.01,
        circuit_seconds=1,
    )
    assert started.is_set()
    assert released.wait(1)
    api._clear_api_task_circuit("unit-cooperative-timeout")

    assert timed_out["status"] == "API_TASK_TIMEOUT"
    assert not marker.exists()


def test_runtime_redaction_handles_flag_values_and_nested_payloads():
    payload = {
        "cmd": "run --token should-hide --safe visible authorization: Bearer secret-value",
        "nested": ["api_key=abc123", {"access_token": "raw-token", "ok": "visible"}],
    }

    redacted = api.sanitize_api_result(payload)
    encoded = json.dumps(redacted, sort_keys=True)

    assert "should-hide" not in encoded
    assert "secret-value" not in encoded
    assert "abc123" not in encoded
    assert "raw-token" not in encoded
    assert "visible" in encoded


def test_bounded_worker_sanitizes_result_before_returning():
    result = api._run_bounded_api_task(
        "unit-redaction",
        lambda: {"status": "OK", "authorization": "Bearer raw-secret", "nested": ["token=abc123"]},
        timeout_seconds=0.1,
    )

    encoded = json.dumps(result, sort_keys=True)
    assert "raw-secret" not in encoded
    assert "abc123" not in encoded
    assert result["status"] == "OK"
