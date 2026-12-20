from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from app import storage
from app.risk_engine import validate


FINAL30_SYMBOLS = ["RELIANCE", "INFY", "TCS", "SBIN", "HDFC"] + [f"SYM{i:02d}" for i in range(25)]


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    lock = {
        "date": today,
        "final_30_lock_status": "LOCKED",
        "final_30_count": 30,
        "final_30_symbols": FINAL30_SYMBOLS,
        "runtime_scan_symbols_count": 30,
        "canonical_final30_truth": {
            "trade_readiness_status": "FINAL30_TRADE_DATA_READY",
            "trade_data_ready_count": 30,
            "exact_blocker": None,
        },
    }
    storage.write_json("final_30_today.json", lock)
    import app.universe_discovery as universe_discovery

    monkeypatch.setattr(universe_discovery, "final_30_lock_status", lambda *args, **kwargs: lock)


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        paper_max_open_positions=10,
        paper_max_trades_per_day=10,
        max_open_positions=10,
        max_trades_per_day=3,
        max_daily_loss=1500.0,
        max_risk_per_trade=500.0,
        min_confidence=70,
        min_rr=1.2,
        symbols=FINAL30_SYMBOLS,
        paper_capital=100000.0,
        max_total_exposure=100000.0,
        max_notional_per_trade=100000.0,
        max_strategy_open_positions=20,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _candidate(symbol="RELIANCE", direction="BUY", **overrides):
    base = {
        "symbol": symbol,
        "direction": direction,
        "strategy": "DEMO_MOMENTUM",
        "entry_price": 100.0,
        "stop_loss": 99.0 if direction == "BUY" else 101.0,
        "target": 102.0 if direction == "BUY" else 98.0,
        "confidence": 80,
        "rr": 2.0,
    }
    base.update(overrides)
    return base


def _open_position(symbol, entry_price=100.0, quantity=500, strategy="DEMO_MOMENTUM"):
    return {
        "order_id": f"P_{symbol}",
        "symbol": symbol,
        "status": "OPEN",
        "entry_price": entry_price,
        "quantity": quantity,
        "strategy": strategy,
    }


def _exit_pending_position(symbol, entry_price=100.0, quantity=500, strategy="DEMO_MOMENTUM"):
    return {
        "order_id": f"EX_{symbol}",
        "symbol": symbol,
        "status": "EXIT_PENDING",
        "entry_price": entry_price,
        "quantity": quantity,
        "strategy": strategy,
    }


# ---------------------------------------------------------------------------
# 1. Position size invalid when raw qty < 1
# ---------------------------------------------------------------------------

