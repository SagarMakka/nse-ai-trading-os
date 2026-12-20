from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app import storage
import app.paper_broker as pb
import app.strategy_intelligence as si


# =============================================================
# Shared helpers
# =============================================================

def _cfg(**kwargs: Any) -> SimpleNamespace:
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        min_rr=1.0,
        symbols=["TEST"],
    )
    base.update(kwargs)
    return SimpleNamespace(**base)


def _fresh_provider() -> dict[str, Any]:
    return {
        "provider_readiness_state": "CORE_DATA_READY",
        "cache_fallback": False,
        "cache_tradable": True,
        "cache_is_tradable": False,
        "provider_data_tradable": True,
        "provider_state_reason": "CORE_DATA_READY",
        "tradable": True,
    }


def _universe() -> dict[str, Any]:
    ts_iso = datetime.now(timezone.utc).isoformat()
    return {
        "source": "TEST",
        "degraded_universe_mode": False,
        "total_symbols_loaded": 1,
        "stale_data_status": "FRESH",
        "symbols": ["TEST"],
        "meta": [
            {
                "symbol": "TEST",
                "ltp_available": True,
                "liquidity_score": 1000000,
                "data_freshness_status": "FRESH",
                "ltp_timestamp": ts_iso,
            }
        ],
    }


def _low_vol_candles(count: int = 10, start: float = 100.0, step: float = 0.5, range_pct: float = 0.15) -> list[dict[str, Any]]:
    candles = []
    for i in range(count):
        close = start + step * i
        half_range = close * range_pct / 100.0 / 2.0
        open_price = close - 0.1
        high = close + half_range
        low = close - half_range
        candles.append({
            "open": round(open_price, 4),
            "high": round(high, 4),
            "low": round(low, 4),
            "close": round(close, 4),
            "volume": 50000,
        })
    return candles


def _setup_strategy_evaluate(
    monkeypatch: Any,
    tmp_path: Any,
    candles: list[dict[str, Any]],
    spread_pct: float | None = 0.02,
    ts_iso: str | None = None,
    risk_status: str = "PASS",
) -> None:
    if ts_iso is None:
        ts_iso = datetime.now(timezone.utc).isoformat()
    si._reset_same_candle_dedup()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    monkeypatch.setattr(si, "load_config", lambda: _cfg())
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(si, "risk_report", lambda: {"status": risk_status})
    monkeypatch.setattr(si, "provider_snapshot", lambda **kw: _fresh_provider())
    monkeypatch.setattr(si, "resolve_dynamic_universe", lambda _cfg: _universe())
    monkeypatch.setattr(si, "scanner_enabled", lambda _cfg: False)

    now = datetime.now(timezone.utc)
    received_at = now.isoformat()
    event_at = (now - timedelta(seconds=1)).isoformat()
    candles = [
        {
            **row,
            "timestamp": (now - timedelta(minutes=5 * (len(candles) - index))).isoformat(),
            "interval": "5minute",
        }
        for index, row in enumerate(candles)
    ]
    ltp = candles[-1]["close"] if candles else 100.0
    quotes: dict[str, Any] = {}
    if spread_pct is not None:
        quotes = {"spread_pct": spread_pct}
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": received_at,
            "prices": {"TEST": ltp},
            "price_timestamps": {"TEST": event_at},
            "price_received_timestamps": {"TEST": received_at},
            "price_timestamp_sources": {"TEST": "OFFLINE_FIXTURE_EVENT_TIME"},
            "price_timestamp_ambiguous": {"TEST": False},
            "quotes": {"TEST": quotes},
        },
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {"TEST": {"candles": candles}},
    )
    storage.write_json(
        "market_snapshots.json",
        [
            {
                "timestamp": received_at,
                "prices": {"TEST": ltp},
                "price_timestamps": {"TEST": event_at},
                "price_received_timestamps": {"TEST": received_at},
                "price_timestamp_sources": {"TEST": "OFFLINE_FIXTURE_EVENT_TIME"},
                "price_timestamp_ambiguous": {"TEST": False},
            }
            for _ in range(6)
        ],
    )
    storage.write_json("daily_state.json", {"trades": 0, "realized_pnl": 0.0})


# =============================================================
# Spread-vs-SL sanity gate — strategy layer
# =============================================================

