from __future__ import annotations

from typing import Any


SAFE_STATUSES = {
    "MARKET_CLOSED_SAFE",
    "HOLIDAY_SAFE",
    "SYSTEM_READY_NO_TRADE",
    "NO_VALID_SETUP_BUT_SYSTEM_READY",
    "PAPER_SESSION_READY",
    "PAPER_READY_WAITING_FOR_SIGNAL",
    "PAPER_ORDER_READY",
    "PAPER_SESSION_RUNNING",
    "PAPER_SESSION_NO_VALID_SETUP",
    "PAPER_SESSION_ORDER_PLACED",
    "PAPER_SESSION_MONITORING_POSITION",
    "PAPER_SESSION_EOD_RECONCILED",
    "PAPER_SESSION_STOPPED_MARKET_CLOSED",
    "PAPER_SESSION_STOPPED_OPERATOR",
    "EOD_RECONCILED_OK",
}


NEXT_SAFE_COMMANDS = {
    "MARKET_CLOSED_SAFE": "env PYTHONPATH=. venv/bin/python scripts/status_summary.py",
    "HOLIDAY_SAFE": "env PYTHONPATH=. venv/bin/python scripts/status_summary.py",
    "SYSTEM_READY_NO_TRADE": "env PYTHONPATH=. venv/bin/python scripts/monday_market_validation.py --paper --no-auto-approval",
    "NO_VALID_SETUP_BUT_SYSTEM_READY": "env PYTHONPATH=. venv/bin/python scripts/monday_market_validation.py --paper --no-auto-approval",
    "PAPER_SESSION_READY": "env PYTHONPATH=. venv/bin/python scripts/paper_session_loop.py --paper",
    "PAPER_READY_WAITING_FOR_SIGNAL": "env PYTHONPATH=. venv/bin/python scripts/monday_market_validation.py --paper --no-auto-approval",
    "PAPER_ORDER_READY": "curl -s -X POST http://127.0.0.1:8080/paperclip/war-room/paper-auto-approval/start -H 'Content-Type: application/json' -d '{\"dry_run\": true}'",
    "PAPER_SESSION_RUNNING": "env PYTHONPATH=. venv/bin/python scripts/status_summary.py",
    "PAPER_SESSION_NO_VALID_SETUP": "env PYTHONPATH=. venv/bin/python scripts/status_summary.py",
    "PAPER_SESSION_ORDER_PLACED": "env PYTHONPATH=. venv/bin/python scripts/status_summary.py",
    "PAPER_SESSION_MONITORING_POSITION": "env PYTHONPATH=. venv/bin/python scripts/status_summary.py",
    "PAPER_SESSION_EOD_RECONCILED": "nse-start",
    "PAPER_SESSION_STOPPED_MARKET_CLOSED": "nse-start",
    "PAPER_SESSION_STOPPED_OPERATOR": "env PYTHONPATH=. venv/bin/python scripts/status_summary.py",
    "DATA_NOT_READY": "env PYTHONPATH=. venv/bin/python scripts/morning_startup.py --paper --core-only",
    "DATA_NOT_READY_LTP": "env PYTHONPATH=. venv/bin/python scripts/market_open_canary.py --paper --max-symbols 10",
    "DATA_NOT_READY_CANDLES": "env PYTHONPATH=. venv/bin/python scripts/morning_startup.py --paper --core-only",
    "DATA_NOT_READY_UNIVERSE": "env PYTHONPATH=. venv/bin/python scripts/morning_startup.py --paper",
    "DATA_NOT_READY_LIQUIDITY": "env PYTHONPATH=. venv/bin/python scripts/morning_startup.py --paper",
    "PROVIDER_DEGRADED_CACHE_ONLY": "env PYTHONPATH=. venv/bin/python scripts/status_summary.py",
    "PROVIDER_TIMEOUT": "env PYTHONPATH=. venv/bin/python scripts/dhan_budget_status.py",
    "PROVIDER_ERROR": "env PYTHONPATH=. venv/bin/python scripts/dhan_budget_status.py",
    "DHAN_COOLDOWN_ACTIVE": "env PYTHONPATH=. venv/bin/python scripts/dhan_budget_status.py",
    "DHAN_TOKEN_UNAUTHORIZED": "env PYTHONPATH=. venv/bin/python scripts/daily_start.py",
    "SAFETY_BLOCKER_LIVE_FLAGS": "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper",
    "SAFETY_BLOCKER_WRONG_MODE": "env PYTHONPATH=. venv/bin/python -m app.mode_manager paper",
    "SAFETY_BLOCKER_REAL_ORDER_PATH": "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper",
    "SAFETY_BLOCKER_SECRET_EXPOSURE_RISK": "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper",
    "RISK_BLOCKER": "env PYTHONPATH=. venv/bin/python scripts/status_summary.py",
    "COMPLIANCE_BLOCKER": "env PYTHONPATH=. venv/bin/python scripts/status_summary.py",
    "CAPITAL_BLOCKER": "env PYTHONPATH=. venv/bin/python scripts/status_summary.py",
    "DUPLICATE_POSITION_BLOCKER": "env PYTHONPATH=. venv/bin/python scripts/eod_paper_reconcile.py",
    "STALE_POSITION_BLOCKER": "env PYTHONPATH=. venv/bin/python scripts/daily_start.py --skip-token --reset-stale-paper",
    "READINESS_ENDPOINT_TIMEOUT": "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper",
    "TECHNICAL_BLOCKER_RUNTIME": "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper",
    "PAPER_SESSION_STOPPED_SAFETY_BLOCKER": "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper",
    "PAPER_SESSION_STOPPED_PROVIDER_BLOCKER": "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper",
    "PAPER_SESSION_STOPPED_RUNTIME_BLOCKER": "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper",
    "API_SERVER_DOWN": "./enginectl.sh restart",
    "PROJECT_ROOT_MISMATCH": "cd /root/nse-trading-engine && nse-start",
    "CONFIG_INVALID": "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper",
    "CACHE_CORRUPT": "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper",
}


