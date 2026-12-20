from app.market_session import market_status
from app.market_context import market_context
from app.reporting import risk_report
from app.storage import read_json
from app.agent_bridge import status_snapshot
from app.risk_engine import max_trades_per_day_for_mode, paper_trades_today
from app.daily_state_compat import daily_loss_breached


def _latest_prices(symbols: list[str]) -> dict:
    snapshots = read_json("market_snapshots.json", [])
    if not snapshots:
        return {}
    last = snapshots[-1].get("prices", {})
    return {s: last.get(s) for s in symbols if s in last}


def _score_symbol(symbol: str, cfg, market: dict, snapshots: list, open_symbols: set, daily_state: dict) -> dict:
    prices = [s.get("prices", {}).get(symbol) for s in snapshots[-5:] if s.get("prices", {}).get(symbol) is not None]
    latest_ltp = prices[-1] if prices else None
    if len(prices) < 5:
        time_ok = bool(market.get("market_open"))
        duplicate = symbol in open_symbols
        trade_count = paper_trades_today(daily_state) if str(getattr(cfg, "trading_mode", "")).upper() == "PAPER" else int(daily_state.get("trades", 0) or 0)
        _breached, _diag = daily_loss_breached(daily_state, cfg.max_daily_loss)
        daily_ok = trade_count < max_trades_per_day_for_mode(cfg) and not _breached
        return {
            "symbol": symbol,
            "ltp": latest_ltp,
            "change_pct": None,
            "momentum_score": None,
            "liquidity_score": None,
            "spread_slippage_risk": "UNKNOWN",
            "duplicate_position_risk": duplicate,
            "current_position_status": "OPEN" if duplicate else "FLAT",
            "time_of_day_validity": time_ok,
            "risk_eligibility": bool(latest_ltp is not None and time_ok and daily_ok and not duplicate),
            "suggested_action": "NO_TRADE",
            "reason": "LTP_ONLY_READY_CANDLES_MISSING" if latest_ltp is not None else "MISSING_LTP",
        }

    change_pct = ((prices[-1] - prices[0]) / prices[0]) * 100 if prices[0] else 0.0
    momentum_score = round(min(100.0, abs(change_pct) * 120), 2)
    duplicate = symbol in open_symbols
    time_ok = bool(market.get("market_open"))
    trade_count = paper_trades_today(daily_state) if str(getattr(cfg, "trading_mode", "")).upper() == "PAPER" else int(daily_state.get("trades", 0) or 0)
    _breached, _diag = daily_loss_breached(daily_state, cfg.max_daily_loss)
    daily_ok = trade_count < max_trades_per_day_for_mode(cfg) and not _breached
    signal_ok = abs(change_pct) >= 0.04
    risk_eligible = (not duplicate) and time_ok and daily_ok and signal_ok

    if not risk_eligible:
        return {
            "symbol": symbol,
            "ltp": round(prices[-1], 2),
            "change_pct": round(change_pct, 4),
            "momentum_score": momentum_score,
            "liquidity_score": None,
            "spread_slippage_risk": "UNKNOWN",
            "duplicate_position_risk": duplicate,
            "current_position_status": "OPEN" if duplicate else "FLAT",
            "time_of_day_validity": time_ok,
            "risk_eligibility": False,
            "suggested_action": "NO_TRADE",
            "reason": "Risk or session constraints not satisfied",
        }

    return {
        "symbol": symbol,
        "ltp": round(prices[-1], 2),
        "change_pct": round(change_pct, 4),
        "momentum_score": momentum_score,
        "liquidity_score": None,
        "spread_slippage_risk": "UNKNOWN",
        "duplicate_position_risk": duplicate,
        "current_position_status": "OPEN" if duplicate else "FLAT",
        "time_of_day_validity": time_ok,
        "risk_eligibility": True,
        "suggested_action": "BUY" if change_pct > 0 else "SELL",
        "reason": "Momentum setup available",
    }


