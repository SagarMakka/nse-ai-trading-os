from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.canonical_execution_store import (
    CanonicalExecutionStore,
    database_path,
    reconcile_snapshot,
)
from app import risk_engine, storage
import scripts.daily_start as daily_start
import scripts.eod_paper_reconcile as eod


ACCOUNTING_DATE = "2026-08-04"

LEGACY_PROJECTION_TEST_MIGRATIONS = {
    "tests/test_projection_boundary_hotfix.py": {
        "old_assumption": "ACTIVE marker plus JSON fixtures was enough to claim canonical execution activation.",
        "category": "A",
        "new_canonical_setup": "Create and activate execution_lifecycle.sqlite, then use JSON only as compatibility projection.",
        "why": "R21 makes SQLite the operational economic authority after activation; marker-only JSON fixtures are obsolete.",
    }
}


def _cfg() -> SimpleNamespace:
    return SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        paper_max_open_positions=10,
        paper_max_trades_per_day=10,
        max_open_positions=10,
        max_trades_per_day=10,
        max_daily_loss=1500.0,
        max_risk_per_trade=100.0,
        min_confidence=70,
        min_rr=1.2,
        paper_capital=100000.0,
        max_total_exposure=100000.0,
        max_notional_per_trade=100000.0,
        max_strategy_open_positions=10,
        nse_no_new_entries_after_ist="15:10",
    )


def _projection_daily(**overrides: object) -> dict:
    daily = {
        "json_authority": "PROJECTION_ONLY",
        "paper_only": True,
        "live_order_enabled": False,
        "allow_live_trading": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "date": ACCOUNTING_DATE,
        "trades": 0,
        "realized_pnl": 0.0,
    }
    daily.update(overrides)
    return daily


def _empty_snapshot(daily: dict | None = None) -> dict:
    return {
        "source_generation": "R21-PROJECTION-BOUNDARY-FIXTURE",
        "orders": [],
        "positions": [],
        "daily_state": daily if daily is not None else _projection_daily(),
        "exit_intents": [],
        "pnl_postings": [],
        "transition_events": [],
        "execution_audit_events": [],
        "exit_commit_journal": {},
        "trade_journal": [],
        "audit_log": [],
        "transaction_journal": {},
    }


def _manifest(snapshot: dict, manifest_id: str = "R21-PROJECTION-BOUNDARY-M1") -> dict:
    report = reconcile_snapshot(snapshot)
    digest = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)
    import hashlib

    fixture_hash = hashlib.sha256(digest.encode()).hexdigest()
    return {
        "manifest_id": manifest_id,
        "source_hashes": report["source_hashes"],
        "source_generation": snapshot["source_generation"],
        "schema_version": 1,
        "canonical_generation": report["generation"],
        "source_file_hashes": {"projection-boundary-fixture.json": fixture_hash},
        "source_manifest_digest": snapshot["source_generation"],
    }


def _activate_empty_store(root: Path, daily: dict | None = None) -> CanonicalExecutionStore:
    store = CanonicalExecutionStore(database_path(root))
    snapshot = _empty_snapshot(daily)
    manifest = _manifest(snapshot)
    store.import_snapshot(snapshot, manifest)
    store.activate(manifest["manifest_id"], manifest["source_hashes"])
    store.project(lambda _payload: None)
    return store


def _canonical_order_position(position: dict) -> tuple[dict, dict]:
    symbol = str(position.get("symbol") or "INFY").upper()
    order_id = str(position.get("order_id") or f"PAPER-{symbol}-1")
    position_id = str(position.get("position_id") or f"POS-{order_id}")
    direction = str(position.get("direction") or "BUY").upper()
    quantity = int(float(position.get("quantity") or 1))
    entry_price = float(position.get("entry_price") or 100.0)
    order = {
        "mode": "PAPER",
        "order_id": order_id,
        "position_id": position_id,
        "candidate_id": position.get("candidate_id") or f"CAND-{order_id}",
        "status": "FILLED",
        "symbol": symbol,
        "direction": direction,
        "quantity": quantity,
        "entry_price": entry_price,
        "created_at": position.get("created_at") or f"{ACCOUNTING_DATE}T09:20:00+05:30",
    }
    canonical_position = {
        "mode": "PAPER",
        **position,
        "position_id": position_id,
        "order_id": order_id,
        "status": "OPEN",
        "symbol": symbol,
        "direction": direction,
        "quantity": quantity,
        "entry_price": entry_price,
        "opened_at": position.get("opened_at") or f"{ACCOUNTING_DATE}T09:20:00+05:30",
    }
    return order, canonical_position