def next_safe_command(status: str | None) -> str:
    return NEXT_SAFE_COMMANDS.get(str(status or ""), "env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper")


def severity(status: str | None) -> str:
    status = str(status or "")
    if status in SAFE_STATUSES:
        return "SAFE"
    if status.startswith("SAFETY_BLOCKER"):
        return "SAFETY_BLOCKER"
    if status.startswith("DATA_NOT_READY") or status.startswith("PROVIDER") or status in {"DHAN_COOLDOWN_ACTIVE", "DHAN_TOKEN_UNAUTHORIZED"}:
        return "RECOVERABLE"
    return "BLOCKER"


def _first_int(source: dict[str, Any], keys: tuple[str, ...], default: int = 0) -> int:
    for key in keys:
        value = source.get(key)
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                return default
    return default


def candle_thresholds(freshness: dict[str, Any]) -> dict[str, Any]:
    total = _first_int(freshness, ("total_symbols_loaded", "symbols_requested_count", "provider_requested_symbols_count"))
    available = _first_int(
        freshness,
        (
            "available_candle_count",
            "core_candle_ready_count",
            "candle_ready_symbols_count",
            "full_candle_ready_count",
            "candle_count",
        ),
    )
    minimum = _first_int(freshness, ("required_candle_count", "min_core_candle_ready_symbols", "minimum_required_for_strategy"), 3)
    ratio_base = total or int(freshness.get("full_ltp_ready_count") or freshness.get("eligible_symbols_count") or available or 0)
    return {
        "required_candle_count": minimum,
        "available_candle_count": available,
        "candle_coverage_ratio": round((available / ratio_base), 4) if ratio_base else 0.0,
        "minimum_required_for_strategy": minimum,
        "candle_strategy_ready": available >= minimum,
    }


def classify_candle_readiness(freshness: dict[str, Any]) -> dict[str, Any]:
    thresholds = candle_thresholds(freshness)
    available = thresholds["available_candle_count"]
    required = thresholds["required_candle_count"]
    total = _first_int(freshness, ("total_symbols_loaded", "symbols_requested_count", "provider_requested_symbols_count"))
    missing = _first_int(freshness, ("missing_candle_count", "missing_candle_symbols_count"))
    if not missing and total:
        missing = max(0, total - available)

    warnings: list[str] = []
    if missing and available >= required:
        warnings.append("PARTIAL_CANDLE_COVERAGE")

    if available < required:
        status = "DATA_NOT_READY_CANDLES"
    elif missing:
        status = "CANDLES_PARTIAL_STRATEGY_READY"
    else:
        status = "PASS"
    return {**thresholds, "missing_candle_count": missing, "status": status, "warnings": warnings}