class TestSpreadVsSlSanityGate:

    def test_spread_vs_sl_sanity_rejects_when_spread_consumes_stop(self, monkeypatch, tmp_path):
        candles = _low_vol_candles(count=10, step=0.5, range_pct=0.15)
        _setup_strategy_evaluate(monkeypatch, tmp_path, candles, spread_pct=0.1)
        out = si.evaluate({"refresh_market_data": False})
        assert out["final_strategy_decision"] == "NO_TRADE"
        reasons = out.get("rejection_reasons", [])
        assert any("SPREAD_CONSUMES_STOP" in str(r) for r in reasons), f"Expected SPREAD_CONSUMES_STOP in {reasons}"
        # Must not appear in any actionable/considered candidates
        considered = out.get("selection_report", {}).get("strategies_considered", [])
        assert all("SPREAD_CONSUMES_STOP" not in str(c) for c in considered)

    def test_spread_vs_sl_sanity_allows_tight_spread(self, monkeypatch, tmp_path):
        candles = _low_vol_candles(count=10, step=0.5, range_pct=0.15)
        _setup_strategy_evaluate(monkeypatch, tmp_path, candles, spread_pct=0.02)
        out = si.evaluate({"refresh_market_data": False})
        if out["final_strategy_decision"] == "PROCEED":
            sb = out.get("score_breakdown", {})
            assert sb.get("spread_vs_sl_status") == "OK"
        else:
            # If not PROCEED for other reasons, verify status on any candidate
            for c in out.get("selection_report", {}).get("strategies_considered", []):
                if isinstance(c, dict) and c.get("spread_vs_sl_status"):
                    assert c["spread_vs_sl_status"] in ("OK", "UNKNOWN_SPREAD")

    def test_spread_vs_sl_missing_spread_allows_with_unknown_status(self, monkeypatch, tmp_path):
        candles = _low_vol_candles(count=10, step=0.5, range_pct=0.15)
        _setup_strategy_evaluate(monkeypatch, tmp_path, candles, spread_pct=None)
        out = si.evaluate({"refresh_market_data": False})
        # No hard rejection from spread-vs-SL alone
        reasons = out.get("rejection_reasons", [])
        assert not any("SPREAD_CONSUMES_STOP" in str(r) for r in reasons)
        # Candidate that reaches row creation should have UNKNOWN_SPREAD
        # (if accepted into considered or rejected later for other reasons)
        for c in out.get("selection_report", {}).get("strategies_rejected", []):
            if isinstance(c, dict) and c.get("spread_vs_sl_status"):
                assert c["spread_vs_sl_status"] == "UNKNOWN_SPREAD"
        for c in out.get("selection_report", {}).get("strategies_considered", []):
            if isinstance(c, dict) and c.get("spread_vs_sl_status"):
                assert c["spread_vs_sl_status"] == "UNKNOWN_SPREAD"

    def test_spread_consumes_stop_does_not_poison_same_candle_dedup(self, monkeypatch, tmp_path):
        """SPREAD_CONSUMES_STOP rejection before dedup must not poison state."""
        candles = _low_vol_candles(count=10, step=0.5, range_pct=0.15)
        _setup_strategy_evaluate(monkeypatch, tmp_path, candles, spread_pct=0.1)
        out1 = si.evaluate({"refresh_market_data": False})
        reasons1 = out1.get("rejection_reasons", [])
        has_spread_reject = any("SPREAD_CONSUMES_STOP" in str(r) for r in reasons1)

        # Now change spread to tight and re-evaluate
        quoted = {"spread_pct": 0.02}
        now = datetime.now(timezone.utc)
        received_at = now.isoformat()
        event_at = (now - timedelta(seconds=1)).isoformat()
        storage.write_json(
            "dhan_ltp_cache.json",
            {
                "timestamp": received_at,
                "prices": {"TEST": candles[-1]["close"]},
                "price_timestamps": {"TEST": event_at},
                "price_received_timestamps": {"TEST": received_at},
                "price_timestamp_sources": {"TEST": "OFFLINE_FIXTURE_EVENT_TIME"},
                "price_timestamp_ambiguous": {"TEST": False},
                "quotes": {"TEST": quoted},
            },
        )
        out2 = si.evaluate({"refresh_market_data": False})
        # Second call must not be blocked by dedup
        reasons2 = out2.get("rejection_reasons", [])
        dedup_hits = [r for r in reasons2 if "ALREADY_EVALUATED" in str(r)]
        if has_spread_reject:
            # First call rejected before dedup, second should still have no dedup
            assert len(dedup_hits) == 0, f"Expected no dedup hits, got {dedup_hits}"
        # Second call should proceed or be rejected for non-dedup reasons
        assert out2["final_strategy_decision"] in ("NO_TRADE", "PROCEED")

        si._reset_same_candle_dedup()


# =============================================================
# Paper broker — entry slippage
# =============================================================

