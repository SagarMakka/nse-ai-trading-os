from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app import storage


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "dhan_exchange_segment": "NSE_EQ",
        "dhan_product_type": "INTRADAY",
        "nse_scanner_enabled": True,
        "nse_scanner_final_count": 30,
        "min_trade_ready_final30": 20,
        "min_trade_ready_candle_count": 5,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _symbols(count: int) -> list[str]:
    return [f"SYM{i}" for i in range(count)]


def _completed_candles(now: datetime, count: int = 5) -> list[dict[str, object]]:
    latest_completed = now - timedelta(minutes=1)
    return [
        {
            "timestamp": (latest_completed - timedelta(minutes=offset)).isoformat(),
            "interval": "1minute",
            "open": 100,
            "high": 101,
            "low": 99,
            "close": 100 + offset,
            "volume": 1000,
        }
        for offset in range(count)
    ]


def _event_ltp_payload(
    symbols: list[str],
    prices: dict[str, float],
    *,
    event_time: datetime,
    received_time: datetime | None = None,
    source: str = "DHAN_QUOTE",
) -> dict:
    received = received_time or event_time
    return {
        "timestamp": received.isoformat(),
        "source": source,
        "prices": prices,
        "price_timestamps": {symbol: event_time.isoformat() for symbol in symbols},
        "price_received_timestamps": {symbol: received.isoformat() for symbol in symbols},
        "price_timestamp_sources": {symbol: "DHAN_LAST_TRADE_TIME" for symbol in symbols},
        "price_timestamp_ambiguous": {symbol: False for symbol in symbols},
    }


def _today_ist() -> str:
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()


def _write_final30_lock(symbols: list[str]) -> None:
    payload = {
        "date": _today_ist(),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "locked_at": datetime.now(timezone.utc).isoformat(),
        "source": "ADAPTIVE_UNIVERSE",
        "final_30_source": "ADAPTIVE_UNIVERSE",
        "status": "FINAL30_LOCKED",
        "progressive_lock_status": "FINAL30_LOCKED",
        "final_30_lock_status": "LOCKED",
        "final_30_count": len(symbols),
        "symbol_count": len(symbols),
        "target_count": 30,
        "target_final_count": 30,
        "symbols": symbols,
        "final_30_symbols": symbols,
        "candidates": [{"symbol": symbol, "rank": idx + 1} for idx, symbol in enumerate(symbols)],
        "freshness_summary": {"current_day_fresh_validation": True, "fresh_ltp_count": len(symbols), "fresh_candle_count": len(symbols), "cache_only": False},
        "validation_summary": {"current_day_fresh_validation": True, "validated_symbol_count": len(symbols), "cache_fallback_tradable": False},
        "current_day_fresh_validation": True,
        "runtime_scan_symbols_count": len(symbols),
        "replacement_policy": {
            "mutation_after_lock_enabled": True,
            "final30_intraday_replacement_enabled": True,
            "max_replacements_per_day": 5,
            "replacements_used_today": 0,
            "min_minutes_between_replacements": 0,
            "last_replacement_at": None,
            "dry_run_only": False,
        },
        "paper_only_safety": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    }
    storage.write_json("final_30_today.json", payload)
    storage.write_json(f"final_30_locked_{payload['date']}.json", payload)


def _write_ltp_and_candles(tmp_path, symbols: list[str], ready_count: int):
    now = datetime.now(timezone.utc)
    latest_completed = now - timedelta(minutes=1)
    storage.write_json(
        "dhan_ltp_cache.json",
        _event_ltp_payload(
            symbols,
            {symbol: 100 + idx for idx, symbol in enumerate(symbols)},
            event_time=now,
        ),
    )
    candles = {}
    for idx, symbol in enumerate(symbols):
        if idx >= ready_count:
            candles[symbol] = {"fetched_at": now.isoformat(), "candles": []}
            continue
        candles[symbol] = {
            "fetched_at": now.isoformat(),
            "interval": "1minute",
            "candles": [
                {
                    "timestamp": (latest_completed - timedelta(minutes=offset)).isoformat(),
                    "interval": "1minute",
                    "open": 100,
                    "high": 101,
                    "low": 99,
                    "close": 100 + offset,
                    "volume": 1000,
                }
                for offset in range(5)
            ],
        }
    storage.write_json("dhan_candle_cache.json", candles)


def _patch_security_ids(monkeypatch, symbols: list[str]):
    import app.trade_data_readiness as tdr

    monkeypatch.setattr(
        tdr,
        "find_security_ids",
        lambda requested: {
            "mapping": {symbol: str(1000 + idx) for idx, symbol in enumerate(requested)},
            "missing": [],
            "debug": {},
        },
    )


