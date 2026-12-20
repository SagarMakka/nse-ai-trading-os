from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from pathlib import Path
from datetime import datetime, timedelta, timezone
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError
import hashlib
import hmac
import ipaddress
import os
import re
import sys
import threading
from urllib.parse import urlparse

from app.config import load_config
from app import storage
from app.storage import read_json
from app.kill_switch import status as kill_status
from app.dhan_broker import health as dhan_health
from app.dhan_market_data import dhan_ltp_forced_refresh_diagnostic, data_status as dhan_data_status
from app.data_provider import DataProvider
from app.reporting import war_room_status, daily_report, risk_report, paperclip_brief, paperclip_compact_brief
from app.readiness import readiness_matrix
from app.market_session import market_status
from app.risk_engine import validate
from app.agent_brain import market_snapshot as build_agent_market_snapshot, strategy_options as build_strategy_options
from app.agent_bridge import (
    status_snapshot,
    list_candidates,
    latest_candidate,
    create_synthetic_candidate,
    approve_candidate_and_execute,
    reject_candidate,
    audit_log as bridge_audit_log,
)
from app.learning_engine import (
    learning_status,
    strategy_scorecard,
    regime_scorecard,
    agent_scorecard,
    rejected_candidate_review,
    recommendations as learning_recommendations,
    eod_run as learning_eod_run,
    apply_paper_recommendations,
    eod_summary_with_learning,
)
from app.war_room_os import (
    agent_registry,
    hierarchy,
    skill_matrix,
    governance_policy,
    agent_decision_board,
    daily_workflow,
    status as war_room_status_v1,
    decision_board,
    active_agents,
    audit as war_room_audit,
    session_start,
    session_stop,
    cycle_run,
    agent_vote,
    final_decision,
    emergency_halt,
    resume_paper_only,
    supervisor_status,
    supervisor_start,
    supervisor_stop,
    eod_summary,
    paper_auto_approval_status,
    paper_auto_approval_start,
    paper_auto_approval_stop,
)
from app.strategy_intelligence import (
    status as strategy_intelligence_status,
    strategy_registry as strategy_intelligence_registry,
    strategy_families as strategy_intelligence_families,
    executable_strategies as strategy_intelligence_executable,
    shadow_strategies as strategy_intelligence_shadow,
    selection_report as strategy_intelligence_selection_report,
    evaluate as strategy_intelligence_evaluate,
    shadow_evaluate as strategy_intelligence_shadow_evaluate,
    register_strategy_spec,
    disable_strategy as strategy_intelligence_disable,
    promote_to_shadow as strategy_intelligence_promote_shadow,
    promote_to_paper_tradable as strategy_intelligence_promote_paper,
)
from app.json_safe import to_json_safe
from app.preflight import (
    preflight_matrix,
    live_readiness_report,
    runtime_health,
    issue_runner_status,
    agent_health_matrix,
    startup_self_test,
    record_manual_codex_resolution,
)
from app.operational_hardening import loophole_report
from app.self_heal import (
    run_total_audit,
    safe_local_cleanup,
    trade_blockers,
    paper_readiness,
    strategy_diagnostics,
    liquidity_diagnostics,
    agents_pipeline_diagnostics,
)
from app.universe import resolve_dynamic_universe
from app.status_taxonomy import next_safe_command
from app.paperclip_dashboard import build_dashboard_status, dashboard_html
from app.history_retention import read_json_history_page

_DOCS_ENABLED = str(os.getenv("NSE_API_DOCS_ENABLED", "false")).strip().lower() in {"1", "true", "yes", "y", "on"}
app = FastAPI(
    title="NSE Trading Engine",
    docs_url="/docs" if _DOCS_ENABLED else None,
    redoc_url="/redoc" if _DOCS_ENABLED else None,
    openapi_url="/openapi.json" if _DOCS_ENABLED else None,
)
_BOOT_TS = datetime.now(timezone.utc).isoformat()


_LOOPBACK_HOSTS = {"localhost", "testclient"}
_MUTATION_SCOPES: dict[tuple[str, str], set[str]] = {
    ("POST", "/paperclip/data/warmup"): {"provider:refresh"},
    ("POST", "/paperclip/agent-brain/dhan-ltp-diagnostic"): {"provider:refresh"},
    ("POST", "/paperclip/agent-bridge/candidates"): {"candidate:write"},
    ("POST", "/paperclip/agent-bridge/candidates/{candidate_id}/approve"): {"order:approve"},
    ("POST", "/paperclip/agent-bridge/candidates/{candidate_id}/reject"): {"candidate:write"},
    ("POST", "/paperclip/strategy-intelligence/evaluate"): {"strategy:write"},
    ("POST", "/paperclip/strategy-intelligence/shadow-evaluate"): {"strategy:write"},
    ("POST", "/paperclip/strategy-intelligence/register-strategy-spec"): {"strategy:write"},
    ("POST", "/paperclip/strategy-intelligence/disable-strategy"): {"strategy:write"},
    ("POST", "/paperclip/strategy-intelligence/promote-to-shadow"): {"strategy:write"},
    ("POST", "/paperclip/strategy-intelligence/promote-to-paper-tradable"): {"strategy:write"},
    ("POST", "/paperclip/war-room/session/start"): {"admin"},
    ("POST", "/paperclip/war-room/session/stop"): {"admin"},
    ("POST", "/paperclip/war-room/cycle/run"): {"admin"},
    ("POST", "/paperclip/war-room/agent-vote"): {"admin"},
    ("POST", "/paperclip/war-room/final-decision"): {"admin"},
    ("POST", "/paperclip/war-room/emergency-halt"): {"admin"},
    ("POST", "/paperclip/war-room/resume-paper-only"): {"admin"},
    ("POST", "/paperclip/war-room/paper-auto-approval/start"): {"order:approve", "admin"},
    ("POST", "/paperclip/war-room/paper-auto-approval/stop"): {"admin"},
    ("POST", "/paperclip/war-room/supervisor/start"): {"admin"},
    ("POST", "/paperclip/war-room/supervisor/stop"): {"admin"},
    ("POST", "/paperclip/learning/eod-run"): {"learning:write"},
    ("POST", "/paperclip/learning/apply-paper-recommendations"): {"learning:write"},
    ("POST", "/paperclip/issue-runner/manual-resolution"): {"admin"},
    ("POST", "/paperclip/self-heal/run"): {"admin"},
}
_SCOPE_ALIASES = {"api:write", "admin"}
_API_POOL_LOCK = threading.Lock()
_API_POOL_MAX_WORKERS = 4
_API_POOL: ThreadPoolExecutor | None = None
_API_RETIRED_POOLS: set[ThreadPoolExecutor] = set()
_API_TRACKED_FUTURES: dict[Future, ThreadPoolExecutor] = {}
_API_POOL_IN_FLIGHT = 0
_API_CIRCUITS: dict[str, datetime] = {}
_API_TASK_LOCAL = threading.local()