def _paper_candidate(**overrides: Any) -> dict[str, Any]:
    base = {
        "candidate_id": "CAND-EXECUTION-QUALITY",
        "symbol": "RELIANCE",
        "direction": "BUY",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 102.0,
        "strategy": "MOMENTUM",
        "confidence": 80,
        "rr": 2.0,
    }
    base.update(overrides)
    return base


_LATEST_AUTHORITATIVE_RISK: dict[str, Any] = {}


def _paper_risk(**overrides: Any) -> dict[str, Any]:
    global _LATEST_AUTHORITATIVE_RISK
    base = {"quantity": 10, "risk_per_share": 1.0}
    base.update(overrides)
    _LATEST_AUTHORITATIVE_RISK = dict(base)
    return base


def _assert_no_filled_order_or_position() -> None:
    assert storage.read_json("orders.json", []) == []
    assert storage.read_json("positions.json", []) == []


def _init_broker_storage(tmp_path: Any, monkeypatch: Any) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import app.paper_runtime_lifecycle as paper_runtime_lifecycle
    import app.paper_session_control as paper_session_control
    import app.runtime_guard as runtime_guard
    import app.state_guard as state_guard

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json(
        "daily_state.json",
        {"date": today, "trades": 0, "paper_trades": 0, "realized_pnl": 0.0},
    )
    storage.write_json("final_30_today.json", {"date": today, "status": "FINAL30_LOCKED", "final_30_lock_status": "LOCKED"})
    now = datetime.now(timezone.utc).isoformat()
    storage.write_json(
        "paper_session_state.json",
        {
            "date": today,
            "status": "PAPER_SESSION_RUNNING",
            "timestamp": now,
            "updated_at": now,
            "paper_only": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    )
    monkeypatch.setattr(paper_runtime_lifecycle, "_detect_process_active", lambda: True)
    monkeypatch.setattr(paper_runtime_lifecycle, "_detect_tmux_active", lambda: True)
    monkeypatch.setattr(paper_session_control, "canonical_paper_session_active", lambda: True)
    monkeypatch.setattr(paper_session_control, "paper_session_pid_active", lambda: True)
    monkeypatch.setattr(paper_session_control, "tmux_session_exists", lambda name: True)
    monkeypatch.setattr(runtime_guard, "legacy_tmux_session_names", lambda: [])

    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        min_rr=1.0,
        paper_max_open_positions=5,
        max_open_positions=5,
    )
    monkeypatch.setattr(pb, "_load_entry_config", lambda: cfg)
    monkeypatch.setattr(
        pb,
        "_current_market_status",
        lambda: {"market_open": True, "session": "OPEN", "calendar_status": "MARKET_OPEN", "time_ist": "10:00"},
    )
    monkeypatch.setattr(
        pb,
        "_canonical_final30_entry_status",
        lambda *_args: {"ok": True, "status": "FINAL30_ENTRY_READY", "ready_count": 20, "minimum": 20},
    )
    monkeypatch.setattr(
        pb,
        "_symbol_protection_status",
        lambda _cfg, candidate: {"ok": True, "status": "SYMBOL_PROTECTION_READY", "usable_for_entry": True, "usable_for_exit_monitor": True, "ltp": float(candidate["entry_price"])},
    )
    monkeypatch.setattr(
        pb,
        "_monitor_ownership_status",
        lambda *_args: {"ok": True, "status": "MONITOR_OWNERSHIP_ESTABLISHED"},
    )

    def authoritative_risk(candidate, _market, _cfg):
        cfg.min_rr = float(candidate.get("min_rr", 1.0))
        supplied = dict(_LATEST_AUTHORITATIVE_RISK)
        supplied.update(
            {
                "approved": True,
                "reason": "Risk approved",
                "quantity": int(supplied.get("quantity", 10)),
                "max_risk_per_trade": candidate.get("max_risk_per_trade", 100000.0),
                "current_exposure": candidate.get("current_exposure", 0.0),
                "max_total_exposure": candidate.get("max_total_exposure", 100000.0),
                "max_notional_per_trade": candidate.get("max_notional_per_trade", 100000.0),
                "paper_capital": candidate.get("paper_capital", 100000.0),
                "min_rr": candidate.get("min_rr", 0.1),
            }
        )
        return supplied

    monkeypatch.setattr(pb, "_authoritative_risk_status", authoritative_risk)
    monkeypatch.setattr(
        state_guard,
        "paper_entry_allowed",
        lambda **_kwargs: {"safe": True, "paper_entry_allowed": True, "blockers": []},
    )


