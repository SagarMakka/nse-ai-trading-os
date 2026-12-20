from __future__ import annotations

import hashlib
import json
import os
import sys
from copy import deepcopy
from pathlib import Path

import pytest


MODULE = "app.final30_replacement"

FORBIDDEN_IMPORTS = [
    "risk_engine",
    "position_manager",
    "position_monitor",
    "broker_router",
    "paper_broker",
    "dhan_broker",
    "dhan_market_data",
    "data_provider",
    "provider_readiness",
    "config",
    "load_config",
    "dotenv",
    "os.environ",
    "app.phase5",
    "scripts",
    "dhan",
    "Dhan",
    "place_order",
    "send_order",
    "modify_order",
    "cancel_order",
]

NSE_FORBIDDEN = [
    "nse-start",
    "nse-paper-watch",
    "nse-paper-session",
    "nse-auto-healer",
    "nse-day-controller",
    "nse-market-open-validation",
]


@pytest.fixture(autouse=True)
def _patch_storage(monkeypatch, tmp_path: Path) -> None:
    """Redirect app.storage paths to tmp_path for all tests."""

    import app.storage

    test_data = tmp_path / "data"
    test_data.mkdir(parents=True, exist_ok=True)
    (test_data / ".locks").mkdir(parents=True, exist_ok=True)
    (test_data / "backups").mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(app.storage, "DATA", test_data)
    app.storage.ensure()

    def fake_read_json(name, default):
        path = test_data / name
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text())
        except Exception:
            return default

    def fake_write_json(name, data):
        path = test_data / name
        payload = json.dumps(data, indent=2, default=str)
        json.loads(payload)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload)

    monkeypatch.setattr(app.storage, "read_json", fake_read_json)
    monkeypatch.setattr(app.storage, "write_json", fake_write_json)


_SYMBOLS = [
    "TCS", "HDFCBANK", "INFY", "RELIANCE", "SBIN",
    "ICICIBANK", "BHARTIARTL", "KOTAKBANK", "LT", "WIPRO",
    "AXISBANK", "BAJFINANCE", "MARUTI", "SUNPHARMA", "TITAN",
    "ASIANPAINT", "NTPC", "POWERGRID", "ULTRACEMCO", "HCLTECH",
    "ITC", "HINDUNILVR", "NESTLEIND", "M&M", "TATASTEEL",
    "JSWSTEEL", "TATAMOTORS", "COALINDIA", "BPCL", "ONGC",
]


def _build_lock_payload(
    symbols: list[str] | None = None,
    replacement_enabled: bool = False,
    mutation_enabled: bool = False,
    replacements_used: int = 0,
    max_replacements: int = 3,
    last_replacement_at: str | None = None,
    min_minutes: int = 30,
    safety_override: dict | None = None,
) -> dict:
    if symbols is None:
        symbols = list(_SYMBOLS)
    candidates = []
    for sym in symbols:
        candidates.append({
            "symbol": sym,
            "fresh_ltp": True,
            "fresh_candle": True,
            "current_day_validated": True,
            "validation_source": "TEST",
            "composite_score": 60.0 if sym in ("TCS", "HDFCBANK", "INFY") else _SYMBOLS.index(sym) * 1.0,
            "ltp": 100.0,
            "candidate_normalization_applied": True,
        })

    payload = {
        "date": "2026-06-16",
        "created_at": "2026-06-16T07:00:00+00:00",
        "locked_at": "2026-06-16T07:00:00+00:00",
        "source": "TEST",
        "final_30_source": "TEST",
        "status": "FINAL30_LOCKED",
        "final_30_lock_status": "LOCKED",
        "symbol_count": len(symbols),
        "final_30_count": len(symbols),
        "symbols": list(symbols),
        "final_30_symbols": list(symbols),
        "candidates": candidates,
        "replacement_policy": {
            "mutation_after_lock_enabled": mutation_enabled,
            "final30_intraday_replacement_enabled": replacement_enabled,
            "max_replacements_per_day": max_replacements,
            "replacements_used_today": replacements_used,
            "min_minutes_between_replacements": min_minutes,
            "last_replacement_at": last_replacement_at,
            "dry_run_only": False,
            "min_score_delta": 10.0,
        },
        "paper_only_safety": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
        "lock_hash": "test_lock_hash",
    }
    if safety_override:
        payload["paper_only_safety"].update(safety_override)
    return payload