def test_final30_lock_alone_is_not_trade_data_ready(monkeypatch, tmp_path):
    from app.trade_data_readiness import FINAL30_TRADE_DATA_INSUFFICIENT, FINAL30_DATA_PARTIAL, final30_trade_data_status

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=19)

    out = final30_trade_data_status(symbols, _cfg())

    assert out["final30_trade_data_status"] == FINAL30_DATA_PARTIAL
    assert out["exact_blocker"] == FINAL30_TRADE_DATA_INSUFFICIENT
    assert out["trade_data_ready_count"] == 19
    assert out["missing_candle_count"] == 11


def test_missing_candle_symbol_cannot_enter_strategy_universe(monkeypatch, tmp_path):
    import app.universe_discovery as discovery
    from app.universe_scanner import scanner_universe_for_strategy

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(29) + ["RUBYMILLS"]
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=29)
    monkeypatch.setattr(
        discovery,
        "runtime_candidates",
        lambda cfg, allow_fallback_scan=True: {
            "source": "ADAPTIVE_UNIVERSE",
            "candidates": [{"symbol": symbol, "ltp": 100 + idx, "timestamp": datetime.now(timezone.utc).isoformat()} for idx, symbol in enumerate(symbols)],
            "payload": {"symbols": symbols},
            "final_30_lock_status": "LOCKED",
            "block_new_orders": False,
        },
    )

    out = scanner_universe_for_strategy(_cfg())

    assert out["block_new_orders"] is False
    assert "RUBYMILLS" not in out["symbols"]
    assert out["trade_data_ready_count"] == 29
    assert any(row["symbol"] == "RUBYMILLS" for row in out["data_quality_rejections"])
    assert out["full_universe_discovery_ran_this_cycle"] is False


def test_no_data_ready_candidates_blocks_without_full_scan(monkeypatch, tmp_path):
    import app.universe_discovery as discovery
    from app.trade_data_readiness import NO_DATA_READY_CANDIDATES
    from app.universe_scanner import scanner_universe_for_strategy

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=0)
    monkeypatch.setattr(
        discovery,
        "runtime_candidates",
        lambda cfg, allow_fallback_scan=True: {
            "source": "ADAPTIVE_UNIVERSE",
            "candidates": [{"symbol": symbol, "ltp": 100 + idx, "timestamp": datetime.now(timezone.utc).isoformat()} for idx, symbol in enumerate(symbols)],
            "payload": {"symbols": symbols},
            "final_30_lock_status": "LOCKED",
            "block_new_orders": False,
        },
    )

    out = scanner_universe_for_strategy(_cfg())

    assert out["block_new_orders"] is True
    assert out["exact_blocker"] == NO_DATA_READY_CANDIDATES
    assert out["symbols"] == []
    assert out["full_universe_discovery_ran_this_cycle"] is False


def test_previous_day_candles_do_not_mark_intraday_trade_ready(monkeypatch, tmp_path):
    import app.trade_data_readiness as tdr
    from app.trade_data_readiness import STALE_CANDLE_CACHE, symbol_trade_data_readiness

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(tdr, "_complete_five_minute_candles_now", lambda: 20)
    symbol = "RELIANCE"
    _patch_security_ids(monkeypatch, [symbol])
    now = datetime.now(timezone.utc)
    previous_day = now - timedelta(days=1)
    storage.write_json(
        "dhan_ltp_cache.json",
        _event_ltp_payload([symbol], {symbol: 2500}, event_time=now),
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            symbol: {
                "fetched_at": now.isoformat(),
                "candles": [
                    {"timestamp": previous_day.isoformat(), "open": 1, "high": 2, "low": 1, "close": 2}
                    for _ in range(5)
                ],
            }
        },
    )

    out = symbol_trade_data_readiness(symbol, _cfg())

    assert out["trade_data_ready"] is False
    assert out["reason"] in {"SYMBOL_ILLIQUID_NO_CANDLES", "SYMBOL_HYDRATION_RETRY_PENDING", STALE_CANDLE_CACHE}