def _json_error(status_code: int, status: str, reason: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "status": status,
            "reason": reason,
            "trading_action_allowed": False,
            "live_action_allowed": False,
        },
    )


def _is_loopback_host(host: str | None) -> bool:
    if not host:
        return False
    normalized = str(host).strip().lower()
    if normalized in _LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _forwarded_hosts(request: Request) -> list[str]:
    hosts: list[str] = []
    for header in ("x-forwarded-for", "x-real-ip", "forwarded"):
        raw = request.headers.get(header)
        if not raw:
            continue
        if header == "forwarded":
            parts = []
            for item in raw.split(";"):
                if item.strip().lower().startswith("for="):
                    parts.append(item.split("=", 1)[1].strip().strip('"[]'))
        else:
            parts = [part.strip().strip("[]") for part in raw.split(",")]
        hosts.extend([part for part in parts if part])
    return hosts


def _request_is_loopback(request: Request) -> bool:
    client_host = request.client.host if request.client else None
    if not _is_loopback_host(client_host):
        return False
    return all(_is_loopback_host(host) for host in _forwarded_hosts(request))


def _configured_token_hash() -> str:
    value = str(os.getenv("NSE_API_CONTROL_TOKEN_SHA256", "") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        return ""
    return value


def _configured_scopes() -> set[str]:
    raw = str(os.getenv("NSE_API_CONTROL_SCOPES", "") or "")
    return {scope.strip() for scope in raw.split(",") if scope.strip()}


def _bearer_token(request: Request) -> str | None:
    auth = request.headers.get("authorization") or ""
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def _path_template(request: Request) -> str:
    scope = dict(request.scope)
    for route in app.routes:
        methods = getattr(route, "methods", None)
        if methods and request.method.upper() not in methods:
            continue
        try:
            match, _child_scope = route.matches(scope)
        except Exception:
            continue
        if str(match) == "Match.FULL":
            return str(getattr(route, "path", request.url.path))
    return request.url.path


def _required_scopes(request: Request) -> set[str]:
    method = request.method.upper()
    scoped = _MUTATION_SCOPES.get((method, _path_template(request)))
    if scoped is not None:
        return scoped
    if method in {"POST", "PUT", "PATCH", "DELETE"}:
        return {"admin"}
    return set()


def _authorized_for_scope(request: Request, required: set[str]) -> JSONResponse | None:
    if not required:
        return None
    expected_hash = _configured_token_hash()
    if not expected_hash:
        return _json_error(503, "API_AUTH_NOT_CONFIGURED", "NSE_API_CONTROL_TOKEN_SHA256_REQUIRED")
    token = _bearer_token(request)
    if not token:
        return _json_error(401, "API_AUTH_REQUIRED", "BEARER_TOKEN_REQUIRED")
    actual_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(actual_hash, expected_hash):
        return _json_error(401, "API_AUTH_FAILED", "BEARER_TOKEN_INVALID")
    granted = _configured_scopes()
    if not (required & granted or granted & _SCOPE_ALIASES):
        return _json_error(403, "API_SCOPE_FORBIDDEN", "REQUIRED_SCOPE_MISSING")
    return None


def _origin_allowed(request: Request) -> bool:
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return True
    parsed = urlparse(origin)
    host = parsed.hostname
    if not _is_loopback_host(host):
        return False
    allowed = {
        item.strip().rstrip("/")
        for item in str(os.getenv("NSE_API_ALLOWED_ORIGINS", "http://127.0.0.1:8080,http://localhost:8080") or "").split(",")
        if item.strip()
    }
    current = f"{parsed.scheme}://{host}"
    if parsed.port:
        current = f"{current}:{parsed.port}"
    return current in allowed


def _redact_runtime_text(value: str | None) -> str | None:
    if not value:
        return value
    redacted = str(value)
    secret_names = r"(?:authorization|bearer|token|secret|password|api_key|access_token)"
    redacted = re.sub(
        rf"(?i)(--?{secret_names})(\s+)(\S+)",
        lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]",
        redacted,
    )
    redacted = re.sub(
        rf"(?i)({secret_names})(\s*[:=]\s*)(bearer\s+)?(\S+)",
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3) or ''}[REDACTED]",
        redacted,
    )
    return redacted


def sanitize_api_result(value):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if any(marker in str(key).lower() for marker in ("authorization", "bearer", "token", "secret", "password", "api_key", "access_token")):
                out[key] = item if item is None or item == "" else "[REDACTED]"
            else:
                out[key] = sanitize_api_result(item)
        return out
    if isinstance(value, list):
        return [sanitize_api_result(item) for item in value]
    if isinstance(value, tuple):
        return tuple(sanitize_api_result(item) for item in value)
    if isinstance(value, str):
        return _redact_runtime_text(value)
    return value


def _read_json_passive(name: str, default):
    with storage.read_only_state_context():
        return read_json(name, default)


def _passive_get_result(func, *args, **kwargs):
    with storage.read_only_state_context():
        return sanitize_api_result(func(*args, **kwargs))


