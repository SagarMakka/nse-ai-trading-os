from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from app.verified_final30_snapshot import (
    SNAPSHOT_LOCK_MISSING,
    SNAPSHOT_PROVIDER_UNAVAILABLE,
    SNAPSHOT_TRADE_DATA_READY,
    SNAPSHOT_DATA_PARTIAL,
    SNAPSHOT_NOT_TRADE_READY,
    SNAPSHOT_UNKNOWN,
    VerifiedSymbolSnapshot,
    VerifiedFinal30Snapshot,
    build_verified_final30_snapshot,
    verified_snapshot_to_dict,
    human_summary,
    filter_strategy_ready_symbols,
    filter_agent_ready_symbols,
    filter_replacement_candidate_symbols,
    _build_verified_symbol,
    _classify_snapshot_status,
    _next_safe_action_from_status,
)
from app.provider_data_contract import (
    LTP_READY,
    LTP_STALE,
    LTP_MISSING,
    LTP_CACHE_ONLY,
    LTP_UNKNOWN,
    CANDLES_READY,
    CANDLES_MISSING,
    CANDLES_STALE,
    DHAN_LTP_STALE_OR_MISSING,
    NONE,
    UNAVAILABLE,
    UNKNOWN,
    PROVIDER_GLOBAL_DOWN,
    SECURITY_ID_MAPPING_ERROR,
    SymbolProviderContract,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _seconds_ago(n: int) -> datetime:
    return _utc_now() - timedelta(seconds=n)


def _cache_ts(n: int = 10) -> str:
    return _seconds_ago(n).isoformat()


def _lock_payload(
    status: str = "LOCKED",
    count: int = 30,
    symbols: list[str] | None = None,
    date: str | None = None,
) -> dict[str, Any]:
    syms = symbols or [f"SYM{i}" for i in range(1, count + 1)]
    return {
        "date": date or _utc_now().isoformat()[:10],
        "final_30_lock_status": status,
        "status": status,
        "final_30_count": count,
        "final_30_symbols": syms,
        "symbols": syms,
    }


def _ltp_cache(
    symbols: list[str],
    age: int = 5,
    source: str = "LIVE_DHAN",
) -> dict[str, Any]:
    received = _utc_now()
    event = received - timedelta(seconds=age)
    return {
        "timestamp": received.isoformat(),
        "source": source,
        "prices": {s: 100.0 + i for i, s in enumerate(symbols)},
        "price_timestamps": {s: event.isoformat() for s in symbols},
        "price_received_timestamps": {s: received.isoformat() for s in symbols},
        "price_timestamp_sources": {s: "DHAN_LAST_TRADE_TIME" for s in symbols},
        "price_timestamp_ambiguous": {s: False for s in symbols},
    }


def _candle_cache_ready(symbols: list[str], age: int = 10) -> dict[str, Any]:
    cc: dict[str, Any] = {}
    latest = _seconds_ago(age)
    for i, sym in enumerate(symbols):
        cc[sym] = {
            "interval": "5minute",
            "candles": [
                {
                    "close": 100.0 + i + j,
                    "timestamp": (latest - timedelta(minutes=5 * j)).isoformat(),
                    "interval": "5minute",
                    "volume": 10000,
                }
                for j in range(25)
            ],
            "fetched_at": _utc_now().isoformat(),
        }
    return cc


def _candle_cache_missing(symbols: list[str]) -> dict[str, Any]:
    return {sym: {} for sym in symbols}


def _security_map(symbols: list[str]) -> dict[str, str]:
    return {s: f"SEC_{s}" for s in symbols}


# ======================================================================
# _build_verified_symbol
# ======================================================================


def test_build_verified_symbol_ready():
    contract = SymbolProviderContract(
        symbol="RELIANCE",
        ltp_status=LTP_READY,
        candle_status=CANDLES_READY,
        security_id_present=True,
        security_id="12345",
        source="LIVE_DHAN",
        trade_data_ready=True,
        compatible_for_price_only_strategy=True,
        compatible_for_volume_strategy=True,
        blocker_class=NONE,
        next_safe_action="EVALUATE_SYMBOL",
    )
    vs = _build_verified_symbol(contract)
    assert vs.symbol == "RELIANCE"
    assert vs.can_be_sent_to_agent is True
    assert vs.can_be_replacement_candidate is False
    assert vs.trade_data_ready is True


def test_build_verified_symbol_not_ready():
    contract = SymbolProviderContract(
        symbol="RELIANCE",
        ltp_status=LTP_STALE,
        candle_status=CANDLES_MISSING,
        security_id_present=False,
        trade_data_ready=False,
        blocker_class=SECURITY_ID_MAPPING_ERROR,
    )
    vs = _build_verified_symbol(contract)
    assert vs.can_be_sent_to_agent is False
    assert vs.can_be_replacement_candidate is True
    assert vs.trade_data_ready is False


def test_build_verified_symbol_ready_not_replacement():
    contract = SymbolProviderContract(
        symbol="RELIANCE",
        ltp_status=LTP_READY,
        candle_status=CANDLES_READY,
        security_id_present=True,
        trade_data_ready=True,
        blocker_class=NONE,
    )
    vs = _build_verified_symbol(contract)
    assert vs.can_be_sent_to_agent is True
    assert vs.can_be_replacement_candidate is False


def test_build_verified_symbol_cache_not_agent_ready():
    contract = SymbolProviderContract(
        symbol="RELIANCE",
        ltp_status=LTP_CACHE_ONLY,
        candle_status=CANDLES_READY,
        security_id_present=True,
        trade_data_ready=False,
        blocker_class=NONE,
    )
    vs = _build_verified_symbol(contract)
    assert vs.can_be_sent_to_agent is False
    assert vs.can_be_ranked_by_strategy is False
    assert vs.can_be_replacement_candidate is True


# ======================================================================
# _classify_snapshot_status
# ======================================================================


def test_classify_lock_missing():
    status, reasons = _classify_snapshot_status("MISSING", 0, 0, 20, False)
    assert status == SNAPSHOT_LOCK_MISSING


def test_classify_not_trade_ready():
    status, reasons = _classify_snapshot_status("LOCKED", 0, 30, 20, False)
    assert status == SNAPSHOT_NOT_TRADE_READY


def test_classify_data_partial():
    status, reasons = _classify_snapshot_status("LOCKED", 10, 30, 20, False)
    assert status == SNAPSHOT_DATA_PARTIAL


def test_classify_trade_data_ready():
    status, reasons = _classify_snapshot_status("LOCKED", 20, 30, 20, True)
    assert status == SNAPSHOT_TRADE_DATA_READY


def test_classify_trade_data_ready_above():
    status, reasons = _classify_snapshot_status("LOCKED", 30, 30, 20, True)
    assert status == SNAPSHOT_TRADE_DATA_READY


def test_classify_provider_unavailable():
    status, reasons = _classify_snapshot_status("LOCKED", 0, 0, 20, False)
    assert status == SNAPSHOT_PROVIDER_UNAVAILABLE


def test_classify_provider_global_failed_priority():
    status, reasons = _classify_snapshot_status(
        "LOCKED", 30, 30, 20, True, provider_blockers=[PROVIDER_GLOBAL_DOWN]
    )
    assert status == SNAPSHOT_PROVIDER_UNAVAILABLE


# ======================================================================
# _next_safe_action_from_status
# ======================================================================


def test_next_safe_action_mapping():
    assert _next_safe_action_from_status(SNAPSHOT_LOCK_MISSING) == "RUN_FINAL30_DISCOVERY"
    assert _next_safe_action_from_status(SNAPSHOT_PROVIDER_UNAVAILABLE) == "RUN_PROVIDER_HYDRATION"
    assert _next_safe_action_from_status(SNAPSHOT_NOT_TRADE_READY) == "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"
    assert _next_safe_action_from_status(SNAPSHOT_DATA_PARTIAL) == "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"
    assert _next_safe_action_from_status(SNAPSHOT_TRADE_DATA_READY) == "EVALUATE_DATA_READY_SYMBOLS"
    assert _next_safe_action_from_status(SNAPSHOT_UNKNOWN) == "EVALUATE_SNAPSHOT"


# ======================================================================
# build_verified_final30_snapshot (integration-style)
# ======================================================================


def test_empty_symbols(monkeypatch):
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="MISSING", count=0, symbols=[]),
    )
    snap = build_verified_final30_snapshot()
    assert snap.snapshot_status == SNAPSHOT_LOCK_MISSING
    assert snap.final30_lock_status == "MISSING"
    assert snap.total_symbols == 0


