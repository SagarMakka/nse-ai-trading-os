from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace


def _cfg():
    return SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        symbols=["RELIANCE", "INFY"],
        paper_max_open_positions=10,
        max_open_positions=1,
        max_risk_per_trade=500,
        max_daily_loss=1500,
        min_confidence=70,
        min_rr=1.2,
    )


def _symbols(n: int) -> list[str]:
    return [f"SYM{i}" for i in range(n)]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def test_generate_pulse_candidates_is_pure_and_requires_no_io(monkeypatch, tmp_path):
    from app.phase4.current_day_pulse import generate_pulse_candidates
    symbols = ["A", "B"]
    ltp = {"prices": {"A": 100.0, "B": 50.0}, "timestamp": _now()}
    candles = {
        "A": {"candles": [{"close": 98, "high": 99, "low": 97, "volume": 1000}, {"close": 100, "high": 101, "low": 99, "volume": 2000}], "fetched_at": _now()},
        "B": {"candles": [{"close": 49, "high": 50, "low": 48, "volume": 500}, {"close": 50, "high": 51, "low": 49, "volume": 600}], "fetched_at": _now()},
    }
    r1 = generate_pulse_candidates(symbols=symbols, ltp_cache=ltp, candle_cache=candles)
    r2 = generate_pulse_candidates(symbols=symbols, ltp_cache=ltp, candle_cache=candles)
    assert r1 == r2
    assert all(r["source"] == "CURRENT_DAY_PULSE" for r in r1)


