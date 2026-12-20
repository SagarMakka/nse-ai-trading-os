from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import storage


def _today() -> str:
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()


def _symbols(count: int = 30) -> list[str]:
    return [f"SYM{i}" for i in range(count)]


def _lock(symbols: list[str] | None = None, **policy_overrides):
    symbols = symbols or _symbols()
    policy = {
        "mutation_after_lock_enabled": True,
        "final30_intraday_replacement_enabled": True,
        "max_replacements_per_day": 2,
        "replacements_used_today": 0,
        "min_minutes_between_replacements": 0,
        "last_replacement_at": None,
        "dry_run_only": False,
    }
    policy.update(policy_overrides)
    return {
        "date": _today(),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "locked_at": datetime.now(timezone.utc).isoformat(),
        "source": "TEST",
        "final_30_source": "TEST",
        "status": "FINAL30_LOCKED",
        "progressive_lock_status": "FINAL30_LOCKED",
        "final_30_lock_status": "LOCKED",
        "final_30_count": len(symbols),
        "symbol_count": len(symbols),
        "symbols": list(symbols),
        "final_30_symbols": list(symbols),
        "candidates": [{"symbol": symbol, "rank": idx + 1, "fresh_ltp": True, "fresh_candle": True} for idx, symbol in enumerate(symbols)],
        "replacement_policy": policy,
        "paper_only_safety": {
            "LIVE_NOT_ALLOWED": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    }


def test_final30_mutation_service_adds_generation_hash_and_projections(monkeypatch, tmp_path):
    import app.final30_mutation_service as svc

    monkeypatch.setattr(storage, "DATA", tmp_path)
    committed = svc.commit_final30_lock_payload(_lock(), mutation_reason="TEST_LOCK")

    legacy = storage.read_json("final_30_today.json", {})
    dated = storage.read_json(f"final_30_locked_{_today()}.json", {})

    assert committed["generation"] == 1
    assert committed["state_hash"]
    assert legacy["canonical_generation"] == 1
    assert legacy["canonical_state_hash"] == committed["state_hash"]
    assert dated["projection_source"] == "final30_truth_today.json"


def test_final30_mutation_service_rejects_stale_cas(monkeypatch, tmp_path):
    import app.final30_mutation_service as svc

    monkeypatch.setattr(storage, "DATA", tmp_path)
    first = svc.commit_final30_lock_payload(_lock(), mutation_reason="INITIAL")
    svc.commit_final30_lock_payload(_lock(_symbols()[::-1]), expected_generation=first["generation"], mutation_reason="SECOND")

    with pytest.raises(svc.Final30CasError):
        svc.commit_final30_lock_payload(_lock(), expected_generation=first["generation"], mutation_reason="STALE")


def test_projection_failure_marks_divergence_and_blocks_truth(monkeypatch, tmp_path):
    import app.final30_mutation_service as svc
    from app.final30_truth import read_final30_truth

    monkeypatch.setattr(storage, "DATA", tmp_path)
    original = storage.write_json

    def flaky_write(name, data):
        if name == "final_30_today.json":
            raise OSError("projection disk failure")
        return original(name, data)

    monkeypatch.setattr(storage, "write_json", flaky_write)
    with pytest.raises(svc.Final30ProjectionError):
        svc.commit_final30_lock_payload(_lock(), mutation_reason="PROJECTION_FAIL")

    monkeypatch.setattr(storage, "write_json", original)
    divergence = storage.read_json("final30_projection_divergence.json", {})
    truth = read_final30_truth(trading_date=_today())

    assert divergence["status"] == "ACTIVE"
    assert divergence["reason"] == "FINAL30_PROJECTION_DIVERGENCE"
    assert truth["block_new_orders"] is True
    assert truth["exact_blocker"] == "FINAL30_TRUTH_DIVERGENCE"


def test_protected_symbol_replacement_is_blocked(monkeypatch, tmp_path):
    import app.final30_mutation_service as svc

    monkeypatch.setattr(storage, "DATA", tmp_path)
    lock = _lock()
    storage.write_json("positions.json", [{"symbol": "SYM29", "status": "OPEN"}])

    with pytest.raises(ValueError) as exc:
        svc.mutate_final30_replacements(
            lock,
            [
                {
                    "old_symbol": "SYM29",
                    "new_symbol": "GOODNEW",
                    "reason": "TEST",
                    "candidate": {"symbol": "GOODNEW", "fresh_ltp": True, "fresh_candle": True},
                }
            ],
            cfg=SimpleNamespace(min_trade_ready_final30=20),
        )

    assert "REPLACE_OUT_PROTECTED:SYM29" in str(exc.value)


def test_replacement_cap_and_cooldown_are_enforced(monkeypatch, tmp_path):
    import app.final30_mutation_service as svc

    monkeypatch.setattr(storage, "DATA", tmp_path)
    lock = _lock(
        max_replacements_per_day=1,
        replacements_used_today=1,
        last_replacement_at=(datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
        min_minutes_between_replacements=30,
    )

    with pytest.raises(ValueError) as exc:
        svc.mutate_final30_replacements(
            lock,
            [
                {
                    "old_symbol": "SYM29",
                    "new_symbol": "GOODNEW",
                    "reason": "TEST",
                    "candidate": {"symbol": "GOODNEW", "fresh_ltp": True, "fresh_candle": True},
                }
            ],
            protected_symbols=[],
        )

    text = str(exc.value)
    assert "REPLACEMENT_CAP_EXCEEDED" in text
    assert "REPLACEMENT_COOLDOWN_ACTIVE" in text


def test_global_provider_failure_does_not_increment_symbol_attempts():
    import app.final30_hydration as hydration

    state = {"date": _today(), "symbols": {}}
    hydration._record_attempts(
        state,
        ["SYM1", "SYM2"],
        {"status": "PROVIDER_COOLDOWN_ACTIVE", "provider_failure_reason": "PROVIDER_COOLDOWN_ACTIVE"},
    )

    assert state["symbols"] == {}
    assert state["provider_failures"][0]["affected_symbols_count"] == 2
    assert state["provider_failures"][0]["per_symbol_attempt_incremented"] is False


def test_locked_membership_does_not_shrink_when_readiness_falls(monkeypatch, tmp_path):
    import app.final30_mutation_service as svc

    monkeypatch.setattr(storage, "DATA", tmp_path)
    original = _lock()
    first = svc.commit_final30_lock_payload(original, mutation_reason="INITIAL_LOCK")
    degraded = _lock(_symbols(28))
    degraded["locked_at"] = datetime.now(timezone.utc).isoformat()

    second = svc.commit_final30_lock_payload(
        degraded,
        trade_data={
            "final30_trade_data_status": "FINAL30_DATA_PARTIAL",
            "trade_data_ready_count": 18,
            "min_trade_ready_final30": 20,
            "exact_blocker": "FINAL30_TRADE_DATA_INSUFFICIENT",
        },
        mutation_reason="READINESS_REFRESH",
    )
    legacy = storage.read_json("final_30_today.json", {})

    assert second["symbols"] == first["symbols"]
    assert second["count"] == 30
    assert second["trade_data_ready_count"] == 18
    assert second["locked_at"] == first["locked_at"]
    assert legacy["final_30_count"] == 30
    assert "FINAL30_LOCKED_MEMBERSHIP_PRESERVED" in second["invariant_warnings"]


def test_session_close_reporting_cannot_mutate_locked_membership(monkeypatch, tmp_path):
    import app.final30_mutation_service as svc

    monkeypatch.setattr(storage, "DATA", tmp_path)
    first = svc.commit_final30_lock_payload(_lock(), mutation_reason="INITIAL_LOCK")
    close_snapshot = _lock(_symbols(28))
    second = svc.commit_final30_lock_payload(
        close_snapshot,
        mutation_reason="SESSION_CLOSE_REPORTING",
    )

    assert second["symbols"] == first["symbols"]
    assert second["membership_lineage"] == first["membership_lineage"]
    assert second["membership_source"] == first["membership_source"]


def test_hydration_replacement_cannot_mutate_same_day_locked_membership(monkeypatch, tmp_path):
    import app.final30_mutation_service as svc

    monkeypatch.setattr(storage, "DATA", tmp_path)
    lock = _lock()
    first = svc.commit_final30_lock_payload(lock, mutation_reason="INITIAL_LOCK")
    replacement = svc.mutate_final30_replacements(
        lock,
        [
            {
                "old_symbol": "SYM29",
                "new_symbol": "GOODNEW",
                "reason": "STALE_REQUIRED_CANDLES",
                "candidate": {"symbol": "GOODNEW", "fresh_ltp": True, "fresh_candle": True},
            }
        ],
        cfg=SimpleNamespace(min_trade_ready_final30=20),
        protected_symbols=[],
        mutation_reason="FINAL30_HYDRATION_REPLACEMENT",
    )

    assert replacement["count"] == 30
    assert replacement["symbols"] == first["symbols"]
    assert replacement["locked_at"] == first["locked_at"]
    assert replacement["membership_source"] == first["membership_source"]
    assert replacement["membership_lineage"] == first["membership_lineage"]


def test_invalid_replacement_retains_locked_symbol_and_cardinality(monkeypatch, tmp_path):
    import app.final30_mutation_service as svc

    monkeypatch.setattr(storage, "DATA", tmp_path)
    lock = _lock()
    first = svc.commit_final30_lock_payload(lock, mutation_reason="INITIAL_LOCK")

    with pytest.raises(ValueError, match="REPLACE_IN_ALREADY_LOCKED"):
        svc.mutate_final30_replacements(
            lock,
            [{"old_symbol": "SYM29", "new_symbol": "SYM28", "reason": "NO_VALID_REPLACEMENT"}],
            protected_symbols=[],
        )

    current = storage.read_json("final30_truth_today.json", {})
    assert current["symbols"] == first["symbols"]
    assert current["count"] == 30
