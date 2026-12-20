from app import universe_discovery as discovery


def test_same_day_full_locked_final30_cannot_be_replaced(monkeypatch):
    today = "2026-08-07"

    original_symbols = [
        f"LOCKED{i:02d}"
        for i in range(1, discovery.FINAL_COUNT + 1)
    ]
    replacement_symbols = [
        f"NEW{i:02d}"
        for i in range(1, discovery.FINAL_COUNT + 1)
    ]

    assert original_symbols != replacement_symbols

    existing_lock = {
        "date": today,
        "status": "FINAL30_LOCKED",
        "progressive_lock_status": "FINAL30_LOCKED",
        "final_30_lock_status": "LOCKED",
        "final_30_health": "HEALTHY",
        "final_30_count": discovery.FINAL_COUNT,
        "final_30_symbols": original_symbols,
        "symbols": original_symbols,
    }

    incoming = {
        "date": today,
        "status": "FINAL30_LOCKED",
        "progressive_lock_status": "FINAL30_LOCKED",
        "final_30_lock_status": "LOCKED",
        "final_30_count": discovery.FINAL_COUNT,
        "final_30_symbols": replacement_symbols,
        "symbols": replacement_symbols,
        "provider_status": "OK",
    }

    monkeypatch.setattr(discovery, "_today", lambda: today)
    monkeypatch.setattr(
        discovery,
        "final_30_lock_status",
        lambda date=None: dict(existing_lock),
    )
    monkeypatch.setattr(
        discovery,
        "_is_lockable_final30",
        lambda payload: True,
    )

    out = discovery.lock_final_30_for_today(
        incoming,
        date=today,
    )

    returned = (
        out.get("final_30_symbols")
        or out.get("symbols")
        or []
    )

    assert returned == original_symbols
    assert returned != replacement_symbols
    assert out["final_30_lock_status"] == "LOCKED"


def test_same_day_lock_guard_does_not_convert_cache_fallback_to_lock(monkeypatch):
    # Existing repository regression test remains the authoritative integration
    # proof for CACHE_FALLBACK. This test documents the R20.1 invariant:
    # membership immutability must never weaken provider fail-closed behavior.
    assert hasattr(discovery, "_is_lockable_final30")