def test_lock_not_locked(monkeypatch):
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="STALE", count=30),
    )
    snap = build_verified_final30_snapshot()
    assert snap.snapshot_status == SNAPSHOT_LOCK_MISSING


def test_provider_unavailable(monkeypatch):
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=0, symbols=[]),
    )
    snap = build_verified_final30_snapshot()
    assert snap.snapshot_status == SNAPSHOT_PROVIDER_UNAVAILABLE


def test_trade_data_ready_all_ready(monkeypatch):
    symbols = [f"SYM{i}" for i in range(1, 31)]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=30, symbols=symbols),
    )
    snap = build_verified_final30_snapshot(
        ltp_cache=_ltp_cache(symbols, age=5),
        candle_cache=_candle_cache_ready(symbols, age=10),
        security_map=_security_map(symbols),
    )
    assert snap.snapshot_status == SNAPSHOT_TRADE_DATA_READY
    assert snap.trade_data_ready_count == 30
    assert snap.can_send_to_agent_count == 30
    assert snap.replacement_candidate_count == 0
    assert snap.ltp_ready_count == 30
    assert snap.candle_ready_count == 30
    assert snap.security_id_present_count == 30


def test_trade_data_ready_exactly_threshold(monkeypatch):
    symbols = [f"SYM{i}" for i in range(1, 31)]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=30, symbols=symbols),
    )
    ltp = _ltp_cache(symbols[:25], age=5)
    candle = {s: {} for s in symbols}
    for s in symbols[:25]:
        candle[s] = _candle_cache_ready([s], age=10).get(s, {})
    snap = build_verified_final30_snapshot(
        ltp_cache=ltp,
        candle_cache=candle,
        security_map=_security_map(symbols),
        min_trade_ready_threshold=20,
    )
    assert snap.snapshot_status == SNAPSHOT_TRADE_DATA_READY
    assert snap.trade_data_ready_count == 25
    assert snap.can_send_to_agent_count == 25


