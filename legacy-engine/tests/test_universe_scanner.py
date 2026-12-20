from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app import storage
import app.universe as universe
import app.universe_scanner as scanner


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "dhan_exchange_segment": "NSE_EQ",
        "dhan_product_type": "INTRADAY",
        "data_provider": "DHAN",
        "nse_scanner_enabled": True,
        "nse_scanner_final_count": 30,
        "nse_scanner_stage1_max_symbols": 300,
        "nse_scanner_stage2_max_symbols": 100,
        "nse_scanner_min_price": 50,
        "nse_scanner_max_price": 5000,
        "nse_scanner_min_turnover": 1000000,
        "nse_scanner_max_spread_bps": 40,
        "nse_scanner_min_candle_count": 3,
        "nse_scanner_min_atr_pct": 0.25,
        "nse_scanner_active_windows": "09:20-11:30,13:30-14:45",
        "nse_scanner_slow_window": "11:30-13:30",
        "nse_scanner_no_new_entry_after": "14:45",
        "symbols": ["RELIANCE"],
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _setup(monkeypatch, tmp_path, count=60):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    master = tmp_path / "dhan_api_scrip_master.csv"
    rows = ["SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME,SEM_TOT_TRADED_QTY"]
    for idx in range(count):
        rows.append(f"NSE,E,{1000 + idx},STOCK{idx:03d}-EQ,EQUITY,{5000000 + idx * 1000}")
    rows.extend(
        [
            "NSE,E,9001,BADBE-BE,EQUITY,9000000",
            "BSE,E,9002,BSEONLY-EQ,EQUITY,9000000",
            "NSE,D,9003,DERIV-EQ,EQUITY,9000000",
        ]
    )
    master.write_text("\n".join(rows) + "\n")
    monkeypatch.setattr(universe, "MASTER_PATH", master)
    monkeypatch.setattr(scanner, "data_status", lambda _cfg: {"provider_status": "CACHE_FALLBACK", "provider_failure_reason": None})
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    prices = {f"STOCK{idx:03d}": 100.0 + idx for idx in range(count)}
    symbols = list(prices)
    quotes = {
        f"STOCK{idx:03d}": {
            "turnover": 2000000 + idx * 10000,
            "spread_pct": 0.1,
            "bid": 100.0 + idx - 0.01,
            "ask": 100.0 + idx + 0.01,
        }
        for idx in range(count)
    }
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": now,
            "prices": prices,
            "quotes": quotes,
            "price_timestamps": {symbol: (now_dt - timedelta(seconds=1)).isoformat() for symbol in symbols},
            "price_received_timestamps": {symbol: now for symbol in symbols},
            "price_timestamp_sources": {symbol: "OFFLINE_FIXTURE_EVENT_TIME" for symbol in symbols},
            "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
        },
    )
    candles = {}
    for idx in range(count):
        base = 100.0 + idx
        candles[f"STOCK{idx:03d}"] = {
            "fetched_at": now,
            "interval": "5minute",
            "candles": [
                {
                    "timestamp": (now_dt - timedelta(minutes=30 - step * 5)).isoformat(),
                    "interval": "5minute",
                    "open": base + step,
                    "high": base + step + 1.2,
                    "low": base + step - 1.2,
                    "close": base + step,
                    "volume": 50000 + step * 1000,
                }
                for step in range(5)
            ],
        }
    storage.write_json("dhan_candle_cache.json", candles)


def test_scanner_config_defaults():
    cfg = _cfg()
    assert cfg.nse_scanner_enabled is True
    assert cfg.nse_scanner_final_count == 30
    assert cfg.nse_scanner_stage1_max_symbols == 300
    assert cfg.nse_scanner_stage2_max_symbols == 100
    assert cfg.nse_scanner_min_price == 50
    assert cfg.nse_scanner_max_price == 5000
    assert cfg.nse_scanner_min_turnover == 1000000


def test_full_universe_input_caps_final_candidates_to_20_30(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=80)
    out = scanner.scan_universe(_cfg(nse_scanner_final_count=30))
    assert out["universe_count"] == 80
    assert out["scanned_count"] == 80
    assert out["fresh_ltp_count"] == 80
    assert out["selected_candidates_count"] == 30
    assert len(out["selected_candidates"]) == 30
    assert storage.read_json("universe_scan_snapshot.json", {})["selected_candidates_count"] == 30
    assert len(storage.read_json("universe_scan_candidates.json", {})["symbols"]) == 30


