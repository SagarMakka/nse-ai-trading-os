from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app import storage
from app.runtime_schema import (
    validate_runtime_file, validate_runtime_state, runtime_schema_blockers,
    runtime_schema_summary, recover_runtime_file, _backup_file,
    RUNTIME_SCHEMA_SPECS, ValidationResult, RecoveryResult,
    BLOCKER_INVALID_JSON, BLOCKER_INVALID_SHAPE, BLOCKER_REQUIRED_KEY_MISSING,
    BLOCKER_UNSAFE_FLAG_TRUE, BLOCKER_STALE_DATE, BLOCKER_MISSING_CRITICAL,
    BLOCKER_CORRUPT_TXN_JOURNAL, BLOCKER_LIVE_MODE_UNSAFE,
    BLOCKER_MANUAL_REVIEW, OK, WARNING, ENTRY_BLOCKING, CRITICAL,
    RECOVERY_REBUILD_DEFAULT, RECOVERY_BACKUP_REBUILD, RECOVERY_BLOCK_ONLY,
    RECOVERY_MANUAL_REVIEW,
)

IST = ZoneInfo("Asia/Kolkata")


def _today():
    return datetime.now(IST).date().isoformat()


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    return tmp_path


# -- 1. valid orders.json passes --

def test_valid_orders_json_passes(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "FILLED"}])
    spec = RUNTIME_SCHEMA_SPECS["orders.json"]
    result = validate_runtime_file(data_dir / "orders.json", spec, today=_today())
    assert result.severity == OK
    assert result.valid_schema is True
    assert result.blockers == []


# -- 2. corrupt orders.json invalid JSON blocks --

def test_corrupt_orders_json_blocks(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "orders.json").write_text("{bad json")
    spec = RUNTIME_SCHEMA_SPECS["orders.json"]
    result = validate_runtime_file(data_dir / "orders.json", spec, today=_today())
    assert result.severity == ENTRY_BLOCKING
    assert result.valid_schema is False
    assert any(BLOCKER_INVALID_JSON in b for b in result.blockers)


# -- 3. orders.json wrong type blocks --

def test_orders_json_wrong_type_blocks(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", {"not": "a list"})
    spec = RUNTIME_SCHEMA_SPECS["orders.json"]
    result = validate_runtime_file(data_dir / "orders.json", spec, today=_today())
    assert result.severity == ENTRY_BLOCKING
    assert result.valid_schema is False
    assert any(BLOCKER_INVALID_SHAPE in b for b in result.blockers)


# -- 4. orders.json unsafe true flag blocks and is not erased --

def test_orders_json_unsafe_flag_blocks(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "TCS", "status": "FILLED", "real_broker_order_path_called": True}])
    spec = RUNTIME_SCHEMA_SPECS["orders.json"]
    result = validate_runtime_file(data_dir / "orders.json", spec, today=_today())
    assert result.severity == ENTRY_BLOCKING
    assert result.valid_schema is False
    assert any(BLOCKER_UNSAFE_FLAG_TRUE in b for b in result.blockers)

    raw = storage.read_json("orders.json", [])
    assert raw[0]["real_broker_order_path_called"] is True


# -- 5. missing orders.json can rebuild default [] in tmp_path only when safe --

def test_missing_orders_json_can_rebuild(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "orders.json").unlink(missing_ok=True)
    spec = RUNTIME_SCHEMA_SPECS["orders.json"]
    result = validate_runtime_file(data_dir / "orders.json", spec, today=_today())
    assert result.severity == ENTRY_BLOCKING
    assert result.recovery_action == RECOVERY_REBUILD_DEFAULT
    assert result.safe_to_recover is True

    rec_result = recover_runtime_file(data_dir / "orders.json", spec, result, dry_run=False)
    assert rec_result.success is True
    assert rec_result.action_taken == "REBUILT"
    raw = storage.read_json("orders.json", [])
    assert raw == []


# -- 6. valid positions.json passes --

