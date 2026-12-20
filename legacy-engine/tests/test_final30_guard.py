from __future__ import annotations


def test_final30_requires_current_day_exact_30_unique(monkeypatch):
    import app.final30_guard as guard

    symbols = [f"SYM{i}" for i in range(30)]
    monkeypatch.setattr(
        guard,
        "final_30_lock_status",
        lambda date=None: {
            "date": date,
            "final_30_lock_status": "LOCKED",
            "final_30_count": 30,
            "final_30_symbols": symbols,
            "runtime_scan_symbols_count": 30,
        },
    )

    out = guard.final30_snapshot("2026-06-05")

    assert out["guard_ok"] is True
    assert out["final_30_health"] == "OK"
    assert out["runtime_scan_symbols_count"] == 30


def test_final30_wrong_count_blocks_entries(monkeypatch):
    import app.final30_guard as guard

    monkeypatch.setattr(
        guard,
        "final_30_lock_status",
        lambda date=None: {
            "date": date,
            "final_30_lock_status": "LOCKED",
            "final_30_count": 29,
            "final_30_symbols": [f"SYM{i}" for i in range(29)],
        },
    )

    out = guard.final30_snapshot("2026-06-05")

    assert out["guard_ok"] is False
    assert out["block_new_orders"] is True
    assert "FINAL30_COUNT_29_BLOCK_NEW_ENTRIES" in out["blockers"]