def _seed_canonical_positions(store: CanonicalExecutionStore, positions: list[dict]) -> None:
    for idx, raw in enumerate(positions):
        order, position = _canonical_order_position(raw)
        position_id = position["position_id"]
        store.commit_entry(order, position, idempotency_key=f"R21:ENTRY:{idx}:{position_id}")
        store.project(lambda _payload: None)
        target_status = str(raw.get("status") or "OPEN").upper()
        if target_status in {"EXIT_PENDING", "CLOSED"}:
            pending = store.request_exit(
                position_id,
                str(raw.get("exit_reason") or "STOP_LOSS"),
                expected_generation=0,
                idempotency_key=f"R21:EXIT:{idx}:{position_id}",
            )
            if target_status == "CLOSED":
                exit_price = float(raw.get("exit_fill_price") or raw.get("exit_price") or 98.0)
                entry_price = float(position.get("entry_price") or 100.0)
                quantity = float(position.get("quantity") or 1)
                gross = round((exit_price - entry_price) * quantity, 2)
                charges = float(raw.get("paper_charges") or 0.0)
                result = {
                    **raw,
                    "mode": "PAPER",
                    "position_id": position_id,
                    "order_id": order["order_id"],
                    "symbol": position["symbol"],
                    "direction": position["direction"],
                    "quantity": position["quantity"],
                    "entry_price": position["entry_price"],
                    "exit_price": exit_price,
                    "exit_fill_price": exit_price,
                    "gross_pnl": gross,
                    "paper_charges": charges,
                    "net_pnl": round(gross - charges, 2),
                    "pnl": round(gross - charges, 2),
                    "closed_at": raw.get("closed_at") or f"{ACCOUNTING_DATE}T15:20:00+05:30",
                    "exit_quote": {
                        "evidence_id": f"QUOTE:{position_id}",
                        "quote_generation": f"QUOTE:{position_id}",
                        "source": "fixture",
                        "price": exit_price,
                        "event_timestamp": f"{ACCOUNTING_DATE}T15:20:00+05:30",
                    },
                }
                store.commit_exit(
                    pending["exit_intent_id"],
                    expected_generation=1,
                    result=result,
                    idempotency_key=f"R21:CLOSE:{idx}:{position_id}",
                )
        store.project(lambda _payload: None)


def _install_active_projection(
    root: Path,
    *,
    daily: dict | None = None,
    positions: list[dict] | None = None,
    orders: list[dict] | None = None,
) -> None:
    """Install canonical SQLite authority, then optional compatibility projections."""

    daily_payload = daily if daily is not None else _projection_daily()
    positions_payload = positions if positions is not None else []
    orders_payload = orders if orders is not None else []
    store = _activate_empty_store(root, daily_payload)
    _seed_canonical_positions(store, positions_payload)
    store.project_json_compatibility()

    fixtures = {
        "daily_state.json": daily_payload,
        "positions.json": positions_payload,
        "orders.json": orders_payload,
    }
    with storage.canonical_projection_write_context():
        for name, payload in fixtures.items():
            storage.write_json(name, payload)


@pytest.fixture
def fixed_eod_clock(monkeypatch):
    class FixedDateTime:
        @staticmethod
        def now(tz=None):
            return datetime(2026, 8, 4, 12, 0, tzinfo=tz)

    monkeypatch.setattr(eod, "datetime", FixedDateTime)
    monkeypatch.setattr(eod, "load_config", _cfg)


def _confirmed_breach_position() -> dict:
    return {
        "mode": "PAPER",
        "status": "CLOSED",
        "symbol": "INFY",
        "order_id": "PAPER-BREACH-1",
        "direction": "BUY",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "exit_price": 98.0,
        "max_expected_loss": 500.0,
        "actual_loss": 620.0,
        "closed_at": f"{ACCOUNTING_DATE}T15:20:00+05:30",
    }


def test_eod_reconciled_ok_is_read_only_for_daily_projection(
    monkeypatch, fixed_eod_clock
):
    root = storage.get_state_root()
    _install_active_projection(root)
    calls: list[str] = []
    original_write_json = eod.write_json

    def recording_write_json(name: str, payload: object) -> None:
        calls.append(name)
        original_write_json(name, payload)

    monkeypatch.setattr(eod, "write_json", recording_write_json)

    result = eod.reconcile()

    assert result["final_verdict"] == "EOD_RECONCILED_OK"
    assert result["orders_today"] == 0
    assert result["entry_orders_today"] == 0
    assert result["exit_orders_today"] == 0
    assert result["open_positions_count"] == 0
    assert result["closed_positions_count"] == 0
    assert result["risk_limit_status"] == "PASS"
    assert "daily_state.json" not in calls