def test_data_partial_below_threshold(monkeypatch):
    symbols = [f"SYM{i}" for i in range(1, 31)]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=30, symbols=symbols),
    )
    ltp = _ltp_cache(symbols[:10], age=5)
    candle = {s: {} for s in symbols}
    for s in symbols[:10]:
        candle[s] = _candle_cache_ready([s], age=10).get(s, {})
    snap = build_verified_final30_snapshot(
        ltp_cache=ltp,
        candle_cache=candle,
        security_map=_security_map(symbols),
    )
    assert snap.snapshot_status == SNAPSHOT_DATA_PARTIAL
    assert snap.trade_data_ready_count == 10


def test_not_trade_ready(monkeypatch):
    symbols = [f"SYM{i}" for i in range(1, 31)]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=30, symbols=symbols),
    )
    snap = build_verified_final30_snapshot(
        ltp_cache={"timestamp": _cache_ts(500), "prices": {}},
        candle_cache=_candle_cache_missing(symbols),
        security_map={},
    )
    assert snap.snapshot_status == SNAPSHOT_NOT_TRADE_READY
    assert snap.trade_data_ready_count == 0


def test_explicit_empty_caches_do_not_fallback_to_runtime_files(monkeypatch):
    symbols = ["TEST"]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=1, symbols=symbols),
    )
    monkeypatch.setattr(
        "app.verified_final30_snapshot._read_json_read_only",
        lambda name, default: {"unexpected": True},
    )
    snap = build_verified_final30_snapshot(
        ltp_cache={},
        candle_cache={},
        security_map={},
    )
    assert snap.snapshot_status == SNAPSHOT_NOT_TRADE_READY
    assert snap.trade_data_ready_count == 0
    assert snap.symbols[0].ltp_status == LTP_MISSING


def test_stale_ltp_blocks_agent(monkeypatch):
    symbols = ["TEST"]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=1, symbols=symbols),
    )
    ltp = _ltp_cache(symbols, age=500)
    snap = build_verified_final30_snapshot(
        ltp_cache=ltp,
        candle_cache=_candle_cache_ready(symbols),
        security_map=_security_map(symbols),
    )
    vs = snap.symbols[0]
    assert vs.can_be_sent_to_agent is False
    assert vs.ltp_status != LTP_READY