def test_scanner_consumes_fresh_ltp_cache_symbol_aliases(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=4)
    ltp = storage.read_json("dhan_ltp_cache.json", {})
    ltp["prices"] = {f"STOCK{idx:03d}-EQ": 100.0 + idx for idx in range(4)}
    ltp["quotes"] = {f"STOCK{idx:03d}-EQ": {"spread_pct": None} for idx in range(4)}
    ltp["last_provider_success_at"] = ltp["timestamp"]
    storage.write_json("dhan_ltp_cache.json", ltp)

    out = scanner.scan_universe(_cfg(nse_scanner_final_count=4, nse_scanner_min_turnover=1000000))

    assert out["scanned_count"] == 4
    assert out["missing_ltp_count"] == 0
    assert out["selected_candidates_count"] == 4
    assert out["last_ltp_success_at"] == ltp["timestamp"]
    assert out["data_timestamp"] == ltp["timestamp"]
    assert out["cache_age_seconds"] is not None


def test_scanner_reports_scanned_count_when_ltp_exists_without_turnover(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=8)
    ltp = storage.read_json("dhan_ltp_cache.json", {})
    for quote in ltp["quotes"].values():
        quote["turnover"] = None
        quote["volume"] = None
        quote["spread_pct"] = None
    storage.write_json("dhan_ltp_cache.json", ltp)

    out = scanner.scan_universe(_cfg(nse_scanner_final_count=5, nse_scanner_min_turnover=1000000))

    assert out["scanned_count"] == 8
    assert out["fresh_ltp_count"] == 8
    assert out["rejection_summary"].get("LOW_TURNOVER") is None
    assert out["selected_candidates_count"] == 5


def test_missing_ltp_is_counted_as_not_scanned_by_design(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=6)
    ltp = storage.read_json("dhan_ltp_cache.json", {})
    del ltp["prices"]["STOCK005"]
    storage.write_json("dhan_ltp_cache.json", ltp)

    out = scanner.scan_universe(_cfg(nse_scanner_final_count=5))

    assert out["scanned_count"] == 5
    assert out["missing_ltp_count"] == 0
    assert out["not_scanned_by_design_count"] == 1
    assert out["rejection_summary"]["NOT_SCANNED_BY_DESIGN"] == 1
    assert out["scanner_diagnostics"]["data_unavailable_count"] == 0
    assert out["scanner_diagnostics"]["not_scanned_by_design_count"] == 1
    assert out["broad_universe_diagnostics"]["not_scanned_by_design_count"] == 1
    assert out["broad_universe_diagnostics"]["status"] == "PARTIALLY_SCANNED"


def test_scanner_uses_broad_market_snapshot_after_core_cache_narrows(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=60)
    broad = storage.read_json("dhan_ltp_cache.json", {})
    storage.write_json("market_snapshots.json", [broad])
    storage.write_json(
        "dhan_ltp_cache.json",
        {
            "timestamp": broad["timestamp"],
            "prices": {f"STOCK{idx:03d}": broad["prices"][f"STOCK{idx:03d}"] for idx in range(6)},
            "quotes": {f"STOCK{idx:03d}": broad["quotes"][f"STOCK{idx:03d}"] for idx in range(6)},
            "last_provider_success_at": broad["timestamp"],
        },
    )

    out = scanner.scan_universe(_cfg(nse_scanner_final_count=30))

    assert out["scanned_count"] == 60
    assert out["fresh_ltp_count"] == 60
    assert out["selected_candidates_count"] == 30
    assert out["scanner_diagnostics"]["scan_broad_enough"] is True
    assert out["low_scan_reasons"] == []


def test_stale_illiquid_and_candle_missing_rejections_are_clear(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=6)
    ltp = storage.read_json("dhan_ltp_cache.json", {})
    ltp["prices"]["STOCK001"] = 10
    ltp["quotes"]["STOCK002"]["turnover"] = 1
    ltp["quotes"]["STOCK003"]["spread_pct"] = 1.0
    storage.write_json("dhan_ltp_cache.json", ltp)
    candles = storage.read_json("dhan_candle_cache.json", {})
    candles["STOCK004"]["candles"] = []
    storage.write_json("dhan_candle_cache.json", candles)
    out = scanner.scan_universe(_cfg(nse_scanner_final_count=5))
    reasons = out["rejection_summary"]
    assert out["scanned_count"] == 6
    assert reasons["PRICE_OUT_OF_RANGE"] == 1
    assert reasons["LOW_TURNOVER"] == 1
    assert reasons["SPREAD_TOO_WIDE"] == 1
    assert reasons["CANDLES_MISSING"] == 1


def test_broad_universe_diagnostics_full_coverage(monkeypatch, tmp_path):
    """All 60 symbols have fresh LTP: broad universe is fully scanned."""
    _setup(monkeypatch, tmp_path, count=60)
    out = scanner.scan_universe(_cfg(nse_scanner_final_count=30))
    diag = out["broad_universe_diagnostics"]
    assert diag["master_universe_count"] == 60
    assert diag["fresh_ltp_count"] == 60
    assert diag["not_scanned_by_design_count"] == 0
    assert diag["scanned_fraction"] == 1.0
    assert diag["full_universe_discovery_ran_this_cycle"] is False
    assert diag["status"] == "FULLY_SCANNED"


