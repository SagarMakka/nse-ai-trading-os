from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import ROOT
from app.auto_healer_intelligence.diagnostics import DiagnosticStatus, DiagnosticSeverity, DiagnosticFact, DoctorResult
from app.auto_healer_intelligence.constants import ACTIVE_TICK_STALE_SECONDS_DEFAULT
from app.auto_healer_intelligence.utils import safe_env_bool, safe_read_json, utc_now, file_age_hours
from app.storage import DATA


ACTIVE_TICK_CACHE_FILE = "active_position_tick_cache.json"


def diagnose_tick_feed() -> DoctorResult:
    facts: list[DiagnosticFact] = []
    blockers: list[str] = []
    warnings: list[str] = []

    tick_enabled = safe_env_bool("ACTIVE_POSITION_TICK_FEED_ENABLED", False)
    ws_enabled = safe_env_bool("ACTIVE_POSITION_DHAN_WS_ENABLED", False)
    rest_fallback = safe_env_bool("ACTIVE_POSITION_REST_FALLBACK_ENABLED", False)

    if tick_enabled:
        facts.append(DiagnosticFact(
            fact_id="TICK_FEED_ENABLED",
            category="TICK_FEED",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message="Active position tick feed is enabled",
            evidence={"ws_enabled": ws_enabled, "rest_fallback": rest_fallback},
            confidence=1.0,
        ))
    else:
        facts.append(DiagnosticFact(
            fact_id="TICK_FEED_DISABLED",
            category="TICK_FEED",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P3.value,
            message="Active position tick feed is disabled - SL/TP may use REST or candle cache",
            confidence=1.0,
        ))
        warnings.append("TICK_FEED_DISABLED")

    if ws_enabled:
        facts.append(DiagnosticFact(
            fact_id="TICK_FEED_WS_ENABLED",
            category="TICK_FEED",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message="Dhan WS tick feed is enabled",
            confidence=1.0,
        ))
    else:
        facts.append(DiagnosticFact(
            fact_id="TICK_FEED_WS_DISABLED",
            category="TICK_FEED",
            status=DiagnosticStatus.OK.value,
            severity=DiagnosticSeverity.INFO.value,
            message="Dhan WS tick feed is disabled",
            confidence=1.0,
        ))

    cache_path = DATA / ACTIVE_TICK_CACHE_FILE
    cache_data = safe_read_json(cache_path)
    open_positions = _safe_open_positions_count()

    threshold_hours = ACTIVE_TICK_STALE_SECONDS_DEFAULT / 3600.0

    if cache_data is None:
        missing_status = DiagnosticStatus.WARN.value if open_positions > 0 and (tick_enabled or ws_enabled) else DiagnosticStatus.OK.value
        facts.append(DiagnosticFact(
            fact_id="TICK_CACHE_MISSING",
            category="TICK_FEED",
            status=missing_status,
            severity=DiagnosticSeverity.P2.value if open_positions else DiagnosticSeverity.P3.value,
            message="Active tick cache file does not exist",
            evidence={"open_positions": open_positions},
            confidence=0.9,
            recommended_next_action="Tick cache will be created when tick feed starts",
        ))
        if missing_status == DiagnosticStatus.WARN.value:
            warnings.append("TICK_CACHE_MISSING")
    else:
        age_hours = file_age_hours(cache_path)
        rows = cache_data if isinstance(cache_data, list) else (cache_data.get("ticks") if isinstance(cache_data, dict) else [])
        row_count = len(rows) if isinstance(rows, list) else 0

        if age_hours is not None and age_hours <= threshold_hours:
            facts.append(DiagnosticFact(
                fact_id="TICK_CACHE_OK",
                category="TICK_FEED",
                status=DiagnosticStatus.OK.value,
                severity=DiagnosticSeverity.INFO.value,
                message=f"Tick cache exists with {row_count} entries, {age_hours:.2f}h old",
                evidence={"cache_age_hours": round(age_hours, 2), "entry_count": row_count},
                confidence=0.9,
            ))
        elif age_hours is not None:
            facts.append(DiagnosticFact(
                fact_id="TICK_CACHE_STALE",
                category="TICK_FEED",
                status=DiagnosticStatus.WARN.value,
                severity=DiagnosticSeverity.P2.value,
                message=f"Tick cache is {age_hours:.2f}h old ({row_count} entries)",
                evidence={"cache_age_hours": round(age_hours, 2), "entry_count": row_count, "open_positions": open_positions},
                confidence=0.8,
                recommended_next_action="Tick feed should refresh the cache",
            ))
            if open_positions > 0:
                warnings.append("TICK_CACHE_STALE_WITH_OPEN_POSITIONS")
        else:
            facts.append(DiagnosticFact(
                fact_id="TICK_CACHE_TIMESTAMP_UNKNOWN",
                category="TICK_FEED",
                status=DiagnosticStatus.UNKNOWN.value,
                severity=DiagnosticSeverity.P2.value,
                message=f"Tick cache timestamp could not be determined ({row_count} entries)",
                evidence={"entry_count": row_count, "open_positions": open_positions},
                confidence=0.7,
                recommended_next_action="Verify tick cache file metadata",
            ))
            warnings.append("TICK_CACHE_TIMESTAMP_UNKNOWN")

    sl_tp_source = _determine_sl_tp_source(tick_enabled, ws_enabled, rest_fallback, cache_data, cache_path)
    facts.append(DiagnosticFact(
        fact_id="SL_TP_DATA_SOURCE",
        category="TICK_FEED",
        status=sl_tp_source["status"],
        severity=DiagnosticSeverity.P2.value if sl_tp_source["status"] != DiagnosticStatus.OK.value else DiagnosticSeverity.INFO.value,
        message=f"SL/TP data source: {sl_tp_source['source']}",
        evidence={"source": sl_tp_source["source"], "detail": sl_tp_source["detail"]},
        confidence=sl_tp_source["confidence"],
        recommended_next_action=sl_tp_source.get("recommended", ""),
    ))
    if sl_tp_source["status"] == DiagnosticStatus.WARN.value:
        warnings.append(f"SL_TP_SOURCE_{sl_tp_source['source']}")

    if open_positions > 0 and not tick_enabled:
        facts.append(DiagnosticFact(
            fact_id="TICK_FEED_OFF_WITH_OPEN_POSITIONS",
            category="TICK_FEED",
            status=DiagnosticStatus.WARN.value,
            severity=DiagnosticSeverity.P2.value,
            message=f"{open_positions} open position(s) but tick feed is off",
            evidence={"open_positions": open_positions, "tick_feed_enabled": tick_enabled},
            confidence=0.85,
            recommended_next_action="Enable tick feed or ensure REST fallback is working",
        ))
        warnings.append("TICK_FEED_OFF_WITH_OPEN_POSITIONS")

    overall_status = _derive_overall_status(facts)
    return DoctorResult(
        doctor_name="tick_feed_doctor",
        status=overall_status,
        blockers=blockers,
        warnings=list(dict.fromkeys(warnings)),
        facts=facts,
        confidence=_compute_confidence(facts),
        evidence_summary=f"Tick feed diagnostics: enabled={tick_enabled}, ws={ws_enabled}, rest_fallback={rest_fallback}, open_positions={open_positions}",
        human_required=any(f.human_required for f in facts),
        recommended_next_action=_recommend_next(overall_status, warnings),
    )