def test_position_size_invalid_when_raw_qty_zero(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    cfg = _cfg(max_risk_per_trade=1.0)
    candidate = _candidate(entry_price=200.0, stop_loss=198.0, target=205.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is False
    assert out["reason"] == "POSITION_SIZE_INVALID"
    assert "condition_detail" in out


# ---------------------------------------------------------------------------
# 2. Capital availability normalizes to affordable quantity
# ---------------------------------------------------------------------------

def test_capital_availability_normalizes_unaffordable_raw_quantity(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    cfg = _cfg(
        paper_capital=500.0,
        max_notional_per_trade=100000.0,
        max_total_exposure=100000.0,
    )
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True
    assert out["quantity"] == 5
    assert out["notional"] <= cfg.paper_capital


# ---------------------------------------------------------------------------
# 3. Capital availability allows affordable
# ---------------------------------------------------------------------------

def test_capital_availability_allows_affordable(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    cfg = _cfg(
        paper_capital=100000.0,
        max_notional_per_trade=100000.0,
        max_total_exposure=100000.0,
    )
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True


# ---------------------------------------------------------------------------
# 4. Trade notional cap normalizes oversized raw quantity
# ---------------------------------------------------------------------------

def test_trade_notional_cap_normalizes_oversized(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    cfg = _cfg(
        max_notional_per_trade=10000.0,
        paper_capital=100000.0,
        max_total_exposure=100000.0,
    )
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True
    assert out["quantity"] == 100
    assert out["notional"] <= cfg.max_notional_per_trade


# ---------------------------------------------------------------------------
# 5. Trade notional cap allows within limit
# ---------------------------------------------------------------------------

def test_trade_notional_cap_allows_within_limit(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    cfg = _cfg(
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
        max_total_exposure=100000.0,
    )
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True


# ---------------------------------------------------------------------------
# 6. Total exposure cap normalizes when raw quantity would exceed cap
# ---------------------------------------------------------------------------

def test_total_exposure_cap_normalizes_when_raw_quantity_would_exceed_cap(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [
        _open_position("SBIN", entry_price=50.0, quantity=500),
    ])
    cfg = _cfg(
        max_total_exposure=30000.0,
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
    )
    candidate = _candidate(entry_price=50.0, stop_loss=49.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True
    assert out["quantity"] == 100
    assert out["total_exposure_after_trade"] <= cfg.max_total_exposure


# ---------------------------------------------------------------------------
# 7. Total exposure cap allows within limit
# ---------------------------------------------------------------------------

def test_total_exposure_cap_allows_within_limit(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [
        _open_position("SBIN", entry_price=50.0, quantity=100),
    ])
    cfg = _cfg(
        max_total_exposure=200000.0,
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
    )
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True


# ---------------------------------------------------------------------------
# 8. Closed positions excluded from exposure
# ---------------------------------------------------------------------------

def test_closed_positions_excluded_from_exposure(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [
        {"order_id": "P_CLOSED1", "symbol": "SBIN", "status": "CLOSED", "entry_price": 99999.0, "quantity": 999},
        {"order_id": "P_CLOSED2", "symbol": "HDFC", "status": "CLOSED", "entry_price": 88888.0, "quantity": 888},
    ])
    cfg = _cfg(
        max_total_exposure=200000.0,
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
    )
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True


# ---------------------------------------------------------------------------
# 9. Malformed positions ignored for exposure
# ---------------------------------------------------------------------------

def test_malformed_positions_ignored_for_exposure(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [
        {"order_id": "P_BAD1", "symbol": "BAD1", "status": "OPEN"},
        {"order_id": "P_BAD2", "symbol": "BAD2", "status": "OPEN", "entry_price": None, "quantity": None},
        {"order_id": "P_BAD3", "symbol": "BAD3", "status": "OPEN", "entry_price": "invalid", "quantity": "invalid"},
    ])
    cfg = _cfg(
        max_total_exposure=200000.0,
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
    )
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True


# ---------------------------------------------------------------------------
# 10. Strategy open position cap blocks
# ---------------------------------------------------------------------------

def test_strategy_open_position_cap_blocks(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [
        _open_position("SBIN", strategy="DEMO_MOMENTUM"),
        _open_position("HDFC", strategy="DEMO_MOMENTUM"),
    ])
    cfg = _cfg(
        max_strategy_open_positions=2,
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
        max_total_exposure=200000.0,
    )
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is False
    assert out["reason"] == "STRATEGY_OPEN_POSITION_CAP_REACHED"
    assert "condition_detail" in out


# ---------------------------------------------------------------------------
# 11. Different strategy allowed
# ---------------------------------------------------------------------------

def test_strategy_open_position_cap_allows_different_strategy(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [
        _open_position("SBIN", strategy="OTHER_STRATEGY"),
        _open_position("HDFC", strategy="OTHER_STRATEGY"),
    ])
    cfg = _cfg(
        max_strategy_open_positions=2,
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
        max_total_exposure=200000.0,
    )
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True


# ---------------------------------------------------------------------------
# 12. Strategy missing in candidate skips cap
# ---------------------------------------------------------------------------

def test_strategy_open_position_cap_skipped_when_strategy_missing(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [
        _open_position("SBIN", strategy="DEMO_MOMENTUM"),
    ])
    cfg = _cfg(
        max_strategy_open_positions=1,
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
        max_total_exposure=200000.0,
    )
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    del candidate["strategy"]
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True


# ---------------------------------------------------------------------------
# 13. Strategy cap defaults to global max_open_positions
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# 13a. EXIT_PENDING counts toward total exposure
# ---------------------------------------------------------------------------

def test_exit_pending_positions_count_toward_total_exposure(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [
        _exit_pending_position("SBIN", entry_price=50.0, quantity=500),
    ])
    cfg = _cfg(
        max_total_exposure=30000.0,
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
    )
    candidate = _candidate(entry_price=50.0, stop_loss=49.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True
    assert out["quantity"] == 100
    assert out["total_exposure_after_trade"] <= cfg.max_total_exposure


# ---------------------------------------------------------------------------
# 13b. EXIT_PENDING counts toward strategy open-position cap
# ---------------------------------------------------------------------------

def test_exit_pending_positions_count_toward_strategy_open_cap(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [
        _exit_pending_position("SBIN", strategy="DEMO_MOMENTUM"),
    ])
    cfg = _cfg(
        max_strategy_open_positions=1,
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
        max_total_exposure=200000.0,
    )
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is False
    assert out["reason"] == "STRATEGY_OPEN_POSITION_CAP_REACHED"
    assert "condition_detail" in out


# ---------------------------------------------------------------------------
# 13c. EXIT_PENDING with different strategy does not block
# ---------------------------------------------------------------------------

def test_exit_pending_different_strategy_does_not_block_strategy_cap(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [
        _exit_pending_position("SBIN", strategy="OTHER_STRATEGY"),
    ])
    cfg = _cfg(
        max_strategy_open_positions=1,
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
        max_total_exposure=200000.0,
    )
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True


# ---------------------------------------------------------------------------
# 14. Strategy cap defaults to global max_open_positions
# ---------------------------------------------------------------------------

def test_strategy_open_cap_defaults_to_global_max_open_positions(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [
        _open_position("SBIN", strategy="DEMO_MOMENTUM"),
        _open_position("HDFC", strategy="DEMO_MOMENTUM"),
    ])
    cfg = _cfg(
        max_open_positions=10,
        max_strategy_open_positions=None,
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
        max_total_exposure=200000.0,
    )
    del cfg.max_strategy_open_positions
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True


# ---------------------------------------------------------------------------
# 14. Global max_open_positions preserved at 10
# ---------------------------------------------------------------------------

def test_global_max_open_positions_preserved_at_10(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    cfg = _cfg(paper_max_open_positions=10, max_total_exposure=10000000.0)
    market = {"market_open": True, "session": "OPEN"}

    storage.write_json("positions.json", [])
    out0 = validate(_candidate("RELIANCE"), market, cfg)
    assert out0["approved"] is True

    open_positions = [_open_position(f"SYM{i}") for i in range(9)]
    storage.write_json("positions.json", open_positions)
    out9 = validate(_candidate("INFY"), market, cfg)
    assert out9["approved"] is True

    open_positions = [_open_position(f"SYM{i}") for i in range(10)]
    storage.write_json("positions.json", open_positions)
    out10 = validate(_candidate("TCS"), market, cfg)
    assert out10["approved"] is False
    assert out10["reason"] == "Max open positions reached"


# ---------------------------------------------------------------------------
# 15. Strategy daily trade cap is deferred (not implemented)
# ---------------------------------------------------------------------------

def test_strategy_daily_trade_cap_not_implemented(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    from app.risk_engine import validate
    import inspect
    source = inspect.getsource(validate)
    assert "STRATEGY_DAILY_TRADE_CAP_REACHED" not in source


# ---------------------------------------------------------------------------
# 16. Existing daily trade cap still works
# ---------------------------------------------------------------------------

def test_existing_daily_trade_cap_still_works(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("daily_state.json", {
        "date": today, "trades": 10, "realized_pnl": 0, "halted": False,
    })
    storage.write_json("orders.json", [
        {"order_id": f"P{i}", "mode": "PAPER", "symbol": "RELIANCE", "created_at": f"{today}T09:30:00+05:30", "status": "FILLED"}
        for i in range(10)
    ])
    cfg = _cfg(paper_max_trades_per_day=10)
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is False
    assert "Max paper trades per day reached" in out["reason"]


# ---------------------------------------------------------------------------
# 17. Existing daily loss cap still works
# ---------------------------------------------------------------------------

def test_existing_daily_loss_cap_still_works(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("daily_state.json", {
        "date": today, "trades": 0, "realized_pnl": -1600.0, "halted": False,
    })
    cfg = _cfg(max_daily_loss=1500.0)
    candidate = _candidate(entry_price=100.0, stop_loss=99.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is False
    assert out["reason"] == "Max daily loss breached"


# ---------------------------------------------------------------------------
# 18. Existing duplicate symbol still works
# ---------------------------------------------------------------------------

def test_existing_duplicate_symbol_still_works(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [
        {"order_id": "P1", "symbol": "RELIANCE", "status": "OPEN"},
    ])
    cfg = _cfg(
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
        max_total_exposure=200000.0,
    )
    candidate = _candidate("RELIANCE")
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is False
    assert out["reason"] == "Duplicate symbol position blocked"


# ---------------------------------------------------------------------------
# 19. Existing SL/target/RR/confidence gates still work
# ---------------------------------------------------------------------------

def test_existing_sl_target_rr_confidence_gates_still_work(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)

    cfg = _cfg(
        max_notional_per_trade=100000.0,
        paper_capital=100000.0,
        max_total_exposure=200000.0,
    )
    market = {"market_open": True, "session": "OPEN"}

    out_missing_sl = validate(_candidate(stop_loss=None), market, cfg)
    assert out_missing_sl["approved"] is False
    assert out_missing_sl["reason"] == "MISSING_STOP_LOSS_BLOCK_ORDER"

    out_invalid_sl_side = validate(_candidate(stop_loss=101.0, entry_price=100.0), market, cfg)
    assert out_invalid_sl_side["approved"] is False
    assert out_invalid_sl_side["reason"] == "INVALID_STOP_LOSS_SIDE_BLOCK_ORDER"

    out_missing_target = validate(_candidate(target=0), market, cfg)
    assert out_missing_target["approved"] is False
    assert out_missing_target["reason"] == "INVALID_TARGET_BLOCK_ORDER"

    out_invalid_target_side = validate(_candidate(target=99.0, entry_price=100.0), market, cfg)
    assert out_invalid_target_side["approved"] is False
    assert out_invalid_target_side["reason"] == "INVALID_TARGET_SIDE_BLOCK_ORDER"

    out_low_confidence = validate(_candidate(confidence=50), market, cfg)
    assert out_low_confidence["approved"] is False
    assert out_low_confidence["reason"] == "Confidence below threshold"

    out_low_rr = validate(_candidate(rr=0.5), market, cfg)
    assert out_low_rr["approved"] is False
    assert out_low_rr["reason"] == "Reward:risk below threshold"


# ---------------------------------------------------------------------------
# 20. No data mutation by validate
# ---------------------------------------------------------------------------

def test_no_data_mutation_by_validate(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    validate(_candidate(entry_price=100.0, stop_loss=99.0), {"market_open": True, "session": "OPEN"}, _cfg())
    positions = storage.read_json("positions.json", [])
    assert positions == []
    daily = storage.read_json("daily_state.json", None)
    assert daily is not None
    assert isinstance(daily, dict)


# ---------------------------------------------------------------------------
# 21. Condition detail present for new rejections
# ---------------------------------------------------------------------------

def test_condition_detail_present_for_new_rejections(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)

    cfg_small_qty = _cfg(max_risk_per_trade=1.0)
    out_size = validate(_candidate(entry_price=200.0, stop_loss=198.0, target=205.0), {"market_open": True, "session": "OPEN"}, cfg_small_qty)
    assert "condition_detail" in out_size
    assert "risk_per_share" in out_size["condition_detail"]

    cfg_notional = _cfg(max_notional_per_trade=10000.0, paper_capital=100000.0, max_total_exposure=100000.0)
    out_notional = validate(_candidate(entry_price=100.0, stop_loss=99.0), {"market_open": True, "session": "OPEN"}, cfg_notional)
    assert out_notional["approved"] is True
    assert out_notional["notional"] <= cfg_notional.max_notional_per_trade

    cfg_capital = _cfg(paper_capital=500.0, max_notional_per_trade=100000.0, max_total_exposure=100000.0)
    out_capital = validate(_candidate(entry_price=100.0, stop_loss=99.0), {"market_open": True, "session": "OPEN"}, cfg_capital)
    assert out_capital["approved"] is True
    assert out_capital["notional"] <= cfg_capital.paper_capital

    storage.write_json("positions.json", [
        _open_position("SBIN", entry_price=50.0, quantity=500),
    ])
    cfg_exposure = _cfg(max_total_exposure=30000.0, max_notional_per_trade=100000.0, paper_capital=100000.0)
    out_exposure = validate(_candidate(entry_price=50.0, stop_loss=49.0), {"market_open": True, "session": "OPEN"}, cfg_exposure)
    assert out_exposure["approved"] is True
    assert out_exposure["total_exposure_after_trade"] <= cfg_exposure.max_total_exposure

    storage.write_json("positions.json", [
        _open_position("SBIN", strategy="DEMO_MOMENTUM"),
        _open_position("HDFC", strategy="DEMO_MOMENTUM"),
    ])
    cfg_strategy = _cfg(max_strategy_open_positions=2, max_notional_per_trade=100000.0, paper_capital=100000.0, max_total_exposure=200000.0)
    out_strategy = validate(_candidate(entry_price=100.0, stop_loss=99.0), {"market_open": True, "session": "OPEN"}, cfg_strategy)
    assert "condition_detail" in out_strategy
    assert "strategy=" in out_strategy["condition_detail"]


# ---------------------------------------------------------------------------
# 22. No config required for new defaults
# ---------------------------------------------------------------------------

def test_no_config_required_for_new_defaults(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    cfg = _cfg(
        max_risk_per_trade=100.0,
        max_notional_per_trade=None,
        paper_capital=None,
        max_total_exposure=None,
        max_strategy_open_positions=None,
    )
    del cfg.max_notional_per_trade
    del cfg.paper_capital
    del cfg.max_total_exposure
    del cfg.max_strategy_open_positions
    candidate = _candidate(entry_price=100.0, stop_loss=98.0, target=105.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(candidate, market, cfg)
    assert out["approved"] is True


# =============================================================================
# Phase 2F: Daily loss gate — gross OR net breach
# =============================================================================


def test_daily_loss_blocks_on_net_realized_pnl_breach(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("daily_state.json", {
        "date": today, "trades": 0, "realized_pnl": -500.0, "gross_realized_pnl": -500.0, "net_realized_pnl": -1600.0, "paper_charges_total": 0.0, "halted": False,
    })
    cfg = _cfg(max_daily_loss=1500.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(_candidate(), market, cfg)
    assert out["approved"] is False
    assert out["reason"] == "Max daily loss breached"
    assert out.get("daily_loss_basis") == "GROSS_OR_NET"


def test_daily_loss_blocks_on_gross_realized_pnl_breach(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("daily_state.json", {
        "date": today, "trades": 0, "realized_pnl": -1600.0, "gross_realized_pnl": -1600.0, "net_realized_pnl": -500.0, "paper_charges_total": 0.0, "halted": False,
    })
    cfg = _cfg(max_daily_loss=1500.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(_candidate(), market, cfg)
    assert out["approved"] is False
    assert out["reason"] == "Max daily loss breached"


def test_daily_loss_allows_when_both_gross_and_net_within_limit(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("daily_state.json", {
        "date": today, "trades": 0, "realized_pnl": -500.0, "gross_realized_pnl": -500.0, "net_realized_pnl": -600.0, "paper_charges_total": 100.0, "halted": False,
    })
    cfg = _cfg(max_daily_loss=1500.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(_candidate(), market, cfg)
    assert out["approved"] is True


def test_daily_loss_falls_back_to_realized_pnl_when_net_missing(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("daily_state.json", {
        "date": today, "trades": 0, "realized_pnl": -1600.0, "halted": False,
    })
    cfg = _cfg(max_daily_loss=1500.0)
    market = {"market_open": True, "session": "OPEN"}
    out = validate(_candidate(), market, cfg)
    assert out["approved"] is False
    assert out["reason"] == "Max daily loss breached"