def test_per_symbol_ltp_timestamp_marks_trade_data_ready(monkeypatch, tmp_path):
    from app.trade_data_readiness import FINAL30_TRADE_DATA_READY, final30_trade_data_status

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=30)
    now = datetime.now(timezone.utc)
    old = now - timedelta(minutes=20)
    payload = _event_ltp_payload(
        symbols,
        {symbol: 100 + idx for idx, symbol in enumerate(symbols)},
        event_time=now - timedelta(seconds=1),
        received_time=now,
    )
    # Prove the explicit per-symbol receive/event maps, rather than an old
    # envelope fetch time, authorize readiness.
    payload["timestamp"] = old.isoformat()
    storage.write_json("dhan_ltp_cache.json", payload)

    out = final30_trade_data_status(symbols, _cfg())

    assert out["final30_trade_data_status"] == FINAL30_TRADE_DATA_READY
    assert out["trade_data_ready_count"] == 30


def test_strategy_returns_exact_trade_data_blocker(monkeypatch, tmp_path):
    import app.strategy_intelligence as strategy
    from app.trade_data_readiness import FINAL30_TRADE_DATA_INSUFFICIENT

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(strategy, "load_config", lambda: _cfg())
    monkeypatch.setattr(strategy, "market_status", lambda: {"market_open": True})
    monkeypatch.setattr(strategy, "provider_snapshot", lambda: {"provider_readiness_state": "CORE_DATA_READY"})
    monkeypatch.setattr(strategy, "_check_cache_fallback", lambda provider: None)
    monkeypatch.setattr(strategy, "strategy_registry", lambda: {"strategies": [{"strategy_id": "test", "enabled": True, "lifecycle": "PAPER_TRADABLE"}]})
    monkeypatch.setattr(strategy, "scanner_enabled", lambda cfg: True)
    monkeypatch.setattr(
        strategy,
        "scanner_universe_for_strategy",
        lambda cfg: {
            "block_new_orders": True,
            "exact_blocker": FINAL30_TRADE_DATA_INSUFFICIENT,
            "source": "ADAPTIVE_UNIVERSE",
            "final30_trade_data": {"trade_data_ready_count": 19, "min_trade_ready_final30": 20},
        },
    )

    out = strategy.evaluate()

    assert out["final_strategy_decision"] == "NO_TRADE"
    assert out["no_trade_reason"] == FINAL30_TRADE_DATA_INSUFFICIENT
    assert out["best_rejected_candidate"] is None


def test_final30_missing_candles_triggers_bounded_hydration(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan
    from app.final30_hydration import hydrate_or_replace_final30

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _write_final30_lock(symbols)
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=29)
    calls = []

    def fake_warmup(requested, cfg, **kwargs):
        calls.append(list(requested))
        now = datetime.now(timezone.utc)
        candles = storage.read_json("dhan_candle_cache.json", {})
        candles["SYM29"] = {
            "fetched_at": now.isoformat(),
            "interval": "1minute",
            "candles": _completed_candles(now),
        }
        storage.write_json("dhan_candle_cache.json", candles)
        return {"status": "CORE_DATA_READY", "symbols_requested_original_count": len(requested)}

    monkeypatch.setattr(dhan, "warmup_market_data", fake_warmup)

    out = hydrate_or_replace_final30(_cfg(), no_heal=False)

    assert calls == [["SYM29"]]
    assert out["full_scan_used"] is False
    assert out["after"]["trade_data_ready_count"] == 30


def test_final30_stale_ltp_triggers_bounded_refresh(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan
    from app.final30_hydration import hydrate_or_replace_final30

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _write_final30_lock(symbols)
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=30)
    old = datetime.now(timezone.utc) - timedelta(minutes=20)
    storage.write_json(
        "dhan_ltp_cache.json",
        {"timestamp": old.isoformat(), "prices": {symbol: 100 + idx for idx, symbol in enumerate(symbols)}},
    )
    candles_before = storage.read_json("dhan_candle_cache.json", {})
    calls = []

    def fake_ltp(requested, cfg, force_refresh=False):
        calls.append(list(requested))
        now = datetime.now(timezone.utc)
        storage.write_json(
            "dhan_ltp_cache.json",
            _event_ltp_payload(
                symbols,
                {symbol: 100 + idx for idx, symbol in enumerate(symbols)},
                event_time=now,
            ),
        )
        return {"provider_status": "OK", "returned_symbols_count": len(requested), "cache_age_seconds": 0}

    monkeypatch.setattr(dhan, "get_dhan_ltp_snapshot", fake_ltp)

    out = hydrate_or_replace_final30(_cfg(), no_heal=False)

    assert calls == [symbols]
    assert out["action"] == "FINAL30_BOUNDED_LTP_REFRESH"
    assert out["refresh_attempted_count"] == 30
    assert out["refresh_success_count"] == 30
    assert out["full_scan_used"] is False
    assert out["after"]["trade_data_ready_count"] == 30
    assert storage.read_json("dhan_candle_cache.json", {}) == candles_before