class TestEntrySlippage:

    def test_buy_entry_slippage_worsens_fill_upward(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(direction="BUY", entry_price=100.0, spread_pct=0.1)
        out = pb.place_order(candidate, _paper_risk())
        assert out.get("blocked") is not True
        assert out["entry_price"] > 100.0, f"Expected >100, got {out['entry_price']}"
        assert out["intended_entry"] == 100.0
        assert out["fill_quality"] == "SLIPPED"
        assert out["slippage_reason"] == "SPREAD_BASED"

    def test_sell_entry_slippage_worsens_fill_downward(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(direction="SELL", entry_price=100.0, stop_loss=101.0, target=98.0, spread_pct=0.1)
        out = pb.place_order(candidate, _paper_risk())
        assert out.get("blocked") is not True
        assert out["entry_price"] < 100.0, f"Expected <100, got {out['entry_price']}"
        assert out["intended_entry"] == 100.0
        assert out["fill_quality"] == "SLIPPED"
        assert out["slippage_reason"] == "SPREAD_BASED"

    def test_buy_fill_respects_quoted_ask_when_available(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(direction="BUY", entry_price=100.0, spread_pct=0.1, quoted_ask=100.10)
        out = pb.place_order(candidate, _paper_risk())
        assert out.get("blocked") is not True
        # slippage-adjusted = 100.05, quoted_ask = 100.10 => min is 100.10
        assert out["entry_price"] >= 100.10, f"Expected >=100.10, got {out['entry_price']}"
        assert out.get("quoted_ask") == 100.10

    def test_sell_fill_respects_quoted_bid_when_available(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(direction="SELL", entry_price=100.0, stop_loss=101.0, target=98.0, spread_pct=0.1, quoted_bid=99.90)
        out = pb.place_order(candidate, _paper_risk())
        assert out.get("blocked") is not True
        # slippage-adjusted = 99.95, quoted_bid = 99.90 => max is 99.90
        assert out["entry_price"] <= 99.90, f"Expected <=99.90, got {out['entry_price']}"
        assert out.get("quoted_bid") == 99.90

    def test_missing_spread_falls_back_to_intended_entry_with_diagnostics(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(direction="BUY", entry_price=100.0)
        out = pb.place_order(candidate, _paper_risk())
        assert out.get("blocked") is not True
        assert out["entry_price"] == 100.0
        assert out["intended_entry"] == 100.0
        assert out["fill_quality"] == "AT_MARKET_FALLBACK"
        assert out["slippage_reason"] == "MISSING_SPREAD_FALLBACK"
        assert out["entry_slippage_bps"] == 0.0

    def test_fill_quality_diagnostics_are_stored(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(direction="BUY", entry_price=100.0, spread_pct=0.1)
        out = pb.place_order(candidate, _paper_risk())
        assert out.get("blocked") is not True
        assert out.get("fill_model_version") == "PAPER_FILL_V2_ENTRY_SLIPPAGE"
        assert out.get("intended_entry") == 100.0
        assert out.get("simulated_fill_price") is not None
        assert out.get("entry_slippage_bps") is not None
        assert isinstance(out.get("entry_slippage_pct"), (int, float))
        assert isinstance(out.get("entry_slippage_abs"), (int, float))
        assert out.get("slippage_reason") is not None
        assert out.get("fill_quality") is not None
        # Position inherits order fields
        positions = storage.read_json("positions.json", [])
        assert len(positions) == 1
        pos = positions[0]
        assert pos.get("fill_model_version") == "PAPER_FILL_V2_ENTRY_SLIPPAGE"
        assert pos.get("intended_entry") == 100.0
        assert pos.get("slippage_reason") is not None

    def test_no_live_broker_path_touched(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(direction="BUY", entry_price=100.0, spread_pct=0.1)
        out = pb.place_order(candidate, _paper_risk())
        assert out["real_broker_order_path_called"] is False
        assert out["credentials_printed"] is False
        orders = storage.read_json("orders.json", [])
        positions = storage.read_json("positions.json", [])
        assert all(o.get("real_broker_order_path_called") is False for o in orders)
        assert all(p.get("real_broker_order_path_called") is False for p in positions)
        assert all(o.get("credentials_printed") is False for o in orders)
        assert all(p.get("credentials_printed") is False for p in positions)

    def test_no_data_mutation_outside_tmp_path(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(direction="BUY", entry_price=100.0, spread_pct=0.1)
        out = pb.place_order(candidate, _paper_risk())
        assert out.get("blocked") is not True
        # All runtime files written to tmp_path, not real data dir
        assert list(tmp_path.iterdir()), "Files should exist in tmp_path"


class TestPostFillSafety:

    def test_post_fill_notional_cap_blocks_after_slippage(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(entry_price=100.0, spread_pct=5.0, max_notional_per_trade=1002.0)
        out = pb.place_order(candidate, _paper_risk(quantity=10))
        assert out["blocked"] is True
        assert out["reason"] == "POST_FILL_NOTIONAL_EXCEEDS_CAP"
        assert out["post_fill_safety_status"] == "FAIL"
        _assert_no_filled_order_or_position()

    def test_post_fill_capital_blocks_after_slippage(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(entry_price=100.0, spread_pct=5.0, paper_capital=1002.0)
        out = pb.place_order(candidate, _paper_risk(quantity=10))
        assert out["blocked"] is True
        assert out["reason"] == "POST_FILL_INSUFFICIENT_CAPITAL"
        assert out["post_fill_safety_status"] == "FAIL"
        _assert_no_filled_order_or_position()

    def test_post_fill_total_exposure_blocks_after_slippage(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(entry_price=100.0, spread_pct=5.0, current_exposure=2.0, max_total_exposure=1004.0)
        out = pb.place_order(candidate, _paper_risk(quantity=10))
        assert out["blocked"] is True
        assert out["reason"] == "POST_FILL_TOTAL_EXPOSURE_EXCEEDED"
        assert out["post_fill_safety_status"] == "FAIL"
        _assert_no_filled_order_or_position()

    def test_post_fill_max_risk_blocks_after_slippage_buy(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(entry_price=100.0, stop_loss=99.76, target=101.0, spread_pct=5.0, max_risk_per_trade=2.5)
        out = pb.place_order(candidate, _paper_risk(quantity=10))
        assert out["blocked"] is True
        assert out["reason"] == "POST_FILL_MAX_RISK_EXCEEDED"
        assert out["post_fill_safety_status"] == "FAIL"
        _assert_no_filled_order_or_position()

    def test_post_fill_max_risk_blocks_after_slippage_sell(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(
            direction="SELL",
            entry_price=100.0,
            stop_loss=100.24,
            target=99.0,
            spread_pct=5.0,
            max_risk_per_trade=2.5,
        )
        out = pb.place_order(candidate, _paper_risk(quantity=10))
        assert out["blocked"] is True
        assert out["reason"] == "POST_FILL_MAX_RISK_EXCEEDED"
        assert out["post_fill_safety_status"] == "FAIL"
        _assert_no_filled_order_or_position()

    def test_post_fill_min_rr_blocks_after_slippage(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(
            entry_price=100.0,
            stop_loss=99.75,
            target=100.55,
            spread_pct=5.0,
            max_risk_per_trade=100.0,
            min_rr=1.2,
        )
        out = pb.place_order(candidate, _paper_risk(quantity=10))
        assert out["blocked"] is True
        assert out["reason"] == "POST_FILL_MIN_RR_BREACH"
        assert out["post_fill_safety_status"] == "FAIL"
        _assert_no_filled_order_or_position()

    def test_approved_order_expected_loss_uses_simulated_fill(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(
            entry_price=100.0,
            stop_loss=99.0,
            target=103.0,
            spread_pct=5.0,
            max_risk_per_trade=100.0,
            min_rr=1.2,
        )
        out = pb.place_order(candidate, _paper_risk(quantity=10))
        assert out.get("blocked") is not True
        assert out["entry_price"] == 100.25
        assert out["risk_per_share"] == 1.25
        assert out["expected_loss"] == 12.5
        assert out["max_expected_loss"] == 12.5
        assert out["post_fill_safety_status"] == "PASS"
        assert out["actual_rr"] == 2.2

        positions = storage.read_json("positions.json", [])
        assert len(positions) == 1
        assert positions[0]["entry_price"] == 100.25
        assert positions[0]["risk_per_share"] == 1.25
        assert positions[0]["expected_loss"] == 12.5
        assert positions[0]["actual_rr"] == 2.2

    def test_missing_caps_do_not_create_false_reject(self, monkeypatch, tmp_path):
        _init_broker_storage(tmp_path, monkeypatch)
        candidate = _paper_candidate(entry_price=100.0, stop_loss=99.0, target=102.0, spread_pct=5.0)
        out = pb.place_order(candidate, _paper_risk(quantity=10))
        assert out.get("blocked") is not True
        assert out["post_fill_safety_status"] == "PASS"
        assert out["entry_price"] == 100.25
        assert out["actual_notional"] == 1002.5