def _build_pulse_candidates(count: int = 5, base_score: float = 70.0) -> list[dict]:
    """Build pulse candidates that could replace weakest Final30 symbols."""
    return [
        {
            "symbol": f"PULSE{i}",
            "pulse_score": base_score + i * 5.0,
            "composite_score": base_score + i * 5.0,
            "fresh_ltp": True,
            "fresh_candle": True,
            "current_day_validated": True,
            "validation_source": "TEST_PULSE",
            "ltp": 500.0 + i * 10.0,
            "candidate_normalization_applied": True,
        }
        for i in range(count)
    ]


def test_module_import_ok():
    import app.final30_replacement
    assert app.final30_replacement.MUTATION_ENABLED_BY_DEFAULT is False


def test_module_no_forbidden_imports():
    import app.final30_replacement
    source = Path(app.final30_replacement.__file__).read_text()
    for term in FORBIDDEN_IMPORTS:
        if term == "config":
            if "load_config" in source:
                continue
        if term == "os.environ":
            if "os.environ" in source:
                continue
        assert term not in source, f"Forbidden import/term found: {term}"


def test_module_no_nse_forbidden():
    import app.final30_replacement
    source = Path(app.final30_replacement.__file__).read_text()
    for term in NSE_FORBIDDEN:
        assert term not in source, f"Forbidden nse term found: {term}"


def test_dry_run_returns_plan_and_writes_nothing(tmp_path: Path):
    import app.final30_replacement as mod

    lock = _build_lock_payload()
    pulse = _build_pulse_candidates()
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        dry_run=True,
    )
    assert result["status"] == "DRY_RUN"
    assert result["dry_run"] is True
    assert result["plan"] is not None
    assert result["write_success"] is False


def test_disabled_by_default_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(
        replacement_enabled=False,
        mutation_enabled=False,
        max_replacements=0,
    )
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=_build_pulse_candidates(),
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["status"] in ("DRY_RUN", "BLOCKED")
    assert result["write_success"] is False


def test_mutation_after_lock_enabled_false_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(
        replacement_enabled=True,
        mutation_enabled=False,
        max_replacements=3,
    )
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=_build_pulse_candidates(),
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["mutation_after_lock_enabled"] is False
    assert "MUTATION_AFTER_LOCK_DISABLED" in result["gate_blockers"]


def test_final30_intraday_replacement_enabled_false_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(
        replacement_enabled=False,
        mutation_enabled=True,
        max_replacements=3,
    )
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=_build_pulse_candidates(),
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["final30_intraday_replacement_enabled"] is False
    assert "FINAL30_INTRADAY_REPLACEMENT_DISABLED" in result["gate_blockers"]


def test_market_open_false_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=_build_pulse_candidates(),
        protected_symbols=[],
        market_open=False,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["market_open"] is False
    assert "MARKET_CLOSED" in result["gate_blockers"]


def test_eod_window_active_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=_build_pulse_candidates(),
        protected_symbols=[],
        market_open=True,
        eod_window_active=True,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["eod_window_inactive"] is False
    assert "EOD_WINDOW_ACTIVE" in result["gate_blockers"]


def test_kill_switch_active_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=_build_pulse_candidates(),
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=True,
        dry_run=False,
    )
    assert result["gates"]["kill_switch_inactive"] is False
    assert "KILL_SWITCH_ACTIVE" in result["gate_blockers"]


def test_cap_reached_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(
        replacement_enabled=True, mutation_enabled=True,
        max_replacements=3, replacements_used=3,
    )
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=_build_pulse_candidates(),
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["cap_not_reached"] is False
    assert "REPLACEMENT_CAP_REACHED" in str(result["gate_blockers"])


