from __future__ import annotations

from types import SimpleNamespace

import pytest

import app.risk_engine as risk


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "paper_max_open_positions": 10,
        "paper_max_trades_per_day": 10,
        "max_open_positions": 10,
        "max_trades_per_day": 10,
        "max_daily_loss": 1500.0,
        "max_risk_per_trade": 100.0,
        "min_confidence": 70,
        "min_rr": 1.2,
        "paper_capital": 100000.0,
        "max_total_exposure": 100000.0,
        "max_notional_per_trade": 100000.0,
        "max_strategy_open_positions": 10,
        "nse_no_new_entries_after_ist": "15:10",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _candidate(**overrides):
    base = {
        "symbol": "INFY",
        "direction": "BUY",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 103.0,
        "confidence": 80,
        "rr": 2.0,
        "strategy": "MOMENTUM",
    }
    base.update(overrides)
    return base


@pytest.fixture
def isolated_risk(monkeypatch):
    positions = []
    state = {
        "date": "2026-06-16",
        "trades": 0,
        "realized_pnl": 0,
        "gross_realized_pnl": 0,
        "net_realized_pnl": 0,
    }
    calls = {"read_json": [], "write_json": [], "broker": []}

    monkeypatch.setattr(risk, "critical_state_blocker", lambda: {"blocked": False})
    monkeypatch.setattr(risk, "is_halted", lambda: False)
    monkeypatch.setattr(risk, "daily_state", lambda: dict(state))
    monkeypatch.setattr(risk, "paper_trades_today", lambda current_state=None: int((current_state or state).get("trades", 0) or 0))
    monkeypatch.setattr(risk, "paper_stop_loss_breach", lambda current_state=None, **kwargs: {"blocked": False})
    monkeypatch.setattr(risk, "_symbol_allowed_by_current_validated_lock", lambda symbol: (True, None))

    def fake_read_json(name, default):
        calls["read_json"].append(name)
        if name == "orders.json":
            return []
        if name == "positions.json":
            return list(positions)
        raise AssertionError(f"unexpected state read: {name}")

    def fake_write_json(name, payload):
        calls["write_json"].append(name)
        raise AssertionError(f"risk validate must not write state in these tests: {name}")

    monkeypatch.setattr(risk, "read_json", fake_read_json)
    monkeypatch.setattr(risk, "write_json", fake_write_json)
    return SimpleNamespace(positions=positions, state=state, calls=calls)


def _validate(candidate=None, market=None, cfg=None):
    return risk.validate(
        _candidate() if candidate is None else candidate,
        {"market_open": True, "session": "OPEN"} if market is None else market,
        _cfg() if cfg is None else cfg,
    )


def test_kill_switch_active_blocks_entry(monkeypatch, isolated_risk):
    monkeypatch.setattr(risk, "is_halted", lambda: True)

    assert _validate()["reason"] == "Kill switch active"


def test_market_closed_blocks_entry(isolated_risk):
    decision = _validate(market={"market_open": False, "session": "CLOSED"})

    assert decision == {"approved": False, "reason": "Market not open: CLOSED"}


def test_daily_loss_breached_blocks_entry(isolated_risk):
    isolated_risk.state.update({"realized_pnl": -1600, "gross_realized_pnl": -100, "net_realized_pnl": -100})

    decision = _validate()

    assert decision["approved"] is False
    assert decision["reason"] == "Max daily loss breached"
    assert decision["daily_loss_basis"] == "GROSS_OR_NET"


def test_max_positions_reached_blocks_entry(isolated_risk):
    isolated_risk.positions.extend([{"symbol": "RELIANCE", "status": "OPEN"}])

    decision = _validate(cfg=_cfg(paper_max_open_positions=1))

    assert decision["reason"] == "Max open positions reached"


def test_one_open_position_with_capacity_allows_different_symbol(isolated_risk):
    isolated_risk.positions.extend(
        [{"symbol": "RELIANCE", "status": "OPEN", "quantity": 1, "entry_price": 100.0}]
    )

    decision = _validate(cfg=_cfg(paper_max_open_positions=10))

    assert decision["approved"] is True
    assert decision["reason"] == "Risk approved"


