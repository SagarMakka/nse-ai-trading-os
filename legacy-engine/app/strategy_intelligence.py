from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.config import Config, load_config
from app.candidate_normalizer import candidate_symbol, normalize_candidates
from app.data_provider import get_snapshot
from app.journal import audit
from app.market_session import market_status
from app.market_context import freshness_metrics
from app.provider_readiness import provider_snapshot
from app.reporting import risk_report
from app.storage import append_json, read_json, state_is_read_only, write_json
from app.history_retention import read_json_history_page, tail_json_rows
from app.universe import resolve_dynamic_universe
from app.universe_scanner import scanner_enabled, scanner_universe_for_strategy
from app.candle_evidence import current_session_completed_candles
from app.strategy_candle_data import STRATEGY_MIN_COMPLETED_CANDLES, load_strategy_candle_cache

REGISTRY_FILE = "strategy_registry.json"
SELECTION_REPORT_FILE = "strategy_selection_reports.json"
SHADOW_REPORT_FILE = "strategy_shadow_reports.json"
SCORE_THRESHOLD = 45.0
MOMENTUM_CHANGE_THRESHOLD_PCT = 0.04
MAX_SIGNAL_AGE_SEC = 180
SIGNAL_FRESHNESS_REJECTIONS = {"STALE_SIGNAL_TIMESTAMP", "SIGNAL_TIMESTAMP_MISSING"}
_MIN_VOLATILITY_HISTORY = STRATEGY_MIN_COMPLETED_CANDLES
_ATR_STABLE_HISTORY = 14
_ATR_SL_MULTIPLIER = 1.5
_TARGET_RR_MULTIPLE = 2.0
_MIN_SL_PCT = 0.2
_MAX_SL_PCT = 2.0
_MAX_TARGET_PCT = 4.0
_MAX_CANDLE_RANGE_PCT = 5.0
_MAX_GAP_PCT = 2.5
_MAX_JUMP_PCT = 3.0
CACHE_BLOCKED_STATES = {"PROVIDER_CACHE_ONLY", "PROVIDER_STALE_CACHE_ONLY"}
_MAX_SPREAD_TO_SL_RATIO = 0.30
_SPREAD_CONSUMES_STOP_REASON = "SPREAD_CONSUMES_STOP"
_SAME_CANDLE_SEEN: dict[str, str] = {}
LIFECYCLE = {
    "IDEA",
    "SPEC_ONLY",
    "BACKTEST_REQUIRED",
    "BACKTEST_PASSED",
    "SHADOW_ONLY",
    "PAPER_TRADABLE",
    "PROMOTED_FOR_PAPER_PRIORITY",
    "DISABLED",
    "REJECTED",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _guard(cfg: Config) -> str | None:
    if str(cfg.trading_mode).upper() != "PAPER":
        return "NO_TRADE"
    if bool(cfg.allow_live_trading) or bool(cfg.dhan_live_order_enabled):
        return "NO_TRADE"
    if str(cfg.dhan_exchange_segment).upper() != "NSE_EQ":
        return "SCOPE_VIOLATION_NO_TRADE"
    if str(cfg.dhan_product_type).upper() != "INTRADAY":
        return "SCOPE_VIOLATION_NO_TRADE"
    return None


def _base_registry() -> list[dict[str, Any]]:
    families = {
        "Momentum / Trend Continuation": ["opening-range-breakout", "intraday-momentum-continuation", "vwap-trend-continuation", "high-volume-breakout", "relative-strength-continuation", "trend-pullback-continuation"],
        "Mean Reversion / Range": ["vwap-mean-reversion", "support-resistance-bounce", "range-fade", "overextension-reversal", "gap-fill-attempt"],
        "Breakout / Volatility Expansion": ["range-breakout", "volatility-compression-breakout", "pdh-pdl-breakout", "consolidation-breakout", "volume-expansion-breakout"],
        "Reversal": ["failed-breakout-reversal", "liquidity-sweep-reversal", "exhaustion-reversal", "double-top-bottom-reversal"],
        "Gap Strategies": ["gap-and-go", "gap-fill", "gap-fade", "gap-hold-continuation"],
        "Relative Strength / Sector Rotation": ["sector-leader-continuation", "stock-vs-index-rs", "peer-strength-confirmation", "weak-stock-weak-sector-short-bias"],
        "VWAP / Institutional Flow": ["vwap-reclaim", "vwap-rejection", "vwap-band-extension", "vwap-trend-hold"],
        "Risk-Off / No-Trade": ["chop-filter", "low-liquidity-filter", "event-risk-filter", "stale-data-filter", "high-spread-filter", "low-confidence-no-trade"],
    }
    rows: list[dict[str, Any]] = []
    for family, templates in families.items():
        for template in templates:
            strategy_id = template.upper().replace("-", "_")
            is_executable = strategy_id in {"INTRADAY_MOMENTUM_CONTINUATION", "VWAP_TREND_CONTINUATION", "RANGE_BREAKOUT", "LOW_CONFIDENCE_NO_TRADE"}
            status = "PAPER_TRADABLE" if is_executable and strategy_id != "LOW_CONFIDENCE_NO_TRADE" else "SPEC_ONLY"
            rows.append(
                {
                    "strategy_id": strategy_id,
                    "strategy_name": template,
                    "strategy_family": family,
                    "strategy_type": "TEMPLATE",
                    "status": status,
                    "executable": bool(is_executable),
                    "signal_function_available": bool(is_executable),
                    "required_data": ["market_snapshots", "daily_state", "risk_report"],
                    "compatible_market_regimes": ["TRENDING_UP", "TRENDING_DOWN", "RANGE_BOUND", "HIGH_VOLATILITY"],
                    "incompatible_market_regimes": ["UNCLEAR"],
                    "required_liquidity": "MEDIUM",
                    "required_volatility_condition": "NORMAL_OR_HIGH",
                    "minimum_rr": 1.2,
                    "max_slippage_allowed": 0.4,
                    "max_spread_allowed": 0.25,
                    "entry_logic_summary": "Template placeholder",
                    "exit_logic_summary": "SL/target or time-stop",
                    "risk_model_summary": "Fixed fractional paper model",
                    "failure_modes": ["CHOP", "LOW_LIQUIDITY", "DATA_STALE"],
                    "overfitting_risk": "MEDIUM",
                    "sample_size": 0,
                    "paper_performance_summary": {},
                    "last_selected_at": None,
                    "last_rejected_reason": None,
                    "allowed_for_candidate_creation": bool(status == "PAPER_TRADABLE" and is_executable),
                }
            )
    return rows


def strategy_registry() -> dict[str, Any]:
    raw = read_json(REGISTRY_FILE, [])
    rows = raw.get("strategies") if isinstance(raw, dict) else raw
    if not isinstance(rows, list) or not rows:
        rows = _base_registry()
        if not state_is_read_only():
            write_json(REGISTRY_FILE, rows)
    base = _base_registry()
    by_id = {str(row.get("strategy_id")): row for row in base if isinstance(row, dict) and row.get("strategy_id")}
    for row in rows:
        if not isinstance(row, dict):
            continue
        strategy_id = str(row.get("strategy_id") or row.get("hypothesis_id") or "").upper().strip()
        if not strategy_id:
            continue
        existing = by_id.get(strategy_id, {})
        by_id[strategy_id] = {**existing, **row, "strategy_id": strategy_id}
    return {"as_of": _now(), "strategies": list(by_id.values())}


def strategy_families() -> dict[str, Any]:
    rows = strategy_registry()["strategies"]
    families: dict[str, list[str]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        families.setdefault(str(row.get("strategy_family") or "Research / Learning"), []).append(str(row.get("strategy_id")))
    return {"as_of": _now(), "families": families}


def executable_strategies() -> dict[str, Any]:
    rows = strategy_registry()["strategies"]
    return {"strategies": [r for r in rows if isinstance(r, dict) and r.get("executable")]}


def shadow_strategies() -> dict[str, Any]:
    rows = strategy_registry()["strategies"]
    return {"strategies": [r for r in rows if isinstance(r, dict) and r.get("status") in {"SHADOW_ONLY", "SPEC_ONLY", "BACKTEST_REQUIRED"}]}


def _eligible(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if isinstance(r, dict) and r.get("status") == "PAPER_TRADABLE" and bool(r.get("executable")) and bool(r.get("allowed_for_candidate_creation"))]


def _strategy_requires_candles(strategy: dict[str, Any]) -> bool:
    return str(strategy.get("strategy_id", "")).upper() not in {"INTRADAY_MOMENTUM_CONTINUATION"}


def _parse_ts(raw: Any) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _check_cache_fallback(provider: dict[str, Any]) -> dict[str, Any] | None:
    state = provider.get("provider_readiness_state", "")
    if state == "PROVIDER_CACHE_ONLY":
        return {
            "reason": "PROVIDER_CACHE_ONLY_NOT_TRADABLE",
            "rejection_reason": "PROVIDER_CACHE_ONLY_NOT_TRADABLE",
            "primary_failed_condition": "PROVIDER_CACHE_ONLY_NOT_TRADABLE",
            "condition_detail": f"provider_state={state}; cache_fallback={provider.get('cache_fallback')}",
        }
    if state == "PROVIDER_STALE_CACHE_ONLY":
        return {
            "reason": "PROVIDER_STALE_CACHE_NOT_TRADABLE",
            "rejection_reason": "PROVIDER_STALE_CACHE_NOT_TRADABLE",
            "primary_failed_condition": "PROVIDER_STALE_CACHE_NOT_TRADABLE",
            "condition_detail": f"provider_state={state}; cache_fallback={provider.get('cache_fallback')}",
        }
    cache_fallback = provider.get("cache_fallback", False)
    if cache_fallback:
        return {
            "reason": "PROVIDER_CACHE_FALLBACK_NOT_TRADABLE",
            "rejection_reason": "PROVIDER_CACHE_FALLBACK_NOT_TRADABLE",
            "primary_failed_condition": "PROVIDER_CACHE_FALLBACK_NOT_TRADABLE",
            "condition_detail": f"provider_state={state}; cache_fallback=True",
        }
    cache_tradable = provider.get("cache_tradable")
    if cache_tradable is False:
        return {
            "reason": "MARKET_DATA_NOT_TRADABLE",
            "rejection_reason": "MARKET_DATA_NOT_TRADABLE",
            "primary_failed_condition": "MARKET_DATA_NOT_TRADABLE",
            "condition_detail": f"provider_state={state}; cache_tradable=False",
        }
    return None


def _signal_freshness_blocked(score: dict[str, Any], now_ts: datetime | None = None) -> dict[str, Any] | None:
    if now_ts is None:
        now_ts = datetime.now(timezone.utc)
    ts_raw = score.get("data_timestamp") or score.get("signal_generated_at")
    if not ts_raw:
        return {
            "reason": "SIGNAL_TIMESTAMP_MISSING",
            "rejection_reason": "SIGNAL_TIMESTAMP_MISSING",
            "primary_failed_condition": "SIGNAL_TIMESTAMP_MISSING",
            "condition_detail": "signal_timestamp=missing; actionable candidate requires fresh timestamp",
        }
    ts = _parse_ts(ts_raw)
    if ts is None:
        return {
            "reason": "STALE_SIGNAL_TIMESTAMP",
            "rejection_reason": "STALE_SIGNAL_TIMESTAMP",
            "primary_failed_condition": "STALE_SIGNAL_TIMESTAMP",
            "condition_detail": f"signal_timestamp=unparseable: {ts_raw}",
        }
    age = (now_ts - ts).total_seconds()
    if age > MAX_SIGNAL_AGE_SEC:
        return {
            "reason": "STALE_SIGNAL_TIMESTAMP",
            "rejection_reason": "STALE_SIGNAL_TIMESTAMP",
            "primary_failed_condition": "STALE_SIGNAL_TIMESTAMP",
            "condition_detail": f"signal_age_seconds={age:.1f}; max_age={MAX_SIGNAL_AGE_SEC}",
            "signal_generated_at": ts.isoformat(),
            "signal_age_seconds": round(age, 1),
        }
    return None


def _reset_same_candle_dedup() -> None:
    _SAME_CANDLE_SEEN.clear()


def _same_candle_dedup_blocked(score: dict[str, Any], strategy_id: str) -> dict[str, Any] | None:
    ts_raw = score.get("data_timestamp")
    if not ts_raw:
        return None
    ts = _parse_ts(ts_raw)
    if ts is None:
        return None
    bucket_epoch = int(ts.timestamp() // 300) * 300
    bucket_ts = datetime.fromtimestamp(bucket_epoch, tz=timezone.utc).isoformat()
    symbol = str(score.get("symbol", "")).upper()
    direction = str(score.get("direction", "BUY")).upper()
    key = f"{symbol}|{direction}|{strategy_id}|{bucket_ts}"
    if key in _SAME_CANDLE_SEEN:
        detail = f"dedup_key={key}"
        return {
            "reason": "SAME_CANDIDATE_ALREADY_EVALUATED",
            "rejection_reason": "SAME_CANDIDATE_ALREADY_EVALUATED",
            "primary_failed_condition": "SAME_CANDIDATE_ALREADY_EVALUATED",
            "condition_detail": detail,
            "dedup_key": key,
        }
    _SAME_CANDLE_SEEN[key] = bucket_ts
    return None


def _risk_status_value(report: dict[str, Any]) -> str:
    return str(report.get("status") or report.get("risk_status") or "UNKNOWN").upper()


def _recent_candle_volume(candles: list[dict[str, Any]]) -> float | None:
    vols = []
    for row in candles[-5:]:
        try:
            if isinstance(row, dict) and row.get("volume") is not None:
                vols.append(float(row.get("volume") or 0))
        except Exception:
            continue
    return sum(vols) / len(vols) if vols else None


def _symbol_liquidity(sym: str, meta: dict[str, Any], candles: list[dict[str, Any]], quote: dict[str, Any] | None) -> dict[str, Any]:
    ltp = meta.get("ltp")
    try:
        ltp = float(ltp) if ltp is not None else None
    except Exception:
        ltp = None
    if ltp is None and candles:
        try:
            ltp = float(candles[-1].get("close"))
        except Exception:
            ltp = None
    ltp_available = bool(meta.get("ltp_available") or ltp is not None)
    ltp_fresh = ltp_available and meta.get("data_freshness_status") != "STALE"
    candle_ready = len(candles) >= STRATEGY_MIN_COMPLETED_CANDLES
    candle_volume = _recent_candle_volume(candles)
    quote = quote or {}
    bid = quote.get("bid")
    ask = quote.get("ask")
    spread_pct = quote.get("spread_pct")
    if spread_pct is None and bid is not None and ask is not None and ltp:
        try:
            spread_pct = ((float(ask) - float(bid)) / float(ltp)) * 100.0
        except Exception:
            spread_pct = None
    hard_reject = False
    status = "LIQUIDITY_OK"
    reason = None
    if not ltp_available:
        status, reason, hard_reject = "NO_LTP", "NO_LTP", True
    elif not ltp_fresh:
        status, reason, hard_reject = "STALE_DATA", "STALE_LTP", True
    elif not ltp or ltp <= 0:
        status, reason, hard_reject = "NO_LTP", "INVALID_PRICE", True
    elif not candle_ready:
        status, reason, hard_reject = "NO_CANDLES", "NO_CANDLES", True
    elif candle_volume is not None and candle_volume < 100:
        status, reason, hard_reject = "LOW_CANDLE_VOLUME", "LOW_CANDLE_VOLUME", True
    elif spread_pct is not None and spread_pct > 0.5:
        status, reason, hard_reject = "SPREAD_TOO_WIDE", "SPREAD_TOO_WIDE", True
    elif not quote:
        status, reason = "LIQUIDITY_PARTIAL_OK", "QUOTE_DEPTH_MISSING_CANDLE_VOLUME_OK"
    elif bid is None or ask is None:
        status, reason = "LIQUIDITY_DATA_PARTIAL", "DEPTH_MISSING_CANDLE_VOLUME_OK"

    profile_score = float(meta.get("liquidity_score", 0.0) or 0.0)
    volume_score = 60.0 if candle_volume is None else min(100.0, max(0.0, candle_volume / 5000.0 * 100.0))
    profile_component = min(100.0, profile_score / 1000000.0 * 100.0) if profile_score > 0 else 55.0
    spread_component = 75.0 if spread_pct is None else max(0.0, 100.0 - spread_pct * 120.0)
    liquidity_score = round((volume_score * 0.45) + (profile_component * 0.35) + (spread_component * 0.20), 2)
    return {
        "symbol": sym,
        "ltp": ltp,
        "ltp_available": ltp_available,
        "ltp_fresh": ltp_fresh,
        "ltp_status": "OK" if ltp_fresh else status,
        "candle_ready": candle_ready,
        "candle_status": "OK" if candle_ready else "NO_CANDLES",
        "candle_volume": candle_volume,
        "quote_available": bool(quote),
        "depth_available": bool((quote.get("depth") or {}).get("available")) if isinstance(quote.get("depth"), dict) else False,
        "spread_pct": spread_pct,
        "spread_status": "UNKNOWN" if spread_pct is None else "OK" if spread_pct <= 0.5 else "SPREAD_TOO_WIDE",
        "liquidity_score": liquidity_score,
        "liquidity_status": status,
        "liquidity_reason": reason,
        "hard_reject": hard_reject,
    }


def _compact_rejected_row(row: dict[str, Any]) -> dict[str, Any]:
    keys = [
        "strategy_id",
        "strategy",
        "symbol",
        "reason",
        "rejection_reason",
        "primary_failed_condition",
        "condition_detail",
        "final_strategy_score",
        "score_gap",
        "confidence",
        "planned_rr",
        "change_pct",
        "signal_quality_score",
        "regime_fit_score",
        "liquidity_score",
        "spread_slippage_score",
        "data_freshness_score",
        "learning_score",
        "paper_performance_score",
        "overfitting_penalty",
        "risk_penalty",
        "liquidity_status",
        "spread_pct",
        "spread_status",
        "ltp_status",
        "candle_status",
        "data_freshness_status",
        "entry_price",
        "volatility_history_count",
        "candle_range_pct",
        "price_gap_pct",
        "price_jump_pct",
        "atr_value",
    ]
    return {key: row.get(key) for key in keys if key in row}


def _rejection_summary(rejected: list[dict[str, Any]]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for row in rejected:
        reason = str(row.get("primary_failed_condition") or row.get("reason") or row.get("rejection_reason") or "UNKNOWN")
        summary[reason] = summary.get(reason, 0) + 1
    return dict(sorted(summary.items(), key=lambda item: (-item[1], item[0])))


def _best_rejected(rejected: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not rejected:
        return None
    non_stale = [
        row for row in rejected
        if str(row.get("primary_failed_condition") or row.get("reason") or row.get("rejection_reason") or "").upper()
        not in SIGNAL_FRESHNESS_REJECTIONS
    ]
    pool = non_stale or rejected
    scored = [row for row in pool if row.get("final_strategy_score") is not None]
    if scored:
        return _compact_rejected_row(sorted(scored, key=lambda row: float(row.get("final_strategy_score") or 0.0), reverse=True)[0])
    return _compact_rejected_row(pool[0])


def _no_trade_diagnostics(rejected: list[dict[str, Any]], symbol_scores: list[dict[str, Any]], threshold: float) -> dict[str, Any]:
    summary = _rejection_summary(rejected)
    best = _best_rejected(rejected)
    primary_reason = "NO_ELIGIBLE_STRATEGY_SCORE"
    all_signal_stale = bool(rejected) and all(
        str(row.get("primary_failed_condition") or row.get("reason") or row.get("rejection_reason") or "").upper()
        in SIGNAL_FRESHNESS_REJECTIONS
        for row in rejected
    )
    if all_signal_stale:
        primary_reason = "NO_FRESH_SIGNAL_CANDIDATES"
    if best:
        if not all_signal_stale:
            primary_reason = str(best.get("primary_failed_condition") or best.get("reason") or best.get("rejection_reason") or primary_reason)
    elif summary:
        primary_reason = next(iter(summary), primary_reason)
    operator_reason = primary_reason
    if best and best.get("symbol"):
        operator_reason = f"{primary_reason}: best={best.get('symbol')} score={best.get('final_strategy_score')} threshold={threshold}"
        if best.get("condition_detail"):
            operator_reason = f"{operator_reason}; {best.get('condition_detail')}"
    return {
        "primary_reason": primary_reason,
        "operator_reason": operator_reason,
        "score_threshold": threshold,
        "symbols_scored": len(symbol_scores),
        "rejection_summary": summary,
        "best_rejected_candidate": best,
    }


def _symbol_scores(cfg: Config, symbols: list[str], universe_meta: dict[str, Any]) -> list[dict[str, Any]]:
    candle_cache = load_strategy_candle_cache(symbols, interval=getattr(cfg, "candle_interval", None) or "5minute")
    ltp_cache = read_json("dhan_ltp_cache.json", {}) or {}
    quote_cache = ltp_cache.get("quotes", {}) if isinstance(ltp_cache, dict) else {}
    daily = read_json("daily_state.json", {})
    try:
        from app.learning_engine import recommendations as learning_recommendations

        learning = learning_recommendations()
    except Exception:
        learning = {"status": "UNAVAILABLE", "sample_size": 0}
    risk = risk_report()
    rows: list[dict[str, Any]] = []
    by_symbol = {str(item.get("symbol", "")).upper(): item for item in universe_meta.get("meta", []) if isinstance(item, dict)}
    normalized_symbols = [symbol for symbol in (candidate_symbol(s) for s in symbols) if symbol]
    for sym in normalized_symbols:
        candle_row = candle_cache.get(sym) if isinstance(candle_cache, dict) else None
        candles = (
            current_session_completed_candles(candle_row).get("candles", [])
            if isinstance(candle_row, dict)
            else []
        )
        prices = [row.get("close") for row in candles[-5:] if isinstance(row, dict) and row.get("close") is not None]
        meta = by_symbol.get(sym, {})
        liquidity = _symbol_liquidity(sym, meta, candles, quote_cache.get(sym) if isinstance(quote_cache, dict) else None)
        ltp_available = liquidity["ltp_available"]
        ltp_fresh = liquidity["ltp_fresh"]
        candle_ready = liquidity["candle_ready"]
        if len(prices) < STRATEGY_MIN_COMPLETED_CANDLES:
            rows.append(
                {
                    "symbol": sym,
                    "signal_quality_score": 20.0 if ltp_fresh else 0.0,
                    "regime_fit_score": 35.0 if ltp_fresh else 0.0,
                    "risk_reward_score": 0.0,
                    "data_freshness_score": 70.0 if ltp_fresh else 0.0,
                    "liquidity_score": liquidity["liquidity_score"],
                    "liquidity_status": liquidity["liquidity_status"],
                    "spread_pct": liquidity.get("spread_pct"),
                    "spread_status": liquidity["spread_status"],
                    "ltp_status": liquidity["ltp_status"],
                    "candle_status": liquidity["candle_status"],
                    "hard_reject": liquidity["hard_reject"],
                    "spread_slippage_score": 55.0 if meta.get("ltp_available") else 10.0,
                    "learning_score": 0.0,
                    "paper_performance_score": 0.0,
                    "overfitting_penalty": 0.0,
                    "risk_penalty": 0.0,
                    "direction": "BUY",
                    "change_pct": 0.0,
                    "daily_trade_count": int(daily.get("trades", 0) or 0),
                    "daily_pnl": float(daily.get("realized_pnl", 0.0) or 0.0),
                    "ltp_available": ltp_available,
                    "ltp_fresh": ltp_fresh,
                    "candle_ready": candle_ready,
                    "data_freshness_status": meta.get("data_freshness_status", "UNKNOWN"),
                    "reason": liquidity["liquidity_status"] if liquidity["hard_reject"] else "LTP_ONLY_READY_CANDLES_MISSING",
                    "primary_failed_condition": liquidity["liquidity_status"] if liquidity["hard_reject"] else "CANDLES_MISSING_FOR_SCORE",
                    "condition_detail": f"candles={len(prices)} required=5",
                    "entry_price": liquidity["ltp"],
                    "data_timestamp": meta.get("ltp_timestamp") or (candle_row or {}).get("fetched_at"),
                }
            )
            continue
        change_pct = ((prices[-1] - prices[0]) / prices[0] * 100.0) if prices[0] else 0.0
        momentum_ok = abs(change_pct) >= MOMENTUM_CHANGE_THRESHOLD_PCT
        meta = by_symbol.get(sym, {})
        liquidity_score = liquidity["liquidity_score"]
        rows.append(
            {
                "symbol": sym,
                "signal_quality_score": min(100.0, abs(change_pct) * 140.0),
                "regime_fit_score": 70.0 if momentum_ok else 35.0,
                "risk_reward_score": 70.0,
                "liquidity_score": liquidity_score,
                "liquidity_status": liquidity["liquidity_status"],
                "spread_pct": liquidity.get("spread_pct"),
                "spread_status": liquidity["spread_status"],
                "ltp_status": liquidity["ltp_status"],
                "candle_status": liquidity["candle_status"],
                "hard_reject": liquidity["hard_reject"],
                "spread_slippage_score": 55.0 if meta.get("ltp_available") else 10.0,
                "data_freshness_score": 100.0,
                "learning_score": 50.0 if learning.get("status") == "OK" else 30.0,
                "paper_performance_score": 50.0,
                "overfitting_penalty": 15.0 if (learning.get("sample_size") or 0) < 20 else 5.0,
                "risk_penalty": 100.0 if _risk_status_value(risk) not in {"PASS", "OK", "GREEN"} else 0.0,
                "direction": "BUY" if change_pct > 0 else "SELL",
                "change_pct": change_pct,
                "primary_failed_condition": None if momentum_ok else "CHANGE_PCT_BELOW_THRESHOLD",
                "condition_detail": None if momentum_ok else f"abs_change_pct={abs(change_pct):.4f}; required>={MOMENTUM_CHANGE_THRESHOLD_PCT:.4f}",
                "daily_trade_count": int(daily.get("trades", 0) or 0),
                "daily_pnl": float(daily.get("realized_pnl", 0.0) or 0.0),
                "ltp_available": bool(meta.get("ltp_available")),
                "ltp_fresh": ltp_fresh,
                "candle_ready": candle_ready,
                "data_freshness_status": meta.get("data_freshness_status", "UNKNOWN"),
                "entry_price": liquidity["ltp"] or prices[-1],
                "data_timestamp": meta.get("ltp_timestamp") or (candle_row or {}).get("fetched_at"),
            }
        )
    return rows


# =============================================================
# Phase 2C — Volatility/gap/jump helpers
# =============================================================


def _volatility_metrics_from_candles(candles: list[dict]) -> dict[str, Any]:
    """Compute volatility metrics from candle list.

    Returns structured metadata or rejection dict.
    """
    valid: list[dict[str, float]] = []
    for c in candles:
        try:
            o = float(c.get("open", 0) or 0)
            h = float(c.get("high", 0) or 0)
            lo = float(c.get("low", 0) or 0)
            cl = float(c.get("close", 0) or 0)
            if o > 0 and h > 0 and lo > 0 and cl > 0:
                valid.append({"open": o, "high": h, "low": lo, "close": cl})
        except (TypeError, ValueError):
            continue

    if len(valid) < _MIN_VOLATILITY_HISTORY:
        return {
            "rejection": "INSUFFICIENT_VOLATILITY_HISTORY",
            "rejection_reason": "INSUFFICIENT_VOLATILITY_HISTORY",
            "primary_failed_condition": "INSUFFICIENT_VOLATILITY_HISTORY",
            "condition_detail": f"valid_candles={len(valid)}; required>={_MIN_VOLATILITY_HISTORY}",
            "volatility_history_count": len(valid),
        }

    range_pcts: list[float] = []
    for cv in valid:
        rng = (cv["high"] - cv["low"]) / cv["open"] * 100.0
        range_pcts.append(rng)

    if all(r == 0.0 for r in range_pcts):
        return {
            "rejection": "VOLATILITY_ZERO",
            "rejection_reason": "VOLATILITY_ZERO",
            "primary_failed_condition": "VOLATILITY_ZERO",
            "condition_detail": "all candle high-low ranges are zero",
            "volatility_history_count": len(valid),
            "candle_range_pct": 0.0,
        }

    latest = valid[-1]
    candle_range_pct = (latest["high"] - latest["low"]) / latest["open"] * 100.0

    if candle_range_pct > _MAX_CANDLE_RANGE_PCT:
        return {
            "rejection": "CANDLE_RANGE_TOO_WIDE",
            "rejection_reason": "CANDLE_RANGE_TOO_WIDE",
            "primary_failed_condition": "CANDLE_RANGE_TOO_WIDE",
            "condition_detail": f"candle_range_pct={candle_range_pct:.2f}%; max_allowed={_MAX_CANDLE_RANGE_PCT}%",
            "volatility_history_count": len(valid),
            "candle_range_pct": round(candle_range_pct, 4),
        }

    if len(valid) >= _ATR_STABLE_HISTORY:
        volatility_method = "ATR_14"
        atr_pct = sum(range_pcts[-_ATR_STABLE_HISTORY:]) / _ATR_STABLE_HISTORY
    else:
        volatility_method = "AVG_RANGE_5"
        atr_pct = sum(range_pcts[-_MIN_VOLATILITY_HISTORY:]) / _MIN_VOLATILITY_HISTORY

    return {
        "volatility_method": volatility_method,
        "atr_pct": round(atr_pct, 4),
        "avg_range_pct": round(sum(range_pcts) / len(range_pcts), 4),
        "volatility_history_count": len(valid),
        "candle_range_pct": round(candle_range_pct, 4),
        "latest_completed_candle": latest,
        "previous_completed_candle": valid[-2] if len(valid) >= 2 else None,
    }


def _price_gap_jump_block(candles: list[dict], ltp: float | None) -> dict[str, Any] | None:
    """Check if price gap or jump exceeds thresholds.

    Returns None (no block) or dict with rejection reason.
    """
    valid = [c for c in candles if all(k in c and c.get(k) for k in ("open", "high", "low", "close"))]
    if len(valid) < 2:
        return None

    pc = valid[-2]
    lc = valid[-1]
    prev_close = float(pc["close"])
    curr_open = float(lc["open"])
    latest_close = float(lc["close"])
    effective_price = float(ltp) if ltp is not None and float(ltp) > 0 else latest_close

    gap_pct = abs(curr_open - prev_close) / prev_close * 100.0
    jump_pct = abs(effective_price - prev_close) / prev_close * 100.0

    result = {
        "gap_pct": round(gap_pct, 4),
        "jump_pct": round(jump_pct, 4),
    }

    if gap_pct > _MAX_GAP_PCT:
        return {
            **result,
            "rejection": "PRICE_GAP_TOO_LARGE",
            "rejection_reason": "PRICE_GAP_TOO_LARGE",
            "primary_failed_condition": "PRICE_GAP_TOO_LARGE",
            "condition_detail": f"gap_pct={gap_pct:.2f}%; max_allowed={_MAX_GAP_PCT}%",
        }

    if jump_pct > _MAX_JUMP_PCT:
        return {
            **result,
            "rejection": "PRICE_JUMP_TOO_LARGE",
            "rejection_reason": "PRICE_JUMP_TOO_LARGE",
            "primary_failed_condition": "PRICE_JUMP_TOO_LARGE",
            "condition_detail": f"jump_pct={jump_pct:.2f}%; max_allowed={_MAX_JUMP_PCT}%",
        }

    return result


def _volatility_sl_target(entry: float, direction: str, atr_pct: float) -> dict[str, Any]:
    """Compute volatility/range-based SL and RR-based target.

    Returns computed levels or rejection dict.
    """
    if entry <= 0 or atr_pct <= 0:
        return {
            "rejection": "INVALID_VOLATILITY_SL_TARGET",
            "rejection_reason": "INVALID_VOLATILITY_SL_TARGET",
            "primary_failed_condition": "INVALID_VOLATILITY_SL_TARGET",
            "condition_detail": f"entry={entry}; atr_pct={atr_pct}",
        }

    raw_sl_pct = atr_pct * _ATR_SL_MULTIPLIER
    sl_pct = max(_MIN_SL_PCT, min(_MAX_SL_PCT, raw_sl_pct))
    sl_distance = entry * sl_pct / 100.0
    target_distance = sl_distance * _TARGET_RR_MULTIPLE
    target_pct = target_distance / entry * 100.0

    if target_pct > _MAX_TARGET_PCT:
        target_distance = entry * _MAX_TARGET_PCT / 100.0
        target_pct = _MAX_TARGET_PCT

    if direction == "BUY":
        stop_loss = round(entry - sl_distance, 2)
        target = round(entry + target_distance, 2)
    else:
        stop_loss = round(entry + sl_distance, 2)
        target = round(entry - target_distance, 2)

    planned_rr = round(target_distance / sl_distance, 2) if sl_distance > 0 else 0.0

    return {
        "stop_loss": stop_loss,
        "target": target,
        "sl_distance": round(sl_distance, 4),
        "target_distance": round(target_distance, 4),
        "sl_pct": round(sl_pct, 4),
        "target_pct": round(target_pct, 4),
        "planned_rr": planned_rr,
    }


def evaluate(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = load_config()
    guard = _guard(cfg)
    market = market_status()
    registry = strategy_registry()["strategies"]
    eligible = _eligible(registry)
    if guard:
        return {"final_strategy_decision": "NO_TRADE", "no_trade_reason": guard, "selected_strategy": None, "rejected_strategies": [r.get("strategy_id") for r in registry if isinstance(r, dict)]}
    if not market.get("market_open"):
        return {"final_strategy_decision": "NO_TRADE", "no_trade_reason": "NO_TRADE", "reason": "MARKET_CLOSED"}

    provider = provider_snapshot()
    cache_block = _check_cache_fallback(provider)
    if cache_block:
        return {
            "final_strategy_decision": "NO_TRADE",
            "no_trade_reason": cache_block["reason"],
            "reason": cache_block["reason"],
            "diagnostic_reason": cache_block["condition_detail"],
            "selected_strategy": None,
            "selected_symbol": None,
            "selected_direction": None,
            "strategy_score": 0.0,
            "rejected_strategies": [r.get("strategy_id") for r in registry if isinstance(r, dict) and r.get("strategy_id")],
            "rejection_reasons": [cache_block["reason"]],
            "rejection_summary": {cache_block["reason"]: 1},
            "best_rejected_candidate": None,
            "provider_blocker": cache_block,
        }

    rejected: list[dict[str, Any]] = []
    considered: list[dict[str, Any]] = []
    scanner_universe = scanner_universe_for_strategy(cfg) if scanner_enabled(cfg) else {}
    if scanner_universe.get("block_new_orders"):
        blocker = str(scanner_universe.get("exact_blocker") or scanner_universe.get("reason") or "INSUFFICIENT_DISCOVERY_BLOCK_NEW_ORDERS")
        return {
            "final_strategy_decision": "NO_TRADE",
            "no_trade_reason": blocker,
            "reason": blocker,
            "diagnostic_reason": blocker,
            "selected_strategy": None,
            "selected_symbol": None,
            "selected_direction": None,
            "strategy_score": 0.0,
            "rejected_strategies": [],
            "rejection_reasons": [blocker],
            "rejection_summary": {blocker: 1},
            "best_rejected_candidate": None,
            "selection_report": {"universe_source": scanner_universe.get("source"), "universe_size": 0, "final_decision": "NO_TRADE"},
            "universe": scanner_universe,
        }
    universe = scanner_universe if scanner_universe.get("symbols") else resolve_dynamic_universe(cfg)
    freshness = freshness_metrics(universe)
    symbols = [row["symbol"] for row in normalize_candidates(universe.get("symbols", []))]
    # Keep strategy/universe/data-source coherent after restarts: if DHAN is
    # active and market is open, refresh snapshot for the dynamic universe.
    refresh_market_data = bool(isinstance(payload, dict) and payload.get("refresh_market_data") is True)
    if refresh_market_data and symbols and market.get("market_open") and str(getattr(cfg, "data_provider", "")).upper() == "DHAN":
        try:
            refreshed = get_snapshot(symbols)
            audit(
                "STRATEGY_UNIVERSE_SNAPSHOT_REFRESHED",
                {"source": refreshed.get("source"), "symbols": len(symbols), "prices": len((refreshed.get("prices") or {}))},
            )
            scanner_universe = scanner_universe_for_strategy(cfg) if scanner_enabled(cfg) else {}
            if scanner_universe.get("block_new_orders"):
                blocker = str(scanner_universe.get("exact_blocker") or scanner_universe.get("reason") or "INSUFFICIENT_DISCOVERY_BLOCK_NEW_ORDERS")
                return {
                    "final_strategy_decision": "NO_TRADE",
                    "no_trade_reason": blocker,
                    "reason": blocker,
                    "diagnostic_reason": blocker,
                    "selected_strategy": None,
                    "selected_symbol": None,
                    "selected_direction": None,
                    "strategy_score": 0.0,
                    "rejected_strategies": [],
                    "rejection_reasons": [blocker],
                    "rejection_summary": {blocker: 1},
                    "best_rejected_candidate": None,
                    "selection_report": {"universe_source": scanner_universe.get("source"), "universe_size": 0, "final_decision": "NO_TRADE"},
                    "universe": scanner_universe,
                }
            universe = scanner_universe if scanner_universe.get("symbols") else resolve_dynamic_universe(cfg)
            freshness = freshness_metrics(universe)
            symbols = [row["symbol"] for row in normalize_candidates(universe.get("symbols", []))]
        except Exception:
            # Strategy intelligence should degrade to existing snapshot data,
            # not fail hard in PAPER mode.
            pass
    symbol_scores = _symbol_scores(cfg, symbols, universe)
    meta_by_symbol = {str(item.get("symbol", "")).upper(): item for item in universe.get("meta", []) if isinstance(item, dict)}
    candle_cache_2c = load_strategy_candle_cache(
        [score.get("symbol") for score in symbol_scores],
        interval=getattr(cfg, "candle_interval", None) or "5minute",
    )
    for strategy in eligible:
        for score in symbol_scores:
            if score.get("hard_reject"):
                rejected.append({**score, "strategy_id": strategy["strategy_id"], "reason": score.get("liquidity_status") or score.get("reason"), "rejection_reason": score.get("liquidity_status") or score.get("reason")})
                continue
            if not score.get("ltp_available"):
                rejected.append({**score, "strategy_id": strategy["strategy_id"], "reason": "NO_LTP", "rejection_reason": "NO_LTP", "primary_failed_condition": "NO_LTP"})
                continue
            if not score.get("ltp_fresh"):
                rejected.append({**score, "strategy_id": strategy["strategy_id"], "reason": "STALE_DATA", "rejection_reason": "STALE_DATA", "primary_failed_condition": "STALE_DATA"})
                continue
            freshness_block = _signal_freshness_blocked(score)
            if freshness_block:
                rejected.append({
                    **score,
                    "strategy_id": strategy["strategy_id"],
                    **freshness_block,
                    "reason": freshness_block["reason"],
                    "rejection_reason": freshness_block["reason"],
                })
                continue
            if _strategy_requires_candles(strategy) and not score.get("candle_ready"):
                rejected.append({**score, "strategy_id": strategy["strategy_id"], "reason": "NO_CANDLES", "rejection_reason": "NO_CANDLES", "primary_failed_condition": "NO_CANDLES"})
                continue
            final = (
                score["regime_fit_score"] * 0.2
                + score["signal_quality_score"] * 0.2
                + score["risk_reward_score"] * 0.1
                + score["liquidity_score"] * 0.1
                + score["spread_slippage_score"] * 0.1
                + score["data_freshness_score"] * 0.1
                + score["learning_score"] * 0.1
                + score["paper_performance_score"] * 0.1
                - score["overfitting_penalty"]
                - score["risk_penalty"]
            )
            entry = float(score.get("entry_price") or 0.0)
            direction = score.get("direction", "BUY")
            meta = meta_by_symbol.get(score["symbol"], {})

            # Phase 2C: Volatility/gap/jump gates
            candle_row_2c = candle_cache_2c.get(score["symbol"]) if isinstance(candle_cache_2c, dict) else None
            symbol_candles = current_session_completed_candles(candle_row_2c)["candles"]

            vol_metrics = _volatility_metrics_from_candles(symbol_candles)
            if vol_metrics.get("rejection"):
                rejected.append({
                    **score,
                    "strategy_id": strategy["strategy_id"],
                    "reason": vol_metrics["rejection"],
                    "rejection_reason": vol_metrics["rejection"],
                    "primary_failed_condition": vol_metrics.get("primary_failed_condition", vol_metrics["rejection"]),
                    "condition_detail": vol_metrics.get("condition_detail", ""),
                    "volatility_history_count": vol_metrics.get("volatility_history_count"),
                    "candle_range_pct": vol_metrics.get("candle_range_pct"),
                })
                continue

            ltp_for_gap = float(score.get("entry_price") or 0.0) or None
            gap_jump_block = _price_gap_jump_block(symbol_candles, ltp_for_gap if ltp_for_gap and ltp_for_gap > 0 else None)
            if gap_jump_block and gap_jump_block.get("rejection"):
                rejected.append({
                    **score,
                    "strategy_id": strategy["strategy_id"],
                    "reason": gap_jump_block["rejection"],
                    "rejection_reason": gap_jump_block["rejection"],
                    "primary_failed_condition": gap_jump_block.get("primary_failed_condition", gap_jump_block["rejection"]),
                    "condition_detail": gap_jump_block.get("condition_detail", ""),
                    "price_gap_pct": gap_jump_block.get("gap_pct"),
                    "price_jump_pct": gap_jump_block.get("jump_pct"),
                    "volatility_history_count": vol_metrics.get("volatility_history_count"),
                    "candle_range_pct": vol_metrics.get("candle_range_pct"),
                })
                continue

            sl_target = _volatility_sl_target(entry, direction, vol_metrics["atr_pct"])
            if sl_target.get("rejection"):
                rejected.append({
                    **score,
                    "strategy_id": strategy["strategy_id"],
                    "reason": sl_target["rejection"],
                    "rejection_reason": sl_target["rejection"],
                    "primary_failed_condition": sl_target.get("primary_failed_condition", sl_target["rejection"]),
                    "condition_detail": sl_target.get("condition_detail", ""),
                    "atr_value": vol_metrics.get("atr_pct"),
                    "volatility_history_count": vol_metrics.get("volatility_history_count"),
                    "candle_range_pct": vol_metrics.get("candle_range_pct"),
                })
                continue

            stop_loss = sl_target["stop_loss"]
            target_price = sl_target["target"]
            risk_per_share = sl_target["sl_distance"]
            rr = sl_target["planned_rr"]

            # Phase 2E: Spread-vs-SL sanity gate
            _spread_raw = score.get("spread_pct")
            _spread_pct_v = None
            if _spread_raw is not None:
                try:
                    _spread_pct_v = float(_spread_raw)
                except (TypeError, ValueError):
                    _spread_pct_v = None
            _sl_pct_v = sl_target.get("sl_pct")
            if _spread_pct_v is not None and _spread_pct_v > 0 and _sl_pct_v is not None and _sl_pct_v > 0:
                _spread_to_sl = _spread_pct_v / _sl_pct_v
                if _spread_to_sl > _MAX_SPREAD_TO_SL_RATIO:
                    rejected.append({
                        **score,
                        "strategy_id": strategy["strategy_id"],
                        "reason": _SPREAD_CONSUMES_STOP_REASON,
                        "rejection_reason": _SPREAD_CONSUMES_STOP_REASON,
                        "primary_failed_condition": _SPREAD_CONSUMES_STOP_REASON,
                        "condition_detail": f"spread_pct={_spread_pct_v:.4f} sl_pct={_sl_pct_v:.4f} max_ratio={_MAX_SPREAD_TO_SL_RATIO}",
                        "spread_pct": _spread_pct_v,
                        "sl_pct": _sl_pct_v,
                        "spread_to_sl_ratio": round(_spread_to_sl, 4),
                        "spread_vs_sl_status": "SPREAD_CONSUMES_STOP",
                        "volatility_history_count": vol_metrics.get("volatility_history_count"),
                        "candle_range_pct": vol_metrics.get("candle_range_pct"),
                    })
                    continue

            row = {
                "strategy_id": strategy["strategy_id"],
                "strategy": strategy["strategy_id"],
                "symbol": score["symbol"],
                "security_id": meta.get("security_id"),
                "exchange_segment": str(getattr(cfg, "dhan_exchange_segment", "NSE_EQ")).upper(),
                "product_type": str(getattr(cfg, "dhan_product_type", "INTRADAY")).upper(),
                "direction": direction,
                "entry_price": round(entry, 2) if entry else None,
                "stop_loss": stop_loss,
                "target": target_price,
                "quantity": None,
                "risk_per_share": round(risk_per_share, 2),
                "planned_rr": rr,
                "confidence": int(min(95.0, max(0.0, final + 20.0))),
                "regime_fit_score": score.get("regime_fit_score", 0.0),
                "signal_quality_score": score.get("signal_quality_score", 0.0),
                "risk_reward_score": score.get("risk_reward_score", 0.0),
                "liquidity_score": score.get("liquidity_score", 0.0),
                "liquidity_status": score.get("liquidity_status"),
                "spread_status": score.get("spread_status"),
                "ltp_status": score.get("ltp_status"),
                "candle_status": score.get("candle_status"),
                "spread_slippage_score": score.get("spread_slippage_score", 0.0),
                "data_freshness_score": score.get("data_freshness_score", 0.0),
                "learning_score": score.get("learning_score", 0.0),
                "paper_performance_score": score.get("paper_performance_score", 0.0),
                "overfitting_penalty": score.get("overfitting_penalty", 0.0),
                "risk_penalty": score.get("risk_penalty", 0.0),
                "final_strategy_score": round(final, 2),
                "score_gap": round(max(0.0, SCORE_THRESHOLD - final), 2),
                "primary_failed_condition": score.get("primary_failed_condition") or "WEAK_SCORE",
                "condition_detail": score.get("condition_detail"),
                "change_pct": score.get("change_pct"),
                "data_timestamp": score.get("data_timestamp"),
                # Phase 2C volatility/gap metadata
                "volatility_method": vol_metrics.get("volatility_method"),
                "atr_value": vol_metrics.get("atr_pct"),
                "avg_range_value": vol_metrics.get("avg_range_pct"),
                "sl_distance": sl_target.get("sl_distance"),
                "target_distance": sl_target.get("target_distance"),
                "sl_pct": sl_target.get("sl_pct"),
                "target_pct": sl_target.get("target_pct"),
                "volatility_history_count": vol_metrics.get("volatility_history_count"),
                "candle_range_pct": vol_metrics.get("candle_range_pct"),
                "price_gap_pct": gap_jump_block.get("gap_pct") if gap_jump_block else None,
                "price_jump_pct": gap_jump_block.get("jump_pct") if gap_jump_block else None,
                # Phase 2E: Spread-vs-SL diagnostic
                "spread_pct": _spread_pct_v,
                "spread_vs_sl_status": "OK" if _spread_pct_v is not None else "UNKNOWN_SPREAD",
                "spread_to_sl_ratio": round(_spread_pct_v / _sl_pct_v, 4) if (_spread_pct_v is not None and _spread_pct_v > 0 and _sl_pct_v is not None and _sl_pct_v > 0) else None,
            }
            if final < SCORE_THRESHOLD:
                rejected.append({**row, "reason": "WEAK_SCORE", "rejection_reason": "WEAK_SCORE"})
            else:
                dedup_block = _same_candle_dedup_blocked(row, strategy["strategy_id"])
                if dedup_block:
                    rejected.append({**row, **dedup_block})
                else:
                    considered.append(row)

    decision: dict[str, Any]
    if not considered:
        diagnostics = _no_trade_diagnostics(rejected, symbol_scores, SCORE_THRESHOLD)
        decision = {
            "final_strategy_decision": "NO_TRADE",
            "no_trade_reason": "NO_STRATEGY_SETUP",
            "reason": diagnostics["operator_reason"],
            "diagnostic_reason": diagnostics["operator_reason"],
            "no_trade_diagnostics": diagnostics,
            "rejection_summary": diagnostics["rejection_summary"],
            "best_rejected_candidate": diagnostics["best_rejected_candidate"],
            "selected_strategy": None,
            "selected_symbol": None,
            "selected_direction": None,
            "strategy_score": 0.0,
        }
        try:
            from app.trade_quality import advisory_trade_quality
            _prov_meta = {
                "provider_readiness_state": provider.get("provider_readiness_state"),
                "cache_fallback": provider.get("cache_fallback"),
                "is_stale": provider.get("is_stale") or provider.get("stale"),
                "provider_age_seconds": provider.get("provider_age_seconds"),
            }
            _best_rejected = decision.get("best_rejected_candidate")
            if _best_rejected is not None:
                _atq = advisory_trade_quality(
                    candidate=_best_rejected,
                    metadata=_prov_meta,
                    decision=decision,
                )
                decision["advisory_trade_quality"] = _atq
        except Exception as _atq_err:
            decision["advisory_trade_quality_error"] = str(_atq_err)
    else:
        best = sorted(considered, key=lambda x: x["final_strategy_score"], reverse=True)[0]
        decision = {
            "final_strategy_decision": "PROCEED",
            "selected_strategy": best["strategy_id"],
            "selected_symbol": best["symbol"],
            "selected_direction": best["direction"],
            "strategy_score": best["final_strategy_score"],
            "reason": "BEST_EXPLAINABLE_SCORE",
            "score_breakdown": best,
        }
        for item in registry:
            if isinstance(item, dict) and item.get("strategy_id") == best["strategy_id"]:
                item["last_selected_at"] = _now()
        write_json(REGISTRY_FILE, registry)
        try:
            from app.trade_quality import advisory_trade_quality
            _prov_meta = {
                "provider_readiness_state": provider.get("provider_readiness_state"),
                "cache_fallback": provider.get("cache_fallback"),
                "is_stale": provider.get("is_stale") or provider.get("stale"),
                "provider_age_seconds": provider.get("provider_age_seconds"),
            }
            _atq = advisory_trade_quality(
                candidate=best,
                metadata=_prov_meta,
                decision=decision,
            )
            decision["advisory_trade_quality"] = _atq
        except Exception as _atq_err:
            decision["advisory_trade_quality_error"] = str(_atq_err)

    report = {
        "timestamp": _now(),
        "session_id": payload.get("session_id") if isinstance(payload, dict) else None,
        "market_regime": payload.get("market_regime", "UNCLEAR") if isinstance(payload, dict) else "UNCLEAR",
        "universe_source": universe.get("source"),
        "scanner": universe.get("scanner"),
        "degraded_universe_mode": bool(universe.get("degraded_universe_mode")),
        "universe_size": len(symbols),
        "strategies_considered": considered,
        "strategies_rejected": rejected,
        "selected_strategy": decision.get("selected_strategy"),
        "selected_symbol": decision.get("selected_symbol"),
        "selected_direction": decision.get("selected_direction"),
        "final_score": decision.get("strategy_score", 0.0),
        "score_breakdown": decision.get("score_breakdown"),
        "reason": decision.get("reason"),
        "diagnostic_reason": decision.get("diagnostic_reason"),
        "no_trade_reason": decision.get("no_trade_reason"),
        "no_trade_diagnostics": decision.get("no_trade_diagnostics"),
        "rejection_summary": decision.get("rejection_summary") or _rejection_summary(rejected),
        "best_rejected_candidate": decision.get("best_rejected_candidate"),
        "risk_status": _risk_status_value(risk_report()),
        "compliance_status": "PASS" if not guard else "BLOCKED",
        "data_freshness_status": universe.get("stale_data_status", "UNKNOWN"),
        "freshness": freshness,
        "learning_recommendation_used": True,
        "overfitting_warning": "SMALL_SAMPLE_WARNING",
        "final_decision": decision["final_strategy_decision"],
    }
    append_json(SELECTION_REPORT_FILE, report)
    return {
        **decision,
        "rejected_strategies": rejected,
        "rejection_reasons": [x.get("reason") for x in rejected],
        "rejection_summary": report.get("rejection_summary"),
        "no_trade_diagnostics": report.get("no_trade_diagnostics"),
        "best_rejected_candidate": report.get("best_rejected_candidate"),
        "selection_report": report,
        "universe": {
            "source": universe.get("source"),
            "degraded_universe_mode": bool(universe.get("degraded_universe_mode")),
            "total_symbols_loaded": universe.get("total_symbols_loaded", 0),
            "symbols": symbols,
            "freshness": freshness,
            "scanner": universe.get("scanner"),
        },
    }


def shadow_evaluate(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    rows = shadow_strategies()["strategies"]
    snapshots = read_json("market_snapshots.json", [])
    last_prices = snapshots[-1].get("prices", {}) if snapshots else {}
    out = []
    for row in rows[:20]:
        symbol = "RELIANCE"
        entry = float(last_prices.get(symbol, 1000.0))
        sl = round(entry * 0.997, 2)
        tgt = round(entry * 1.005, 2)
        out.append(
            {
                "strategy_id": row["strategy_id"],
                "symbol": symbol,
                "direction": "BUY",
                "entry_price": entry,
                "stop_loss": sl,
                "target": tgt,
                "result_tag": "SHADOW_ONLY_NOT_EXECUTED",
            }
        )
    report = {"timestamp": _now(), "count": len(out), "paper_order_created": False, "rows": out}
    append_json(SHADOW_REPORT_FILE, report)
    return report


def selection_report(*, limit: int | None = None, offset: int | None = None) -> dict[str, Any]:
    page = read_json_history_page(SELECTION_REPORT_FILE, limit=limit, offset=offset)
    return {
        "reports": page["items"],
        "pagination": {key: page[key] for key in ("limit", "offset", "next_offset", "total", "has_more", "bounded")},
    }


def status() -> dict[str, Any]:
    cfg = load_config()
    rows = strategy_registry()["strategies"]
    return {
        "strategy_intelligence_enabled": True,
        "paper_only": str(cfg.trading_mode).upper() == "PAPER",
        "live_trading_disabled": not bool(cfg.allow_live_trading) and not bool(cfg.dhan_live_order_enabled),
        "total_strategy_families": len(strategy_families()["families"]),
        "total_strategy_specs": len(rows),
        "total_executable_strategies": len([r for r in rows if isinstance(r, dict) and r.get("executable")]),
        "total_paper_tradable_strategies": len([r for r in rows if isinstance(r, dict) and r.get("status") == "PAPER_TRADABLE"]),
        "total_shadow_strategies": len([r for r in rows if isinstance(r, dict) and r.get("status") in {"SHADOW_ONLY", "SPEC_ONLY", "BACKTEST_REQUIRED"}]),
        "last_evaluation_at": (tail_json_rows(SELECTION_REPORT_FILE, limit=1) or [{}])[-1].get("timestamp"),
        "final_status": "LIVE_NOT_ALLOWED",
    }


def register_strategy_spec(payload: dict[str, Any]) -> dict[str, Any]:
    rows = strategy_registry()["strategies"]
    strategy_id = str(payload.get("strategy_id") or "").strip().upper()
    if not strategy_id:
        return {"status": "NO_TRADE", "reason": "MISSING_STRATEGY_ID"}
    item = dict(payload)
    item["strategy_id"] = strategy_id
    item["status"] = "SPEC_ONLY"
    item["executable"] = False
    item["allowed_for_candidate_creation"] = False
    rows.append(item)
    write_json(REGISTRY_FILE, rows)
    return {"status": "OK", "strategy_id": strategy_id}


def _transition(strategy_id: str, to_status: str) -> dict[str, Any]:
    if to_status not in LIFECYCLE:
        return {"status": "NO_TRADE", "reason": "INVALID_STATUS"}
    rows = strategy_registry()["strategies"]
    for row in rows:
        if row.get("strategy_id") == strategy_id:
            row["status"] = to_status
            row["allowed_for_candidate_creation"] = bool(to_status == "PAPER_TRADABLE" and row.get("executable"))
            write_json(REGISTRY_FILE, rows)
            return {"status": "OK", "strategy_id": strategy_id, "new_status": to_status}
    return {"status": "NO_TRADE", "reason": "NOT_FOUND"}


def disable_strategy(strategy_id: str) -> dict[str, Any]:
    return _transition(strategy_id, "DISABLED")


def promote_to_shadow(strategy_id: str) -> dict[str, Any]:
    return _transition(strategy_id, "SHADOW_ONLY")


def promote_to_paper_tradable(strategy_id: str) -> dict[str, Any]:
    cfg = load_config()
    guard = _guard(cfg)
    if guard:
        return {"status": guard}
    rows = strategy_registry()["strategies"]
    for row in rows:
        if row.get("strategy_id") == strategy_id:
            if not row.get("executable"):
                return {"status": "NO_TRADE", "reason": "NOT_EXECUTABLE"}
            return _transition(strategy_id, "PAPER_TRADABLE")
    return {"status": "NO_TRADE", "reason": "NOT_FOUND"}