def test_eod_ignores_stale_stop_loss_projection_fields(
    monkeypatch, fixed_eod_clock
):
    root = storage.get_state_root()
    stale_daily = _projection_daily(
        paper_stop_loss_breach_block=True,
        paper_stop_loss_breach_reason="STALE_PROJECTION_VALUE",
        paper_stop_loss_breach_symbol="OLD",
    )
    _install_active_projection(root, daily=stale_daily)
    before = (root / "daily_state.json").read_bytes()
    calls: list[str] = []
    original_write_json = eod.write_json

    def recording_write_json(name: str, payload: object) -> None:
        calls.append(name)
        original_write_json(name, payload)

    monkeypatch.setattr(eod, "write_json", recording_write_json)

    result = eod.reconcile()

    assert result["final_verdict"] == "EOD_RECONCILED_OK"
    assert result["risk_limit_status"] == "PASS"
    assert "CONFIRMED_STOP_LOSS_BREACH" not in result.get("risk_blockers", [])
    assert "daily_state.json" not in calls
    assert (root / "daily_state.json").read_bytes() == before


def test_genuine_stop_loss_breach_is_reported_without_projection_write():
    root = storage.get_state_root()
    daily = _projection_daily()
    _install_active_projection(
        root,
        daily=daily,
        positions=[_confirmed_breach_position()],
    )
    before = (root / "daily_state.json").read_bytes()
    supplied_state = deepcopy(daily)

    result = risk_engine.paper_stop_loss_breach(
        supplied_state,
        target_date=ACCOUNTING_DATE,
    )

    assert result == {
        "blocked": True,
        "reason": "PAPER_STOP_LOSS_LOSS_EXCEEDED_PLANNED_RISK",
        "symbol": "INFY",
        "order_id": "PAPER-BREACH-1",
        "actual_loss": 620.0,
        "expected_loss": 500.0,
        "excess_loss": 120.0,
        "status": "SL_STATUS_CONFIRMED_BREACH",
    }
    assert supplied_state == daily
    assert (root / "daily_state.json").read_bytes() == before


def test_no_genuine_breach_ignores_stale_projection_without_write():
    root = storage.get_state_root()
    stale_daily = _projection_daily(
        paper_stop_loss_breach_block=True,
        paper_stop_loss_breach_reason="STALE_PROJECTION_VALUE",
        paper_stop_loss_breach_symbol="OLD",
    )
    _install_active_projection(root, daily=stale_daily, positions=[])
    before = (root / "daily_state.json").read_bytes()
    supplied_state = deepcopy(stale_daily)

    result = risk_engine.paper_stop_loss_breach(
        supplied_state,
        target_date=ACCOUNTING_DATE,
    )

    assert result == {"blocked": False}
    assert supplied_state == stale_daily
    assert (root / "daily_state.json").read_bytes() == before


def test_risk_approval_remains_fail_closed_on_genuine_breach(monkeypatch):
    root = storage.get_state_root()
    daily = _projection_daily()
    _install_active_projection(
        root,
        daily=daily,
        positions=[_confirmed_breach_position()],
    )
    monkeypatch.setattr(risk_engine, "critical_state_blocker", lambda: {"blocked": False})
    monkeypatch.setattr(risk_engine, "is_halted", lambda: False)
    monkeypatch.setattr(risk_engine, "daily_state", lambda: deepcopy(daily))
    monkeypatch.setattr(
        risk_engine,
        "_symbol_allowed_by_current_validated_lock",
        lambda _symbol: (True, None),
    )

    result = risk_engine.validate(
        {
            "symbol": "TCS",
            "direction": "BUY",
            "entry_price": 100.0,
            "stop_loss": 99.0,
            "target": 103.0,
            "confidence": 80,
            "rr": 2.0,
            "strategy": "MOMENTUM",
        },
        {"market_open": True, "session": "OPEN"},
        _cfg(),
    )

    assert result["approved"] is False
    assert result["reason"] == "STOP_LOSS_ENFORCEMENT_FAILURE"
    assert result["paper_stop_loss_breach"]["blocked"] is True
    assert result["paper_stop_loss_breach"]["order_id"] == "PAPER-BREACH-1"


@pytest.mark.parametrize("_iteration", range(25))
def test_daily_start_eod_call_path_respects_projection_boundary(
    _iteration, fixed_eod_clock
):
    root = storage.get_state_root()
    _install_active_projection(root)

    result = daily_start.run_eod_reconcile()

    assert result["final_verdict"] == "EOD_RECONCILED_OK"
    assert result["open_positions_count"] == 0


def test_direct_nonprojector_daily_state_write_remains_blocked():
    root = storage.get_state_root()
    _install_active_projection(root)

    with pytest.raises(
        storage.StateRootSafetyError,
        match=(
            "canonical execution projection is read-only outside projector: "
            "daily_state.json"
        ),
    ):
        storage.write_json("daily_state.json", {"date": ACCOUNTING_DATE})