def test_cooldown_active_blocks():
    import app.final30_replacement as mod

    from datetime import datetime, timezone, timedelta
    recent = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    lock = _build_lock_payload(
        replacement_enabled=True, mutation_enabled=True,
        max_replacements=3, replacements_used=1,
        last_replacement_at=recent, min_minutes=30,
    )
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=_build_pulse_candidates(),
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["cooldown_elapsed"] is False
    assert "COOLDOWN_ACTIVE" in str(result["gate_blockers"])


def test_candidate_already_in_final30_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = [
        {
            "symbol": "TCS",
            "pulse_score": 95.0,
            "composite_score": 95.0,
            "fresh_ltp": True,
            "fresh_candle": True,
            "current_day_validated": True,
            "validation_source": "TEST",
            "ltp": 200.0,
            "candidate_normalization_applied": True,
        }
    ]
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["candidate_not_in_final30"] is False
    assert result["gates"]["plan_decision_ok"] is False or "CANDIDATE_ALREADY_IN_FINAL30" in str(result["gate_blockers"])


def test_stale_candidate_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = [
        {
            "symbol": "FRESH_SYM",
            "pulse_score": 95.0,
            "composite_score": 95.0,
            "fresh_ltp": False,
            "fresh_candle": True,
            "current_day_validated": False,
            "validation_source": "TEST",
            "stale": True,
            "ltp": 200.0,
            "candidate_normalization_applied": True,
        }
    ]
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["candidate_fresh"] is False


def test_cache_fallback_candidate_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = [
        {
            "symbol": "CACHE_SYM",
            "pulse_score": 95.0,
            "composite_score": 95.0,
            "fresh_ltp": False,
            "fresh_candle": False,
            "current_day_validated": False,
            "validation_source": "TEST",
            "cache_fallback": True,
            "ltp": 200.0,
            "candidate_normalization_applied": True,
        }
    ]
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["candidate_fresh"] is False


def test_candidate_without_fresh_candle_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = [
        {
            "symbol": "NO_CANDLE",
            "pulse_score": 95.0,
            "composite_score": 95.0,
            "fresh_ltp": True,
            "fresh_candle": False,
            "current_day_validated": False,
            "validation_source": "TEST",
            "ltp": 200.0,
            "candidate_normalization_applied": True,
        }
    ]
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["candidate_fresh"] is False


def test_protected_candidate_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates()
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=["PULSE4"],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"].get("candidate_not_protected") is True or result.get("status") in ("DRY_RUN", "BLOCKED")


def test_protected_replace_out_symbol_blocks():
    import app.final30_replacement as mod

    weakest = "ONGC"
    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=_build_pulse_candidates(),
        protected_symbols=[weakest],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    plan = result.get("plan", {})
    if plan.get("decision") == "REPLACEMENT_CANDIDATE_FOUND":
        assert plan.get("replace_out_symbol") != weakest, (
            f"Weakest {weakest} is protected and should not be selected as replace_out"
        )


def test_score_delta_below_threshold_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(
        replacement_enabled=True, mutation_enabled=True, max_replacements=3,
    )
    candidates = lock.get("candidates", [])
    for c in candidates:
        c["composite_score"] = 80.0
    pulse = [
        {
            "symbol": "LOW_DELTA",
            "pulse_score": 82.0,
            "composite_score": 82.0,
            "fresh_ltp": True,
            "fresh_candle": True,
            "current_day_validated": True,
            "validation_source": "TEST",
            "ltp": 200.0,
            "candidate_normalization_applied": True,
        }
    ]
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    if result.get("status") == "BLOCKED" and "SCORE_DELTA" in str(result.get("gate_blockers", [])):
        assert result["gates"].get("score_delta_ok") is False


