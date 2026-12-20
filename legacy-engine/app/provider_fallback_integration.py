from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.candle_evidence import current_session_completed_candles, parse_candle_time

IP4_VERSION = "cp-integration-ip4-v1"

EFFECTIVE_NATIVE_READY = "NATIVE_READY"
EFFECTIVE_LTP_DERIVED = "LTP_DERIVED_FALLBACK"
EFFECTIVE_NOT_READY = "NOT_READY"
EFFECTIVE_NATIVE_STALE = "NATIVE_STALE"
EFFECTIVE_MISSING = "MISSING"

SOURCE_NATIVE = "native"
SOURCE_LTP_DERIVED = "ltp_derived"
SOURCE_NONE = "none"

QUALITY_GOOD = "GOOD"
MAX_FINAL30_SYMBOLS = 30

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _today_ist() -> str:
    from zoneinfo import ZoneInfo
    return datetime.now(timezone.utc).astimezone(ZoneInfo("Asia/Kolkata")).date().isoformat()


def _safe_int(value: Any, fallback: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return fallback


def _safe_str(value: Any, fallback: str = "") -> str:
    if value is None:
        return fallback
    text = str(value).strip()
    return text if text else fallback


def _read_json(name: str, default: Any = None) -> Any:
    try:
        path = DATA / name
        if not path.exists():
            return default
        return json.loads(path.read_text())
    except Exception:
        return default


def _bounded_final30_symbols(
    symbols: list[str] | None,
    *,
    max_symbols: int = MAX_FINAL30_SYMBOLS,
) -> tuple[list[str], int]:
    if not symbols:
        return [], 0
    limit = max(1, min(_safe_int(max_symbols, MAX_FINAL30_SYMBOLS), MAX_FINAL30_SYMBOLS))
    bounded: list[str] = []
    for raw in symbols:
        symbol = _safe_str(raw).upper()
        if symbol and symbol not in bounded:
            bounded.append(symbol)
        if len(bounded) >= limit:
            break
    return bounded, len(symbols)


def _normalize_symbol_map(values: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(values, dict):
        return {}
    normalized: dict[str, Any] = {}
    for symbol, value in values.items():
        symbol_up = _safe_str(symbol).upper()
        if symbol_up:
            normalized[symbol_up] = value
    return normalized


def _load_final30_symbols() -> list[str]:
    lock = _read_json("final_30_today.json", {}) or {}
    if not isinstance(lock, dict):
        return []
    raw = lock.get("final_30_symbols") or lock.get("symbols") or []
    if not isinstance(raw, list):
        return []
    symbols, _input_count = _bounded_final30_symbols(raw)
    return symbols


def _load_native_candles() -> dict[str, Any]:
    return _normalize_symbol_map(_read_json("dhan_candle_cache.json", {}) or {})


def _load_ltp_derived_candles() -> dict[str, Any]:
    explicit = _read_json("ltp_derived_cache.json", None)
    if isinstance(explicit, dict):
        return _normalize_symbol_map(explicit)
    cache = _read_json("dhan_ltp_cache.json", {}) or {}
    return _normalize_symbol_map(cache)


def load_provider_fallback_inputs() -> tuple[list[str], dict[str, Any], dict[str, Any]]:
    return _load_final30_symbols(), _load_native_candles(), _load_ltp_derived_candles()


@dataclass
class EffectiveCandleReadiness:
    symbol: str = ""
    native_candle_ready: bool = False
    native_candle_count: int = 0
    native_is_fresh: bool = False
    native_age_seconds: int | None = None
    ltp_derived_ready: bool = False
    ltp_derived_quality: str = ""
    ltp_derived_sample_count: int = 0
    ltp_derived_age_seconds: int | None = None
    effective_paper_candle_ready: bool = False
    effective_source: str = SOURCE_NONE
    live_eligible: bool = False
    status: str = EFFECTIVE_MISSING
    blocker: str | None = None
    reason: str | None = None


@dataclass
class ProviderFallbackIntegrationReport:
    schema_version: str = IP4_VERSION
    generated_at: str = ""
    trading_date: str = ""
    final30_locked: bool = False
    total_final30_symbols: int = 0
    native_ready_count: int = 0
    native_stale_count: int = 0
    native_missing_count: int = 0
    ltp_derived_good_count: int = 0
    ltp_derived_thin_count: int = 0
    ltp_derived_stale_count: int = 0
    ltp_derived_invalid_count: int = 0
    effective_paper_ready_count: int = 0
    min_required_count: int = 15
    fallback_available: bool = False
    can_use_for_paper_runtime: bool = False
    can_use_for_live_runtime: bool = False
    source_mix: dict[str, int] = field(default_factory=lambda: {"native": 0, "ltp_derived": 0, "none": 0})
    symbol_statuses: list[EffectiveCandleReadiness] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_safe_action: str = ""


def _classify_native(
    symbol_candles: Any,
    now: datetime | None = None,
) -> tuple[bool, int, bool, int | None]:
    if not symbol_candles:
        return False, 0, False, None
    now = now or _now_utc()
    if isinstance(symbol_candles, dict):
        raw = dict(symbol_candles)
        if not isinstance(raw.get("candles"), list):
            for key in ("data", "entries"):
                if isinstance(raw.get(key), list):
                    raw["candles"] = raw[key]
                    break
    elif isinstance(symbol_candles, list):
        raw = {"interval": "5minute", "candles": symbol_candles}
    else:
        return False, 0, False, None
    completed = current_session_completed_candles(raw, now=now)
    candles = completed["candles"]
    count = int(completed["count"])
    if count < 1:
        return False, 0, False, None
    latest_end = parse_candle_time(candles[-1].get("bar_end_time"))
    age = max(0, int((now - latest_end).total_seconds())) if latest_end is not None else None
    return True, count, bool(age is not None and age < 300), age


def _parse_ts(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        try:
            val = float(raw)
            if val > 10_000_000_000:
                val /= 1000.0
            return datetime.fromtimestamp(val, tz=timezone.utc)
        except Exception:
            return None
    text = _safe_str(raw)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _effective_for_symbol(
    symbol: str,
    native_data: Any,
    ltp_candle: Any,
    now: datetime | None = None,
) -> EffectiveCandleReadiness:
    now = now or _now_utc()
    has_native, native_count, native_fresh, native_age = _classify_native(native_data, now=now)
    ltp_ready = False
    ltp_quality = ""
    ltp_count = 0
    ltp_age = None
    if ltp_candle is not None:
        if hasattr(ltp_candle, "quality_status"):
            ltp_quality = getattr(ltp_candle, "quality_status", "") or ""
            ltp_count = _safe_int(getattr(ltp_candle, "sample_count", 0))
            ltp_age = getattr(ltp_candle, "latest_sample_age_seconds", None)
            ltp_ready = ltp_quality == QUALITY_GOOD
        elif isinstance(ltp_candle, dict):
            ltp_quality = _safe_str(ltp_candle.get("quality_status", ""))
            ltp_count = _safe_int(ltp_candle.get("sample_count", 0))
            ltp_age = ltp_candle.get("latest_sample_age_seconds")
            ltp_ready = ltp_quality == QUALITY_GOOD

    effective_ready = False
    effective_source = SOURCE_NONE
    status = EFFECTIVE_MISSING
    live_eligible = False
    blocker = None
    reason = None

    if has_native and native_fresh:
        effective_ready = True
        effective_source = SOURCE_NATIVE
        status = EFFECTIVE_NATIVE_READY
        live_eligible = False
    elif ltp_ready:
        effective_ready = True
        effective_source = SOURCE_LTP_DERIVED
        status = EFFECTIVE_LTP_DERIVED
        live_eligible = False
    elif has_native and not native_fresh:
        effective_ready = False
        effective_source = SOURCE_NONE
        status = EFFECTIVE_NATIVE_STALE
        live_eligible = False
        blocker = "STALE_NATIVE"
        reason = f"native_stale_age={native_age}"
    elif not has_native:
        effective_ready = False
        effective_source = SOURCE_NONE
        status = EFFECTIVE_MISSING
        live_eligible = False
        blocker = "MISSING_NATIVE"
        reason = "no_native_candle_data"

    return EffectiveCandleReadiness(
        symbol=symbol,
        native_candle_ready=has_native,
        native_candle_count=native_count,
        native_is_fresh=native_fresh,
        native_age_seconds=native_age,
        ltp_derived_ready=ltp_ready,
        ltp_derived_quality=ltp_quality,
        ltp_derived_sample_count=ltp_count,
        ltp_derived_age_seconds=ltp_age,
        effective_paper_candle_ready=effective_ready,
        effective_source=effective_source,
        live_eligible=live_eligible,
        status=status,
        blocker=blocker,
        reason=reason,
    )


def build_provider_fallback_integration_report(
    final30_symbols: list[str] | None = None,
    native_candles_by_symbol: dict[str, Any] | None = None,
    ltp_derived_by_symbol: dict[str, Any] | None = None,
    *,
    now: datetime | None = None,
    min_required_count: int = 15,
    max_symbols: int = MAX_FINAL30_SYMBOLS,
) -> ProviderFallbackIntegrationReport:
    now = now or _now_utc()
    trading_date = _today_ist()

    bounded_symbols, original_symbol_count = _bounded_final30_symbols(
        final30_symbols,
        max_symbols=max_symbols,
    )

    if not bounded_symbols:
        return ProviderFallbackIntegrationReport(
            schema_version=IP4_VERSION,
            generated_at=now.isoformat(),
            trading_date=trading_date,
            final30_locked=False,
            blockers=["FINAL30_NOT_LOCKED"],
            warnings=[],
            next_safe_action="LOCK_FINAL30_FIRST",
        )

    native_candles = _normalize_symbol_map(native_candles_by_symbol)
    ltp_derived = _normalize_symbol_map(ltp_derived_by_symbol)

    symbol_statuses: list[EffectiveCandleReadiness] = []
    native_ready = 0
    native_stale = 0
    native_missing = 0
    ltp_good = 0
    ltp_thin = 0
    ltp_stale = 0
    ltp_invalid = 0
    effective_ready = 0

    for symbol in bounded_symbols:
        native_data = native_candles.get(symbol)
        ltp_data = ltp_derived.get(symbol)

        status = _effective_for_symbol(symbol, native_data, ltp_data, now=now)
        symbol_statuses.append(status)

        if not status.native_candle_ready or not status.native_is_fresh:
            if status.native_candle_ready:
                native_stale += 1
            else:
                native_missing += 1
        if status.native_candle_ready and status.native_is_fresh:
            native_ready += 1

        qual = status.ltp_derived_quality
        if qual == QUALITY_GOOD:
            ltp_good += 1
        elif qual == "THIN":
            ltp_thin += 1
        elif qual == "STALE":
            ltp_stale += 1
        elif qual in ("INVALID", "INSUFFICIENT"):
            ltp_invalid += 1

        if status.effective_paper_candle_ready:
            effective_ready += 1
        elif status.ltp_derived_ready and status.effective_paper_candle_ready:
            effective_ready += 1

    # Recompute effective_ready: native fresh OR LTP GOOD
    effective_ready = sum(1 for s in symbol_statuses if s.effective_paper_candle_ready)

    source_mix = {
        "native": sum(1 for s in symbol_statuses if s.effective_source == SOURCE_NATIVE),
        "ltp_derived": sum(1 for s in symbol_statuses if s.effective_source == SOURCE_LTP_DERIVED),
        "none": sum(1 for s in symbol_statuses if s.effective_source == SOURCE_NONE),
    }

    fallback_available = effective_ready >= min_required_count and source_mix["ltp_derived"] > 0
    can_use_for_paper = fallback_available and source_mix["ltp_derived"] > 0

    blockers: list[str] = []
    warnings: list[str] = []

    if original_symbol_count > len(bounded_symbols):
        warnings.append(f"FINAL30_SYMBOLS_CAPPED:{len(bounded_symbols)}/{original_symbol_count}")

    if not fallback_available and effective_ready < min_required_count:
        blockers.append(f"INSUFFICIENT_EFFECTIVE_READINESS:{effective_ready}/{min_required_count}")

    if source_mix["ltp_derived"] > 0 and source_mix["none"] > 0:
        blocked_symbols = [s.symbol for s in symbol_statuses if s.effective_source == SOURCE_NONE]
        if blocked_symbols:
            blockers.append(f"BLOCKED_SYMBOLS:{len(blocked_symbols)}")

    next_action = "CHECK_OPERATOR_GUIDANCE"
    if fallback_available:
        next_action = "EVALUATE_FALLBACK_FOR_PAPER_RUNTIME"
    elif effective_ready > 0:
        next_action = "IMPROVE_LTP_COVERAGE"
    else:
        next_action = "FIX_NATIVE_CANDLE_READINESS"

    return ProviderFallbackIntegrationReport(
        schema_version=IP4_VERSION,
        generated_at=now.isoformat(),
        trading_date=trading_date,
        final30_locked=True,
        total_final30_symbols=len(bounded_symbols),
        native_ready_count=native_ready,
        native_stale_count=native_stale,
        native_missing_count=native_missing,
        ltp_derived_good_count=ltp_good,
        ltp_derived_thin_count=ltp_thin,
        ltp_derived_stale_count=ltp_stale,
        ltp_derived_invalid_count=ltp_invalid,
        effective_paper_ready_count=effective_ready,
        min_required_count=min_required_count,
        fallback_available=fallback_available,
        can_use_for_paper_runtime=can_use_for_paper,
        can_use_for_live_runtime=False,
        source_mix=source_mix,
        symbol_statuses=symbol_statuses,
        blockers=blockers,
        warnings=warnings,
        next_safe_action=next_action,
    )


def merge_effective_paper_readiness(
    existing_readiness: dict[str, Any] | None = None,
    fallback_report: ProviderFallbackIntegrationReport | None = None,
) -> dict[str, Any]:
    result = dict(existing_readiness or {})
    if fallback_report is None:
        result["ltp_fallback"] = {"available": False, "reason": "no_report"}
        return result
    result["ltp_fallback"] = {
        "available": fallback_report.fallback_available,
        "source": "LTP_DERIVED",
        "good_count": fallback_report.ltp_derived_good_count,
        "effective_paper_ready_count": fallback_report.effective_paper_ready_count,
        "native_ready_count": fallback_report.native_ready_count,
        "min_required": fallback_report.min_required_count,
        "can_use_for_paper_runtime": fallback_report.can_use_for_paper_runtime,
        "can_use_for_live_runtime": False,
        "blockers": fallback_report.blockers,
        "warnings": fallback_report.warnings,
        "next_safe_action": fallback_report.next_safe_action,
    }
    result["effective_paper_ready_count"] = fallback_report.effective_paper_ready_count
    result["fallback_available"] = fallback_report.fallback_available
    return result


def provider_fallback_report_to_dict(
    report: ProviderFallbackIntegrationReport,
) -> dict[str, Any]:
    d = asdict(report)
    d["symbol_statuses"] = [asdict(s) for s in report.symbol_statuses]
    return d


def render_provider_fallback_human(report: ProviderFallbackIntegrationReport) -> str:
    lines: list[str] = []
    lines.append(f"  SCHEMA:              {report.schema_version}")
    lines.append(f"  TIMESTAMP:           {report.generated_at[:19]}")
    lines.append(f"  TRADING DATE:        {report.trading_date}")
    lines.append(f"  FINAL30 LOCKED:      {str(report.final30_locked).lower()}")
    lines.append(f"  TOTAL FINAL30:       {report.total_final30_symbols}")
    lines.append(f"  NATIVE READY:        {report.native_ready_count}")
    lines.append(f"  NATIVE STALE:        {report.native_stale_count}")
    lines.append(f"  NATIVE MISSING:      {report.native_missing_count}")
    lines.append(f"  LTP GOOD:            {report.ltp_derived_good_count}")
    lines.append(f"  LTP THIN:            {report.ltp_derived_thin_count}")
    lines.append(f"  LTP STALE:           {report.ltp_derived_stale_count}")
    lines.append(f"  LTP INVALID:         {report.ltp_derived_invalid_count}")
    lines.append(f"  EFFECTIVE READY:     {report.effective_paper_ready_count}")
    lines.append(f"  MIN REQUIRED:        {report.min_required_count}")
    lines.append(f"  FALLBACK AVAILABLE:  {str(report.fallback_available).lower()}")
    lines.append(f"  CAN USE PAPER:       {str(report.can_use_for_paper_runtime).lower()}")
    lines.append(f"  CAN USE LIVE:        {str(report.can_use_for_live_runtime).lower()}")
    lines.append(f"  SOURCE MIX:          {report.source_mix}")
    lines.append(f"  NEXT SAFE ACTION:    {report.next_safe_action}")
    if report.blockers:
        lines.append(f"  BLOCKERS:            {'; '.join(report.blockers)}")
    if report.warnings:
        lines.append(f"  WARNINGS:            {'; '.join(report.warnings)}")
    if report.symbol_statuses:
        lines.append("")
        lines.append(f"  SYMBOL STATUSES ({len(report.symbol_statuses)}):")
        for s in report.symbol_statuses:
            src_icon = {"native": "N", "ltp_derived": "L", "none": "-"}.get(s.effective_source, "?")
            ready_icon = "OK" if s.effective_paper_candle_ready else "XX"
            qual = s.ltp_derived_quality or "-"
            lines.append(f"    [{ready_icon}/{src_icon}] {s.symbol:<12s} native={str(s.native_is_fresh):<5s} ltp_qual={qual:<12s} source={s.effective_source:<12s}")
    return "\n".join(lines)


def decision_from_provider_fallback_report(
    report: ProviderFallbackIntegrationReport | None = None,
    *,
    provider_decision_status: str = "unknown",
    final30_decision_status: str = "unknown",
) -> dict[str, Any]:
    if report is None:
        return {
            "schema_version": IP4_VERSION,
            "source": "LTP_DERIVED_FALLBACK",
            "status": "NOT_AVAILABLE",
            "fallback_available": False,
            "can_use_for_live_runtime": False,
            "effective_paper_ready_count": 0,
            "provider_decision_status": provider_decision_status,
            "final30_decision_status": final30_decision_status,
            "blockers": ["NO_FALLBACK_REPORT"],
            "next_safe_action": "CHECK_PROVIDER_FALLBACK_INTEGRATION",
        }
    return {
        "schema_version": IP4_VERSION,
        "source": "LTP_DERIVED_FALLBACK",
        "status": "AVAILABLE" if report.fallback_available else "INSUFFICIENT",
        "fallback_available": report.fallback_available,
        "can_use_for_paper_runtime": report.can_use_for_paper_runtime,
        "can_use_for_live_runtime": False,
        "effective_paper_ready_count": report.effective_paper_ready_count,
        "native_ready_count": report.native_ready_count,
        "ltp_derived_good_count": report.ltp_derived_good_count,
        "min_required_count": report.min_required_count,
        "source_mix": report.source_mix,
        "provider_decision_status": provider_decision_status,
        "final30_decision_status": final30_decision_status,
        "blockers": list(report.blockers),
        "warnings": list(report.warnings),
        "next_safe_action": report.next_safe_action,
    }


def build_fallback_component_from_integration_report(
    report: ProviderFallbackIntegrationReport | None = None,
) -> dict[str, Any]:
    if report is None:
        return {
            "component_name": "provider_fallback_integration",
            "status": "NOT_AVAILABLE",
            "allowed": False,
            "blocker_code": "FALLBACK_NOT_EVALUATED",
            "evidence": {},
            "next_safe_action": "EVALUATE_LTP_FALLBACK",
        }
    evidence = {
        "final30_locked": report.final30_locked,
        "total_final30_symbols": report.total_final30_symbols,
        "native_ready_count": report.native_ready_count,
        "native_stale_count": report.native_stale_count,
        "ltp_derived_good_count": report.ltp_derived_good_count,
        "effective_paper_ready_count": report.effective_paper_ready_count,
        "min_required_count": report.min_required_count,
        "fallback_available": report.fallback_available,
        "can_use_for_paper_runtime": report.can_use_for_paper_runtime,
        "source_mix_native": report.source_mix.get("native", 0),
        "source_mix_ltp_derived": report.source_mix.get("ltp_derived", 0),
        "source_mix_none": report.source_mix.get("none", 0),
    }
    if not report.final30_locked:
        return {
            "component_name": "provider_fallback_integration",
            "status": "BLOCKED",
            "allowed": False,
            "blocker_code": "FINAL30_NOT_LOCKED",
            "reason_code": "final30_required",
            "human_message": "Final30 not locked — fallback cannot evaluate symbols",
            "evidence": evidence,
            "next_safe_action": "LOCK_FINAL30_FIRST",
        }
    if report.fallback_available:
        return {
            "component_name": "provider_fallback_integration",
            "status": "READY",
            "allowed": True,
            "blocker_code": None,
            "reason_code": f"effective={report.effective_paper_ready_count}/{report.min_required_count}",
            "human_message": f"LTP fallback available: {report.ltp_derived_good_count} GOOD symbols",
            "evidence": evidence,
            "next_safe_action": "EVALUATE_FALLBACK_FOR_PAPER_RUNTIME",
        }
    if report.effective_paper_ready_count > 0:
        return {
            "component_name": "provider_fallback_integration",
            "status": "PARTIAL",
            "allowed": False,
            "blocker_code": "FALLBACK_INSUFFICIENT",
            "reason_code": f"effective={report.effective_paper_ready_count}/{report.min_required_count}",
            "human_message": f"LTP fallback insufficient: {report.effective_paper_ready_count}/{report.min_required_count}",
            "evidence": evidence,
            "next_safe_action": "COLLECT_MORE_LTP_SAMPLES",
        }
    return {
        "component_name": "provider_fallback_integration",
        "status": "NOT_AVAILABLE",
        "allowed": False,
        "blocker_code": "FALLBACK_NO_COVERAGE",
        "reason_code": "no_effective_coverage",
        "human_message": "No effective candle coverage from LTP fallback",
        "evidence": evidence,
        "next_safe_action": "FIX_NATIVE_CANDLE_READINESS",
    }
