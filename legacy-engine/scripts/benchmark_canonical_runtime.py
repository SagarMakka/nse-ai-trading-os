#!/usr/bin/env python3
"""Offline, deterministic Phase 4 performance characterization.

All databases and compatibility projections are created under one explicit
external fixture root.  This module deliberately does not import provider,
broker, API-server, or runtime-launcher modules.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import statistics
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in os.sys.path:
    os.sys.path.insert(0, str(ROOT))

from app import storage
from app.canonical_execution_store import (
    SCHEMA_VERSION,
    CanonicalExecutionStore,
    database_path,
    reconcile_snapshot,
)
from app.position_monitor import _monitor_status_for_open_positions, _position_price_summary
from app.final30_truth import legacy_lock_from_truth
from scripts import status_summary


def fixture_snapshot() -> dict[str, Any]:
    order = {"order_id": "O-PERF-1", "position_id": "P-PERF-1", "status": "FILLED", "symbol": "INFY", "direction": "BUY"}
    position = {"position_id": "P-PERF-1", "order_id": "O-PERF-1", "status": "OPEN", "generation": 0, "symbol": "INFY", "direction": "BUY", "entry_price": 100.0, "stop_loss": 99.0, "target": 102.0}
    return {"orders": [order], "positions": [position], "daily_state": {"date": "2026-07-12", "realized_pnl": 0}, "trade_journal": [], "audit_log": [], "transaction_journal": {}}


def _empty_v2_snapshot() -> dict[str, Any]:
    """Strict non-economic bootstrap; OPEN state is seeded canonically later."""

    return {
        "source_generation": "BENCHMARK-EMPTY-V2",
        "orders": [],
        "positions": [],
        "daily_state": {
            "date": "2026-07-12",
            "trades": 0,
            "realized_pnl": 0.0,
            "gross_realized_pnl": 0.0,
            "paper_charges_total": 0.0,
            "net_realized_pnl": 0.0,
            "posted_exit_idempotency_keys": [],
        },
        "exit_intents": [],
        "pnl_postings": [],
        "transition_events": [],
        "execution_audit_events": [],
        "exit_commit_journal": {},
        "trade_journal": [],
        "audit_log": [],
        "transaction_journal": {},
    }


def _empty_v2_manifest(snapshot: dict[str, Any]) -> dict[str, Any]:
    report = reconcile_snapshot(snapshot)
    snapshot_hash = hashlib.sha256(
        json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "manifest_id": f"MIGRATION:BENCHMARK:{report['generation']}",
        "source_hashes": report["source_hashes"],
        "source_generation": snapshot["source_generation"],
        "schema_version": SCHEMA_VERSION,
        "canonical_generation": report["generation"],
        "source_file_hashes": {"benchmark-empty-v2.json": snapshot_hash},
        "source_manifest_digest": snapshot["source_generation"],
    }


def _stats(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    return {"median_ms": round(statistics.median(values), 3), "p95_ms": round(ordered[max(0, int(len(ordered) * 0.95) - 1)], 3), "min_ms": round(ordered[0], 3), "max_ms": round(ordered[-1], 3)}


def _measure(fn: Callable[[], Any], iterations: int) -> dict[str, float]:
    fn()  # deterministic warm-up, excluded from results
    values: list[float] = []
    for _ in range(iterations):
        start = time.perf_counter_ns(); fn(); values.append((time.perf_counter_ns() - start) / 1_000_000)
    return _stats(values)


def _active_store(root: Path) -> CanonicalExecutionStore:
    empty = _empty_v2_snapshot()
    manifest = _empty_v2_manifest(empty)
    entry = fixture_snapshot()
    with storage.state_root_context(root, purpose="Phase 4 performance fixture"):
        store = CanonicalExecutionStore(database_path(root))
        imported = store.import_snapshot(empty, manifest)
        store.activate(imported["manifest_id"], manifest["source_hashes"])
        store.project_json_compatibility()
        store.commit_entry(
            entry["orders"][0],
            entry["positions"][0],
            idempotency_key="ENTRY:BENCHMARK:P-PERF-1",
        )
        store.project_json_compatibility()
    return store


def run(*, fixture_root: Path, iterations: int) -> dict[str, Any]:
    fixture_root = storage.validate_isolated_state_root(fixture_root, purpose="Phase 4 performance fixture")
    fixture_root.mkdir(parents=True, exist_ok=True)
    snap = fixture_snapshot()
    original_status_data = status_summary.DATA
    try:
      with storage.state_root_context(fixture_root, purpose="Phase 4 performance fixture"):
        store = _active_store(fixture_root)
        status_summary.DATA = fixture_root
        csv_path = fixture_root / "instrument_master.csv"
        csv_path.write_text("security_id,symbol\n" + "\n".join(f"{i},SYM{i}" for i in range(2000)) + "\n", encoding="utf-8")
        index = {row["symbol"]: row["security_id"] for row in csv.DictReader(csv_path.open())}
        history = "\n".join(json.dumps({"symbol": f"SYM{i}", "event": "OBS"}) for i in range(4000))
        final30 = {"date": "2026-07-12", "count": 30, "symbols": [f"SYM{i}" for i in range(30)], "lock_status": "LOCKED", "trade_readiness_status": "SNAPSHOT_ONLY"}
        metrics = {
            "canonical_status_integrity": _measure(lambda: store.status(run_integrity_check=True), iterations),
            "read_only_reconciliation": _measure(lambda: reconcile_snapshot(snap), iterations),
            "cached_status_summary_service": _measure(lambda: status_summary._collect_orders_positions_snapshot(), iterations),
            "cached_api_get_handler_service": _measure(lambda: status_summary._collect_execution_store_snapshot(), iterations),
            "mocked_monitor_cycle_typed_quote": _measure(lambda: _monitor_status_for_open_positions(interval=1.0, summary=_position_price_summary([{**snap["positions"][0], "ltp": 100.5, "ltp_timestamp": "2026-07-12T00:00:00+00:00"}]), update_result={"exit_quote": {"source": "FIXTURE", "use_allowed_for_normal_exit": True}}), iterations),
            "canonical_entry_import_transaction": _measure(lambda: _active_store(Path(tempfile.mkdtemp(prefix="nse-perf-entry-"))), max(3, iterations // 3)),
            "exit_pending_and_close_pnl_transaction": _measure(lambda: _exit_cycle(), max(3, iterations // 3)),
            "json_projection": _measure(lambda: store.project_json_compatibility(), max(3, iterations // 3)),
            "final30_canonical_projection": _measure(lambda: legacy_lock_from_truth(final30), iterations),
            "bounded_history_tail_reader": _measure(lambda: status_summary._extract_provider_observation_rows(history[-512000:], max_rows=4000), iterations),
            "instrument_master_indexed_lookup": _measure(lambda: index.get("SYM1999"), iterations),
            "startup_smoke_fixture_preflight": _measure(lambda: (store.status(run_integrity_check=True), reconcile_snapshot(snap)), iterations),
        }
        tracemalloc.start(); store.status(run_integrity_check=True); _current, peak = tracemalloc.get_traced_memory(); tracemalloc.stop()
        db_size = database_path(fixture_root).stat().st_size
        projection_size = sum(p.stat().st_size for p in fixture_root.glob("*.json"))
        return {"schema_version": 1, "fixture": {"state_root": "external temporary", "orders": 1, "positions": 1, "instrument_rows": 2000, "history_rows": 4000, "iterations": iterations, "warmups": 1, "network": "not imported or called", "api_server": "not started"}, "metrics": metrics, "memory": {"status_integrity_peak_bytes": peak}, "growth_indicators": {"sqlite_bytes": db_size, "projection_json_bytes": projection_size}, "interpretation": "Baselines only; no undocumented pass/fail thresholds are asserted."}
    finally:
        status_summary.DATA = original_status_data


def _exit_cycle() -> None:
    root = Path(tempfile.mkdtemp(prefix="nse-perf-exit-"))
    with storage.state_root_context(root, purpose="Phase 4 exit fixture"):
        store = _active_store(root)
        pending = store.request_exit("P-PERF-1", "FIXTURE", expected_generation=0, idempotency_key="EXIT:PERF")
        exit_price = 101.0
        store.commit_exit(
            pending["exit_intent_id"],
            expected_generation=1,
            result={
                "position_id": "P-PERF-1",
                "order_id": "O-PERF-1",
                "exit_intent_id": pending["exit_intent_id"],
                "symbol": "INFY",
                "direction": "BUY",
                "quantity": 1,
                "entry_price": 100.0,
                "exit_price": exit_price,
                "exit_fill_price": exit_price,
                "pnl": 1.0,
                "gross_pnl": 1.0,
                "net_pnl": 1.0,
                "paper_charges": 0.0,
                "exit_quote": {
                    "evidence_id": "QUOTE:PERF:CLOSE",
                    "quote_generation": "QUOTE:PERF:CLOSE",
                    "source": "benchmark-fixture",
                    "price": exit_price,
                    "event_timestamp": "2026-07-14T09:15:00+00:00",
                },
            },
            idempotency_key="CLOSE:PERF",
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline canonical runtime benchmark")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--iterations", type=int, default=15)
    args = parser.parse_args(argv)
    if not 3 <= args.iterations <= 100: parser.error("--iterations must be 3..100")
    if ROOT in args.output.resolve().parents: parser.error("--output must be outside repository")
    with tempfile.TemporaryDirectory(prefix="nse-phase4-perf-") as tmp:
        result = run(fixture_root=Path(tmp) / "state", iterations=args.iterations)
    args.output.parent.mkdir(parents=True, exist_ok=True); args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n"); args.output.chmod(0o600)
    print(json.dumps({"status": "OK", "metrics": sorted(result["metrics"]), "iterations": args.iterations}))
    return 0


if __name__ == "__main__": raise SystemExit(main())