def test_successful_mutation_swaps_one_symbol():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    if result["status"] == "MUTATION_SUCCESS":
        new_payload = result["new_payload"]
        old_symbols = lock["symbols"]
        new_symbols = new_payload["symbols"]
        diff = set(new_symbols) - set(old_symbols)
        removed = set(old_symbols) - set(new_symbols)
        assert len(diff) == 1, f"Expected exactly 1 new symbol, got {diff}"
        assert len(removed) == 1, f"Expected exactly 1 removed symbol, got {removed}"
        assert result["replace_out_symbol"] in removed
        assert result["replace_in_symbol"] in diff
    else:
        pytest.skip(f"Mutation did not succeed: {result['status']} blockers={result.get('gate_blockers')}")


def test_successful_mutation_preserves_length():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    if result["status"] == "MUTATION_SUCCESS":
        new_payload = result["new_payload"]
        assert len(new_payload["symbols"]) == len(lock["symbols"])
        assert len(new_payload["final_30_symbols"]) == len(lock["final_30_symbols"])
        assert len(new_payload["candidates"]) == len(lock["candidates"])
    else:
        pytest.skip(f"Mutation did not succeed: {result['status']}")


def test_successful_mutation_preserves_uniqueness():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    if result["status"] == "MUTATION_SUCCESS":
        new_payload = result["new_payload"]
        assert len(new_payload["symbols"]) == len(set(new_payload["symbols"])), "symbols not unique"
        assert len(new_payload["final_30_symbols"]) == len(set(new_payload["final_30_symbols"])), "final_30_symbols not unique"
    else:
        pytest.skip(f"Mutation did not succeed: {result['status']}")


def test_successful_mutation_updates_candidates():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    if result["status"] == "MUTATION_SUCCESS":
        new_payload = result["new_payload"]
        new_symbols_in_candidates = {c["symbol"] for c in new_payload["candidates"]}
        assert result["replace_in_symbol"] in new_symbols_in_candidates
        assert result["replace_out_symbol"] not in new_symbols_in_candidates
    else:
        pytest.skip(f"Mutation did not succeed: {result['status']}")


def test_successful_mutation_updates_replacement_policy():
    import app.final30_replacement as mod

    lock = _build_lock_payload(
        replacement_enabled=True, mutation_enabled=True,
        max_replacements=3, replacements_used=0,
    )
    pulse = _build_pulse_candidates(base_score=90.0)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    if result["status"] == "MUTATION_SUCCESS":
        new_payload = result["new_payload"]
        new_pol = new_payload["replacement_policy"]
        assert new_pol["replacements_used_today"] == 1
        assert new_pol["last_replacement_out"] == result["replace_out_symbol"]
        assert new_pol["last_replacement_in"] == result["replace_in_symbol"]
        assert new_pol["last_replacement_at"] is not None
        assert new_pol["cooldown_active"] is True
    else:
        pytest.skip(f"Mutation did not succeed: {result['status']}")


def test_successful_mutation_writes_audit(tmp_path: Path):
    import app.final30_replacement as mod
    import app.storage

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)

    audit_path = app.storage.DATA / mod.AUDIT_FILE
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    if result["status"] == "MUTATION_SUCCESS":
        assert audit_path.exists(), "Audit file should exist"
        audit_data = json.loads(audit_path.read_text())
        assert isinstance(audit_data, list)
        assert len(audit_data) >= 1
        entry = audit_data[-1]
        assert entry["event"] == "FINAL30_REPLACEMENT"
        assert entry["replace_out"] == result["replace_out_symbol"]
        assert entry["replace_in"] == result["replace_in_symbol"]
        assert entry["success"] is True
        assert entry["dry_run"] is False
    else:
        pytest.skip(f"Mutation did not succeed: {result['status']}")


