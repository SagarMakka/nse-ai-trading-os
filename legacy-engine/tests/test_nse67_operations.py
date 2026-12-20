from __future__ import annotations

import json
import io
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import storage


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def _cfg(**overrides):
    base = dict(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_client_id="secret-client",
        dhan_access_token="header.payload.signature",
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        dhan_order_type="MARKET",
        live_approval_code="",
        data_provider="DHAN",
        symbols=["RELIANCE", "INFY"],
        max_trades_per_day=3,
        max_open_positions=1,
        max_daily_loss=1500.0,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_checkpoint_backup_excludes_venv_and_does_not_print_secrets(tmp_path, capsys):
    import scripts.checkpoint_backup as backup

    out = backup.create_backup("unit-test", tmp_path)
    assert out.exists()
    with tarfile.open(out, "r:gz") as tar:
        names = tar.getnames()
    assert not any(name.startswith("venv/") for name in names)
    assert not any("__pycache__" in name for name in names)
    assert not any(Path(name).name.startswith(".env") for name in names)
    backup.main(["--label", "unit-test", "--backup-dir", str(tmp_path)])
    printed = capsys.readouterr().out
    assert "secret-token" not in printed
    assert "DHAN_ACCESS_TOKEN" not in printed
    assert "restore_command" in printed


def test_rollback_dry_run_requires_confirm_and_does_not_modify(tmp_path, monkeypatch):
    import scripts.checkpoint_backup as backup
    import scripts.rollback_restore as rollback

    marker = Path("/root/nse-trading-engine/data/mode_state.json")
    before = marker.read_text() if marker.exists() else ""
    archive = backup.create_backup("rollback-test", tmp_path)
    out = rollback.restore(archive, confirm=False)
    after = marker.read_text() if marker.exists() else ""
    assert out["status"] == "DRY_RUN"
    assert out["modified"] is False
    assert before == after


def test_rollback_cli_rejects_dry_run_with_confirm(tmp_path):
    import scripts.rollback_restore as rollback

    with pytest.raises(SystemExit) as exc:
        rollback.main([
            "--backup",
            str(tmp_path / "unused.tar.gz"),
            "--dry-run",
            "--confirm",
        ])

    assert exc.value.code == 2


def test_rollback_rejects_sibling_prefix_tar_escape(tmp_path):
    import scripts.rollback_restore as rollback

    archive = tmp_path / "evil.tar.gz"
    payload = b"escape"
    info = tarfile.TarInfo("../nse-trading-engine-evil/pwned.txt")
    info.size = len(payload)
    with tarfile.open(archive, "w:gz") as tar:
        tar.addfile(info, io.BytesIO(payload))

    with pytest.raises(RuntimeError, match="Unsafe backup member path"):
        rollback.restore(archive, confirm=False)


def test_rollback_confirm_blocks_when_engine_stop_fails(tmp_path, monkeypatch):
    import scripts.rollback_restore as rollback

    restore_root = tmp_path / "restore-root"
    restore_root.mkdir()
    archive = tmp_path / "safe.tar.gz"
    payload = b'{"TRADING_MODE":"PAPER"}'
    info = tarfile.TarInfo("data/mode_state.json")
    info.size = len(payload)
    with tarfile.open(archive, "w:gz") as tar:
        tar.addfile(info, io.BytesIO(payload))

    monkeypatch.setattr(rollback, "ROOT", restore_root)
    monkeypatch.setattr(
        rollback.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=1, stdout="", stderr="stop failed"),
    )

    out = rollback.restore(archive, confirm=True)

    assert out["status"] == "BLOCKED"
    assert out["reason"] == "ENGINE_STOP_FAILED"
    assert not (restore_root / "data" / "mode_state.json").exists()


def test_checkpoint_backup_excludes_mutable_runtime_state(tmp_path, monkeypatch):
    import scripts.checkpoint_backup as backup

    repo = tmp_path / "repo"
    (repo / "app").mkdir(parents=True)
    (repo / "data").mkdir()
    (repo / "logs").mkdir()
    (repo / "app" / "safe.py").write_text("print('safe')\n", encoding="utf-8")
    (repo / "data" / "execution_lifecycle.sqlite").write_bytes(b"sqlite")
    (repo / "data" / "execution_lifecycle.sqlite-wal").write_bytes(b"wal")
    (repo / "data" / "execution_lifecycle.sqlite-shm").write_bytes(b"shm")
    (repo / "logs" / "runtime.log").write_text("runtime log\n", encoding="utf-8")
    monkeypatch.setattr(backup, "ROOT", repo)

    archive = backup.create_backup("mutable-runtime", tmp_path / "backups")

    with tarfile.open(archive, "r:gz") as tar:
        names = set(tar.getnames())
    assert "app/safe.py" in names
    assert "data/execution_lifecycle.sqlite" not in names
    assert "data/execution_lifecycle.sqlite-wal" not in names
    assert "data/execution_lifecycle.sqlite-shm" not in names
    assert "logs/runtime.log" not in names


