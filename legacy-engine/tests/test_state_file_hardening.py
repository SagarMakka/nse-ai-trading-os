from __future__ import annotations

from types import SimpleNamespace
import json

from app import storage
from app.risk_engine import validate


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def _cfg(**overrides):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "paper_max_open_positions": 10,
        "paper_max_trades_per_day": 10,
        "max_open_positions": 1,
        "max_trades_per_day": 3,
        "max_daily_loss": 1500.0,
        "max_risk_per_trade": 500.0,
        "min_confidence": 70,
        "min_rr": 1.2,
        "nse_no_new_entries_after_ist": "15:10",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _candidate():
    return {
        "symbol": "INFY",
        "direction": "BUY",
        "entry_price": 100.0,
        "stop_loss": 99.0,
        "target": 102.0,
        "confidence": 80,
        "rr": 2.0,
    }


def test_atomic_write_creates_backup_and_recovers_corrupt_non_critical_json(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("learning_records.json", [{"event": "before"}])
    storage.write_json("learning_records.json", [{"event": "after"}])
    (tmp_path / "learning_records.json").write_text("{bad json")

    recovered = storage.read_json("learning_records.json", [])

    assert recovered == [{"event": "before"}]
    assert storage.state_file_health()["state_file_health"] == "CORRUPT_RECOVERED"
    assert storage.read_json("learning_records.json", []) == [{"event": "before"}]


def test_corrupt_critical_state_without_backup_blocks_trading(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    backup = tmp_path / "backups" / "orders.json.bak"
    backup.unlink(missing_ok=True)
    (tmp_path / "orders.json").write_text("{bad json")

    block = storage.critical_state_blocker()
    decision = validate(_candidate(), {"market_open": True, "session": "OPEN"}, _cfg())

    assert block["blocked"] is True
    assert "orders.json" in block["files"]
    assert decision["approved"] is False
    assert decision["reason"] == "STATE_FILE_CORRUPT_BLOCK_TRADING"


def test_corrupt_critical_state_with_backup_still_blocks_trading(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "OLD", "status": "FILLED"}])
    storage.write_json("orders.json", [])
    (tmp_path / "orders.json").write_text("{bad json")

    recovered = storage.read_json("orders.json", [])
    block = storage.critical_state_blocker()
    decision = validate(_candidate(), {"market_open": True, "session": "OPEN"}, _cfg())

    assert recovered == []
    assert block["blocked"] is True
    assert "orders.json" in block["files"]
    assert decision["approved"] is False
    assert decision["reason"] == "STATE_FILE_CORRUPT_BLOCK_TRADING"


def test_preflight_reports_state_file_health(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.preflight_cli as cli

    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "load_config", lambda: _cfg())
    monkeypatch.setattr(cli, "preflight_matrix", lambda include_live=False: {"blockers": [], "calendar_status": "POST_MARKET", "provider_status": "MARKET_CLOSED", "data_freshness_status": "BLOCKED", "position_monitor_ready": True, "open_positions_count": 0})
    monkeypatch.setattr(cli, "auto_healer_section", lambda: {"auto_healer_status": "NOT_CHECKED"})

    report = cli.build_report()

    assert "preflight_status" in report
    assert report["state_file_health"] in {"OK", "CORRUPT_RECOVERED"}
    assert report["live_order_enabled"] is False
    assert report["allow_live_trading"] is False
    assert report["real_broker_order_path_called"] is False


def test_canonical_projection_files_are_not_default_rebuilt_by_unrelated_write(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    (tmp_path / storage.CANONICAL_EXECUTION_ACTIVATION_MARKER).write_text(
        json.dumps({"status": "ACTIVE"}),
        encoding="utf-8",
    )

    storage.write_json("mode_state.json", {"TRADING_MODE": "PAPER"})

    assert storage.read_json("mode_state.json", {}) == {"TRADING_MODE": "PAPER"}
    assert not (tmp_path / "daily_state.json").exists()
    assert not (tmp_path / "orders.json").exists()


def test_direct_non_projector_daily_state_write_remains_blocked(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    (tmp_path / storage.CANONICAL_EXECUTION_ACTIVATION_MARKER).write_text(
        json.dumps({"status": "ACTIVE"}),
        encoding="utf-8",
    )

    try:
        storage.write_json("daily_state.json", {"date": "2026-07-30"})
    except storage.StateRootSafetyError as exc:
        assert "canonical execution projection is read-only outside projector: daily_state.json" in str(exc)
    else:
        raise AssertionError("daily_state.json write must be projector-only")


def test_read_status_missing_canonical_projection_is_non_mutating(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    (tmp_path / storage.CANONICAL_EXECUTION_ACTIVATION_MARKER).write_text(
        json.dumps({"status": "ACTIVE"}),
        encoding="utf-8",
    )

    marker_before = (tmp_path / storage.CANONICAL_EXECUTION_ACTIVATION_MARKER).read_text(encoding="utf-8")
    observed = storage.read_json("daily_state.json", {"missing": True})

    assert observed == {"missing": True}
    assert (tmp_path / storage.CANONICAL_EXECUTION_ACTIVATION_MARKER).read_text(encoding="utf-8") == marker_before
    assert not (tmp_path / "daily_state.json").exists()
    assert not (tmp_path / "orders.json").exists()
