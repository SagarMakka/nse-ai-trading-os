from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app import storage
from app.api_budget_governor import can_check_symbols, record_checks, status as budget_status
from app.candidate_normalizer import normalize_candidates
from app.dhan_market_data import warmup_market_data
from app.event_sources import collect_event_symbols
from app.exchange_calendar import calendar_status
from app.storage import read_json, write_json
from app.candle_evidence import current_session_completed_candles
from app.symbol_ltp_freshness import evaluate_symbol_ltp_freshness
from app.universe import resolve_dynamic_universe
from app.universe_buckets import BUCKETS, bucket_breakdown, intraday_equity_rejection_reasons, normalize_symbol, source_weight, valid_nse_eq_symbol
from app.phase4.current_day_pulse import generate_pulse_candidates
from app.universe_quality import quality_report

IST = ZoneInfo("Asia/Kolkata")

BASE_FILE = "base_universe_next_day.json"
ACTIVE_FILE = "active_universe_today.json"
LOCK_FILE = "final_30_today.json"
INJECTION_FILE = "watchlist_injection_pool.json"

FINAL30_TARGET_COUNT = 30
PROGRESSIVE_MIN_VALIDATED_SYMBOLS = 10
PROGRESSIVE_PREFERRED_MIN_SYMBOLS = 15
DYNAMIC_BASE_TARGET_SIZE = 450
DYNAMIC_BASE_MIN_SIZE = 250
DYNAMIC_BASE_MAX_SIZE = 650
ACTIVE_UNIVERSE_TARGET_SIZE = 400
ACTIVE_UNIVERSE_MIN_SIZE = 250
ACTIVE_UNIVERSE_MAX_SIZE = 650
FULL_UNIVERSE_ESTIMATE = 3500


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today() -> str:
    return datetime.now(IST).date().isoformat()


def _parse_ts(raw: Any) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _is_today_ist(raw: Any) -> bool:
    ts = _parse_ts(raw)
    return bool(ts and ts.astimezone(IST).date().isoformat() == _today())