def _cached_dhan_data_status_projection() -> dict:
    snapshot = _read_json_passive("dhan_market_snapshot.json", {}) or {}
    provider_state = _read_json_passive("dhan_provider_state.json", {}) or {}
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    provider_state = provider_state if isinstance(provider_state, dict) else {}
    provider_status = (
        snapshot.get("provider_status")
        or provider_state.get("provider_status")
        or provider_state.get("provider_readiness_state")
        or "NO_DATA"
    )
    return {
        **snapshot,
        "provider_status": provider_status,
        "provider_state": provider_state,
        "provider_refresh_performed": False,
        "network_call_performed": False,
        "data_source": "cached_projection",
        "safe_next_action": (
            "WAIT_FOR_COOLDOWN"
            if bool(snapshot.get("cooldown_active") or provider_state.get("cooldown_active"))
            else snapshot.get("safe_next_action")
            or ("RUN_PAPER_CYCLE" if snapshot.get("data_ready_for_strategy") else "RUN_CORE_WARMUP")
        ),
    }


def _cached_decision_board_projection() -> dict:
    board = _read_json_passive("war_room_decision_board.json", {}) or {}
    if isinstance(board, dict) and board:
        return sanitize_api_result(board)
    return {
        "final_decision": "NO_TRADE",
        "no_trade_reason": "NO_DECISION_BOARD_CACHE",
        "data_source": "cached_projection",
        "state_hydration_performed": False,
        "trading_action_allowed": False,
    }


def _cached_market_snapshot_projection() -> dict:
    snapshots = read_json("market_snapshots.json", []) or []
    latest = snapshots[-1] if isinstance(snapshots, list) and snapshots and isinstance(snapshots[-1], dict) else {}
    ltp_cache = read_json("dhan_ltp_cache.json", {}) or {}
    prices = ltp_cache.get("prices") if isinstance(ltp_cache, dict) and isinstance(ltp_cache.get("prices"), dict) else {}
    allowed_symbols = [
        symbol.strip().upper()
        for symbol in os.getenv("SYMBOLS", "RELIANCE,INFY").split(",")
        if symbol.strip()
    ]
    score_symbols = sorted(set(allowed_symbols) | {str(symbol).upper() for symbol in (prices or {}).keys()})
    return {
        "status": "CACHED_MARKET_SNAPSHOT",
        "data_source": "cached_projection",
        "trading_mode": os.getenv("TRADING_MODE", "PAPER").strip().upper(),
        "allowed_symbols": allowed_symbols,
        "scoring": [
            {
                "symbol": symbol,
                "suggested_action": "NO_TRADE",
                "reason": "GET_CACHED_PROJECTION_NO_PROVIDER_REFRESH",
                "ltp": prices.get(symbol) if isinstance(prices, dict) else None,
            }
            for symbol in score_symbols
        ],
        "latest_snapshot": latest,
        "cached_ltp_symbols_count": len(prices or {}),
        "provider_refresh_performed": False,
        "network_call_performed": False,
    }


def _cached_dhan_ltp_diagnostic_projection() -> dict:
    cache = read_json("dhan_ltp_cache.json", {}) or {}
    provider_state = read_json("dhan_provider_state.json", {}) or {}
    return {
        "status": "CACHED_DHAN_LTP_DIAGNOSTIC",
        "data_source": "cached_projection",
        "provider_status": cache.get("provider_status") if isinstance(cache, dict) else None,
        "cache_timestamp": cache.get("timestamp") if isinstance(cache, dict) else None,
        "cache_age_seconds": cache.get("cache_age_seconds") if isinstance(cache, dict) else None,
        "returned_symbols_count": cache.get("returned_symbols_count") if isinstance(cache, dict) else None,
        "provider_block_reason": provider_state.get("provider_block_reason") if isinstance(provider_state, dict) else None,
        "provider_refresh_performed": False,
        "network_call_performed": False,
    }


@app.middleware("http")
async def api_control_plane_guard(request: Request, call_next):
    if not _request_is_loopback(request):
        return _json_error(403, "API_LOOPBACK_REQUIRED", "NON_LOOPBACK_CLIENT_BLOCKED")
    required = _required_scopes(request)
    if required:
        if not _origin_allowed(request):
            return _json_error(403, "API_ORIGIN_FORBIDDEN", "NON_LOOPBACK_ORIGIN_BLOCKED")
        auth_error = _authorized_for_scope(request, required)
        if auth_error is not None:
            return auth_error
    if _DOCS_ENABLED and request.url.path in {"/docs", "/redoc", "/openapi.json"}:
        auth_error = _authorized_for_scope(request, {"admin"})
        if auth_error is not None:
            return auth_error
    return await call_next(request)


def _new_api_task_executor() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(
        max_workers=_API_POOL_MAX_WORKERS,
        thread_name_prefix="nse-api-task",
    )


def _api_future_completed(future: Future) -> None:
    with _API_POOL_LOCK:
        _API_TRACKED_FUTURES.pop(future, None)


def _clear_api_task_circuit(name: str) -> None:
    with _API_POOL_LOCK:
        _API_CIRCUITS.pop(name, None)


def _api_task_executor_snapshot() -> dict:
    """Return non-sensitive ownership facts for lifecycle tests and diagnostics."""
    with _API_POOL_LOCK:
        pools = set(_API_RETIRED_POOLS)
        if _API_POOL is not None:
            pools.add(_API_POOL)
        futures = tuple(_API_TRACKED_FUTURES)
        worker_threads = sorted(
            {
                thread.name
                for pool in pools
                for thread in pool._threads
                if thread.is_alive()
            }
        )
        return {
            "active_pool": _API_POOL is not None,
            "retired_pool_count": len(_API_RETIRED_POOLS),
            "tracked_future_count": len(futures),
            "running_future_count": sum(
                1 for future in futures if future.running() and not future.done()
            ),
            "worker_threads": worker_threads,
        }


def _shutdown_api_task_executor() -> None:
    """Idempotently shut down only API-owned pools and reset module state."""
    global _API_POOL, _API_POOL_IN_FLIGHT
    with _API_POOL_LOCK:
        pools = set(_API_RETIRED_POOLS)
        if _API_POOL is not None:
            pools.add(_API_POOL)
        futures = tuple(_API_TRACKED_FUTURES)
        _API_POOL = None
        _API_RETIRED_POOLS.clear()
        _API_CIRCUITS.clear()
        _API_POOL_IN_FLIGHT = 0

    for future in futures:
        future.cancel()
    for pool in pools:
        pool.shutdown(wait=True, cancel_futures=True)

    with _API_POOL_LOCK:
        _API_TRACKED_FUTURES.clear()