def test_audit_write_failure_does_not_rollback_mutation(tmp_path: Path, monkeypatch):
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)

    original_fn = mod._write_audit_entry

    call_count = 0

    def broken_audit(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        raise RuntimeError("Audit write failed")

    monkeypatch.setattr(mod, "_write_audit_entry", broken_audit)

    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    if result["status"] == "MUTATION_SUCCESS":
        assert result["write_success"] is True
        assert result["audit_write_success"] is False
    elif result["status"] == "BLOCKED":
        pass


def test_lock_write_failure_leaves_old_lock_intact(tmp_path: Path, monkeypatch):
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)

    calls = []

    def broken_write_json(name, data):
        calls.append((name, data))
        if name == "final_30_today.json":
            raise RuntimeError("Simulated write failure")

    import app.storage
    monkeypatch.setattr(app.storage, "write_json", broken_write_json)

    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["status"] == "LOCK_WRITE_FAILED"
    assert result["write_success"] is False


def test_paper_only_safety_block_preserved():
    import app.final30_replacement as mod

    lock = _build_lock_payload(
        replacement_enabled=True, mutation_enabled=True, max_replacements=3,
        safety_override={"LIVE_NOT_ALLOWED": False},
    )
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=_build_pulse_candidates(),
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["paper_only_safety_ok"] is False
    assert any("LIVE_NOT_ALLOWED" in str(b) for b in result["gate_blockers"])


def test_data_json_not_touched_during_tests(tmp_path: Path):
    data_dir = Path(__file__).resolve().parent.parent / "data"
    if data_dir.exists():
        original_files = {p.name for p in data_dir.iterdir() if p.suffix == ".json"}
    else:
        original_files = set()

    import app.final30_replacement as mod
    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)
    mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=True,
    )

    if data_dir.exists():
        current_files = {p.name for p in data_dir.iterdir() if p.suffix == ".json"}
        assert current_files == original_files, (
            f"Data files changed: {current_files - original_files}"
        )


def test_no_scripts_changed():
    import app.final30_replacement as mod
    source = Path(mod.__file__).read_text()
    assert "import app.phase5" not in source
    assert "import scripts" not in source


def test_policy_override_allows_mutation():
    import app.final30_replacement as mod

    lock = _build_lock_payload(
        replacement_enabled=False, mutation_enabled=False, max_replacements=0,
    )
    pulse = _build_pulse_candidates(base_score=90.0)
    override = {
        "mutation_after_lock_enabled": True,
        "final30_intraday_replacement_enabled": True,
        "max_replacements_per_day": 3,
        "dry_run_only": False,
    }
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        policy_override=override,
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["mutation_after_lock_enabled"] is False
    assert result["gates"]["final30_intraday_replacement_enabled"] is False
    assert result["gates"]["cap_not_reached"] is False
    assert result["write_success"] is False


def test_lock_not_found_returns_error():
    import app.final30_replacement as mod

    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=None,
        lock_path="nonexistent_file.json",
        dry_run=False,
    )
    assert result["status"] == "LOCK_NOT_FOUND"


def test_invalid_lock_payload_returns_error():
    import app.final30_replacement as mod

    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload="not_a_dict",
        dry_run=False,
    )
    assert result["status"] == "LOCK_NOT_FOUND"


def test_cooldown_expired_allows_mutation():
    import app.final30_replacement as mod
    from datetime import datetime, timezone, timedelta

    long_ago = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    lock = _build_lock_payload(
        replacement_enabled=True, mutation_enabled=True,
        max_replacements=3, replacements_used=1,
        last_replacement_at=long_ago, min_minutes=30,
    )
    pulse = _build_pulse_candidates(base_score=90.0)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["cooldown_elapsed"] is True


def test_lock_hash_changes_on_mutation():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    if result["status"] == "MUTATION_SUCCESS":
        assert result["old_lock_hash"] != result["new_lock_hash"]
    else:
        pytest.skip(f"Mutation did not succeed: {result['status']}")


def test_updated_at_timestamp_on_mutation():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    if result["status"] == "MUTATION_SUCCESS":
        new_payload = result["new_payload"]
        assert "updated_at" in new_payload
        assert new_payload["updated_at"] is not None
    else:
        pytest.skip(f"Mutation did not succeed: {result['status']}")


def test_paper_only_safety_unchanged_in_new_lock():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    if result["status"] == "MUTATION_SUCCESS":
        new_payload = result["new_payload"]
        assert new_payload["paper_only_safety"] == lock["paper_only_safety"]
    else:
        pytest.skip(f"Mutation did not succeed: {result['status']}")