def _current_day_validated_symbols(symbols: list[str]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    try:
        from app.canonical_market_data_plane import CanonicalMarketDataStore, MarketDataPlanePolicy, load_active_plane_status

        if load_active_plane_status().get("active"):
            policy = MarketDataPlanePolicy()
            store = CanonicalMarketDataStore()
            latest = store.latest_canonical(symbols, freshness_seconds=policy.symbol_freshness_seconds)
            from app.strategy_candle_data import load_strategy_candle_cache

            candle_rows = load_strategy_candle_cache(symbols, interval="1minute")
            candle_ready = {
                symbol
                for symbol, envelope in candle_rows.items()
                if current_session_completed_candles(envelope).get("count", 0) >= 1
            }
            rows = [
                {
                    "symbol": symbol,
                    "fresh_ltp": True,
                    "fresh_candle": symbol in candle_ready,
                    "current_day_validated": True,
                    "validation_source": "CANONICAL_MARKET_DATA_PLANE",
                    "ltp": latest[symbol]["ltp"],
                    "canonical_provider": latest[symbol]["provider"],
                }
                for symbol in symbols
                if latest.get(symbol, {}).get("fresh") and symbol in candle_ready
            ]
            if rows:
                return rows, {
                    "validated": len(rows),
                    "canonical_market_data_plane": True,
                    "stale_ltp": max(0, len(symbols) - len(latest)),
                    "missing_ltp": len([s for s in symbols if s not in latest]),
                    "candles_missing": max(0, len(symbols) - len(candle_ready)),
                    "stale_candles": 0,
                    "provider_not_ready": 0,
                    "budget_blocked": 0,
                }
    except Exception:
        pass
    ltp_cache = read_json("dhan_ltp_cache.json", {}) or {}
    from app.strategy_candle_data import load_strategy_candle_cache

    candle_cache = load_strategy_candle_cache(symbols, interval="5minute", now=datetime.now(timezone.utc))
    breakdown = {
        "validated": 0,
        "stale_ltp": 0,
        "missing_ltp": 0,
        "candles_missing": 0,
        "stale_candles": 0,
        "provider_not_ready": 0,
        "budget_blocked": 0,
    }
    rows: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    for symbol in symbols:
        freshness = evaluate_symbol_ltp_freshness(symbol, ltp_cache, now=now)
        price = freshness.get("price")
        if price is None or price <= 0:
            breakdown["missing_ltp"] += 1
            continue
        eligibility_reasons = intraday_equity_rejection_reasons(symbol, ltp=price, min_price=20.0)
        if eligibility_reasons:
            breakdown["eligibility_rejected"] = breakdown.get("eligibility_rejected", 0) + 1
            continue
        if not freshness.get("fresh"):
            breakdown["stale_ltp"] += 1
            continue
        candle_row = candle_cache.get(symbol) if isinstance(candle_cache, dict) else None
        completed = current_session_completed_candles(candle_row, now=now)
        if not isinstance(candle_row, dict) or not candle_row.get("candles"):
            breakdown["candles_missing"] += 1
            continue
        if completed["count"] < 1:
            breakdown["stale_candles"] += 1
            continue
        rows.append(
            {
                "symbol": symbol,
                "fresh_ltp": True,
                "fresh_candle": True,
                "current_day_validated": True,
                "validation_source": "CURRENT_DAY_PROVIDER_CACHE",
                "ltp": price,
            }
        )
    breakdown["validated"] = len(rows)
    return rows, breakdown


def _score_float(value: Any, default: float = 0.0) -> float:
    try:
        if value in {None, ""}:
            return default
        return float(value)
    except Exception:
        return default


def _hash(payload: dict[str, Any]) -> str:
    symbols = ",".join(str(s) for s in payload.get("symbols") or [])
    raw = f"{payload.get('date')}|{payload.get('status')}|{symbols}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _add(by_symbol: dict[str, dict[str, Any]], symbol: Any, bucket: str, reason: str, score: float = 1.0, extra: dict[str, Any] | None = None) -> None:
    symbol = normalize_symbol(symbol)
    if not valid_nse_eq_symbol(symbol) or bucket not in BUCKETS:
        return
    row = by_symbol.setdefault(
        symbol,
        {
            "symbol": symbol,
            "exchange_segment": "NSE_EQ",
            "source_buckets": [],
            "bucket_scores": {},
            "liquidity_score": 0.0,
            "volatility_score": 0.0,
            "continuity_score": 0.0,
            "learning_score": 0.0,
            "previous_day_reason": reason,
            "quality_flags": [],
        },
    )
    if bucket not in row["source_buckets"]:
        row["source_buckets"].append(bucket)
    row["bucket_scores"][bucket] = max(_score_float(row["bucket_scores"].get(bucket)), round(source_weight(bucket) * score, 4))
    row["liquidity_score"] = max(_score_float(row.get("liquidity_score")), _score_float((extra or {}).get("liquidity_score"), source_weight(bucket)))
    row["volatility_score"] = max(_score_float(row.get("volatility_score")), _score_float((extra or {}).get("volatility_score"), source_weight(bucket) / 2.0))
    row["continuity_score"] = max(_score_float(row.get("continuity_score")), _score_float((extra or {}).get("continuity_score"), 15.0 if bucket in {"PREVIOUS_FINAL30", "SECTOR_CONTINUITY", "LIQUID_CORE"} else 5.0))
    row["learning_score"] = max(_score_float(row.get("learning_score")), _score_float((extra or {}).get("learning_score"), 20.0 if bucket == "LEARNING_WATCHLIST" else 0.0))
    if extra:
        row.update({k: v for k, v in extra.items() if k not in {"source_buckets", "bucket_scores"}})


def _candidate_score(row: dict[str, Any]) -> float:
    return round(
        sum(_score_float(v) for v in (row.get("bucket_scores") or {}).values())
        + _score_float(row.get("liquidity_score"))
        + _score_float(row.get("volatility_score"))
        + _score_float(row.get("continuity_score"))
        + _score_float(row.get("learning_score")),
        4,
    )


def _attach_pulse_scores(
    validated_rows: list[dict[str, Any]],
    pulse_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    pulse_map: dict[str, dict[str, Any]] = {}
    for pr in pulse_rows:
        if not isinstance(pr, dict):
            continue
        sym = pr.get("symbol")
        if sym:
            pulse_map[sym] = pr
    result = []
    for row in validated_rows:
        new_row = dict(row)
        symbol = new_row.get("symbol")
        if symbol and symbol in pulse_map:
            pulse = pulse_map[symbol]
            new_row["pulse_score"] = pulse.get("pulse_score")
            new_row["pulse_evidence"] = pulse.get("evidence", [])
            new_row["pulse_warnings"] = pulse.get("warnings", [])
        result.append(new_row)
    return result


def _rank_validated_active_universe(
    validated_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    ranked = []
    for idx, row in enumerate(validated_rows):
        new_row = dict(row)
        has_pulse = row.get("pulse_score") not in {None, ""}
        pulse = _score_float(row.get("pulse_score"), 0.0) if has_pulse else 0.0
        composite = pulse
        new_row["composite_score"] = round(composite, 6)
        new_row["_pulse_rank_index"] = idx
        ranked.append(new_row)
    ranked.sort(
        key=lambda r: (
            0 if r.get("pulse_score") not in {None, ""} else 1,
            -_score_float(r.get("composite_score"), 0.0),
            int(r.get("_pulse_rank_index") or 0),
        )
    )
    for row in ranked:
        row.pop("_pulse_rank_index", None)
    return ranked


def _select_today_override_slots(
    selected_rows: list[dict[str, Any]],
    max_slots: int = 3,
) -> dict[str, Any]:
    def _empty_policy() -> dict[str, Any]:
        return {
            "today_override_slots_enabled": True,
            "max_today_override_slots": max_slots,
            "today_override_slots_used": 0,
            "today_override_symbols": [],
            "final30_intraday_replacement_enabled": False,
            "max_replacements_per_day": 0,
            "replacements_used_today": 0,
            "mutation_after_lock_enabled": False,
        }

    if not selected_rows:
        return _empty_policy()
    candidates = []
    for idx, row in enumerate(selected_rows):
        fresh_validated = bool(row.get("current_day_validated") or row.get("fresh_ltp")) and bool(row.get("fresh_candle"))
        if not fresh_validated:
            continue
        pulse = row.get("pulse_score")
        has_pulse = pulse not in {None, ""} and _score_float(pulse, 0.0) > 0
        if has_pulse:
            candidates.append((idx, row))
    candidates.sort(key=lambda x: -_score_float(x[1].get("composite_score"), 0.0))
    chosen = candidates[:max_slots]
    slots = []
    for slot_idx, (orig_idx, row) in enumerate(chosen):
        slots.append(
            {
                "symbol": row["symbol"],
                "slot_index": slot_idx,
                "rank": orig_idx,
                "reason": "CURRENT_DAY_PULSE",
                "pulse_score": _score_float(row.get("pulse_score"), 0.0),
                "composite_score": _score_float(row.get("composite_score"), 0.0),
                "validation_status": "FRESH_VALIDATED",
                "source": row.get("validation_source", "CURRENT_DAY_PROVIDER_CACHE"),
                "filled_at_lock_creation": True,
            }
        )
    return {
        "today_override_slots_enabled": True,
        "max_today_override_slots": max_slots,
        "today_override_slots_used": len(slots),
        "today_override_symbols": slots,
        "final30_intraday_replacement_enabled": False,
        "max_replacements_per_day": 0,
        "replacements_used_today": 0,
        "mutation_after_lock_enabled": False,
    }


def _payload_date(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    raw = payload.get("date") or payload.get("trading_day")
    if raw:
        return str(raw)
    ts = _parse_ts(payload.get("created_at") or payload.get("generated_at") or payload.get("timestamp") or payload.get("locked_at"))
    return ts.astimezone(IST).date().isoformat() if ts else None


def _payload_is_for_today(payload: Any, *, target_date: str | None = None) -> bool:
    return bool(isinstance(payload, dict) and _payload_date(payload) == (target_date or _today()))


def _local_symbols_from_file(name: str, *, require_today: bool = False, target_date: str | None = None) -> list[str]:
    payload = read_json(name, None)
    if payload is None:
        return []
    if require_today and not _payload_is_for_today(payload, target_date=target_date):
        return []

    symbols: list[str] = []
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("symbols") or payload.get("final_30_symbols") or payload.get("candidates") or payload.get("rows") or payload.get("watchlist") or []
    else:
        rows = []

    for row in rows:
        if isinstance(row, str):
            symbols.append(normalize_symbol(row))
        elif isinstance(row, dict):
            symbols.append(normalize_symbol(row.get("symbol") or row.get("trading_symbol")))

    out: list[str] = []
    seen: set[str] = set()
    for symbol in symbols:
        if symbol and symbol not in seen and valid_nse_eq_symbol(symbol):
            out.append(symbol)
            seen.add(symbol)
    return out


def _current_lock_payload() -> dict[str, Any]:
    lock = read_json(LOCK_FILE, {}) or {}
    if not isinstance(lock, dict):
        return {}
    if lock.get("date") != _today():
        return {}

    raw_symbols = lock.get("symbols") or lock.get("final_30_symbols") or []
    symbols: list[str] = []
    seen: set[str] = set()
    for raw in raw_symbols:
        symbol = normalize_symbol(raw)
        if symbol and symbol not in seen:
            symbols.append(symbol)
            seen.add(symbol)

    if not symbols:
        return {}
    if any(not valid_nse_eq_symbol(symbol) for symbol in symbols):
        return {}

    clean = dict(lock)
    clean["symbols"] = symbols
    clean["final_30_symbols"] = symbols
    return clean

def _master_liquid_symbols(cfg: Any | None = None, limit: int = 650) -> list[str]:
    try:
        universe = resolve_dynamic_universe(cfg, min_symbols=10, max_symbols=limit) if cfg is not None else {}
        symbols = universe.get("symbols") or []
    except Exception:
        symbols = []
    fallback = ["RELIANCE", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "TCS", "AXISBANK", "KOTAKBANK", "LT", "ITC", "BHARTIARTL", "MARUTI", "SUNPHARMA", "TATAMOTORS", "HINDUNILVR"]
    out = [normalize_symbol(s) for s in symbols] + fallback
    seen: set[str] = set()
    return [s for s in out if valid_nse_eq_symbol(s) and not (s in seen or seen.add(s))][:limit]


def build_base_universe(cfg: Any | None = None, *, target_date: str | None = None) -> dict[str, Any]:
    target_date = target_date or _today()
    by_symbol: dict[str, dict[str, Any]] = {}
    for idx, symbol in enumerate(_master_liquid_symbols(cfg, DYNAMIC_BASE_MAX_SIZE)):
        bucket = "LIQUID_CORE" if idx < 180 else "FALLBACK_LIQUID"
        _add(by_symbol, symbol, bucket, "local/static liquid metadata", 1.0, {"liquidity_score": max(10.0, 100.0 - idx / 8.0)})
        if idx < 90:
            _add(by_symbol, symbol, "HIGH_LIQUIDITY_CONTINUITY" if False else "SECTOR_CONTINUITY", "high liquidity continuity", 0.6)

    for symbol in _local_symbols_from_file("final_30_candidates.json", require_today=True, target_date=target_date) + _local_symbols_from_file("final_30_today.json", require_today=True, target_date=target_date):
        _add(by_symbol, symbol, "PREVIOUS_FINAL30", "previous final30 continuity", 1.0, {"continuity_score": 28.0})
    for symbol in _local_symbols_from_file("learning_watchlist.json") + _local_symbols_from_file("learning_recommendations.json"):
        _add(by_symbol, symbol, "LEARNING_WATCHLIST", "learning-agent watchlist", 1.0, {"learning_score": 30.0})
    for symbol in _local_symbols_from_file("learning_rejected_review.json") + _local_symbols_from_file("learning_rejected_candidates.json"):
        _add(by_symbol, symbol, "REJECTED_INTERESTING", "previous rejected-but-interesting", 1.0)
    for symbol in _local_symbols_from_file("universe_scan_candidates.json"):
        _add(by_symbol, symbol, "BREAKOUTS", "previous breakout candidate", 1.0, {"volatility_score": 22.0})
    for symbol in _local_symbols_from_file("market_snapshots.json"):
        _add(by_symbol, symbol, "VOLUME_LEADERS", "previous market snapshot activity", 0.8)

    rows = []
    for row in by_symbol.values():
        row["adaptive_score"] = _candidate_score(row)
        row["quality_flags"] = ["VALID_NSE_EQ"] if valid_nse_eq_symbol(row["symbol"]) else ["INVALID_NSE_EQ"]
        rows.append(row)
    rows = sorted(rows, key=lambda r: (_score_float(r.get("adaptive_score")), _score_float(r.get("liquidity_score"))), reverse=True)[:DYNAMIC_BASE_MAX_SIZE]
    if len(rows) > DYNAMIC_BASE_TARGET_SIZE:
        rows = rows[:DYNAMIC_BASE_TARGET_SIZE]
    quality = quality_report(rows, min_size=DYNAMIC_BASE_MIN_SIZE, target_size=DYNAMIC_BASE_TARGET_SIZE, max_size=DYNAMIC_BASE_MAX_SIZE)
    payload = {
        "date": target_date,
        "generated_at": _now(),
        "status": "VALID" if quality["quality_status"] == "PASS" else "WEAK",
        "universe_mode": "ADAPTIVE_DEFAULT" if quality["quality_status"] == "PASS" else "FALLBACK_LIQUID",
        "symbols": [row["symbol"] for row in rows],
        "symbols_detail": rows,
        "symbol_count": len(rows),
        "target_size": DYNAMIC_BASE_TARGET_SIZE,
        "min_size": DYNAMIC_BASE_MIN_SIZE,
        "max_size": DYNAMIC_BASE_MAX_SIZE,
        "bucket_breakdown": quality["bucket_breakdown"],
        "quality": quality,
        "previous_day_data_used_for_base_only": True,
        "current_day_fresh_validation_required": True,
        "cache_fallback_tradable": False,
        "full_scan_used": False,
        "full_scan_allowed": False,
        "avoided_full_scan_count": max(0, FULL_UNIVERSE_ESTIMATE - len(rows)),
    }
    write_json(BASE_FILE, payload)
    return payload


def load_base_universe(cfg: Any | None = None, *, date: str | None = None) -> dict[str, Any]:
    date = date or _today()
    payload = read_json(BASE_FILE, {}) or {}
    if isinstance(payload, dict) and payload.get("symbols"):
        quality = payload.get("quality") if isinstance(payload.get("quality"), dict) else quality_report([{"symbol": s, "source_buckets": ["FALLBACK_LIQUID"]} for s in payload.get("symbols", [])], min_size=DYNAMIC_BASE_MIN_SIZE, target_size=DYNAMIC_BASE_TARGET_SIZE, max_size=DYNAMIC_BASE_MAX_SIZE)
        same_date = payload.get("date") == date
        if same_date and int(payload.get("symbol_count") or len(payload.get("symbols") or [])) >= DYNAMIC_BASE_MIN_SIZE and quality.get("quality_status") == "PASS":
            return {**payload, "base_universe_status": "VALID", "fallback_used": False, "fallback_reason": None}
        if payload.get("date") and _not_too_old(str(payload.get("date")), date):
            return {**payload, "base_universe_status": "LATEST_VALID_FALLBACK", "fallback_used": True, "fallback_reason": "TODAY_BASE_MISSING_OR_WEAK_USING_RECENT_VALID_BASE"}
    fallback = build_fallback_universe(cfg, date=date)
    return fallback


def _not_too_old(raw_date: str, today: str) -> bool:
    try:
        return datetime.fromisoformat(today).date() - datetime.fromisoformat(raw_date).date() <= timedelta(days=3)
    except Exception:
        return False


def build_fallback_universe(cfg: Any | None = None, *, date: str | None = None) -> dict[str, Any]:
    date = date or _today()
    by_symbol: dict[str, dict[str, Any]] = {}
    for symbol in _master_liquid_symbols(cfg, DYNAMIC_BASE_TARGET_SIZE):
        _add(by_symbol, symbol, "FALLBACK_LIQUID", "fallback static/index/liquid metadata", 1.0)
    today_final30 = _local_symbols_from_file("final_30_today.json", require_today=True, target_date=date)
    for symbol in today_final30 + _local_symbols_from_file("learning_watchlist.json"):
        _add(by_symbol, symbol, "PREVIOUS_FINAL30" if symbol in _local_symbols_from_file("final_30_today.json") else "LEARNING_WATCHLIST", "fallback continuity/watchlist", 1.0)
    rows = sorted(by_symbol.values(), key=_candidate_score, reverse=True)[:DYNAMIC_BASE_MAX_SIZE]
    quality = quality_report(rows, min_size=max(10, min(DYNAMIC_BASE_MIN_SIZE, len(rows))), target_size=DYNAMIC_BASE_TARGET_SIZE, max_size=DYNAMIC_BASE_MAX_SIZE)
    return {
        "date": date,
        "generated_at": _now(),
        "status": "FALLBACK",
        "universe_mode": "FALLBACK_LIQUID" if rows else "SAFE_BLOCKED",
        "base_universe_status": "FALLBACK_VALID" if rows else "SAFE_BLOCKED",
        "fallback_used": True,
        "fallback_reason": "BASE_UNIVERSE_MISSING_OR_WEAK",
        "symbols": [r["symbol"] for r in rows],
        "symbols_detail": rows,
        "symbol_count": len(rows),
        "bucket_breakdown": bucket_breakdown(rows),
        "quality": quality,
        "previous_day_data_used_for_base_only": True,
        "current_day_fresh_validation_required": True,
        "cache_fallback_tradable": False,
        "full_scan_used": False,
        "full_scan_allowed": False,
        "avoided_full_scan_count": max(0, FULL_UNIVERSE_ESTIMATE - len(rows)),
    }


def _active_refresh_cap(cfg: Any | None = None) -> int:
    return max(1, int(getattr(cfg, "market_open_active_refresh_max_symbols", 250) or 250))


def _market_open(cfg: Any | None = None) -> bool:
    try:
        cal = calendar_status(getattr(cfg, "dhan_exchange_segment", "NSE_EQ"))
        return bool(cal.get("market_open"))
    except Exception:
        return False


def _warm_reduced_active_universe(symbols: list[str], cfg: Any | None, *, force: bool = True) -> dict[str, Any]:
    planned = symbols[:_active_refresh_cap(cfg)]
    if not planned:
        return {"status": "NO_ACTIVE_SYMBOLS", "symbols_requested_original_count": 0, "symbols_fetch_attempted_count": 0}
    if not _market_open(cfg):
        return {"status": "MARKET_NOT_OPEN", "symbols_requested_original_count": len(symbols), "symbols_fetch_attempted_count": 0}
    try:
        return warmup_market_data(planned, cfg, max_symbols=len(planned), dry_run=False, force=force, mode="active_universe")
    except Exception as exc:
        return {
            "status": "ACTIVE_UNIVERSE_WARMUP_FAILED",
            "reason": str(exc)[:160],
            "symbols_requested_original_count": len(symbols),
            "symbols_fetch_attempted_count": len(planned),
        }


def build_active_universe(
    cfg: Any | None = None,
    *,
    simulate_market_open: bool = False,
    state_root: str | None = None,
) -> dict[str, Any]:
    """Build the active universe, isolating every simulated state access.

    Simulation is intentionally explicit: callers must provide a non-production
    state root before this function performs even a storage read.  The storage
    layer owns validation of that boundary and restores the previous root when
    the simulated build finishes.
    """
    if state_root is not None and not simulate_market_open:
        raise storage.StateRootSafetyError(
            "state_root is valid only with simulate_market_open=True"
        )
    if simulate_market_open:
        isolated_root = storage.validate_isolated_state_root(state_root, purpose="simulation")
        with storage.state_root_context(isolated_root, purpose="simulation"):
            return _build_active_universe(cfg, simulate_market_open=True)
    return _build_active_universe(cfg, simulate_market_open=False)


def _build_active_universe(cfg: Any | None = None, *, simulate_market_open: bool = False) -> dict[str, Any]:
    if simulate_market_open:
        storage.validate_isolated_state_root(storage.get_state_root(), purpose="simulation")
    base = load_base_universe(cfg)
    base_symbols = [normalize_symbol(s) for s in base.get("symbols") or [] if valid_nse_eq_symbol(s)]
    event = collect_event_symbols(_today())
    injection = read_json(INJECTION_FILE, {}) or {}
    injection_symbols = [normalize_symbol(s) for s in (injection.get("symbols") or []) if valid_nse_eq_symbol(s)] if isinstance(injection, dict) else []
    merged: list[str] = []
    seen: set[str] = set()
    for symbol in base_symbols + injection_symbols + [row["symbol"] for row in event.get("symbols", [])]:
        if symbol and symbol not in seen:
            merged.append(symbol)
            seen.add(symbol)
    active_symbols = merged[:ACTIVE_UNIVERSE_MAX_SIZE]
    if len(active_symbols) > ACTIVE_UNIVERSE_TARGET_SIZE:
        active_symbols = active_symbols[:ACTIVE_UNIVERSE_TARGET_SIZE]
    planned = min(len(active_symbols), _active_refresh_cap(cfg), int(getattr(cfg, "morning_active_universe_max_live_checks", 650) or 650))
    budget = can_check_symbols(planned, phase="MORNING_ACTIVE", cfg=cfg)
    if not budget.get("allowed") and int(budget.get("phase_remaining") or 0) > 0:
        planned = min(planned, int(budget.get("phase_remaining") or 0))
        budget = can_check_symbols(planned, phase="MORNING_ACTIVE", cfg=cfg)
    live_checked = 0
    simulated_checked = 0
    validated = []
    validation_breakdown: dict[str, int] = {}
    warmup: dict[str, Any] = {"status": "SKIPPED"}
    if budget.get("allowed"):
        if simulate_market_open:
            simulated_checked = planned
            validated = [{"symbol": s, "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True, "validation_source": "SIMULATED_MARKET_OPEN"} for s in active_symbols[:FINAL30_TARGET_COUNT]]
        else:
            planned_symbols = active_symbols[:planned]
            warmup = _warm_reduced_active_universe(planned_symbols, cfg)
            try:
                live_checked = max(0, min(planned, int(warmup.get("symbols_fetch_attempted_count") or 0)))
            except Exception:
                live_checked = 0
            if live_checked:
                record_checks(live_checked, phase="MORNING_ACTIVE", cfg=cfg)
            validated, validation_breakdown = _current_day_validated_symbols(planned_symbols)
            if validated:
                ltp_cache_data = read_json("dhan_ltp_cache.json", {}) or {}
                from app.strategy_candle_data import load_strategy_candle_cache

                candle_cache_data = load_strategy_candle_cache(
                    [r["symbol"] for r in validated],
                    interval=getattr(cfg, "candle_interval", None) or "5minute",
                )
                pulse_rows = generate_pulse_candidates(
                    symbols=[r["symbol"] for r in validated],
                    ltp_cache=ltp_cache_data,
                    candle_cache=candle_cache_data,
                    sector_map=None,
                )
                validated = _attach_pulse_scores(validated, pulse_rows)
                validated = _rank_validated_active_universe(validated)
                validation_breakdown["pulse_ranking_applied"] = True
                validation_breakdown["pulse_ranked_count"] = len(validated)
            lock = create_progressive_lock(validated, active={"active_universe_count": len(active_symbols), "base_universe_count": len(base_symbols), "live_symbols_checked_count": live_checked, "avoided_full_scan_count": max(0, FULL_UNIVERSE_ESTIMATE - live_checked), "api_load_reduction_estimate": round(max(0, FULL_UNIVERSE_ESTIMATE - live_checked) / FULL_UNIVERSE_ESTIMATE, 4), "pulse_ranking_applied": validation_breakdown.get("pulse_ranking_applied", False), "pulse_ranked_count": validation_breakdown.get("pulse_ranked_count", 0), "base": base}, reason="current-day active universe validation", paper=True)
            validation_breakdown["lock_status"] = lock.get("progressive_lock_status")
            validation_breakdown["warmup_status"] = warmup.get("status")
    else:
        validation_breakdown = {"budget_blocked": planned, "validated": 0}
    payload = {
        "date": _today(),
        "generated_at": _now(),
        "status": "ACTIVE_UNIVERSE_BUILT" if active_symbols else "SAFE_BLOCKED",
        "universe_mode": base.get("universe_mode") or "ADAPTIVE_DEFAULT",
        "base_universe_count": len(base_symbols),
        "active_universe_count": len(active_symbols),
        "symbols": active_symbols,
        "validated_symbols": validated,
        "validated_symbol_count": len(validated),
        "validation_breakdown": validation_breakdown,
        "active_universe_warmup": warmup,
        "target_final_count": FINAL30_TARGET_COUNT,
        "morning_live_scan_count_planned": planned,
        "live_symbols_checked_count": live_checked,
        "simulated_symbols_checked_count": simulated_checked,
        "avoided_full_scan_count": max(0, FULL_UNIVERSE_ESTIMATE - live_checked),
        "api_load_reduction_estimate": round(max(0, FULL_UNIVERSE_ESTIMATE - live_checked) / FULL_UNIVERSE_ESTIMATE, 4),
        "full_scan_used": False,
        "full_scan_allowed": False,
        "pulse_ranking_applied": validation_breakdown.get("pulse_ranking_applied", False),
        "pulse_ranked_count": validation_breakdown.get("pulse_ranked_count", 0),
        "event_injection_enabled": True,
        "event_source_status": event.get("event_source_status"),
        "event_symbols_count": event.get("event_symbols_count"),
        "event_symbols_used_count": len([s for s in active_symbols if s in {r["symbol"] for r in event.get("symbols", [])}]),
        "event_source_unavailable_reason": event.get("event_source_unavailable_reason"),
        "api_budget": budget_status(cfg),
        "stale_discovery_cooldown_ignored": bool(budget.get("stale_discovery_cooldown_ignored")),
        "base": base,
    }
    write_json(ACTIVE_FILE, payload)
    return payload


def create_progressive_lock(
    validated: list[dict[str, Any]],
    *,
    active: dict[str, Any] | None = None,
    reason: str | None = None,
    paper: bool = True,
    persist: bool = True,
) -> dict[str, Any]:
    if not active:
        active = {} if not persist else (read_json(ACTIVE_FILE, {}) or {})
    rows = [row for row in normalize_candidates(validated) if row.get("symbol") and not intraday_equity_rejection_reasons(row.get("symbol"), ltp=row.get("ltp"), min_price=20.0)]
    unique: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        symbol = normalize_symbol(row.get("symbol"))
        if symbol and symbol not in seen:
            unique.append({**row, "symbol": symbol})
            seen.add(symbol)
    count = len(unique)
    fresh = all(bool(row.get("current_day_validated") or row.get("fresh_ltp")) and bool(row.get("fresh_candle")) for row in unique)
    can_partial = paper and fresh and PROGRESSIVE_MIN_VALIDATED_SYMBOLS <= count < FINAL30_TARGET_COUNT
    can_full = paper and fresh and count >= FINAL30_TARGET_COUNT
    if can_full:
        selected = unique[:FINAL30_TARGET_COUNT]
        status = "FINAL30_LOCKED"
        final_lock_status = "LOCKED"
    elif can_partial:
        selected = unique
        status = "PARTIAL_FINAL_LOCK"
        final_lock_status = "BLOCK_NEW_ORDERS"
    else:
        selected = unique
        status = "SAFE_BLOCKED"
        final_lock_status = "BLOCK_NEW_ORDERS"
    payload = {
        "date": _today(),
        "created_at": _now(),
        "generated_at": _now(),
        "locked_at": _now() if final_lock_status == "LOCKED" else None,
        "source": "ADAPTIVE_UNIVERSE",
        "final_30_source": "ADAPTIVE_UNIVERSE",
        "status": status,
        "progressive_lock_status": status,
        "final_30_lock_status": final_lock_status,
        "symbol_count": len(selected),
        "final_30_count": len(selected),
        "target_count": FINAL30_TARGET_COUNT,
        "target_final_count": FINAL30_TARGET_COUNT,
        "symbols": [row["symbol"] for row in selected],
        "final_30_symbols": [row["symbol"] for row in selected],
        "candidates": selected,
        "base_universe_count": active.get("base_universe_count"),
        "active_universe_count": active.get("active_universe_count"),
        "live_symbols_checked_count": active.get("live_symbols_checked_count"),
        "avoided_full_scan_count": active.get("avoided_full_scan_count"),
        "api_load_reduction_estimate": active.get("api_load_reduction_estimate"),
        "bucket_breakdown": ((active.get("base") or {}).get("bucket_breakdown") if isinstance(active.get("base"), dict) else None) or {},
        "freshness_summary": {"current_day_fresh_validation": fresh, "fresh_ltp_count": count if fresh else 0, "fresh_candle_count": count if fresh else 0, "cache_only": False},
        "validation_summary": {"validated_symbol_count": count, "previous_day_data_used_for_base_only": True, "cache_fallback_tradable": False},
        "provider_freshness_summary": {"cache_fallback_tradable": False, "current_day_fresh_validation_required": True},
        "bucket_diversity_summary": {"bucket_breakdown": ((active.get("base") or {}).get("bucket_breakdown") if isinstance(active.get("base"), dict) else None) or {}},
        "pending_discovery_status": "BACKGROUND_DISCOVERY_ACTIVE" if status == "PARTIAL_FINAL_LOCK" else "COMPLETE" if status == "FINAL30_LOCKED" else "BLOCKED",
        "background_discovery_active": status == "PARTIAL_FINAL_LOCK",
        "partial_trading_enabled": False,
        "progressive_trading_enabled": False,
        "can_trade_partial_universe": False,
        "partial_lock_reason": reason or ("validated symbols below 30 but above progressive minimum" if status == "PARTIAL_FINAL_LOCK" else None),
        "blocked_reason": None if final_lock_status == "LOCKED" else _blocked_reason(count, fresh, paper),
        "replacement_policy": _select_today_override_slots(selected),
        "selection_score_summary": {"rank_key": "adaptive/current_day_validation"},
        "rejection_summary": {},
        "previous_day_data_used_for_base_only": True,
        "current_day_fresh_validation_required": True,
        "cache_fallback_tradable": False,
        "current_tradable_universe_source": status if status == "FINAL30_LOCKED" else "SAFE_BLOCKED",
        "paper_only_safety": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    }
    payload["lock_hash"] = _hash(payload)
    if final_lock_status == "LOCKED" and persist:
        from app.final30_mutation_service import commit_final30_lock_payload

        commit_final30_lock_payload(
            payload,
            source_name="adaptive_universe.create_progressive_lock",
            write_legacy=True,
            mutation_reason="ADAPTIVE_UNIVERSE_LOCK",
        )
    return payload


def _blocked_reason(count: int, fresh: bool, paper: bool) -> str:
    if not paper:
        return "PARTIAL_TRADING_PAPER_ONLY"
    if not fresh:
        return "CURRENT_DAY_FRESH_VALIDATION_MISSING"
    if count < PROGRESSIVE_MIN_VALIDATED_SYMBOLS:
        return "PROGRESSIVE_MIN_VALIDATED_SYMBOLS_NOT_MET"
    return "SAFE_BLOCKED"


def adaptive_status(cfg=None) -> dict[str, object]:
    base = read_json(BASE_FILE, {}) or {}
    active = read_json(ACTIVE_FILE, {}) or {}
    raw_lock = read_json(LOCK_FILE, {}) or {}
    lock = _current_lock_payload()

    budget_file = globals().get("API_BUDGET_FILE", "api_budget_today.json")
    injection_file = globals().get("INJECTION_FILE", "intraday_injection_pool.json")

    budget = read_json(budget_file, {}) or {}
    injection = read_json(injection_file, {}) or {}

    if not isinstance(base, dict):
        base = {}
    if not isinstance(active, dict):
        active = {}
    if not isinstance(raw_lock, dict):
        raw_lock = {}
    if not isinstance(budget, dict):
        budget = {}
    if not isinstance(injection, dict):
        injection = {}

    raw_lock_today = raw_lock.get("date") == _today()
    invalid_raw_lock = bool(raw_lock_today and raw_lock and not lock)

    progressive_min = int(globals().get("PROGRESSIVE_MIN_VALIDATED_SYMBOLS", 10) or 10)
    final30_target = int(globals().get("FINAL30_TARGET_COUNT", 30) or 30)

    progressive = str(
        lock.get("progressive_lock_status")
        or ("INVALID_FINAL30_LOCK" if invalid_raw_lock else "MISSING")
    )

    locked_symbols = lock.get("symbols") or lock.get("final_30_symbols") or []
    if not isinstance(locked_symbols, list):
        locked_symbols = []

    final_count = int(lock.get("final_30_count") or len(locked_symbols) or 0)
    partial_count = int(lock.get("partial_symbol_count") or active.get("partial_symbol_count") or 0)
    if progressive == "PARTIAL_FINAL_LOCK" and partial_count <= 0:
        partial_count = final_count

    if lock:
        current_source = lock.get("current_tradable_universe_source") or progressive
        blocked_reason = lock.get("blocked_reason")
        final30_status = progressive if progressive in {"PARTIAL_FINAL_LOCK", "FINAL30_LOCKED"} else "MISSING"
        exact_blocker = blocked_reason or (
            None if progressive in {"PARTIAL_FINAL_LOCK", "FINAL30_LOCKED"} else "NO_VALIDATED_LOCK"
        )
    elif invalid_raw_lock:
        current_source = "SAFE_BLOCKED"
        blocked_reason = "INVALID_OR_STALE_FINAL30_LOCK"
        final30_status = "INVALID_FINAL30_LOCK"
        exact_blocker = "INVALID_OR_STALE_FINAL30_LOCK"
        final_count = 0
        partial_count = 0
    else:
        current_source = "NONE"
        blocked_reason = None
        final30_status = "MISSING"
        exact_blocker = (
            "PROGRESSIVE_MIN_VALIDATED_SYMBOLS_NOT_MET"
            if int(active.get("validated_symbol_count") or 0) < progressive_min
            and int(active.get("live_symbols_checked_count") or 0) > 0
            else "NO_VALIDATED_LOCK"
        )

    budget_remaining = budget.get("budget_remaining") or {}
    if not isinstance(budget_remaining, dict):
        budget_remaining = {}

    injection_symbols = injection.get("symbols") or []
    if not isinstance(injection_symbols, list):
        injection_symbols = []

    return {
        "universe_mode": base.get("universe_mode") or "SAFE_BLOCKED",
        "universe_mode_reason": base.get("fallback_reason") or "EOD_BASE_PLUS_LIVE_ACTIVATION",
        "base_universe_status": base.get("base_universe_status") or base.get("status"),
        "base_universe_date": base.get("date"),
        "base_universe_count": int(base.get("symbol_count") or len(base.get("symbols") or [])),
        "base_universe_quality_score": (
            (base.get("quality") or {}).get("quality_score")
            if isinstance(base.get("quality"), dict)
            else None
        ),
        "base_bucket_breakdown": base.get("bucket_breakdown")
        or (
            (base.get("quality") or {}).get("bucket_breakdown")
            if isinstance(base.get("quality"), dict)
            else {}
        ),
        "fallback_used": bool(base.get("fallback_used")),
        "fallback_reason": base.get("fallback_reason"),

        "active_universe_count": int(active.get("active_universe_count") or 0),
        "validated_symbol_count": final_count,
        "live_symbols_checked_count": int(
            active.get("live_symbols_checked_count")
            or budget.get("live_symbols_checked_count")
            or 0
        ),
        "avoided_full_scan_count": int(
            active.get("avoided_full_scan_count")
            or base.get("avoided_full_scan_count")
            or 0
        ),
        "api_load_reduction_estimate": active.get("api_load_reduction_estimate"),
        "api_budget_status": budget.get("api_budget_status"),
        "budget_remaining": budget_remaining,
        "next_allowed_request_time": budget.get("next_allowed_request_time"),

        "injection_enabled": True,
        "injection_pool_count": int(injection.get("injection_pool_count") or len(injection_symbols)),
        "injection_budget_remaining": budget_remaining.get("intraday_injection_live_checks"),
        "event_injection_enabled": True,
        "event_source_status": active.get("event_source_status"),
        "event_symbols_count": active.get("event_symbols_count", 0),
        "event_symbols_used_count": active.get("event_symbols_used_count", 0),
        "event_source_unavailable_reason": active.get("event_source_unavailable_reason"),

        "progressive_trading_enabled": True,
        "progressive_lock_status": progressive,
        "partial_symbol_count": partial_count,
        "target_final_count": final30_target,
        "background_discovery_active": bool(lock.get("background_discovery_active"))
        or (progressive == "MISSING" and int(active.get("live_symbols_checked_count") or 0) > 0),
        "can_trade_partial_universe": bool(lock.get("can_trade_partial_universe")),
        "partial_lock_reason": lock.get("partial_lock_reason"),
        "blocked_reason": blocked_reason,
        "final30_intraday_replacement_enabled": False,
        "replacements_used_today": 0,
        "final30_status": final30_status,
        "final30_count": final_count,

        "full_scan_required": False,
        "full_scan_used": False,
        "full_scan_allowed": False,
        "partial_trading_enabled": bool(lock.get("partial_trading_enabled")),
        "previous_day_data_used_for_base_only": True,
        "current_day_fresh_validation_required": True,
        "cache_fallback_tradable": False,
        "current_tradable_universe_source": current_source,
        "morning_live_scan_count_planned": active.get("morning_live_scan_count_planned", 0),
        "validation_breakdown": active.get("validation_breakdown") or lock.get("validation_summary") or {},
        "exact_blocker": exact_blocker,
        "next_action": "nse-market-open-validation --paper --hydrate-and-validate"
        if progressive in {"MISSING", "INVALID_FINAL30_LOCK"}
        else "nse-paper-watch --once",
    }



def max_open_positions_for_mode(cfg=None) -> int:
    configured = int(
        getattr(cfg, "paper_max_open_positions", None)
        or getattr(cfg, "max_open_positions", 1)
        or 1
    )

    try:
        status = adaptive_status(cfg)
        progressive = str(status.get("progressive_lock_status") or status.get("final30_status") or "").upper()
        final_count = int(status.get("final30_count") or 0)
        partial_count = int(status.get("partial_symbol_count") or 0)
        effective_count = final_count or partial_count

        # Concentration guard: partial or under-15 universe must not use full position capacity.
        if progressive == "PARTIAL_FINAL_LOCK" or (0 < effective_count < 15):
            return min(configured, 2)
    except Exception:
        return configured

    return configured



def symbol_in_current_lock(symbol: str) -> bool:
    lock = _current_lock_payload()
    if str(lock.get("final_30_lock_status")).upper() != "LOCKED":
        return False
    return normalize_symbol(symbol) in {normalize_symbol(s) for s in lock.get("symbols") or lock.get("final_30_symbols") or []}


def current_lock_present() -> bool:
    lock = _current_lock_payload()
    return bool(lock and lock.get("date") == _today() and (lock.get("symbols") or lock.get("final_30_symbols")))
