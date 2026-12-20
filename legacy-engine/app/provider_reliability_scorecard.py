from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from typing import Any


PROVIDER_RELIABILITY_OK = "PROVIDER_RELIABILITY_OK"
PROVIDER_RELIABILITY_DEGRADED = "PROVIDER_RELIABILITY_DEGRADED"


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in {None, ""}:
            return default
        return int(value)
    except Exception:
        return default


def _cfg_bool(cfg: Any | None, attr: str, env_name: str, default: bool) -> bool:
    value = getattr(cfg, attr, None) if cfg is not None else None
    if value is None:
        value = os.getenv(env_name, str(default))
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _cfg_int(cfg: Any | None, attr: str, env_name: str, default: int) -> int:
    value = getattr(cfg, attr, None) if cfg is not None else None
    if value is None:
        value = os.getenv(env_name)
    return _as_int(value, default)


def _health_rows(report: Any) -> list[dict[str, Any]]:
    rows = _get(report, "provider_health", []) or []
    return [row for row in rows if isinstance(row, dict)]


def _source_kind_map(report: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for row in _health_rows(report):
        name = str(row.get("name") or "").strip()
        kind = str(row.get("kind") or "").upper().strip()
        if name and kind:
            out[name] = kind
    return out


def _selected_sources(report: Any, key: str) -> dict[str, str]:
    sources = _get(report, key, {}) or {}
    return {str(symbol): str(source) for symbol, source in sources.items()} if isinstance(sources, dict) else {}


def _is_auth_error(row: dict[str, Any]) -> bool:
    text = f"{row.get('status') or ''} {row.get('last_error') or ''}".upper()
    return any(token in text for token in ("AUTH", "UNAUTHORIZED", "FORBIDDEN", "TOKEN", "CREDENTIAL"))


def _is_rate_limit_error(row: dict[str, Any]) -> bool:
    text = f"{row.get('status') or ''} {row.get('last_error') or ''}".upper()
    return any(token in text for token in ("RATE", "LIMIT", "THROTTLE", "COOLDOWN", "429"))


def _monitor_stale_events(monitor_protection: Any | None) -> int:
    if not monitor_protection:
        return 0
    status = str(_get(monitor_protection, "status", "") or "").upper()
    blockers = _get(monitor_protection, "blockers", []) or []
    if isinstance(blockers, str):
        blockers = [blockers]
    stale_blockers = [
        blocker
        for blocker in blockers
        if "MONITOR_LTP_SOFT_STALE" in str(blocker).upper()
        or "MONITOR_LTP_HARD_STALE" in str(blocker).upper()
        or "FAST_MONITOR_STALE" in str(blocker).upper()
    ]
    return int(status in {"SOFT_STALE_REFRESH", "HARD_STALE_FAILSAFE", "FAST_MONITOR_STALE"}) + len(stale_blockers)


def _final30_repair_events(report: Any, final30_repair: Any | None) -> int:
    if final30_repair:
        return 1
    return int(str(_get(report, "next_action", "") or "").upper() in {"RUN_FINAL30_LTP_REFRESH", "RUN_FINAL30_CANDLE_HYDRATION"})


@dataclass
class ProviderReliabilityScorecard:
    ltp_success_count: int = 0
    ltp_missing_count: int = 0
    ltp_stale_count: int = 0
    candle_success_count: int = 0
    candle_missing_count: int = 0
    candle_stale_count: int = 0
    monitor_stale_events: int = 0
    final30_repair_events: int = 0
    provider_auth_errors: int = 0
    provider_rate_limit_errors: int = 0
    backup_used_count: int = 0
    provider_demoted_reason: str | None = None
    provider_reliability_status: str = PROVIDER_RELIABILITY_OK
    advisory_only: bool = True
    blocking_enabled: bool = False
    blocks_trading: bool = False
    warnings: list[str] = field(default_factory=list)


def build_provider_reliability_scorecard(
    report: Any,
    *,
    cfg: Any | None = None,
    monitor_protection: Any | None = None,
    final30_repair: Any | None = None,
) -> dict[str, Any]:
    score = ProviderReliabilityScorecard(
        ltp_success_count=_as_int(_get(report, "fresh_ltp_count", 0)),
        ltp_missing_count=_as_int(_get(report, "missing_ltp_count", 0)),
        ltp_stale_count=_as_int(_get(report, "stale_ltp_count", 0)),
        candle_success_count=_as_int(_get(report, "fresh_candle_count", 0)),
        candle_missing_count=_as_int(_get(report, "missing_candle_count", 0)),
        candle_stale_count=_as_int(_get(report, "stale_candle_count", 0)),
        monitor_stale_events=_monitor_stale_events(monitor_protection),
        final30_repair_events=_final30_repair_events(report, final30_repair),
    )

    for row in _health_rows(report):
        score.provider_auth_errors += int(_is_auth_error(row))
        score.provider_rate_limit_errors += int(_is_rate_limit_error(row))

    source_kinds = _source_kind_map(report)
    backup_sources = 0
    for selected in (
        _selected_sources(report, "selected_ltp_sources"),
        _selected_sources(report, "selected_candle_sources"),
    ):
        for source in selected.values():
            normalized = str(source or "").strip()
            if (
                source_kinds.get(normalized) == "BACKUP"
                or normalized.lower().startswith("backup")
                or normalized.lower().startswith("zerodha")
            ):
                backup_sources += 1
    score.backup_used_count = backup_sources

    stale_threshold = max(1, _cfg_int(cfg, "provider_reliability_stale_ltp_degrade_threshold", "PROVIDER_RELIABILITY_STALE_LTP_DEGRADE_THRESHOLD", 3))
    missing_threshold = max(1, _cfg_int(cfg, "provider_reliability_missing_ltp_degrade_threshold", "PROVIDER_RELIABILITY_MISSING_LTP_DEGRADE_THRESHOLD", 3))

    if score.provider_auth_errors:
        score.provider_demoted_reason = "PROVIDER_AUTH_ERRORS"
    elif score.provider_rate_limit_errors:
        score.provider_demoted_reason = "PROVIDER_RATE_LIMIT_ERRORS"
    elif score.ltp_stale_count >= stale_threshold:
        score.provider_demoted_reason = "REPEATED_STALE_LTP"
    elif score.ltp_missing_count >= missing_threshold:
        score.provider_demoted_reason = "REPEATED_MISSING_LTP"

    if score.provider_demoted_reason:
        score.provider_reliability_status = PROVIDER_RELIABILITY_DEGRADED

    score.blocking_enabled = _cfg_bool(cfg, "provider_reliability_blocking_enabled", "PROVIDER_RELIABILITY_BLOCKING_ENABLED", False)
    score.blocks_trading = bool(score.blocking_enabled and score.provider_reliability_status == PROVIDER_RELIABILITY_DEGRADED)
    score.advisory_only = not score.blocks_trading
    if not score.blocks_trading and score.provider_reliability_status == PROVIDER_RELIABILITY_DEGRADED:
        score.warnings.append("PROVIDER_RELIABILITY_ADVISORY_ONLY")

    return asdict(score)