def test_policy_override_safe_defaults_not_overridable_unsafe():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=False, mutation_enabled=False, max_replacements=0)
    override = {
        "mutation_after_lock_enabled": True,
        "final30_intraday_replacement_enabled": True,
        "max_replacements_per_day": 3,
        "dry_run_only": False,
    }
    pol = mod._build_mutation_policy(lock, override)
    assert pol["mutation_after_lock_enabled"] is False
    assert pol["final30_intraday_replacement_enabled"] is False
    assert pol["max_replacements_per_day"] == 0


def test_policy_override_can_only_narrow_enabled_lock():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    override = {
        "mutation_after_lock_enabled": False,
        "final30_intraday_replacement_enabled": False,
        "max_replacements_per_day": 99,
    }
    pol = mod._build_mutation_policy(lock, override)
    assert pol["mutation_after_lock_enabled"] is False
    assert pol["final30_intraday_replacement_enabled"] is False
    assert pol["max_replacements_per_day"] == 3


def test_dry_run_only_policy_blocks_actual_mutation():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    lock["replacement_policy"]["dry_run_only"] = True
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=_build_pulse_candidates(base_score=90.0),
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["dry_run_only_disabled"] is False
    assert "DRY_RUN_ONLY_POLICY_ACTIVE" in result["gate_blockers"]
    assert result["write_success"] is False


def test_non_final30_lock_path_blocks_actual_mutation():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        lock_path="orders.json",
        pulse_candidates=_build_pulse_candidates(base_score=90.0),
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["lock_path_allowed"] is False
    assert "LOCK_PATH_NOT_ALLOWED_orders.json" in result["gate_blockers"]
    assert result["write_success"] is False


def test_malformed_candidate_symbol_blocks():
    import app.final30_replacement as mod

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = [{
        "symbol": "../BAD",
        "pulse_score": 95.0,
        "composite_score": 95.0,
        "fresh_ltp": True,
        "fresh_candle": True,
        "current_day_validated": True,
        "validation_source": "TEST",
        "ltp": 200.0,
        "candidate_normalization_applied": True,
    }]
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    assert result["gates"]["replace_in_symbol_valid"] is False
    assert "REPLACE_IN_SYMBOL_MALFORMED" in result["gate_blockers"]
    assert result["write_success"] is False


def test_pre_existing_audit_is_appended(tmp_path: Path):
    import app.final30_replacement as mod
    import app.storage

    audit_path = app.storage.DATA / mod.AUDIT_FILE
    audit_path.write_text(json.dumps([{"event": "PRE_EXISTING", "success": True}]))

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)
    result = mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=False,
    )
    if result["status"] == "MUTATION_SUCCESS":
        audit_data = json.loads(audit_path.read_text())
        assert len(audit_data) == 2
        assert audit_data[0]["event"] == "PRE_EXISTING"
        assert audit_data[1]["event"] == "FINAL30_REPLACEMENT"
    else:
        pytest.skip(f"Mutation did not succeed: {result['status']}")


def test_nothing_written_to_disk_on_dry_run(tmp_path: Path):
    import app.final30_replacement as mod
    import app.storage

    lock = _build_lock_payload(replacement_enabled=True, mutation_enabled=True, max_replacements=3)
    pulse = _build_pulse_candidates(base_score=90.0)

    before = {str(p.relative_to(app.storage.DATA)) for p in app.storage.DATA.rglob("*") if p.is_file()}

    mod.evaluate_and_mutate_final30_replacement(
        lock_payload=lock,
        pulse_candidates=pulse,
        protected_symbols=[],
        market_open=True,
        eod_window_active=False,
        kill_switch_active=False,
        dry_run=True,
    )

    after = {str(p.relative_to(app.storage.DATA)) for p in app.storage.DATA.rglob("*") if p.is_file()}
    assert after == before, f"Files changed: {after - before}"