def test_no_usable_data_with_fresh_candles_routes_to_final30_ltp_repair(monkeypatch):
    symbols = [f"SYM{i}" for i in range(1, 31)]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=30, symbols=symbols),
    )

    snap = build_verified_final30_snapshot(
        ltp_cache=_ltp_cache(symbols, age=999),
        candle_cache=_candle_cache_ready(symbols, age=10),
        provider_snapshot={
            "provider_status": "NO_DATA",
            "provider_readiness_state": "PROVIDER_FAILED",
            "provider_error_summary": "NO_USABLE_DATA",
        },
        security_map=_security_map(symbols),
    )

    assert snap.snapshot_status == SNAPSHOT_NOT_TRADE_READY
    assert snap.blocker == DHAN_LTP_STALE_OR_MISSING
    assert snap.next_safe_action == "RUN_FINAL30_HYDRATION_OR_REPLACEMENT"
    assert snap.candle_ready_count == 30
    assert snap.ltp_stale_count == 30


def test_stale_no_usable_data_overlay_does_not_block_after_ltp_refresh(monkeypatch):
    symbols = [f"SYM{i}" for i in range(1, 31)]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=30, symbols=symbols),
    )

    snap = build_verified_final30_snapshot(
        ltp_cache=_ltp_cache(symbols, age=5, source="DHAN_LTP"),
        candle_cache=_candle_cache_ready(symbols, age=10),
        provider_snapshot={
            "provider_status": "NO_DATA",
            "provider_readiness_state": "PROVIDER_FAILED",
            "provider_error_summary": "NO_USABLE_DATA",
        },
        security_map=_security_map(symbols),
    )

    assert snap.snapshot_status == SNAPSHOT_TRADE_DATA_READY
    assert snap.blocker is None
    assert snap.trade_data_ready_count == 30


def test_per_symbol_ltp_timestamps_make_verified_snapshot_ready(monkeypatch):
    symbols = [f"SYM{i}" for i in range(1, 31)]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=30, symbols=symbols),
    )
    now = _utc_now()
    old = now - timedelta(minutes=20)
    ltp = {
        "timestamp": old.isoformat(),
        "source": "DHAN_LTP",
        "prices": {symbol: 100.0 + idx for idx, symbol in enumerate(symbols)},
        "price_timestamps": {symbol: now.isoformat() for symbol in symbols},
    }

    snap = build_verified_final30_snapshot(
        ltp_cache=ltp,
        candle_cache=_candle_cache_ready(symbols, age=10),
        security_map=_security_map(symbols),
    )

    assert snap.snapshot_status == SNAPSHOT_TRADE_DATA_READY
    assert snap.trade_data_ready_count == 30
    assert snap.ltp_ready_count == 30


def test_missing_candles_blocks_agent(monkeypatch):
    symbols = ["TEST"]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=1, symbols=symbols),
    )
    ltp = _ltp_cache(symbols, age=5)
    snap = build_verified_final30_snapshot(
        ltp_cache=ltp,
        candle_cache=_candle_cache_missing(symbols),
        security_map=_security_map(symbols),
    )
    vs = snap.symbols[0]
    assert vs.can_be_sent_to_agent is False
    assert vs.candle_status != CANDLES_READY


def test_missing_security_id_blocks_agent(monkeypatch):
    symbols = ["TEST"]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=1, symbols=symbols),
    )
    ltp = _ltp_cache(symbols, age=5)
    snap = build_verified_final30_snapshot(
        ltp_cache=ltp,
        candle_cache=_candle_cache_ready(symbols),
        security_map={},
    )
    vs = snap.symbols[0]
    assert vs.can_be_sent_to_agent is False
    assert vs.security_id_present is False