def test_broad_universe_diagnostics_partial_coverage(monkeypatch, tmp_path):
    """Only 30 of 60 symbols have LTP: unscanned are NOT_SCANNED_BY_DESIGN."""
    _setup(monkeypatch, tmp_path, count=60)
    ltp = storage.read_json("dhan_ltp_cache.json", {})
    ltp["prices"] = {f"STOCK{idx:03d}": float(100 + idx) for idx in range(30)}
    storage.write_json("dhan_ltp_cache.json", ltp)
    out = scanner.scan_universe(_cfg(nse_scanner_final_count=30))
    diag = out["broad_universe_diagnostics"]
    assert diag["master_universe_count"] == 60
    assert diag["fresh_ltp_count"] == 30
    assert diag["not_scanned_by_design_count"] == 30
    assert diag["scanned_fraction"] == 0.5
    assert diag["status"] == "NOT_SCANNED_BY_DESIGN"


def test_not_scanned_by_design_appears_in_low_scan_reasons_informational(monkeypatch, tmp_path):
    """50+ fresh LTP >= target 50: low_scan_reasons is empty even with not-scanned symbols."""
    _setup(monkeypatch, tmp_path, count=100)
    ltp = storage.read_json("dhan_ltp_cache.json", {})
    ltp["prices"] = {f"STOCK{idx:03d}": float(100 + idx) for idx in range(60)}
    storage.write_json("dhan_ltp_cache.json", ltp)
    out = scanner.scan_universe(_cfg(nse_scanner_final_count=30))
    assert out["scanned_count"] >= 50
    assert out["low_scan_reasons"] == []


def test_not_scanned_by_design_in_low_scan_reasons_when_below_target(monkeypatch, tmp_path):
    """30 fresh LTP < target 50: low_scan_reasons mentions NOT_SCANNED_BY_DESIGN informatively."""
    _setup(monkeypatch, tmp_path, count=60)
    ltp = storage.read_json("dhan_ltp_cache.json", {})
    ltp["prices"] = {f"STOCK{idx:03d}": float(100 + idx) for idx in range(30)}
    storage.write_json("dhan_ltp_cache.json", ltp)
    out = scanner.scan_universe(_cfg(nse_scanner_final_count=30))
    assert out["scanned_count"] < 50  # target = max(50, 30) = 50
    assert any("not scanned by design" in r for r in out.get("low_scan_reasons", []))
    assert all("MISSING_LTP" not in r for r in out.get("low_scan_reasons", []))


def test_scanner_diagnostics_has_not_scanned_by_design_count(monkeypatch, tmp_path):
    """scanner_diagnostics includes not_scanned_by_design_count field."""
    _setup(monkeypatch, tmp_path, count=10)
    out = scanner.scan_universe(_cfg(nse_scanner_final_count=5))
    assert "not_scanned_by_design_count" in out["scanner_diagnostics"]
    assert out["scanner_diagnostics"]["full_universe_discovery_ran_this_cycle"] is False


def test_provider_failure_does_not_crash_scanner(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=5)
    monkeypatch.setattr(scanner, "data_status", lambda _cfg: (_ for _ in ()).throw(RuntimeError("DHAN_CANDLE_PROVIDER_ERROR")))
    out = scanner.scan_universe(_cfg(nse_scanner_final_count=3))
    assert out["provider_status"] == "PROVIDER_ERROR"
    assert out["selected_candidates_count"] == 3


def test_scanner_keeps_live_safety_flags_and_does_not_use_broker(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=5)
    import app.dhan_broker as broker

    monkeypatch.setattr(broker, "place_order", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("live broker path called")))
    cfg = _cfg()
    out = scanner.scan_universe(cfg)
    assert cfg.trading_mode == "PAPER"
    assert cfg.allow_live_trading is False
    assert cfg.dhan_live_order_enabled is False
    assert out["selected_candidates_count"] > 0


def test_strategy_intelligence_uses_scanner_candidate_pool(monkeypatch, tmp_path):
    _setup(monkeypatch, tmp_path, count=40)
    import app.strategy_intelligence as si

    cfg = _cfg(nse_scanner_final_count=20)
    monkeypatch.setattr(si, "load_config", lambda: cfg)
    monkeypatch.setattr(si, "market_status", lambda: {"market_open": True, "session": "OPEN"})
    monkeypatch.setattr(si, "risk_report", lambda: {"risk_status": "PASS"})
    out = si.evaluate({"refresh_market_data": False})
    assert out["selection_report"]["universe_source"] in {"NSE_SCANNER", "FALLBACK_BATCH_SCAN", "FULL_UNIVERSE_DISCOVERY", "PARTIAL_DISCOVERY"}
    assert out["selection_report"]["universe_size"] == 20
    assert set(out["universe"]["symbols"]) == set(storage.read_json("universe_scan_candidates.json", {})["symbols"])