def test_post_hydration_stale_ltp_gets_quote_only_refresh(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan
    from app.final30_hydration import hydrate_or_replace_final30

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _write_final30_lock(symbols)
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=29)
    calls = {"warmup": [], "ltp": []}

    def fake_warmup(requested, cfg, **kwargs):
        calls["warmup"].append(list(requested))
        now = datetime.now(timezone.utc)
        candles = storage.read_json("dhan_candle_cache.json", {})
        candles["SYM29"] = {
            "fetched_at": now.isoformat(),
            "interval": "1minute",
            "candles": _completed_candles(now),
        }
        storage.write_json("dhan_candle_cache.json", candles)
        old = now - timedelta(minutes=20)
        storage.write_json(
            "dhan_ltp_cache.json",
            {"timestamp": old.isoformat(), "prices": {symbol: 100 + idx for idx, symbol in enumerate(symbols)}},
        )
        return {"status": "CORE_DATA_READY", "symbols_requested_original_count": len(requested)}

    def fake_ltp(requested, cfg, force_refresh=False):
        calls["ltp"].append((list(requested), force_refresh))
        now = datetime.now(timezone.utc)
        storage.write_json(
            "dhan_ltp_cache.json",
            _event_ltp_payload(
                symbols,
                {symbol: 100 + idx for idx, symbol in enumerate(symbols)},
                event_time=now,
            ),
        )
        return {"provider_status": "LIVE_DHAN", "returned_symbols_count": len(requested), "cache_age_seconds": 0}

    monkeypatch.setattr(dhan, "warmup_market_data", fake_warmup)
    monkeypatch.setattr(dhan, "get_dhan_ltp_snapshot", fake_ltp)

    out = hydrate_or_replace_final30(_cfg(), no_heal=False)

    assert calls["warmup"] == [["SYM29"]]
    assert calls["ltp"] == [(symbols, True)]
    assert out["post_hydration_ltp_refresh"]["status"] == "LIVE_DHAN"
    assert out["after"]["trade_data_ready_count"] == 30


def test_final30_hydration_respects_provider_budget_block(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan
    from app.final30_hydration import hydrate_or_replace_final30

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _write_final30_lock(symbols)
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=30)
    old = datetime.now(timezone.utc) - timedelta(minutes=20)
    storage.write_json(
        "dhan_ltp_cache.json",
        {"timestamp": old.isoformat(), "prices": {symbol: 100 + idx for idx, symbol in enumerate(symbols)}},
    )
    monkeypatch.setattr(
        dhan,
        "get_dhan_ltp_snapshot",
        lambda requested, cfg, force_refresh=False: {
            "provider_status": "PROVIDER_COOLDOWN_ACTIVE",
            "provider_failure_reason": "PROVIDER_COOLDOWN_ACTIVE",
            "returned_symbols_count": 0,
        },
    )

    out = hydrate_or_replace_final30(_cfg(), no_heal=False)

    assert out["status"] == "DHAN_LTP_REFRESH_BLOCKED"
    assert out["action"] == "FINAL30_BOUNDED_LTP_REFRESH"
    assert out["next_data_action"] == "TRUE_EXTERNAL_DHAN_LTP_BLOCKER"
    assert out["full_scan_used"] is False


def test_final30_ltp_endpoint_failure_reports_true_external_ltp_blocker(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan
    from app.final30_hydration import hydrate_or_replace_final30

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _write_final30_lock(symbols)
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=30)
    old = datetime.now(timezone.utc) - timedelta(minutes=20)
    storage.write_json(
        "dhan_ltp_cache.json",
        {"timestamp": old.isoformat(), "prices": {symbol: 100 + idx for idx, symbol in enumerate(symbols)}},
    )
    monkeypatch.setattr(
        dhan,
        "get_dhan_ltp_snapshot",
        lambda requested, cfg, force_refresh=False: (_ for _ in ()).throw(RuntimeError("ltp endpoint unavailable")),
    )

    out = hydrate_or_replace_final30(_cfg(), no_heal=False)

    assert out["status"] == "DHAN_LTP_REFRESH_BLOCKED"
    assert out["action"] == "FINAL30_BOUNDED_LTP_REFRESH"
    assert out["next_data_action"] == "TRUE_EXTERNAL_DHAN_LTP_BLOCKER"
    assert out["full_scan_used"] is False