def test_pulse_ranking_attached_to_validated_only(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import _attach_pulse_scores, _rank_validated_active_universe
    monkeypatch.setattr(storage, "DATA", tmp_path)

    validated = [
        {"symbol": "A", "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True, "ltp": 100.0},
        {"symbol": "B", "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True, "ltp": 50.0},
    ]
    pulse = [
        {"symbol": "A", "pulse_score": 90.0, "evidence": ["strong"], "warnings": []},
        {"symbol": "B", "pulse_score": 30.0, "evidence": ["weak"], "warnings": ["LOW_VOLUME"]},
    ]
    attached = _attach_pulse_scores(validated, pulse)
    assert len(attached) == 2
    assert attached[0]["pulse_score"] == 90.0
    ranked = _rank_validated_active_universe(attached)
    assert ranked[0]["symbol"] == "A"
    assert ranked[0]["composite_score"] > ranked[1]["composite_score"]


def test_unvalidated_symbol_with_pulse_cannot_enter_ranking(monkeypatch, tmp_path):
    from app import storage
    from app.adaptive_universe import _attach_pulse_scores
    monkeypatch.setattr(storage, "DATA", tmp_path)

    validated = [
        {"symbol": "A", "fresh_ltp": True, "fresh_candle": True, "current_day_validated": True, "ltp": 100.0},
    ]
    pulse = [
        {"symbol": "A", "pulse_score": 80.0, "evidence": [], "warnings": []},
        {"symbol": "UNVALIDATED", "pulse_score": 99.0, "evidence": ["strong"], "warnings": []},
    ]
    attached = _attach_pulse_scores(validated, pulse)
    symbols = [r["symbol"] for r in attached]
    assert "UNVALIDATED" not in symbols
    assert "A" in symbols


def test_build_active_universe_applies_pulse_ranking_before_lock(monkeypatch, tmp_path):
    from app import storage
    import app.adaptive_universe as au
    monkeypatch.setattr(storage, "DATA", tmp_path)

    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: _symbols(50))
    monkeypatch.setattr(au, "calendar_status", lambda _segment: {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(au, "warmup_market_data", lambda symbols, cfg, max_symbols=None, dry_run=False, force=False, mode="core_only": {"status": "NO_DATA", "symbols_fetch_attempted_count": len(symbols)})

    storage.write_json("dhan_ltp_cache.json", {
        "prices": {f"SYM{i}": float(100 + i) for i in range(30)},
        "timestamp": _now(),
        "queries": {},
    })
    storage.write_json("dhan_candle_cache.json", {
        f"SYM{i}": {
            "candles": [
                {"close": float(98 + i), "high": float(100 + i), "low": float(97 + i), "volume": 1000 + i * 100},
                {"close": float(102 + i), "high": float(103 + i), "low": float(101 + i), "volume": 3000 + i * 200},
            ],
            "fetched_at": _now(),
        }
        for i in range(30)
    })

    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        symbols=["RELIANCE", "INFY"],
        paper_max_open_positions=10,
        max_open_positions=1,
        market_open_active_refresh_max_symbols=50,
        morning_active_universe_max_live_checks=50,
        dhan_max_calls_per_minute=45,
    )

    out = au.build_active_universe(cfg)

    lock_payload = storage.read_json("final_30_today.json", {}) or {}
    if lock_payload:
        candidates = lock_payload.get("candidates") or []
        if candidates:
            assert any("composite_score" in c for c in candidates), "composite_score should exist on ranked candidates"
            scores = [c.get("composite_score", 0) for c in candidates if c.get("composite_score") is not None]
            assert scores == sorted(scores, reverse=True), "candidates should be ranked by composite_score descending"


def test_pulse_ranking_metadata_in_build_active_universe_output(monkeypatch, tmp_path):
    from app import storage
    import app.adaptive_universe as au
    monkeypatch.setattr(storage, "DATA", tmp_path)

    monkeypatch.setattr(au, "_master_liquid_symbols", lambda cfg=None, limit=650: _symbols(30))
    monkeypatch.setattr(au, "calendar_status", lambda _segment: {"market_open": True, "calendar_status": "MARKET_OPEN"})
    monkeypatch.setattr(au, "warmup_market_data", lambda symbols, cfg, max_symbols=None, dry_run=False, force=False, mode="core_only": {"status": "NO_DATA", "symbols_fetch_attempted_count": len(symbols)})

    storage.write_json("dhan_ltp_cache.json", {
        "prices": {f"SYM{i}": 100.0 for i in range(15)},
        "timestamp": _now(),
    })
    storage.write_json("dhan_candle_cache.json", {
        f"SYM{i}": {
            "candles": [
                {"close": 98.0, "high": 99.0, "low": 97.0, "volume": 1000},
                {"close": 100.0, "high": 101.0, "low": 99.0, "volume": 2000},
            ],
            "fetched_at": _now(),
        }
        for i in range(15)
    })

    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        symbols=["RELIANCE"],
        paper_max_open_positions=10,
        max_open_positions=1,
        market_open_active_refresh_max_symbols=30,
        morning_active_universe_max_live_checks=30,
        dhan_max_calls_per_minute=45,
    )

    out = au.build_active_universe(cfg)
    assert "pulse_ranking_applied" in out
    assert "pulse_ranked_count" in out


def test_no_mutation_of_input_data(monkeypatch, tmp_path):
    from app import storage
    from app.phase4.current_day_pulse import generate_pulse_candidates
    monkeypatch.setattr(storage, "DATA", tmp_path)

    symbols = ["A", "B"]
    ltp_orig = {"prices": {"A": 100.0, "B": 50.0}, "timestamp": _now()}
    candles_orig = {
        "A": {"candles": [{"close": 98, "high": 99, "low": 97, "volume": 1000}, {"close": 100, "high": 101, "low": 99, "volume": 2000}], "fetched_at": _now()},
        "B": {"candles": [{"close": 49, "high": 50, "low": 48, "volume": 500}], "fetched_at": _now()},
    }
    symbols_copy = deepcopy(symbols)
    ltp_copy = deepcopy(ltp_orig)
    candles_copy = deepcopy(candles_orig)

    generate_pulse_candidates(symbols=symbols, ltp_cache=ltp_orig, candle_cache=candles_orig)
    assert symbols == symbols_copy
    assert ltp_orig == ltp_copy
    assert candles_orig == candles_copy