def test_valid_positions_json_passes(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    spec = RUNTIME_SCHEMA_SPECS["positions.json"]
    result = validate_runtime_file(data_dir / "positions.json", spec, today=_today())
    assert result.severity == OK
    assert result.valid_schema is True


# -- 7. corrupt positions.json blocks --

def test_corrupt_positions_json_blocks(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "positions.json").write_text("not json")
    spec = RUNTIME_SCHEMA_SPECS["positions.json"]
    result = validate_runtime_file(data_dir / "positions.json", spec, today=_today())
    assert result.severity == ENTRY_BLOCKING
    assert result.valid_schema is False
    assert any(BLOCKER_INVALID_JSON in b for b in result.blockers)


# -- 8. positions.json unsafe true flag blocks and is not erased --

def test_positions_json_unsafe_flag_blocks(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "TCS", "status": "OPEN", "direction": "BUY", "credentials_printed": True}])
    spec = RUNTIME_SCHEMA_SPECS["positions.json"]
    result = validate_runtime_file(data_dir / "positions.json", spec, today=_today())
    assert result.severity == ENTRY_BLOCKING
    assert result.valid_schema is False
    assert any(BLOCKER_UNSAFE_FLAG_TRUE in b for b in result.blockers)

    raw = storage.read_json("positions.json", [])
    assert raw[0]["credentials_printed"] is True


# -- 9. missing positions.json can rebuild default [] only when safe --

def test_missing_positions_json_can_rebuild(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "positions.json").unlink(missing_ok=True)
    spec = RUNTIME_SCHEMA_SPECS["positions.json"]
    result = validate_runtime_file(data_dir / "positions.json", spec, today=_today())
    assert result.recovery_action == RECOVERY_REBUILD_DEFAULT
    assert result.safe_to_recover is True

    rec_result = recover_runtime_file(data_dir / "positions.json", spec, result, dry_run=False)
    assert rec_result.success is True
    assert rec_result.action_taken == "REBUILT"
    raw = storage.read_json("positions.json", [])
    assert raw == []


# -- 10. corrupt paper_transaction_journal blocks --

def test_corrupt_txn_journal_blocks(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "paper_transaction_journal.json").write_text("{{{broken")
    spec = RUNTIME_SCHEMA_SPECS["paper_transaction_journal.json"]
    result = validate_runtime_file(data_dir / "paper_transaction_journal.json", spec, today=_today())
    assert result.severity == ENTRY_BLOCKING
    assert result.valid_schema is False


# -- 11. pending incomplete journal blocks --