def test_hydration_status_marks_missing_candle_pending(monkeypatch, tmp_path):
    from app.final30_hydration import final30_trade_data_preflight

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _write_final30_lock(symbols)
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=29)

    out = final30_trade_data_preflight(symbols, _cfg())

    assert out["hydration_pending_count"] == 1
    assert out["hydration_pending_symbols"] == ["SYM29"]
    assert out["next_data_action"] == "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"


def test_repeated_hydration_failure_marks_replacement_required(monkeypatch, tmp_path):
    from app.final30_hydration import REPLACEMENT_REQUIRED, final30_trade_data_preflight

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _write_final30_lock(symbols)
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=29)
    storage.write_json("final30_hydration_state.json", {"date": _today_ist(), "symbols": {"SYM29": {"hydration_attempts": 2}}, "replacements": []})

    out = final30_trade_data_preflight(symbols, _cfg(final30_hydration_max_retries=2))

    assert out["replacement_required_count"] == 1
    assert out["replacement_required_symbols"] == ["SYM29"]
    assert out["bad_symbols"][-1]["hydration_status"] == REPLACEMENT_REQUIRED


def test_post_lock_hydration_recommends_but_does_not_replace(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan
    from app.final30_hydration import hydrate_or_replace_final30

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    replacement = "GOODNEW"
    bad_candidate = "BADCAND"
    _write_final30_lock(symbols)
    _patch_security_ids(monkeypatch, symbols + [replacement, bad_candidate])
    _write_ltp_and_candles(tmp_path, symbols + [replacement, bad_candidate], ready_count=31)
    candles = storage.read_json("dhan_candle_cache.json", {})
    candles["SYM29"] = {"fetched_at": datetime.now(timezone.utc).isoformat(), "candles": []}
    candles[bad_candidate] = {"fetched_at": datetime.now(timezone.utc).isoformat(), "candles": []}
    storage.write_json("dhan_candle_cache.json", candles)
    storage.write_json("active_universe_today.json", {"validated_symbols": [{"symbol": bad_candidate}, {"symbol": replacement}]})
    storage.write_json("final30_hydration_state.json", {"date": _today_ist(), "symbols": {"SYM29": {"hydration_attempts": 2}}, "replacements": []})
    monkeypatch.setattr(dhan, "warmup_market_data", lambda *args, **kwargs: {"status": "NO_DATA"})

    out = hydrate_or_replace_final30(_cfg(final30_hydration_max_retries=2), no_heal=False)
    lock = storage.read_json("final_30_today.json", {})

    assert out["replacements"] == []
    assert "replacement_candidates_recommended" in out
    assert lock["final_30_symbols"] == symbols
    assert replacement not in lock["final_30_symbols"]
    assert "SYM29" in lock["final_30_symbols"]
    assert out["full_scan_used"] is False


def test_force_candle_hydration_respects_provider_cooldown(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan

    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(dhan, "should_skip_provider", lambda cal: False)
    monkeypatch.setattr(dhan, "_classify_auth_config", lambda cfg: (None, None))
    monkeypatch.setattr(
        dhan,
        "_cooldown_status_for_cfg",
        lambda cfg=None: {
            "cooldown_active": True,
            "cooldown_until": datetime.now(timezone.utc).isoformat(),
            "cooldown_remaining_seconds": 60,
        },
    )

    out = dhan.get_dhan_intraday_candles(
        ["SYM1"],
        _cfg(),
        force_refresh=True,
        dry_run=False,
    )

    assert out["provider_status"] == "PROVIDER_COOLDOWN_ACTIVE"
    assert out["provider_failure_reason"] == "PROVIDER_COOLDOWN_ACTIVE"


def test_replacement_validation_reuses_precomputed_security_maps(monkeypatch):
    import app.final30_hydration as hydration

    candidate_rows = [{"symbol": "GOOD", "replacement_source": "TEST"}]
    ltp_lookup = {"GOOD": {"ltp": 101.0, "timestamp": datetime.now(timezone.utc)}}
    security_map = {"GOOD": "12345"}
    calls: list[dict] = []

    def fake_readiness(symbol, cfg, *, ltp_lookup=None, security_map=None):
        calls.append({"symbol": symbol, "ltp_lookup": ltp_lookup, "security_map": security_map})
        return {
            "trade_data_ready": True,
            "fresh_ltp": True,
            "fresh_candle": True,
            "security_id_present": True,
        }

    monkeypatch.setattr(hydration, "symbol_trade_data_readiness", fake_readiness)

    out = hydration._validated_replacement(
        "BAD",
        ["BAD"],
        set(),
        _cfg(),
        candidate_rows=candidate_rows,
        ltp_lookup=ltp_lookup,
        security_map=security_map,
    )

    assert out["symbol"] == "GOOD"
    assert calls == [{"symbol": "GOOD", "ltp_lookup": ltp_lookup, "security_map": security_map}]


def test_replacement_never_uses_unvalidated_full_universe_symbol(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan
    from app.final30_hydration import hydrate_or_replace_final30

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _write_final30_lock(symbols)
    _patch_security_ids(monkeypatch, symbols + ["OUTSIDE"])
    _write_ltp_and_candles(tmp_path, symbols + ["OUTSIDE"], ready_count=31)
    candles = storage.read_json("dhan_candle_cache.json", {})
    candles["SYM29"] = {"fetched_at": datetime.now(timezone.utc).isoformat(), "candles": []}
    storage.write_json("dhan_candle_cache.json", candles)
    storage.write_json("final30_hydration_state.json", {"date": _today_ist(), "symbols": {"SYM29": {"hydration_attempts": 2}}, "replacements": []})
    monkeypatch.setattr(dhan, "warmup_market_data", lambda *args, **kwargs: {"status": "NO_DATA"})

    out = hydrate_or_replace_final30(_cfg(final30_hydration_max_retries=2), no_heal=False)

    assert out["replacements"] == []
    assert out["action"] == "HYDRATION_READINESS_ONLY_LOCKED_MEMBERSHIP"
    assert "OUTSIDE" not in storage.read_json("final_30_today.json", {})["final_30_symbols"]


def test_replacement_cap_enforced(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan
    from app.final30_hydration import hydrate_or_replace_final30

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    replacements = ["GOODA", "GOODB"]
    _write_final30_lock(symbols)
    _patch_security_ids(monkeypatch, symbols + replacements)
    _write_ltp_and_candles(tmp_path, symbols + replacements, ready_count=32)
    candles = storage.read_json("dhan_candle_cache.json", {})
    for symbol in ("SYM28", "SYM29"):
        candles[symbol] = {"fetched_at": datetime.now(timezone.utc).isoformat(), "candles": []}
    storage.write_json("dhan_candle_cache.json", candles)
    storage.write_json("active_universe_today.json", {"validated_symbols": [{"symbol": s} for s in replacements]})
    storage.write_json("final30_hydration_state.json", {"date": _today_ist(), "symbols": {"SYM28": {"hydration_attempts": 2}, "SYM29": {"hydration_attempts": 2}}, "replacements": []})
    monkeypatch.setattr(dhan, "warmup_market_data", lambda *args, **kwargs: {"status": "NO_DATA"})

    out = hydrate_or_replace_final30(_cfg(final30_hydration_max_retries=2, final30_replacement_cap_per_day=1), no_heal=False)

    assert out["replacements"] == []
    assert out["replacements_used_today"] == 0
    assert storage.read_json("final_30_today.json", {})["final_30_symbols"] == symbols


def test_no_replacement_exists_blocks_honestly(monkeypatch, tmp_path):
    import app.dhan_market_data as dhan
    from app.final30_hydration import hydrate_or_replace_final30

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _write_final30_lock(symbols)
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=0)
    storage.write_json("final30_hydration_state.json", {"date": _today_ist(), "symbols": {s: {"hydration_attempts": 2} for s in symbols}, "replacements": []})
    monkeypatch.setattr(dhan, "warmup_market_data", lambda *args, **kwargs: {"status": "NO_DATA"})

    out = hydrate_or_replace_final30(_cfg(final30_hydration_max_retries=2), no_heal=False)

    assert out["action"] == "HYDRATION_READINESS_ONLY_LOCKED_MEMBERSHIP"
    assert out["after"]["exact_blocker"] == "NO_DATA_READY_CANDIDATES"
    assert out["next_data_action"] == "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"


def test_twenty_trade_ready_symbols_allows_final30_readiness(monkeypatch, tmp_path):
    from app.trade_data_readiness import FINAL30_TRADE_DATA_READY, final30_trade_data_status

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    _patch_security_ids(monkeypatch, symbols)
    _write_ltp_and_candles(tmp_path, symbols, ready_count=20)

    out = final30_trade_data_status(symbols, _cfg(min_trade_ready_final30=20))

    assert out["final30_trade_data_status"] == FINAL30_TRADE_DATA_READY
    assert out["exact_blocker"] is None


def test_bounded_security_lookup_warns_without_blocking_fresh_trade_data(monkeypatch, tmp_path):
    import app.trade_data_readiness as tdr
    from app.trade_data_readiness import FINAL30_TRADE_DATA_READY, final30_trade_data_status

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    now = datetime.now(timezone.utc).isoformat()
    monkeypatch.setattr(
        tdr,
        "find_security_ids",
        lambda _symbols: (_ for _ in ()).throw(AssertionError("unexpected full lookup")),
    )
    storage.write_json(
        "dhan_ltp_cache.json",
        _event_ltp_payload(
            symbols,
            {symbol: 100 for symbol in symbols},
            event_time=datetime.fromisoformat(now),
        ),
    )
    storage.write_json(
        "dhan_candle_cache.json",
        {
            symbol: {
                "fetched_at": now,
                "interval": "1minute",
                "candles": _completed_candles(datetime.fromisoformat(now)),
            }
            for symbol in symbols
        },
    )

    out = final30_trade_data_status(
        symbols,
        _cfg(min_trade_ready_final30=20),
        allow_security_lookup=False,
        ignore_missing_security_id=True,
    )

    assert out["final30_trade_data_status"] == FINAL30_TRADE_DATA_READY
    assert out["security_id_lookup_mode"] == "BOUNDED_CACHE_ONLY"
    assert len(out["missing_security_id_symbols"]) == 30
    assert out["trade_data_ready_count"] == 30
    assert any("SECURITY_ID_MAPPING_MISSING_BOUNDED_DIAGNOSTIC" in w for w in out["warnings"])


def test_adaptive_lock_writes_canonical_final30_truth(monkeypatch, tmp_path):
    from app.adaptive_universe import create_progressive_lock
    from app.final30_truth import read_final30_truth

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)

    lock = create_progressive_lock(
        [
            {
                "symbol": symbol,
                "fresh_ltp": True,
                "fresh_candle": True,
                "current_day_validated": True,
            }
            for symbol in symbols
        ],
        paper=True,
    )
    truth = read_final30_truth()

    assert lock["final_30_lock_status"] == "LOCKED"
    assert truth["lock_status"] == "LOCKED"
    assert truth["trading_date"] == _today_ist()
    assert truth["count"] == 30
    assert truth["symbols"] == symbols
    assert truth["trade_readiness_status"] == "FINAL30_LOCKED_TRADE_DATA_PARTIAL"


def test_reconciler_repairs_empty_legacy_from_current_adaptive_validation(monkeypatch, tmp_path):
    from app.final30_truth import reconcile_final30_truth

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    storage.write_json(
        "final_30_today.json",
        {
            "date": "2000-01-01",
            "final_30_lock_status": "LOCKED",
            "final_30_count": 0,
            "final_30_symbols": [],
        },
    )
    storage.write_json(
        "active_universe_today.json",
        {
            "date": _today_ist(),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "active_universe_count": 30,
            "validated_symbols": [
                {
                    "symbol": symbol,
                    "fresh_ltp": True,
                    "fresh_candle": True,
                    "current_day_validated": True,
                }
                for symbol in symbols
            ],
            "validation_breakdown": {"lock_status": "FINAL30_LOCKED"},
        },
    )

    truth = reconcile_final30_truth(cfg=_cfg(), repair=True)
    repaired = storage.read_json("final_30_today.json", {})

    assert truth["lock_status"] == "LOCKED"
    assert truth["count"] == 30
    assert truth["symbols"] == symbols
    assert any("legacy_final_30_today_stale" in warning for warning in truth["invariant_warnings"])
    assert repaired["date"] == _today_ist()
    assert repaired["final_30_lock_status"] == "LOCKED"
    assert repaired["final_30_symbols"] == symbols


def test_old_final30_today_cannot_override_current_validation(monkeypatch, tmp_path):
    from app.final30_truth import reconcile_final30_truth

    monkeypatch.setattr(storage, "DATA", tmp_path)
    current_symbols = _symbols(30)
    storage.write_json(
        "final_30_today.json",
        {
            "date": "2000-01-01",
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "final_30_symbols": [f"OLD{i}" for i in range(30)],
        },
    )
    storage.write_json(
        "active_universe_today.json",
        {
            "date": _today_ist(),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "validated_symbols": [
                {
                    "symbol": symbol,
                    "fresh_ltp": True,
                    "fresh_candle": True,
                    "current_day_validated": True,
                }
                for symbol in current_symbols
            ],
            "validation_breakdown": {"lock_status": "FINAL30_LOCKED"},
        },
    )

    truth = reconcile_final30_truth(cfg=_cfg(), repair=True)

    assert truth["lock_status"] == "LOCKED"
    assert truth["symbols"] == current_symbols
    assert "OLD0" not in truth["symbols"]


def test_router_ready_threshold_suppresses_no_data_ready_candidates(monkeypatch, tmp_path):
    from app.trade_data_readiness import FINAL30_TRADE_DATA_READY, final30_trade_data_status

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    now = datetime.now(timezone.utc)
    candles = _completed_candles(now)

    def ready_row(symbol: str, idx: int):
        return SimpleNamespace(
            symbol=symbol,
            quote=SimpleNamespace(ltp=100 + idx, timestamp=now, age_seconds=1, fresh=True, security_id=str(1000 + idx), stale_reason=None),
            candles=SimpleNamespace(candles=candles, latest_timestamp=now, age_seconds=1, fresh=True, stale_reason=None),
            ltp_fresh=True,
            candles_fresh=True,
            provider_disagreement=False,
            selected_ltp_source="cache",
            selected_candle_source="cache",
            blocker=None,
        )

    rows = [ready_row(symbol, idx) for idx, symbol in enumerate(symbols[:29])]
    rows.append(
        SimpleNamespace(
            symbol=symbols[29],
            quote=SimpleNamespace(ltp=129, timestamp=now, age_seconds=1, fresh=True, security_id="1029", stale_reason=None),
            candles=None,
            ltp_fresh=True,
            candles_fresh=False,
            provider_disagreement=False,
            selected_ltp_source="cache",
            selected_candle_source="NONE",
            blocker="CANDLES_MISSING",
        )
    )
    router_report = SimpleNamespace(
        symbols=rows,
        ready_for_entry_count=29,
        ready_for_exit_monitor_count=30,
        fresh_ltp_count=30,
        stale_ltp_count=0,
        missing_ltp_count=0,
        fresh_candle_count=29,
        stale_candle_count=0,
        missing_candle_count=1,
        provider_disagreement_count=0,
        selected_ltp_sources={symbol: "cache" for symbol in symbols},
        selected_candle_sources={**{symbol: "cache" for symbol in symbols[:29]}, symbols[29]: "NONE"},
        external_blockers=[],
        no_full_scan=True,
        next_action="RUN_FINAL30_CANDLE_HYDRATION",
        data_router_status="ROUTER_PARTIAL",
        provider_reliability_scorecard={},
    )

    out = final30_trade_data_status(
        symbols,
        _cfg(min_trade_ready_final30=20),
        allow_security_lookup=False,
        ignore_missing_security_id=True,
        router_report=router_report,
    )

    assert out["final30_trade_data_status"] == FINAL30_TRADE_DATA_READY
    assert out["exact_blocker"] is None
    assert out["trade_data_ready_count"] == 29
    assert out["next_data_action"] == "RUN_FINAL30_CANDLE_HYDRATION"


def test_one_none_candle_source_is_symbol_hydration_not_global_no_data(monkeypatch, tmp_path):
    from app.final30_truth import build_final30_truth, trade_data_view_from_truth

    monkeypatch.setattr(storage, "DATA", tmp_path)
    symbols = _symbols(30)
    lock = {
        "date": _today_ist(),
        "final_30_lock_status": "LOCKED",
        "status": "FINAL30_LOCKED",
        "final_30_count": 30,
        "final_30_symbols": symbols,
        "source": "ADAPTIVE_UNIVERSE",
    }
    trade_data = {
        "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
        "exact_blocker": None,
        "trade_data_ready_count": 29,
        "min_trade_ready_final30": 20,
        "missing_candle_count": 1,
        "stale_candle_count": 0,
        "bad_symbols": [
            {
                "symbol": symbols[-1],
                "reason": "CANDLES_MISSING",
                "candle_source": "NONE",
                "trade_data_ready": False,
            }
        ],
        "market_data_router": {
            "ready_for_entry_count": 29,
            "ready_for_exit_monitor_count": 30,
            "selected_candle_sources": {symbols[-1]: "NONE"},
            "next_action": "RUN_FINAL30_CANDLE_HYDRATION",
        },
        "next_data_action": "RUN_FINAL30_CANDLE_HYDRATION",
    }

    truth = build_final30_truth(lock, cfg=_cfg(), trade_data=trade_data)
    view = trade_data_view_from_truth(truth)

    assert truth.trade_readiness_status == "FINAL30_TRADE_READY"
    assert truth.can_greenlight_entries is True
    assert symbols[-1] in truth.symbols_needing_hydration
    assert view["exact_blocker"] is None
    assert view["next_data_action"] == "RUN_FINAL30_CANDLE_HYDRATION"
    assert view["final30_trade_data_status"] == "FINAL30_TRADE_DATA_READY"