def test_duplicate_symbol_blocks_entry(isolated_risk):
    isolated_risk.positions.extend([{"symbol": "INFY", "status": "EXIT_PENDING"}])

    decision = _validate()

    assert decision["reason"] == "Duplicate symbol position blocked"


@pytest.mark.parametrize(
    ("candidate", "reason"),
    [
        (_candidate(stop_loss=None), "MISSING_STOP_LOSS_BLOCK_ORDER"),
        (_candidate(stop_loss=101), "INVALID_STOP_LOSS_SIDE_BLOCK_ORDER"),
        (_candidate(target=0), "INVALID_TARGET_BLOCK_ORDER"),
        (_candidate(target=99), "INVALID_TARGET_SIDE_BLOCK_ORDER"),
        (_candidate(direction="SELL", stop_loss=99), "INVALID_STOP_LOSS_SIDE_BLOCK_ORDER"),
        (_candidate(direction="SELL", stop_loss=101, target=101), "INVALID_TARGET_SIDE_BLOCK_ORDER"),
    ],
)
def test_invalid_stop_loss_target_or_direction_blocks_entry(isolated_risk, candidate, reason):
    assert _validate(candidate=candidate)["reason"] == reason


def test_confidence_threshold_blocks_weak_candidate(isolated_risk):
    assert _validate(candidate=_candidate(confidence=69))["reason"] == "Confidence below threshold"


def test_risk_reward_threshold_blocks_weak_candidate(isolated_risk):
    assert _validate(candidate=_candidate(rr=1.1))["reason"] == "Reward:risk below threshold"


def test_notional_cap_normalizes_oversized_candidate(isolated_risk):
    decision = _validate(cfg=_cfg(max_notional_per_trade=5000.0, max_risk_per_trade=100.0))

    assert decision["approved"] is True
    assert decision["quantity"] == 50
    assert decision["raw_risk_quantity"] == 100
    assert decision["notional"] <= decision["max_notional_per_trade"]


def test_zero_safe_quantity_after_caps_rejects_clearly(isolated_risk):
    decision = _validate(cfg=_cfg(max_notional_per_trade=99.0, max_risk_per_trade=100.0))

    assert decision["approved"] is False
    assert decision["reason"] == "SAFE_QUANTITY_ZERO_AFTER_CAPS"


def test_total_exposure_cap_normalizes_oversized_candidate(isolated_risk):
    isolated_risk.positions.extend(
        [{"symbol": "RELIANCE", "status": "OPEN", "quantity": 100, "entry_price": 950.0}]
    )

    decision = _validate(cfg=_cfg(max_total_exposure=100000.0))

    assert decision["approved"] is True
    assert decision["quantity"] == 50
    assert decision["total_exposure_after"] <= decision["max_total_exposure"]


def test_strategy_cap_blocks_candidate(isolated_risk):
    isolated_risk.positions.extend(
        [{"symbol": "RELIANCE", "status": "OPEN", "quantity": 1, "entry_price": 100.0, "strategy": "MOMENTUM"}]
    )

    decision = _validate(cfg=_cfg(max_strategy_open_positions=1))

    assert decision["reason"] == "STRATEGY_OPEN_POSITION_CAP_REACHED"


def test_current_validated_lock_blocks_candidate(monkeypatch, isolated_risk):
    monkeypatch.setattr(
        risk,
        "_symbol_allowed_by_current_validated_lock",
        lambda symbol: (False, "SYMBOL_OUTSIDE_CURRENT_VALIDATED_LOCK"),
    )

    decision = _validate()

    assert decision["reason"] == "SYMBOL_OUTSIDE_CURRENT_VALIDATED_LOCK"


def test_eod_window_blocks_late_session_entry(isolated_risk):
    decision = _validate(market={"market_open": True, "session": "OPEN", "current_time_ist": "15:11"})

    assert decision["reason"] == "NO_NEW_ENTRIES_EOD_WINDOW"


def test_valid_safe_paper_candidate_passes(isolated_risk):
    decision = _validate()

    assert decision["approved"] is True
    assert decision["reason"] == "Risk approved"
    assert decision["quantity"] == 100


def test_validate_does_not_call_broker_provider_or_write_state(isolated_risk):
    decision = _validate()

    assert decision["approved"] is True
    assert isolated_risk.calls["read_json"] == ["orders.json", "positions.json"]
    assert isolated_risk.calls["write_json"] == []
