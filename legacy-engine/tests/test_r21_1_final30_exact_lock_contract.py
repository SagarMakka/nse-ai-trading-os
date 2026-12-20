from app import final30_truth as truth
from app import universe_discovery as discovery


TODAY = "2026-08-10"

SYMBOLS = [
    "RELIANCE",
    "TCS",
    "HDFCBANK",
    "ICICIBANK",
    "INFY",
    "ITC",
    "SBIN",
    "BHARTIARTL",
    "LT",
    "AXISBANK",
    "KOTAKBANK",
    "HINDUNILVR",
    "BAJFINANCE",
    "MARUTI",
    "SUNPHARMA",
    "NTPC",
    "POWERGRID",
    "TITAN",
    "ULTRACEMCO",
    "NESTLEIND",
    "ASIANPAINT",
    "HCLTECH",
    "TECHM",
    "WIPRO",
    "TATAMOTORS",
    "JSWSTEEL",
    "TATASTEEL",
    "ADANIPORTS",
    "COALINDIA",
    "EICHERMOT",
]


def _adaptive_payload(count: int, status: str) -> dict:
    symbols = SYMBOLS[:count]
    return {
        "date": TODAY,
        "generated_at": f"{TODAY}T09:30:00+05:30",
        "source": "ADAPTIVE_UNIVERSE",
        "final_30_source": "ADAPTIVE_UNIVERSE",
        "status": status,
        "progressive_lock_status": status,

        # Deliberately model the old contradictory authority state.
        # Exact membership cardinality must dominate this field.
        "final_30_lock_status": "LOCKED",

        "symbols": symbols,
        "final_30_symbols": symbols,
        "freshness_summary": {
            "current_day_fresh_validation": True,
            "fresh_ltp_count": count,
            "fresh_candle_count": count,
            "cache_only": False,
        },
        "validation_summary": {
            "validated_symbol_count": count,
            "current_day_fresh_validation": True,
        },
        "current_day_fresh_validation": True,
        "cache_fallback_tradable": False,
    }


def _trade_data(count: int) -> dict:
    return {
        "trade_data_ready_count": count,
        "min_trade_ready_final30": 20,
        "final30_trade_data_status": "FINAL30_TRADE_DATA_READY",
        "bad_symbols": [],
    }


def test_partial_29_cannot_build_canonical_locked_truth():
    payload = _adaptive_payload(29, "PARTIAL_FINAL_LOCK")

    built = truth.build_final30_truth(
        payload,
        trading_date=TODAY,
        trade_data=_trade_data(29),
        source_name="r21_1_partial",
    )
    data = truth.truth_to_dict(built)

    assert data["count"] == 29
    assert data["lock_status"] == truth.BLOCK_NEW_ORDERS
    assert data["final_30_lock_status"] == truth.BLOCK_NEW_ORDERS
    assert data["can_greenlight_entries"] is False
    assert data["block_new_orders"] is True
    assert data["runtime_scan_symbols_count"] == 0


def test_exact_30_can_build_canonical_locked_truth():
    payload = _adaptive_payload(30, "FINAL30_LOCKED")

    built = truth.build_final30_truth(
        payload,
        trading_date=TODAY,
        trade_data=_trade_data(30),
        source_name="r21_1_full",
    )
    data = truth.truth_to_dict(built)

    assert data["count"] == 30
    assert data["lock_status"] == truth.LOCKED
    assert data["final_30_lock_status"] == truth.LOCKED
    assert data["runtime_scan_symbols_count"] == 30


def test_duplicate_membership_cannot_satisfy_exact_30():
    payload = _adaptive_payload(30, "FINAL30_LOCKED")

    # 30 raw rows but only 29 unique symbols.
    malformed = SYMBOLS[:29] + [SYMBOLS[0]]
    payload["symbols"] = malformed
    payload["final_30_symbols"] = malformed

    built = truth.build_final30_truth(
        payload,
        trading_date=TODAY,
        trade_data=_trade_data(30),
        source_name="r21_1_duplicate",
    )
    data = truth.truth_to_dict(built)

    assert data["count"] == 29
    assert data["lock_status"] == truth.BLOCK_NEW_ORDERS
    assert data["can_greenlight_entries"] is False
    assert data["block_new_orders"] is True


def test_active_universe_partial_is_diagnostic_not_authority():
    rows = [
        {
            "symbol": symbol,
            "fresh_ltp": True,
            "fresh_candle": True,
            "current_day_validated": True,
        }
        for symbol in SYMBOLS[:29]
    ]

    active = {
        "date": TODAY,
        "generated_at": f"{TODAY}T09:30:00+05:30",
        "validated_symbols": rows,
        "validation_breakdown": {
            "lock_status": "PARTIAL_FINAL_LOCK",
        },
    }

    lock = truth._lock_from_active_universe(active, TODAY)

    assert lock["status"] == "PARTIAL_FINAL_LOCK"
    assert lock["progressive_lock_status"] == "PARTIAL_FINAL_LOCK"
    assert lock["final_30_lock_status"] == truth.BLOCK_NEW_ORDERS
    assert lock["final_30_health"] == "BLOCK_NEW_ORDERS"
    assert lock["health"] == "BLOCK_NEW_ORDERS"
    assert lock["current_tradable_universe_source"] == "NONE"
    assert lock["runtime_scan_symbols_count"] == 0


def test_truth_projection_sanitizes_old_locked_29_state():
    raw = {
        "trading_date": TODAY,
        "lock_status": truth.LOCKED,
        "symbols": SYMBOLS[:29],
        "count": 29,
        "can_greenlight_entries": True,
        "can_block_entries": False,
        "final_30_health": "OK",
        "runtime_scan_symbols_count": 29,
        "invariant_warnings": [],
    }

    data = truth.truth_to_dict(raw)

    assert data["lock_status"] == truth.BLOCK_NEW_ORDERS
    assert data["final_30_lock_status"] == truth.BLOCK_NEW_ORDERS
    assert data["can_greenlight_entries"] is False
    assert data["can_block_entries"] is True
    assert data["block_new_orders"] is True
    assert data["runtime_scan_symbols_count"] == 0
    assert "FINAL30_EXACT_CARDINALITY_REQUIRED" in data["invariant_warnings"]


def test_partial_legacy_projection_remains_diagnostic_only():
    raw = {
        "trading_date": TODAY,
        "lock_status": truth.BLOCK_NEW_ORDERS,
        "source_lock_status": "PARTIAL_FINAL_LOCK",
        "symbols": SYMBOLS[:29],
        "count": 29,
        "source": "ADAPTIVE_UNIVERSE",
        "can_greenlight_entries": False,
        "final_30_health": "BLOCK_NEW_ORDERS",
    }

    legacy = truth.legacy_lock_from_truth(raw)

    assert legacy["status"] == "PARTIAL_FINAL_LOCK"
    assert legacy["progressive_lock_status"] == "PARTIAL_FINAL_LOCK"
    assert legacy["final_30_lock_status"] == truth.BLOCK_NEW_ORDERS
    assert legacy["current_tradable_universe_source"] == "NONE"
    assert legacy["final_30_health"] == "BLOCK_NEW_ORDERS"
    assert legacy["runtime_scan_symbols_count"] == 0


def test_universe_discovery_adaptive_lockability_requires_exact_30(monkeypatch):
    monkeypatch.setattr(discovery, "_today", lambda: TODAY)

    partial = _adaptive_payload(29, "PARTIAL_FINAL_LOCK")
    full = _adaptive_payload(30, "FINAL30_LOCKED")

    assert discovery._is_lockable_final30(partial) is False
    assert discovery._is_lockable_final30(full) is True