def test_dhan_budget_status_reads_local_state_only(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.dhan_budget_status as budget
    import app.dhan_market_data as dhan

    monkeypatch.setattr(budget, "load_config", lambda: _cfg())
    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("Dhan called")))
    storage.write_json("dhan_provider_state.json", {"request_count_current_minute": 1, "request_count_current_day": 2})
    out = budget.build_status()
    assert out["request_count_current_minute"] == 1
    assert out["dhan_call_attempted"] is False


def test_market_open_canary_does_not_call_dhan_when_market_closed(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.market_open_canary as canary

    monkeypatch.setattr(canary, "load_config", lambda: _cfg())
    monkeypatch.setattr(canary, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "WEEKEND_CLOSED", "market_open": False})
    monkeypatch.setattr(canary, "get_dhan_ltp_snapshot", lambda *a, **k: (_ for _ in ()).throw(AssertionError("Dhan called")))
    out = canary.run_canary(10)
    assert out["final_verdict"] == "WAIT_FOR_MARKET_OPEN"
    assert out["dhan_request_attempted"] is False


def test_market_open_canary_makes_one_guarded_ltp_call(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.market_open_canary as canary

    cfg = _cfg()
    calls = {"count": 0}
    monkeypatch.setattr(canary, "load_config", lambda: cfg)
    monkeypatch.setattr(canary, "calendar_status", lambda _segment="NSE_EQ": {"calendar_status": "MARKET_OPEN", "market_open": True})
    monkeypatch.setattr(canary, "data_status", lambda _cfg: {"cooldown_active": False, "provider_status": "OK"})
    monkeypatch.setattr(canary, "resolve_dynamic_universe", lambda _cfg, min_symbols, max_symbols: {"symbols": ["RELIANCE", "INFY"]})

    def _ltp(symbols, cfg, force_refresh=False):
        calls["count"] += 1
        return {"provider_status": "OK", "prices": {s: 100.0 for s in symbols}}

    monkeypatch.setattr(canary, "get_dhan_ltp_snapshot", _ltp)
    out = canary.run_canary(10)
    assert calls["count"] == 1
    assert out["dhan_request_attempted"] is True
    assert out["final_verdict"] in {"CANARY_DATA_PARTIAL", "CANARY_DATA_OK"}


def test_eod_reconcile_reads_local_state_only(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.eod_paper_reconcile as eod

    monkeypatch.setattr(eod, "load_config", lambda: _cfg())
    storage.write_json("orders.json", [{"mode": "PAPER", "status": "CLOSED", "created_at": "2099-01-01T00:00:00+00:00"}])
    storage.write_json("positions.json", [{"mode": "PAPER", "status": "CLOSED", "pnl": 12.5}])
    out = eod.reconcile()
    assert out["dhan_call_attempted"] is False
    assert out["broker_call_attempted"] is False
    assert out["closed_positions_count"] == 1
    assert out["live_flags"]["live_not_allowed"] is True


@pytest.mark.allow_subprocess("multiprocessing")
@pytest.mark.allow_subprocess("multiprocessing")
def test_status_summary_preserves_paper_and_does_not_call_dhan(monkeypatch, tmp_path, capsys):
    _tmp_data(monkeypatch, tmp_path)
    import scripts.status_summary as summary
    import app.dhan_market_data as dhan

    monkeypatch.setattr(dhan.requests, "post", lambda *a, **k: (_ for _ in ()).throw(AssertionError("Dhan called")))
    storage.write_json("mode_state.json", {"TRADING_MODE": "PAPER"})
    storage.write_json("war_room_paper_auto_approval.json", {"enabled": False})
    rc = summary.main()
    printed = capsys.readouterr().out
    assert rc == 0
    parsed = json.loads(printed)
    assert parsed["mode"] == "PAPER"
    assert parsed["paper_auto_approval"] == "STOPPED"
    assert "secret-token" not in printed


def test_monday_validation_next_action_is_not_ambiguous():
    import scripts.monday_market_validation as monday

    out = monday._next_action(
        {"calendar_status": "MARKET_OPEN", "final_preflight_status": "PAPER_PREFLIGHT_READY"},
        {},
        {"paper_readiness_status": "PAPER_ORDER_READY"},
    )

    assert out == "PAPER_ORDER_READY"
    assert out != "PAPER_ORDER_READY_DRY_RUN_REQUIRED"