def _safe_open_positions_count() -> int:
    try:
        positions = safe_read_json(DATA / "positions.json", [])
        return len(positions) if isinstance(positions, list) else 0
    except Exception:
        return -1


def _determine_sl_tp_source(tick_enabled: bool, ws_enabled: bool, rest_fallback: bool, cache_data: Any, cache_path: Path) -> dict:
    if tick_enabled and ws_enabled:
        if cache_data is not None:
            age_hours = file_age_hours(cache_path)
            if age_hours is not None and age_hours <= ACTIVE_TICK_STALE_SECONDS_DEFAULT / 3600.0:
                return {"status": DiagnosticStatus.OK.value, "source": "ACTIVE_TICK", "detail": "WebSocket tick feed active and cache fresh", "confidence": 0.95}
            detail = "WS tick feed enabled but cache timestamp is unknown" if age_hours is None else f"WS tick feed enabled but cache is {age_hours:.2f}h old"
            return {"status": DiagnosticStatus.WARN.value, "source": "ACTIVE_TICK", "detail": detail, "confidence": 0.8}
        return {"status": DiagnosticStatus.WARN.value, "source": "ACTIVE_TICK", "detail": "WS tick feed enabled but cache missing", "confidence": 0.7}
    if tick_enabled and rest_fallback:
        return {"status": DiagnosticStatus.WARN.value, "source": "REST_FALLBACK", "detail": "Using REST fallback for SL/TP data", "confidence": 0.85, "recommended": "Enable WS tick feed for better latency"}
    if cache_data is not None:
        return {"status": DiagnosticStatus.WARN.value, "source": "LTP_CACHE", "detail": "Using stale LTP cache for SL/TP data", "confidence": 0.7, "recommended": "Enable tick feed for live SL/TP tracking"}
    return {"status": DiagnosticStatus.WARN.value, "source": "STALE_OR_MISSING", "detail": "No tick source available for SL/TP", "confidence": 0.9, "recommended": "Enable tick feed with WS or REST fallback"}


def _derive_overall_status(facts: list[DiagnosticFact]) -> str:
    if any(f.status == DiagnosticStatus.STOP.value for f in facts):
        return DiagnosticStatus.STOP.value
    if any(f.status == DiagnosticStatus.BLOCKED.value for f in facts):
        return DiagnosticStatus.BLOCKED.value
    if any(f.status == DiagnosticStatus.HUMAN_REQUIRED.value for f in facts):
        return DiagnosticStatus.HUMAN_REQUIRED.value
    if any(f.status == DiagnosticStatus.WARN.value for f in facts):
        return DiagnosticStatus.WARN.value
    return DiagnosticStatus.OK.value


def _compute_confidence(facts: list[DiagnosticFact]) -> float:
    if not facts:
        return 0.0
    return sum(f.confidence for f in facts) / len(facts)


def _recommend_next(overall_status: str, warnings: list[str]) -> str:
    if overall_status == DiagnosticStatus.WARN.value:
        return "Address tick feed warnings: " + ", ".join(warnings[:3])
    if overall_status in (DiagnosticStatus.BLOCKED.value, DiagnosticStatus.STOP.value):
        return "Tick feed issues must be resolved"
    return "Tick feed is healthy"