def test_mixed_readiness(monkeypatch):
    all_symbols = [f"SYM{i}" for i in range(1, 31)]
    ready_symbols = all_symbols[:15]
    not_ready_symbols = all_symbols[15:]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=30, symbols=all_symbols),
    )
    ltp = _ltp_cache(all_symbols, age=5)
    candle = {}
    for s in ready_symbols:
        candle[s] = _candle_cache_ready([s], age=10).get(s, {})
    for s in not_ready_symbols:
        candle[s] = {}
    snap = build_verified_final30_snapshot(
        ltp_cache=ltp,
        candle_cache=candle,
        security_map=_security_map(all_symbols),
    )
    assert snap.trade_data_ready_count == 15
    assert snap.can_send_to_agent_count == 15
    assert snap.replacement_candidate_count == 15
    assert len(filter_strategy_ready_symbols(snap)) == 15
    assert len(filter_agent_ready_symbols(snap)) == 15
    replacements = filter_replacement_candidate_symbols(snap)
    assert len(replacements) == 15
    assert all(not row.trade_data_ready for row in replacements)


def test_cache_fallback_cannot_create_false_green_or_agent_symbol(monkeypatch):
    symbols = ["TEST"]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=1, symbols=symbols),
    )
    snap = build_verified_final30_snapshot(
        ltp_cache=_ltp_cache(symbols, age=5, source="DHAN_CACHE"),
        candle_cache=_candle_cache_ready(symbols, age=10),
        security_map=_security_map(symbols),
        min_trade_ready_threshold=1,
    )
    assert snap.snapshot_status == SNAPSHOT_NOT_TRADE_READY
    assert snap.trade_data_ready_count == 0
    assert snap.can_send_to_agent_count == 0
    assert filter_agent_ready_symbols(snap) == []


def test_provider_global_failed_blocks_even_with_ready_symbols(monkeypatch):
    symbols = ["TEST"]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=1, symbols=symbols),
    )

    snap = build_verified_final30_snapshot(
        ltp_cache=_ltp_cache(symbols, age=5),
        candle_cache=_candle_cache_ready(symbols, age=10),
        provider_snapshot={"provider_status": "PROVIDER_ERROR", "provider_error_summary": "down"},
        security_map=_security_map(symbols),
        min_trade_ready_threshold=1,
    )
    assert snap.trade_data_ready_count == 1
    assert snap.snapshot_status == SNAPSHOT_PROVIDER_UNAVAILABLE
    assert snap.blocker == PROVIDER_GLOBAL_DOWN


def test_custom_threshold(monkeypatch):
    symbols = [f"SYM{i}" for i in range(1, 31)]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=30, symbols=symbols),
    )
    ltp = _ltp_cache(symbols[:15], age=5)
    candle = {s: {} for s in symbols}
    for s in symbols[:15]:
        candle[s] = _candle_cache_ready([s], age=10).get(s, {})
    snap = build_verified_final30_snapshot(
        ltp_cache=ltp,
        candle_cache=candle,
        security_map=_security_map(symbols),
        min_trade_ready_threshold=10,
    )
    assert snap.snapshot_status == SNAPSHOT_TRADE_DATA_READY
    snap2 = build_verified_final30_snapshot(
        ltp_cache=ltp,
        candle_cache=candle,
        security_map=_security_map(symbols),
        min_trade_ready_threshold=20,
    )
    assert snap2.snapshot_status == SNAPSHOT_DATA_PARTIAL


def test_provider_summary_included(monkeypatch):
    symbols = [f"SYM{i}" for i in range(1, 31)]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=30, symbols=symbols),
    )
    snap = build_verified_final30_snapshot(
        ltp_cache=_ltp_cache(symbols, age=5),
        candle_cache=_candle_cache_ready(symbols, age=10),
        security_map=_security_map(symbols),
    )
    summary = snap.provider_summary
    assert summary.get("fresh_ltp_count") == 30
    assert summary.get("fresh_candle_count") == 30
    assert summary.get("trading_ready") is True


def test_symbol_ordering(monkeypatch):
    symbols = ["ZEE", "ABC", "MNO", "XYZ", "DEF"]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=5, symbols=symbols),
    )
    ltp = _ltp_cache(symbols, age=5)
    candle = _candle_cache_ready(symbols, age=10)
    snap = build_verified_final30_snapshot(
        ltp_cache=ltp, candle_cache=candle, security_map=_security_map(symbols),
    )
    ordered = [v.symbol for v in snap.symbols]
    assert ordered == sorted(symbols)