def test_pending_incomplete_journal_blocks(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("paper_transaction_journal.json", {
        "transaction_id": "TXN-TEST",
        "status": "PENDING",
        "symbol": "RELIANCE",
        "direction": "BUY",
        "order_id": "ORD-TEST",
        "position_id": "POS-TEST",
    })
    spec = RUNTIME_SCHEMA_SPECS["paper_transaction_journal.json"]
    result = validate_runtime_file(data_dir / "paper_transaction_journal.json", spec, today=_today())
    assert result.valid_schema is True
    assert result.severity == OK

    out = validate_runtime_state(data_dir, today=_today())
    jr = out["paper_transaction_journal.json"]
    assert jr.valid_schema is False
    assert any("PENDING_JOURNAL_NO_MATCHING_FILES" in b for b in jr.blockers)


def test_projection_only_committed_transaction_journal_marker_is_non_blocking(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    storage.write_json(
        "paper_transaction_journal.json",
        {
            "status": "COMMITTED",
            "json_authority": "PROJECTION_ONLY",
            "canonical_generation": "generation-1",
        },
    )

    out = validate_runtime_state(data_dir, today=_today())
    jr = out["paper_transaction_journal.json"]

    assert jr.valid_schema is True
    assert jr.severity == OK
    assert jr.blockers == []


def test_non_projection_committed_transaction_journal_still_requires_transaction_id(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    storage.write_json("paper_transaction_journal.json", {"status": "COMMITTED"})

    out = validate_runtime_state(data_dir, today=_today())
    jr = out["paper_transaction_journal.json"]

    assert jr.valid_schema is False
    assert jr.severity == ENTRY_BLOCKING
    assert any("transaction_id" in blocker for blocker in jr.blockers)


# -- 12. daily_state stale date produces warning or blocker --

def test_daily_state_stale_date(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("daily_state.json", {"date": "2020-01-01", "trades": 0, "realized_pnl": 0, "halted": False})
    spec = RUNTIME_SCHEMA_SPECS["daily_state.json"]
    result = validate_runtime_file(data_dir / "daily_state.json", spec, today=_today())
    assert result.trading_date_status == "STALE_DATE"
    assert result.blockers == []
    assert any("STALE_SCHEMA_DIAGNOSTIC_ONLY" in w for w in result.warnings)
    assert result.severity == WARNING
    assert result.can_block_today is False
    assert result.can_greenlight_today is False
    assert result.diagnostic_only is True


# -- 13. missing daily_state rebuild dry-run reports action but does not write --

def test_missing_daily_state_dry_run(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "daily_state.json").unlink(missing_ok=True)
    spec = RUNTIME_SCHEMA_SPECS["daily_state.json"]
    result = validate_runtime_file(data_dir / "daily_state.json", spec, today=_today())
    assert result.safe_to_recover is True

    rec_result = recover_runtime_file(data_dir / "daily_state.json", spec, result, dry_run=True)
    assert rec_result.success is True
    assert rec_result.dry_run is True
    assert rec_result.action_taken == "DRY_RUN"
    assert not (data_dir / "daily_state.json").exists()


# -- 14. recovery creates backup before overwrite in tmp_path --

def test_recovery_creates_backup(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    today = _today()
    storage.write_json("daily_state.json", {"date": today, "trades": 0, "realized_pnl": 0, "halted": False})
    backup_dir = data_dir / "schema_backups"
    spec = RUNTIME_SCHEMA_SPECS["daily_state.json"]
    (data_dir / "daily_state.json").write_text("{corrupt}")
    result = validate_runtime_file(data_dir / "daily_state.json", spec, today=today)
    assert result.safe_to_recover is True

    rec_result = recover_runtime_file(data_dir / "daily_state.json", spec, result, backup_dir=backup_dir, dry_run=False)
    assert rec_result.success is True
    assert rec_result.action_taken == "REBUILT"
    assert rec_result.backup_path != ""
    assert Path(rec_result.backup_path).exists()


# -- 15. recovery validates replacement JSON --

def test_recovery_validates_replacement(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "daily_state.json").unlink(missing_ok=True)
    spec = RUNTIME_SCHEMA_SPECS["daily_state.json"]
    result = validate_runtime_file(data_dir / "daily_state.json", spec, today=_today())
    rec_result = recover_runtime_file(data_dir / "daily_state.json", spec, result, dry_run=False)
    assert rec_result.success is True
    from pathlib import Path as P
    import json
    raw = json.loads(P(rec_result.backup_path).read_text()) if rec_result.backup_path and P(rec_result.backup_path).exists() else {}
    assert json.loads((data_dir / "daily_state.json").read_text())["date"] == _today()


# -- 16. recovery refuses unsafe true flag records --

def test_recovery_refuses_unsafe(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "TCS", "status": "FILLED", "real_broker_order_path_called": True}])
    spec = RUNTIME_SCHEMA_SPECS["orders.json"]
    result = validate_runtime_file(data_dir / "orders.json", spec, today=_today())
    assert result.safe_to_recover is False
    rec_result = recover_runtime_file(data_dir / "orders.json", spec, result, dry_run=False)
    assert rec_result.success is False
    assert rec_result.action_taken == "BLOCKED"
    raw = storage.read_json("orders.json", [])
    assert raw[0]["real_broker_order_path_called"] is True


# -- 17. mode_state LIVE/unsafe mode blocks --

def test_mode_state_live_blocks(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("mode_state.json", {"TRADING_MODE": "LIVE"})
    out = validate_runtime_state(data_dir, today=_today())
    mr = out["mode_state.json"]
    assert mr.severity == CRITICAL
    assert mr.valid_schema is False
    assert any(BLOCKER_LIVE_MODE_UNSAFE in b for b in mr.blockers)


# -- 18. provider state corrupt blocks or reports unusable --

def test_provider_state_corrupt_handled(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "dhan_provider_state.json").write_text("{corrupt")
    spec = RUNTIME_SCHEMA_SPECS["dhan_provider_state.json"]
    result = validate_runtime_file(data_dir / "dhan_provider_state.json", spec, today=_today())
    assert result.valid_schema is False
    assert any(BLOCKER_INVALID_JSON in b for b in result.blockers)
    assert result.severity == WARNING or result.severity == CRITICAL


# -- 19. Final30 corrupt/missing locked file blocks entries --

def test_final30_corrupt_blocks(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "final_30_today.json").write_text("{{{bad")
    spec = RUNTIME_SCHEMA_SPECS["final_30_today.json"]
    result = validate_runtime_file(data_dir / "final_30_today.json", spec, today=_today())
    assert result.severity == ENTRY_BLOCKING
    assert result.valid_schema is False


def test_final30_missing_blocks(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "final_30_today.json").unlink(missing_ok=True)
    spec = RUNTIME_SCHEMA_SPECS["final_30_today.json"]
    result = validate_runtime_file(data_dir / "final_30_today.json", spec, today=_today())
    assert result.severity == ENTRY_BLOCKING
    assert any(BLOCKER_MISSING_CRITICAL in b for b in result.blockers)
    assert result.recovery_action == RECOVERY_BLOCK_ONLY


# -- 20. state_guard.safety_blockers includes schema blocker --

def test_state_guard_includes_schema_blockers(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    (data_dir / "final_30_today.json").write_text("{{{bad")
    import app.runtime_contradictions as runtime_contradictions
    from app.state_guard import safety_blockers

    monkeypatch.setattr(runtime_contradictions, "collect_runtime_facts", lambda cfg=None: {})
    monkeypatch.setattr(runtime_contradictions, "detect_runtime_contradictions", lambda _facts: [])
    monkeypatch.setattr(runtime_contradictions, "runtime_contradiction_blockers", lambda _items: [])

    blockers = safety_blockers(SimpleNamespace(trading_mode="PAPER", allow_live_trading=False, dhan_live_order_enabled=False))
    schema_blockers_found = [b for b in blockers if "RUNTIME_SCHEMA" in b]
    assert len(schema_blockers_found) > 0, f"No schema blockers found in: {blockers}"


# -- 21. runtime_guard.check_paper_safety includes schema blocker --

def test_runtime_guard_includes_schema_blockers(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "final_30_today.json").write_text("{{{bad")
    import app.runtime_contradictions as runtime_contradictions
    from app.runtime_guard import check_paper_safety

    monkeypatch.setattr(runtime_contradictions, "collect_runtime_facts", lambda cfg=None: {})
    monkeypatch.setattr(runtime_contradictions, "detect_runtime_contradictions", lambda _facts: [])
    monkeypatch.setattr(runtime_contradictions, "runtime_contradiction_blockers", lambda _items: [])

    out = check_paper_safety()
    assert out["safe"] is False
    assert len(out["runtime_schema_blockers"]) > 0


# -- 22. state_guard.safety_blockers includes CRITICAL schema blocker --

def test_safety_blockers_include_schema_blocker_on_corrupt_final30(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    (data_dir / "final_30_today.json").write_text("{{{bad")
    import app.runtime_contradictions as runtime_contradictions
    from app.state_guard import safety_blockers
    from types import SimpleNamespace

    monkeypatch.setattr(runtime_contradictions, "collect_runtime_facts", lambda cfg=None: {})
    monkeypatch.setattr(runtime_contradictions, "detect_runtime_contradictions", lambda _facts: [])
    monkeypatch.setattr(runtime_contradictions, "runtime_contradiction_blockers", lambda _items: [])

    out = safety_blockers(SimpleNamespace(trading_mode="PAPER", allow_live_trading=False, dhan_live_order_enabled=False))
    assert any("RUNTIME_SCHEMA" in b for b in out), f"Expected schema blocker in: {out}"


# -- 23. tests do not mutate real data/*.json --

def test_no_mutate_real_data(monkeypatch, tmp_path):
    from pathlib import Path as P2
    import os
    real_data = P2(os.path.dirname(storage.__file__)).parent / "data"
    def durable_entries(path):
        return {
            item
            for item in path.iterdir()
            if not (item.name.startswith(".") and item.name.endswith(".tmp"))
        }
    originals = set()
    if real_data.exists():
        originals = durable_entries(real_data)
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    out = validate_runtime_state(tmp_path, today=_today())
    assert "orders.json" in out
    after = set()
    if real_data.exists():
        after = durable_entries(real_data)
    assert originals == after


# -- 24. dry_run=True never writes files --

def test_dry_run_never_writes(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "daily_state.json").unlink(missing_ok=True)
    spec = RUNTIME_SCHEMA_SPECS["daily_state.json"]
    result = validate_runtime_file(data_dir / "daily_state.json", spec, today=_today())
    rec_result = recover_runtime_file(data_dir / "daily_state.json", spec, result, dry_run=True)
    assert rec_result.dry_run is True
    assert not (data_dir / "daily_state.json").exists()


def test_dry_run_existing_corrupt_file_does_not_create_backup(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    backup_dir = data_dir / "schema_backups"
    (data_dir / "daily_state.json").write_text("{corrupt}")
    spec = RUNTIME_SCHEMA_SPECS["daily_state.json"]
    result = validate_runtime_file(data_dir / "daily_state.json", spec, today=_today())

    rec_result = recover_runtime_file(data_dir / "daily_state.json", spec, result, backup_dir=backup_dir, dry_run=True)

    assert rec_result.success is True
    assert rec_result.dry_run is True
    assert rec_result.action_taken == "DRY_RUN"
    assert not backup_dir.exists()
    assert (data_dir / "daily_state.json").read_text() == "{corrupt}"


def test_missing_journal_with_orphan_order_blocks(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "paper_transaction_journal.json").unlink(missing_ok=True)
    storage.write_json("orders.json", [{"order_id": "ORPHAN", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [])

    out = validate_runtime_state(data_dir, today=_today())
    jr = out["paper_transaction_journal.json"]

    assert jr.severity == ENTRY_BLOCKING
    assert jr.valid_schema is False
    assert any("MISSING_JOURNAL_ORDER_WITHOUT_POSITION" in b for b in jr.blockers)
    assert jr.safe_to_recover is False


def test_missing_journal_with_consistent_open_position_is_safe(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "paper_transaction_journal.json").unlink(missing_ok=True)
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "RELIANCE", "status": "FILLED"}])
    storage.write_json("positions.json", [{"position_id": "P1", "symbol": "RELIANCE", "status": "OPEN", "direction": "BUY"}])
    storage.write_json("final_30_today.json", {"date": _today(), "status": "FINAL30_LOCKED", "final_30_lock_status": "LOCKED"})

    out = validate_runtime_state(data_dir, today=_today())
    jr = out["paper_transaction_journal.json"]

    assert jr.severity == OK
    assert jr.valid_schema is True
    assert jr.blockers == []


# -- 25. dry_run=False writes only to tmp_path and creates backup --

def test_dry_run_false_writes_and_backup(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    today = _today()
    storage.write_json("daily_state.json", {"date": today, "trades": 0, "realized_pnl": 0, "halted": False})
    (data_dir / "daily_state.json").write_text("{corrupt}")
    backup_dir = data_dir / "schema_backups"
    spec = RUNTIME_SCHEMA_SPECS["daily_state.json"]
    result = validate_runtime_file(data_dir / "daily_state.json", spec, today=today)
    rec_result = recover_runtime_file(data_dir / "daily_state.json", spec, result, backup_dir=backup_dir, dry_run=False)
    assert rec_result.success is True, f"Recovery failed: {rec_result.summary}"
    assert rec_result.dry_run is False
    assert Path(rec_result.backup_path).exists()
    raw = storage.read_json("daily_state.json", {})
    assert raw["date"] == today

    # Confirm real data not touched
    from pathlib import Path as P3
    import os
    real_data = P3(os.path.dirname(storage.__file__)).parent / "data"
    if real_data.exists():
        for f in ("orders.json", "positions.json", "daily_state.json"):
            real_path = real_data / f
            if real_path.exists():
                import json
                content = json.loads(real_path.read_text())
                if isinstance(content, dict):
                    assert content.get("TRADING_MODE", "PAPER") == "PAPER"


# -- Additional: runtime_schema_summary returns correct counts --

def test_schema_summary_counts(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    storage.write_json("daily_state.json", {"date": _today(), "trades": 0, "realized_pnl": 0, "halted": False})
    (data_dir / "final_30_today.json").write_text("{{{bad")
    summary = runtime_schema_summary(data_dir, today=_today())
    assert summary["blocking_count"] >= 1
    assert summary["ok_count"] >= 2
    assert len(summary["blockers"]) > 0


# -- Additional: runtime_schema_blockers returns list --

def test_schema_blockers_function(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    (data_dir / "final_30_today.json").write_text("bad")
    blockers = runtime_schema_blockers(data_dir, today=_today())
    assert len(blockers) > 0
    assert any("RUNTIME_SCHEMA" in b for b in blockers)
    assert all(isinstance(b, str) for b in blockers)


# -- Additional: validate_runtime_state handles clean state --

def test_validate_runtime_state_clean(monkeypatch, tmp_path):
    data_dir = _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [])
    storage.write_json("positions.json", [])
    storage.write_json("daily_state.json", {"date": _today(), "trades": 0, "realized_pnl": 0, "halted": False})
    storage.write_json("mode_state.json", {"TRADING_MODE": "PAPER"})
    storage.write_json("final_30_today.json", {"date": _today(), "status": "FINAL30_LOCKED", "final_30_lock_status": "LOCKED"})
    storage.write_json("paper_transaction_journal.json", {"transaction_id": "NONE", "status": "COMMITTED"})
    out = validate_runtime_state(data_dir, today=_today())
    blocking = [r for r in out.values() if r.severity in (ENTRY_BLOCKING, CRITICAL)]
    assert len(blocking) == 0, f"Unexpected blockers: {[r.blockers for r in blocking]}"