def api_task_cancelled() -> bool:
    event = getattr(_API_TASK_LOCAL, "cancel_event", None)
    return bool(event and event.is_set())


def _run_api_task_with_cancel_event(func, cancel_event: threading.Event):
    previous = getattr(_API_TASK_LOCAL, "cancel_event", None)
    _API_TASK_LOCAL.cancel_event = cancel_event
    try:
        return func()
    finally:
        if previous is None:
            try:
                delattr(_API_TASK_LOCAL, "cancel_event")
            except AttributeError:
                pass
        else:
            _API_TASK_LOCAL.cancel_event = previous


def _run_bounded_api_task(name: str, func, *, timeout_seconds: float, circuit_seconds: int = 60):
    global _API_POOL, _API_POOL_IN_FLIGHT
    now = datetime.now(timezone.utc)
    blocked_until = _API_CIRCUITS.get(name)
    if blocked_until and blocked_until > now:
        return {
            "status": "API_CIRCUIT_OPEN",
            "reason": name,
            "retry_after_seconds": int((blocked_until - now).total_seconds()),
            "trading_action_allowed": False,
            "live_action_allowed": False,
        }
    with _API_POOL_LOCK:
        if _API_POOL_IN_FLIGHT >= _API_POOL_MAX_WORKERS:
            return {
                "status": "API_WORKER_POOL_SATURATED",
                "reason": name,
                "trading_action_allowed": False,
                "live_action_allowed": False,
            }
        if _API_POOL is None:
            _API_POOL = _new_api_task_executor()
        _API_POOL_IN_FLIGHT += 1
        pool = _API_POOL
    cancel_event = threading.Event()
    try:
        future = pool.submit(_run_api_task_with_cancel_event, func, cancel_event)
    except Exception:
        with _API_POOL_LOCK:
            _API_POOL_IN_FLIGHT = max(0, _API_POOL_IN_FLIGHT - 1)
        raise
    with _API_POOL_LOCK:
        _API_TRACKED_FUTURES[future] = pool
    future.add_done_callback(_api_future_completed)
    try:
        return sanitize_api_result(future.result(timeout=timeout_seconds))
    except TimeoutError:
        cancel_event.set()
        future.cancel()
        _API_CIRCUITS[name] = datetime.now(timezone.utc) + timedelta(seconds=circuit_seconds)
        with _API_POOL_LOCK:
            if _API_POOL is pool:
                _API_POOL = None
            _API_RETIRED_POOLS.add(pool)
        pool.shutdown(wait=False, cancel_futures=True)
        return {
            "status": "API_TASK_TIMEOUT",
            "reason": name,
            "timeout_seconds": timeout_seconds,
            "trading_action_allowed": False,
            "live_action_allowed": False,
        }
    finally:
        with _API_POOL_LOCK:
            _API_POOL_IN_FLIGHT = max(0, _API_POOL_IN_FLIGHT - 1)


app.add_event_handler("shutdown", _shutdown_api_task_executor)


@app.get("/", include_in_schema=False)
def root_dashboard_redirect():
    return RedirectResponse(url="/paperclip/dashboard", status_code=307)


@app.get("/paperclip/dashboard", response_class=HTMLResponse)
def paperclip_dashboard():
    return HTMLResponse(content=dashboard_html())


@app.get("/paperclip/dashboard/status.json")
def paperclip_dashboard_status():
    return JSONResponse(content=to_json_safe(build_dashboard_status()))


@app.get("/paperclip/war-room/dashboard", include_in_schema=False)
def paperclip_war_room_dashboard_redirect():
    return RedirectResponse(url="/paperclip/dashboard", status_code=307)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc):
    return JSONResponse(
        status_code=422,
        content={
            "status": "INVALID_REQUEST",
            "reason": "REQUEST_VALIDATION_FAILED",
            "blockers": ["INVALID_OPERATOR_REQUEST"],
            "trading_action_allowed": False,
            "live_action_allowed": False,
            "safe_next_action": "FIX_REQUEST_BODY",
        },
    )


class DecisionBody(BaseModel):
    approval_agent: str = "CTO"
    reason: str = ""


def _candidate_approval_governance(candidate_id: str, approval_agent: str) -> dict:
    decisions = read_json("war_room_final_decisions.json", []) or []
    if not isinstance(decisions, list):
        return {
            "ok": False,
            "reason": "GOVERNANCE_DECISION_STORE_INVALID",
            "blockers": ["WAR_ROOM_FINAL_DECISIONS_INVALID"],
        }
    for row in reversed(decisions):
        if not isinstance(row, dict):
            continue
        if str(row.get("candidate_id") or "") != str(candidate_id or ""):
            continue
        if str(row.get("decision") or "").upper() != "APPROVE":
            return {
                "ok": False,
                "reason": "GOVERNANCE_FINAL_DECISION_NOT_APPROVE",
                "blockers": ["FINAL_DECISION_NOT_APPROVE"],
                "governance_decision": row,
            }
        if row.get("single_agent_controlled") is True:
            return {
                "ok": False,
                "reason": "GOVERNANCE_SINGLE_AGENT_CONTROL_BLOCK",
                "blockers": ["SINGLE_AGENT_CANNOT_CREATE_AND_APPROVE"],
                "governance_decision": row,
            }
        if str(row.get("candidate_approved_by") or "") != str(approval_agent or ""):
            return {
                "ok": False,
                "reason": "GOVERNANCE_APPROVER_MISMATCH",
                "blockers": ["APPROVER_NOT_BOUND_TO_FINAL_DECISION"],
                "governance_decision": row,
            }
        if not str(row.get("governance_version") or "").strip():
            return {
                "ok": False,
                "reason": "GOVERNANCE_VERSION_MISSING",
                "blockers": ["FINAL_DECISION_GOVERNANCE_VERSION_MISSING"],
                "governance_decision": row,
            }
        return {"ok": True, "governance_decision": row}
    return {
        "ok": False,
        "reason": "GOVERNANCE_FINAL_DECISION_MISSING",
        "blockers": ["MISSING_APPROVED_FINAL_DECISION"],
    }


