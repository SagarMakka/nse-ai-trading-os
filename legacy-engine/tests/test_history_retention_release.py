from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import storage


def _tmp_state(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def test_history_pagination_bounds_war_room_audit(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.war_room_os import audit

    storage.write_json("war_room_audit.json", [{"n": i} for i in range(10)])
    out = audit(limit=3, offset=4)

    assert out["audit"] == [{"n": 4}, {"n": 5}, {"n": 6}]
    assert out["pagination"]["audit"]["bounded"] is True
    assert out["pagination"]["audit"]["next_offset"] == 7


def test_api_history_endpoint_is_paginated(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.api_server import audit

    storage.write_json("audit_log.json", [{"n": i} for i in range(6)])

    out = audit(limit=2, offset=3)

    assert out["items"] == [{"n": 3}, {"n": 4}]
    assert out["limit"] == 2
    assert out["offset"] == 3
    assert out["has_more"] is True


def test_compaction_dry_run_preserves_current_history(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.history_retention import compact_json_history

    rows = [{"n": i} for i in range(1005)]
    storage.write_json("war_room_audit.json", rows)

    out = compact_json_history("war_room_audit.json", keep_last=1000, dry_run=True)

    assert out["status"] == "WOULD_COMPACT"
    assert out["remove_count"] == 5
    assert storage.read_json("war_room_audit.json", []) == rows


def test_compaction_apply_preserves_required_tail_and_archives(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.history_retention import compact_json_history

    rows = [{"n": i} for i in range(1005)]
    storage.write_json("war_room_audit.json", rows)
    archive_dir = tmp_path / "archives"

    out = compact_json_history("war_room_audit.json", keep_last=1000, dry_run=False, archive_dir=archive_dir)

    assert out["status"] == "COMPACTED"
    assert storage.read_json("war_room_audit.json", []) == rows[-1000:]
    archives = list(archive_dir.glob("war_room_audit.json.*.archive"))
    assert len(archives) == 1
    assert json.loads(archives[0].read_text()) == rows


def test_compaction_respects_existing_generation_lock(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.history_retention import compact_json_history

    storage.write_json("war_room_audit.json", [{"n": i} for i in range(1005)])
    (tmp_path / "history_compaction.lock").write_text("active-writer\n")

    out = compact_json_history("war_room_audit.json", keep_last=1000, dry_run=False, archive_dir=tmp_path / "archives")

    assert out["status"] == "BLOCKED_COMPACTION_LOCKED"
    assert len(storage.read_json("war_room_audit.json", [])) == 1005


def test_jsonl_tail_reader_is_bounded(tmp_path):
    from app.history_retention import tail_jsonl_path

    path = tmp_path / "paper_session_cycles.jsonl"
    path.write_text("\n".join(json.dumps({"n": i}) for i in range(20)) + "\n")

    assert tail_jsonl_path(path, limit=4) == [{"n": 16}, {"n": 17}, {"n": 18}, {"n": 19}]


def test_history_page_reports_explicit_limit_cap(monkeypatch, tmp_path):
    _tmp_state(monkeypatch, tmp_path)
    from app.history_retention import read_json_history_page

    storage.write_json("audit_log.json", [{"n": i} for i in range(10)])

    out = read_json_history_page("audit_log.json", limit=5_000, offset=0)

    assert out["limit"] == 500
    assert out["requested_limit"] == 5_000
    assert out["max_limit"] == 500
    assert out["limit_capped"] is True


def test_reconciliation_report_writer_rejects_symlink_escape(tmp_path):
    from app.execution_state_reconciliation import write_report

    approved_root = tmp_path / "reports"
    approved_root.mkdir()
    outside = tmp_path / "outside.json"
    link = approved_root / "report.json"
    link.symlink_to(outside)

    with pytest.raises(ValueError, match="REPORT_PATH_UNSAFE"):
        write_report(link, {"status": "SHOULD_NOT_WRITE"}, approved_root=approved_root)

    assert not outside.exists()


def test_dhan_instrument_index_cache_is_created_and_reused(monkeypatch, tmp_path):
    import app.instruments as instruments

    master = tmp_path / "dhan_api_scrip_master.csv"
    master.write_text(
        "SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME\n"
        "NSE,E,1002,INFY-EQ,EQUITY\n"
    )
    monkeypatch.setattr(instruments, "MASTER_PATH", master)
    first = instruments.find_security_ids(["INFY"])
    index_path = master.with_suffix(master.suffix + ".index.json")

    assert first["mapping"] == {"INFY": "1002"}
    assert index_path.exists()
    monkeypatch.setattr(instruments, "build_master_index", lambda *a, **k: (_ for _ in ()).throw(AssertionError("index should be reused")))
    second = instruments.find_security_ids(["INFY"])
    assert second["indexed_cache_used"] is True


def test_startup_dependency_repair_makes_no_package_manager_call(monkeypatch):
    import app.autofix_engine as autofix

    monkeypatch.setattr(autofix, "_run", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("pip must not run")))

    out = autofix.install_websocket_client()

    assert out.status == "REPAIR_NEEDED"
    assert "does not install dependencies" in out.message


def test_release_manifest_reproducibility_check_passes():
    from scripts.verify_release_manifest import build_manifest

    manifest = build_manifest()

    assert manifest["status"] == "OK"
    assert {row["name"] for row in manifest["packages"]} >= {"fastapi", "requests", "websocket-client"}


def test_release_manifest_binds_exact_interpreter():
    import hashlib
    import sys

    from scripts.verify_release_manifest import build_manifest

    manifest = build_manifest()
    interpreter = Path(sys.executable).resolve()

    assert manifest["python_executable"] == str(interpreter)
    assert manifest["python_executable_sha256"] == hashlib.sha256(interpreter.read_bytes()).hexdigest()
    assert manifest["python_version_runtime"] == sys.version


def test_retention_dry_run_does_not_mutate_repository_data(production_data_hash):
    from app.history_retention import retention_plan

    before = production_data_hash()
    out = retention_plan()
    after = production_data_hash()

    assert out["automatic_deletion"] is False
    assert before == after