def ltp_thresholds(freshness: dict[str, Any]) -> dict[str, Any]:
    available = _first_int(freshness, ("available_ltp_count", "core_ltp_ready_count", "fresh_symbols_count", "ltp_count"))
    minimum = _first_int(freshness, ("required_ltp_count", "min_core_eligible_symbols"), 3)
    return {"required_ltp_count": minimum, "available_ltp_count": available, "ltp_strategy_ready": available >= minimum}


def _only_partial_data_blockers(groups: dict[str, list[str]], freshness: dict[str, Any]) -> bool:
    joined = " ".join((groups.get("data_blockers") or []) + (groups.get("candle_blockers") or [])).upper()
    if not joined:
        return False
    hard_tokens = ["NO_DATA", "ALL_SYMBOLS_MISSING", "ALL_SYMBOLS_STALE"]
    if any(token in joined for token in hard_tokens):
        return False
    candles_ok = candle_thresholds(freshness)["candle_strategy_ready"]
    ltp_ok = ltp_thresholds(freshness)["ltp_strategy_ready"]
    return candles_ok and ltp_ok and all(token in joined for token in ["MISSING"] if token in joined)


def classify_groups(groups: dict[str, list[str]], board: dict[str, Any], freshness: dict[str, Any]) -> str:
    provider = [str(v).upper() for v in groups.get("provider_blockers", [])]
    if groups.get("market_blockers"):
        first = str(groups["market_blockers"][0]).upper()
        return "HOLIDAY_SAFE" if "HOLIDAY" in first else "MARKET_CLOSED_SAFE"
    if groups.get("live_blockers"):
        return "SAFETY_BLOCKER_LIVE_FLAGS"
    if any("COOLDOWN" in b or "RATE_LIMIT" in b for b in provider):
        return "DHAN_COOLDOWN_ACTIVE"
    if any("TIMEOUT" in b for b in provider):
        return "PROVIDER_TIMEOUT"
    if any("UNAUTHORIZED" in b or "TOKEN" in b for b in provider):
        return "DHAN_TOKEN_UNAUTHORIZED"
    if provider:
        return "PROVIDER_ERROR"
    if groups.get("stale_state_blockers") or groups.get("paperclip_blockers"):
        return "TECHNICAL_BLOCKER_RUNTIME"
    if (groups.get("data_blockers") or groups.get("candle_blockers")) and _only_partial_data_blockers(groups, freshness):
        pass
    elif groups.get("data_blockers"):
        joined = " ".join(groups["data_blockers"]).upper()
        if "CANDLE" in joined:
            return "DATA_NOT_READY_CANDLES"
        return "DATA_NOT_READY_LTP" if "LTP" in joined else "DATA_NOT_READY"
    elif groups.get("candle_blockers"):
        return "DATA_NOT_READY_CANDLES"
    if groups.get("liquidity_blockers"):
        return "DATA_NOT_READY_LIQUIDITY"
    if groups.get("risk_blockers"):
        return "RISK_BLOCKER"
    if groups.get("compliance_blockers"):
        return "COMPLIANCE_BLOCKER"
    if groups.get("capital_blockers"):
        return "CAPITAL_BLOCKER"
    if groups.get("execution_blockers"):
        return "DUPLICATE_POSITION_BLOCKER"
    if board.get("final_decision") in {"PAPER_ORDER_FILLED", "POSITION_OPEN"}:
        return "PAPER_SESSION_RUNNING"
    if board.get("final_decision") == "CANDIDATE_PENDING_APPROVAL" or board.get("candidate_id"):
        return "PAPER_ORDER_READY"
    if groups.get("strategy_blockers"):
        return "NO_VALID_SETUP_BUT_SYSTEM_READY"
    if freshness.get("data_ready_for_strategy") or freshness.get("data_ready_for_paper_cycle") or int(freshness.get("eligible_symbols_count") or 0) > 0:
        return "PAPER_READY_WAITING_FOR_SIGNAL"
    return "DATA_NOT_READY_UNIVERSE"