class SyntheticCandidateBody(BaseModel):
    symbol: str
    exchange_segment: str
    product_type: str
    direction: str
    strategy: str
    strategy_grade: str
    entry_price: float
    stop_loss: float
    target: float
    quantity: int
    planned_rr: float
    confidence: int
    change_pct: float
    risk_summary: str
    origin: str = "SYNTHETIC"
    approval_required: bool = True


class HaltBody(BaseModel):
    reason: str = "Manual emergency halt"


class DataWarmupBody(BaseModel):
    mode: str = "core_only"
    force: bool = False
    dry_run: bool = False


class SelfHealRunBody(BaseModel):
    mode: str = "audit_only"
    dry_run: bool = True


class PaperAutoApprovalStartBody(BaseModel):
    dry_run: bool = False
    offline_test_execute: bool = False


class SupervisorStopBody(BaseModel):
    reason: str = "manual_stop"


class ManualResolutionBody(BaseModel):
    reason: str = "Manual Codex target-host resolution accepted"


class AgentVoteBody(BaseModel):
    agent_name: str
    agent_role: str
    vote_type: str
    verdict: str
    reason: str
    confidence: float
    timestamp: str
    session_id: str
    phase: str
    candidate_id: str | None = None


class FinalDecisionBody(BaseModel):
    session_id: str
    candidate_id: str | None = None
    decision: str = "NO_TRADE"
    candidate_created_by: str | None = None
    candidate_approved_by: str | None = None
    candidate_rejected_by: str | None = None
    creator_role: str | None = None
    approver_role: str | None = None


class StrategyIntelligenceEvaluateBody(BaseModel):
    session_id: str | None = None
    market_regime: str | None = None


class StrategySpecBody(BaseModel):
    strategy_id: str
    strategy_name: str | None = None
    strategy_family: str | None = None
    strategy_type: str | None = None


class StrategyActionBody(BaseModel):
    strategy_id: str

@app.get("/health")
def health():
    return {
        "status": "OK",
        "data_source": "cached_projection",
        "trading_mode": os.getenv("TRADING_MODE", "PAPER").strip().upper(),
        "data_provider": os.getenv("DATA_PROVIDER", "DEMO").strip().upper(),
        "kill_switch": {"status": "NOT_CHECKED_GET_SIDE_EFFECT_FREE"},
        "broker_health": {"status": "NOT_CHECKED_GET_SIDE_EFFECT_FREE"},
        "provider_refresh_performed": False,
        "network_call_performed": False,
    }

@app.get("/positions")
def positions():
    return _read_json_passive("positions.json", [])

@app.get("/orders")
def orders():
    return _read_json_passive("orders.json", [])