def market_snapshot(cfg) -> dict:
    market = market_status()
    ctx = market_context(cfg, refresh=True)
    universe = ctx["universe"]
    freshness = ctx["freshness"]
    symbols = [str(s).upper() for s in universe.get("symbols", cfg.symbols)]
    positions = read_json("positions.json", [])
    orders = read_json("orders.json", [])
    daily = read_json("daily_state.json", {})
    snapshots = read_json("market_snapshots.json", [])
    open_symbols = {p.get("symbol") for p in positions if p.get("status") == "OPEN"}

    return {
        "trading_mode": cfg.trading_mode,
        "data_provider": cfg.data_provider,
        "market_status": market,
        "universe_source": universe.get("source"),
        "degraded_universe_mode": bool(universe.get("degraded_universe_mode")),
        "freshness": freshness,
        "provider_status": universe.get("provider_status"),
        "provider_failure_reason": universe.get("provider_failure_reason"),
        "last_provider_success_at": universe.get("last_provider_success_at"),
        "last_provider_error_at": universe.get("last_provider_error_at"),
        "cache_age_seconds": universe.get("cache_age_seconds"),
        "cache_ttl_seconds": universe.get("cache_ttl_seconds"),
        "cooldown_until": universe.get("cooldown_until"),
        "using_cached_data": bool(universe.get("using_cached_data", False)),
        "provider_block_reason": universe.get("provider_block_reason"),
        "last_dhan_request_at": universe.get("last_dhan_request_at"),
        "request_count_current_minute": universe.get("request_count_current_minute"),
        "request_count_current_day": universe.get("request_count_current_day"),
        "last_429_at": universe.get("last_429_at"),
        "last_successful_ltp_at": universe.get("last_successful_ltp_at"),
        "last_empty_data_at": universe.get("last_empty_data_at"),
        "last_market_closed_skip_at": universe.get("last_market_closed_skip_at"),
        "last_forced_diagnostic_at": universe.get("last_forced_diagnostic_at"),
        "provider_requested_symbols_count": universe.get("provider_requested_symbols_count"),
        "provider_returned_symbols_count": universe.get("provider_returned_symbols_count"),
        "allowed_symbols": symbols,
        "current_ltp_snapshot": _latest_prices(symbols),
        "current_positions": positions,
        "current_orders": orders,
        "daily_state": daily,
        "risk_report": risk_report(),
        "candidate_queue_status": status_snapshot(),
        "live_trading_flags": {
            "allow_live_trading": bool(cfg.allow_live_trading),
            "dhan_live_order_enabled": bool(cfg.dhan_live_order_enabled),
            "trading_mode_is_live": str(cfg.trading_mode).upper() == "LIVE",
        },
        "scoring": [
            _score_symbol(symbol, cfg, market, snapshots, open_symbols, daily)
            for symbol in symbols
        ],
    }


def strategy_options() -> dict:
    return {
        "strategies": [
            {
                "strategy_name": "DEMO_MOMENTUM",
                "strategy_grade": "DEMO_ONLY",
                "entry_logic_summary": "Enter on sustained short-window directional momentum.",
                "when_to_avoid": "Flat/choppy price action or weak snapshots.",
                "required_risk_reward": ">= configured min_rr",
                "max_risk_condition": "Per-trade loss must stay within max_risk_per_trade.",
                "paper_only": True,
            },
            {
                "strategy_name": "MOMENTUM_BREAKOUT_TEST",
                "strategy_grade": "AGENT_PAPER_TEST",
                "entry_logic_summary": "Enter after breakout beyond recent micro-range with momentum confirmation.",
                "when_to_avoid": "Low conviction candles, wide slippage risk, or no session liquidity.",
                "required_risk_reward": ">= configured min_rr",
                "max_risk_condition": "Blocked if daily loss/max trades/duplicate position limits are hit.",
                "paper_only": True,
            },
            {
                "strategy_name": "REVERSAL_TEST",
                "strategy_grade": "AGENT_PAPER_TEST",
                "entry_logic_summary": "Counter-trend entry only after exhaustion and reversal confirmation.",
                "when_to_avoid": "Strong trend continuation or low-confidence setup.",
                "required_risk_reward": ">= configured min_rr",
                "max_risk_condition": "Blocked when risk gate conditions are not satisfied.",
                "paper_only": True,
            },
            {
                "strategy_name": "NO_TRADE",
                "strategy_grade": "SAFETY_DEFAULT",
                "entry_logic_summary": "Default safe outcome when evidence is insufficient.",
                "when_to_avoid": "Never avoided; this is the fallback.",
                "required_risk_reward": "N/A",
                "max_risk_condition": "Always valid fallback.",
                "paper_only": True,
            },
        ]
    }