def test_serialization_to_dict(monkeypatch):
    symbols = ["RELIANCE", "TCS"]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=2, symbols=symbols),
    )
    snap = build_verified_final30_snapshot(
        ltp_cache=_ltp_cache(symbols, age=5),
        candle_cache=_candle_cache_ready(symbols, age=10),
        security_map=_security_map(symbols),
        min_trade_ready_threshold=2,
    )
    data = verified_snapshot_to_dict(snap)
    assert data["snapshot_status"] == SNAPSHOT_TRADE_DATA_READY
    assert data["snapshot_id"]
    assert data["generated_at"]
    assert data["trading_date"] == snap.trading_date
    assert data["min_trade_ready_final30"] == 2
    assert data["total_symbols"] == 2
    assert len(data["symbols"]) == 2
    for entry in data["symbols"]:
        assert "symbol" in entry
        assert "rank" in entry
        assert "ltp" in entry
        assert "ltp_timestamp" in entry
        assert "candle_timestamp" in entry
        assert "volume_available" in entry
        assert "failure_class" in entry
        assert "can_be_ranked_by_strategy" in entry
        assert "can_be_sent_to_agent" in entry
        assert "can_be_replacement_candidate" in entry


def test_snapshot_id_is_deterministic_for_same_facts(monkeypatch):
    symbols = ["RELIANCE"]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=1, symbols=symbols),
    )
    kwargs = {
        "ltp_cache": _ltp_cache(symbols, age=5),
        "candle_cache": _candle_cache_ready(symbols, age=10),
        "security_map": _security_map(symbols),
        "min_trade_ready_threshold": 1,
    }
    generated_base = _utc_now()
    generated_times = iter(
        generated_base + timedelta(seconds=offset) for offset in range(4)
    )
    monkeypatch.setattr(
        "app.verified_final30_snapshot._now_utc", lambda: next(generated_times)
    )
    snap1 = build_verified_final30_snapshot(**kwargs)
    snap2 = build_verified_final30_snapshot(**kwargs)
    assert snap1.snapshot_id == snap2.snapshot_id
    assert snap1.generated_at != snap2.generated_at


def test_human_summary_output(monkeypatch):
    symbols = [f"SYM{i}" for i in range(1, 31)]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=30, symbols=symbols),
    )
    snap = build_verified_final30_snapshot(
        ltp_cache=_ltp_cache(symbols, age=5),
        candle_cache=_candle_cache_ready(symbols, age=10),
        security_map=_security_map(symbols),
    )
    summary = human_summary(snap)
    assert "CP3 VerifiedFinal30Snapshot" in summary
    assert SNAPSHOT_TRADE_DATA_READY in summary
    assert "30" in summary


def test_security_id_from_lock_payload(monkeypatch):
    symbols = ["TEST"]
    lock = _lock_payload(status="LOCKED", count=1, symbols=symbols)
    lock["security_id_mapping"] = {"TEST": "SEC001"}
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: lock,
    )
    snap = build_verified_final30_snapshot(
        ltp_cache=_ltp_cache(symbols, age=5),
        candle_cache=_candle_cache_ready(symbols, age=10),
    )
    vs = snap.symbols[0]
    assert vs.security_id == "SEC001"
    assert vs.security_id_present is True


def test_fresh_dhan_sources_resolve_security_ids_without_lock_mapping(monkeypatch):
    symbols = [f"SYM{i}" for i in range(1, 31)]
    monkeypatch.setattr(
        "app.verified_final30_snapshot.final_30_lock_status",
        lambda date=None: _lock_payload(status="LOCKED", count=30, symbols=symbols),
    )
    monkeypatch.setattr(
        "app.verified_final30_snapshot.resolve_security_id_map",
        lambda requested: _security_map(list(requested)),
    )
    ltp = _ltp_cache(symbols, age=5, source="DHAN_LTP")
    candles = _candle_cache_ready(symbols, age=10)
    for row in candles.values():
        row["source"] = "DHAN_INTRADAY"

    snap = build_verified_final30_snapshot(
        ltp_cache=ltp,
        candle_cache=candles,
    )

    assert snap.snapshot_status == SNAPSHOT_TRADE_DATA_READY
    assert snap.trade_data_ready_count == 30
    assert snap.security_id_present_count == 30
    assert snap.ltp_ready_count == 30
    assert snap.candle_ready_count == 30