@app.get("/journal")
def journal(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    return read_json_history_page("trade_journal.json", limit=limit, offset=offset)

@app.get("/audit")
def audit(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    return read_json_history_page("audit_log.json", limit=limit, offset=offset)

@app.get("/daily-state")
def daily_state():
    return _read_json_passive("daily_state.json", {})

@app.get("/paperclip/war-room-status")
def paperclip_war_room_status():
    return war_room_status()

@app.get("/paperclip/daily-report")
def paperclip_daily_report():
    return daily_report()

@app.get("/paperclip/risk-report")
def paperclip_risk_report():
    return risk_report()

@app.get("/paperclip/brief")
def paperclip_agent_brief():
    return paperclip_brief()


@app.get("/paperclip/compact-brief")
def paperclip_agent_compact_brief():
    return paperclip_compact_brief()


@app.get("/readiness")
def readiness():
    return readiness_matrix()

@app.get("/paperclip/readiness")
def paperclip_readiness():
    return readiness_matrix()


@app.get("/paperclip/agent-bridge/status")
def paperclip_agent_bridge_status():
    return status_snapshot()


@app.get("/paperclip/agent-brain/market-snapshot")
def paperclip_agent_brain_market_snapshot():
    return _cached_market_snapshot_projection()


@app.get("/paperclip/agent-brain/dhan-ltp-diagnostic")
def paperclip_agent_brain_dhan_ltp_diagnostic(force: bool = False, dry_run: bool = False):
    _ = force, dry_run
    return _cached_dhan_ltp_diagnostic_projection()


@app.post("/paperclip/agent-brain/dhan-ltp-diagnostic")
def paperclip_agent_brain_dhan_ltp_diagnostic_refresh(body: DataWarmupBody | None = None):
    body = body or DataWarmupBody()

    def task():
        cfg = load_config()
        return dhan_ltp_forced_refresh_diagnostic(cfg.symbols, cfg, force=body.force, dry_run=body.dry_run)

    return JSONResponse(content=to_json_safe(_run_bounded_api_task("dhan_ltp_diagnostic", task, timeout_seconds=8.0)))


@app.get("/paperclip/data/status")
def paperclip_data_status():
    return JSONResponse(content=to_json_safe(_cached_dhan_data_status_projection()))


@app.post("/paperclip/data/warmup")
def paperclip_data_warmup(body: DataWarmupBody | None = None):
    body = body or DataWarmupBody()

    def task():
        cfg = load_config()
        core_symbols = getattr(cfg, "data_warmup_core_symbols", None) or cfg.symbols
        if body.mode in {"core_only", "core"}:
            symbols = core_symbols
            max_symbols = getattr(cfg, "data_warmup_max_symbols_startup", 6)
        else:
            universe = resolve_dynamic_universe(
                cfg,
                min_symbols=int(getattr(cfg, "paper_scan_min_symbols", 15) or 15),
                max_symbols=int(getattr(cfg, "paper_scan_max_symbols", 50) or 50),
            )
            symbols = universe.get("symbols") or cfg.symbols
            max_symbols = int(getattr(cfg, "paper_scan_max_symbols", 50) or 50)
        provider = DataProvider(cfg)
        return provider.warmup_market_data(
            symbols,
            max_symbols=max_symbols,
            dry_run=body.dry_run,
            force=body.force,
            mode=body.mode,
        )

    return JSONResponse(content=to_json_safe(_run_bounded_api_task("data_warmup", task, timeout_seconds=12.0)))


@app.get("/paperclip/agent-brain/strategy-options")
def paperclip_agent_brain_strategy_options():
    return build_strategy_options()


@app.get("/paperclip/agent-bridge/candidates")
def paperclip_agent_bridge_candidates():
    return {"candidates": list_candidates()}


@app.get("/paperclip/agent-bridge/candidates/latest")
def paperclip_agent_bridge_latest_candidate():
    return {"candidate": latest_candidate()}


@app.post("/paperclip/agent-bridge/candidates")
def paperclip_agent_bridge_create_candidate(body: SyntheticCandidateBody):
    cfg = load_config()
    return create_synthetic_candidate(body.model_dump(), cfg)


@app.post("/paperclip/agent-bridge/candidates/{candidate_id}/approve")
def paperclip_agent_bridge_approve(candidate_id: str, body: DecisionBody):
    cfg = load_config()
    market = market_status()
    governance = _candidate_approval_governance(candidate_id, body.approval_agent)
    if not governance.get("ok"):
        return {
            "ok": False,
            "blocked": True,
            "reason": governance.get("reason") or "GOVERNANCE_APPROVAL_BLOCKED",
            "blockers": governance.get("blockers") or ["GOVERNANCE_APPROVAL_BLOCKED"],
            "governance": governance,
            "trading_action_allowed": False,
        }
    return approve_candidate_and_execute(
        candidate_id=candidate_id,
        approval_agent=body.approval_agent,
        reason=body.reason,
        cfg=cfg,
        market=market,
        risk_validator=validate,
    )


@app.post("/paperclip/agent-bridge/candidates/{candidate_id}/reject")
def paperclip_agent_bridge_reject(candidate_id: str, body: DecisionBody):
    return reject_candidate(
        candidate_id=candidate_id,
        approval_agent=body.approval_agent,
        reason=body.reason,
    )


@app.get("/paperclip/agent-bridge/audit")
def paperclip_agent_bridge_audit():
    return {"audit": bridge_audit_log()}


@app.get("/paperclip/war-room/agent-registry")
def paperclip_war_room_agent_registry():
    return agent_registry()


@app.get("/paperclip/war-room/hierarchy")
def paperclip_war_room_hierarchy():
    return hierarchy()


@app.get("/paperclip/war-room/skill-matrix")
def paperclip_war_room_skill_matrix():
    return skill_matrix()


@app.get("/paperclip/war-room/governance")
def paperclip_war_room_governance():
    return governance_policy()


@app.get("/paperclip/war-room/daily-workflow")
def paperclip_war_room_daily_workflow():
    return daily_workflow()


@app.get("/paperclip/war-room/status")
def paperclip_war_room_status_v1():
    return war_room_status_v1()


@app.get("/paperclip/war-room/decision-board")
def paperclip_war_room_decision_board():
    return _cached_decision_board_projection()


@app.get("/paperclip/war-room/active-agents")
def paperclip_war_room_active_agents():
    return active_agents()


@app.get("/paperclip/strategy-intelligence/status")
def paperclip_strategy_intelligence_status():
    return strategy_intelligence_status()


@app.get("/paperclip/strategy-intelligence/strategy-registry")
def paperclip_strategy_intelligence_registry():
    return strategy_intelligence_registry()


@app.get("/paperclip/strategy-intelligence/strategy-families")
def paperclip_strategy_intelligence_families():
    return strategy_intelligence_families()


@app.get("/paperclip/strategy-intelligence/executable-strategies")
def paperclip_strategy_intelligence_executable():
    return strategy_intelligence_executable()


@app.get("/paperclip/strategy-intelligence/shadow-strategies")
def paperclip_strategy_intelligence_shadow():
    return strategy_intelligence_shadow()


@app.get("/paperclip/strategy-intelligence/selection-report")
def paperclip_strategy_intelligence_selection_report(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    return strategy_intelligence_selection_report(limit=limit, offset=offset)


@app.post("/paperclip/strategy-intelligence/evaluate")
def paperclip_strategy_intelligence_eval(body: StrategyIntelligenceEvaluateBody | None = None):
    payload = body.model_dump() if body else {}
    return JSONResponse(content=to_json_safe(strategy_intelligence_evaluate(payload)))


@app.post("/paperclip/strategy-intelligence/shadow-evaluate")
def paperclip_strategy_intelligence_shadow_eval(body: StrategyIntelligenceEvaluateBody | None = None):
    payload = body.model_dump() if body else {}
    return strategy_intelligence_shadow_evaluate(payload)


@app.post("/paperclip/strategy-intelligence/register-strategy-spec")
def paperclip_strategy_intelligence_register(body: StrategySpecBody):
    return register_strategy_spec(body.model_dump())


@app.post("/paperclip/strategy-intelligence/disable-strategy")
def paperclip_strategy_intelligence_disable(body: StrategyActionBody):
    return strategy_intelligence_disable(body.strategy_id.strip().upper())


@app.post("/paperclip/strategy-intelligence/promote-to-shadow")
def paperclip_strategy_intelligence_promote_shadow(body: StrategyActionBody):
    return strategy_intelligence_promote_shadow(body.strategy_id.strip().upper())


@app.post("/paperclip/strategy-intelligence/promote-to-paper-tradable")
def paperclip_strategy_intelligence_promote_paper(body: StrategyActionBody):
    return strategy_intelligence_promote_paper(body.strategy_id.strip().upper())


@app.get("/paperclip/war-room/audit")
def paperclip_war_room_audit(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    return war_room_audit(limit=limit, offset=offset)


@app.post("/paperclip/war-room/session/start")
def paperclip_war_room_session_start():
    return session_start()


@app.post("/paperclip/war-room/session/stop")
def paperclip_war_room_session_stop():
    return session_stop()


@app.post("/paperclip/war-room/cycle/run")
def paperclip_war_room_cycle_run():
    return JSONResponse(content=to_json_safe(cycle_run()))


@app.post("/paperclip/war-room/agent-vote")
def paperclip_war_room_agent_vote(body: AgentVoteBody | None = None):
    if body is None:
        return {"decision": "NO_TRADE", "reason": "MISSING_BODY", "blockers": ["MISSING_AGENT_VOTE_BODY"], "trading_action_allowed": False}
    return agent_vote(body.model_dump(exclude_none=True))


@app.post("/paperclip/war-room/final-decision")
def paperclip_war_room_final_decision(body: FinalDecisionBody | None = None):
    if body is None:
        return {"decision": "NO_TRADE", "reason": "MISSING_BODY", "blockers": ["MISSING_FINAL_DECISION_BODY"], "trading_action_allowed": False}
    return final_decision(body.model_dump(exclude_none=True))


@app.post("/paperclip/war-room/emergency-halt")
def paperclip_war_room_emergency_halt(body: HaltBody | None = None):
    body = body or HaltBody()
    return emergency_halt(body.reason)


@app.post("/paperclip/war-room/resume-paper-only")
def paperclip_war_room_resume_paper_only():
    return resume_paper_only()


@app.get("/paperclip/war-room/supervisor/status")
def paperclip_war_room_supervisor_status():
    return supervisor_status()


@app.get("/paperclip/war-room/paper-auto-approval/status")
def paperclip_war_room_paper_auto_approval_status():
    return paper_auto_approval_status()


@app.post("/paperclip/war-room/paper-auto-approval/start")
def paperclip_war_room_paper_auto_approval_start(body: PaperAutoApprovalStartBody | None = None):
    body = body or PaperAutoApprovalStartBody()
    return paper_auto_approval_start(dry_run=body.dry_run, offline_test_execute=body.offline_test_execute)


@app.post("/paperclip/war-room/paper-auto-approval/stop")
def paperclip_war_room_paper_auto_approval_stop():
    return paper_auto_approval_stop()


@app.post("/paperclip/war-room/supervisor/start")
def paperclip_war_room_supervisor_start():
    return supervisor_start()


@app.post("/paperclip/war-room/supervisor/stop")
def paperclip_war_room_supervisor_stop(body: SupervisorStopBody | None = None):
    body = body or SupervisorStopBody()
    return supervisor_stop(body.reason)


@app.get("/paperclip/war-room/eod-summary")
def paperclip_war_room_eod_summary():
    return eod_summary_with_learning()


@app.get("/paperclip/learning/status")
def paperclip_learning_status():
    return learning_status()


@app.get("/paperclip/learning/strategy-scorecard")
def paperclip_learning_strategy_scorecard():
    return strategy_scorecard()


@app.get("/paperclip/learning/regime-scorecard")
def paperclip_learning_regime_scorecard():
    return regime_scorecard()


@app.get("/paperclip/learning/agent-scorecard")
def paperclip_learning_agent_scorecard():
    return agent_scorecard()


@app.get("/paperclip/learning/rejected-candidate-review")
def paperclip_learning_rejected_candidate_review():
    return rejected_candidate_review()


@app.get("/paperclip/learning/recommendations")
def paperclip_learning_recommendations():
    return learning_recommendations()


@app.post("/paperclip/learning/eod-run")
def paperclip_learning_eod_run():
    return learning_eod_run()


@app.post("/paperclip/learning/apply-paper-recommendations")
def paperclip_learning_apply_paper_recommendations():
    return apply_paper_recommendations()


@app.get("/paperclip/runtime/fingerprint")
def paperclip_runtime_fingerprint():
    cfg = load_config()
    api_path = Path(__file__).resolve()
    route_paths = [getattr(r, "path", None) for r in app.routes]
    auto_routes = [
        "/paperclip/war-room/paper-auto-approval/status",
        "/paperclip/war-room/paper-auto-approval/start",
        "/paperclip/war-room/paper-auto-approval/stop",
    ]
    startup_command = None
    try:
        startup_command = " ".join(Path("/proc/self/cmdline").read_bytes().decode("utf-8", "ignore").split("\x00")).strip()
    except Exception:
        startup_command = None
    startup_command = _redact_runtime_text(os.environ.get("NSE_ENGINE_STARTUP_COMMAND") or startup_command)
    live_order_enabled = bool(cfg.dhan_live_order_enabled)
    allow_live_trading = bool(cfg.allow_live_trading)
    live_not_allowed = bool(str(cfg.trading_mode).upper() == "PAPER" and not allow_live_trading and not live_order_enabled)
    return {
        "status": "OK",
        "boot_timestamp_utc": _BOOT_TS,
        "served_module": "app.api_server:app",
        "api_module_path": str(api_path),
        "app_file_path": str(api_path),
        "cwd": str(Path.cwd()),
        "python_executable": sys.executable,
        "api_module_mtime_utc": datetime.fromtimestamp(api_path.stat().st_mtime, tz=timezone.utc).isoformat(),
        "app_title": app.title,
        "route_count": len([p for p in route_paths if p]),
        "paper_auto_approval_routes_present": all(p in route_paths for p in auto_routes),
        "runtime_fingerprint_route_present": "/paperclip/runtime/fingerprint" in route_paths,
        "runtime_health_route_present": "/paperclip/runtime/health" in route_paths,
        "preflight_route_present": "/paperclip/preflight" in route_paths,
        "live_readiness_route_present": "/paperclip/live-readiness" in route_paths,
        "issue_runner_route_present": "/paperclip/issue-runner/status" in route_paths,
        "agent_health_route_present": "/paperclip/agents/health" in route_paths,
        "agent_decision_board_route_present": "/paperclip/agents/decision-board" in route_paths,
        "startup_self_test_route_present": "/paperclip/startup-self-test" in route_paths,
        "paper_auto_approval_routes": auto_routes,
        "trading_mode": str(cfg.trading_mode).upper(),
        "live_not_allowed": live_not_allowed,
        "live_order_enabled": live_order_enabled,
        "allow_live_trading": allow_live_trading,
        "process_pid": os.getpid(),
        "startup_command": startup_command,
        "api_control_plane": {
            "loopback_required": True,
            "mutation_auth_required": True,
            "docs_enabled": _DOCS_ENABLED,
            "docs_protected": _DOCS_ENABLED,
            "configured_scopes": sorted(_configured_scopes()),
        },
    }


@app.get("/paperclip/runtime/health")
def paperclip_runtime_health():
    route_paths = [getattr(r, "path", None) for r in app.routes if getattr(r, "path", None)]
    return runtime_health(fingerprint=paperclip_runtime_fingerprint(), route_paths=route_paths)


@app.get("/paperclip/issue-runner/status")
def paperclip_issue_runner_status():
    return issue_runner_status()


@app.post("/paperclip/issue-runner/manual-resolution")
def paperclip_issue_runner_manual_resolution(body: ManualResolutionBody | None = None):
    body = body or ManualResolutionBody()
    return record_manual_codex_resolution(body.reason)


@app.get("/paperclip/agent-health")
def paperclip_agent_health():
    return _passive_get_result(lambda: agent_health_matrix(preflight_matrix(include_live=False)))


@app.get("/paperclip/agents/health")
def paperclip_agents_health():
    return _passive_get_result(lambda: agent_health_matrix(preflight_matrix(include_live=False)))


@app.get("/paperclip/agents/decision-board")
def paperclip_agents_decision_board():
    return JSONResponse(content=to_json_safe(_passive_get_result(lambda: agent_decision_board(preflight_matrix(include_live=False)))))


@app.get("/paperclip/startup-self-test")
def paperclip_startup_self_test():
    route_paths = [getattr(r, "path", None) for r in app.routes if getattr(r, "path", None)]
    return JSONResponse(content=to_json_safe(startup_self_test(route_paths=route_paths, fingerprint=paperclip_runtime_fingerprint())))


@app.get("/paperclip/self-heal/status")
def paperclip_self_heal_status():
    return JSONResponse(content=to_json_safe(_passive_get_result(run_total_audit)))


@app.get("/paperclip/trade-blockers")
def paperclip_trade_blockers():
    return JSONResponse(content=to_json_safe(_passive_get_result(trade_blockers, fast=True)))


@app.get("/paperclip/paper-readiness")
def paperclip_paper_readiness():
    started = datetime.now(timezone.utc)
    out = _run_bounded_api_task(
        "paper_readiness",
        lambda: _passive_get_result(paper_readiness),
        timeout_seconds=1.8,
        circuit_seconds=15,
    )
    if isinstance(out, dict) and out.get("status") in {"API_TASK_TIMEOUT", "API_CIRCUIT_OPEN", "API_WORKER_POOL_SATURATED"}:
        elapsed_ms = int((datetime.now(timezone.utc) - started).total_seconds() * 1000)
        out = {
            "paper_readiness_status": "READINESS_ENDPOINT_TIMEOUT",
            "api_worker_status": out.get("status"),
            "elapsed_ms": elapsed_ms,
            "data_source": "api_timeout_guard",
            "cache_age_seconds": None,
            "slow_sections": ["paper_readiness"],
            "timed_out_sections": ["paper_readiness"],
            "diagnostic_hints": ["Cached readiness exceeded route timeout; run operator doctor."],
            "next_safe_command": next_safe_command("READINESS_ENDPOINT_TIMEOUT"),
            "activation_gate": {"allowed": False},
            "paper_auto_approval_enabled": False,
            "paper_auto_approval_status": "STOPPED",
        }
    return JSONResponse(content=to_json_safe(out))


@app.get("/paperclip/strategy/diagnostics")
def paperclip_strategy_diagnostics():
    return JSONResponse(content=to_json_safe(_passive_get_result(strategy_diagnostics)))


@app.get("/paperclip/liquidity/diagnostics")
def paperclip_liquidity_diagnostics():
    return JSONResponse(content=to_json_safe(_passive_get_result(liquidity_diagnostics)))


@app.get("/paperclip/agents/pipeline-diagnostics")
def paperclip_agents_pipeline_diagnostics():
    return JSONResponse(content=to_json_safe(_passive_get_result(agents_pipeline_diagnostics)))


@app.post("/paperclip/self-heal/run")
def paperclip_self_heal_run(body: SelfHealRunBody | None = None):
    body = body or SelfHealRunBody()
    def task():
        if body.mode == "safe_local_cleanup":
            cleanup = safe_local_cleanup(dry_run=body.dry_run)
            return {"cleanup": cleanup, "self_heal": run_total_audit()}
        return run_total_audit()

    return JSONResponse(content=to_json_safe(_run_bounded_api_task("self_heal_run", task, timeout_seconds=10.0)))


@app.get("/paperclip/preflight")
def paperclip_preflight():
    return JSONResponse(content=to_json_safe(_passive_get_result(preflight_matrix)))


@app.get("/paperclip/live-readiness")
def paperclip_live_readiness():
    return JSONResponse(content=to_json_safe(_passive_get_result(live_readiness_report)))


@app.get("/paperclip/loophole-report")
def paperclip_loophole_report():
    return JSONResponse(content=to_json_safe(_passive_get_result(loophole_report)))


@app.get("/paperclip/loophole-scan")
def paperclip_loophole_scan():
    return JSONResponse(content=to_json_safe(_passive_get_result(loophole_report)))


@app.get("/paperclip/state-audit")
def paperclip_state_audit():
    audit = _passive_get_result(run_total_audit)
    return JSONResponse(content=to_json_safe({"status": audit["state_status"], "state": audit["sections"]["state_files"], "orders_positions": audit["sections"]["orders_positions"], "safe_next_action": audit["safe_next_action"]}))


@app.get("/paperclip/production-readiness")
def paperclip_production_readiness():
    audit = _passive_get_result(run_total_audit)
    return JSONResponse(content=to_json_safe({"production_readiness_status": "PAPER_ONLY_SAFE" if audit["live_safety_status"] == "PASS" else "BLOCKED", "self_heal_status": audit["self_heal_status"], "runtime_status": audit["runtime_status"], "data_status": audit["data_status"], "live_readiness_status": "LIVE_BLOCKED", "blockers": audit["critical_blockers"], "safe_next_action": audit["safe_next_action"]}))
