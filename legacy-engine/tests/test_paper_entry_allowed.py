from __future__ import annotations

from types import SimpleNamespace

from app import storage
from app.paper_auto_approval_state import AMBIGUOUS_BLOCKED, RUNNING_DATE_SCOPED, canonical_paper_auto_approval
from app.state_guard import paper_entry_allowed


def _cfg(**kwargs):
    base = {
        "trading_mode": "PAPER",
        "allow_live_trading": False,
        "dhan_live_order_enabled": False,
        "paper_auto_approval": True,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def _mock_active_paper_session(monkeypatch):
    import app.paper_runtime_lifecycle as paper_runtime_lifecycle
    import app.paper_session_control as paper_session_control
    import app.runtime_guard as runtime_guard

    monkeypatch.setattr(paper_runtime_lifecycle, "_detect_process_active", lambda: True)
    monkeypatch.setattr(paper_runtime_lifecycle, "_detect_tmux_active", lambda: True)
    monkeypatch.setattr(paper_session_control, "canonical_paper_session_active", lambda: True)
    monkeypatch.setattr(paper_session_control, "paper_session_pid_active", lambda: True)
    monkeypatch.setattr(paper_session_control, "tmux_session_exists", lambda name: True)
    monkeypatch.setattr(runtime_guard, "legacy_tmux_session_names", lambda: [])


def _write_active_paper_session_state():
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    now = datetime.now(timezone.utc).isoformat()
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json(
        "paper_session_state.json",
        {
            "date": today,
            "status": "PAPER_SESSION_RUNNING",
            "timestamp": now,
            "updated_at": now,
            "paper_only": True,
            "live_order_enabled": False,
            "allow_live_trading": False,
            "real_broker_order_path_called": False,
            "credentials_printed": False,
        },
    )


def _install_broker_boundary(monkeypatch):
    import app.paper_broker as paper_broker
    import app.state_guard as state_guard

    original_paper_entry_allowed = state_guard.paper_entry_allowed

    cfg = SimpleNamespace(
        trading_mode="PAPER",
        allow_live_trading=False,
        dhan_live_order_enabled=False,
        dhan_exchange_segment="NSE_EQ",
        dhan_product_type="INTRADAY",
        min_rr=1.0,
        paper_max_open_positions=5,
        max_open_positions=5,
    )
    monkeypatch.setattr(paper_broker, "_load_entry_config", lambda: cfg)
    monkeypatch.setattr(
        paper_broker,
        "_current_market_status",
        lambda: {"market_open": True, "session": "OPEN", "calendar_status": "MARKET_OPEN", "time_ist": "10:00"},
    )
    monkeypatch.setattr(
        paper_broker,
        "_canonical_final30_entry_status",
        lambda *_args: {"ok": True, "status": "FINAL30_ENTRY_READY", "ready_count": 20, "minimum": 20},
    )
    monkeypatch.setattr(
        paper_broker,
        "_symbol_protection_status",
        lambda _cfg, candidate: {"ok": True, "status": "SYMBOL_PROTECTION_READY", "usable_for_entry": True, "usable_for_exit_monitor": True, "ltp": float(candidate["entry_price"])},
    )
    monkeypatch.setattr(
        paper_broker,
        "_monitor_ownership_status",
        lambda *_args: {"ok": True, "status": "MONITOR_OWNERSHIP_ESTABLISHED"},
    )
    monkeypatch.setattr(
        paper_broker,
        "_authoritative_risk_status",
        lambda *_args: {
            "approved": True,
            "reason": "Risk approved",
            "quantity": 10,
            "max_risk_per_trade": 1000.0,
            "current_exposure": 0.0,
            "max_total_exposure": 100000.0,
            "max_notional_per_trade": 100000.0,
            "paper_capital": 100000.0,
            "min_rr": 1.0,
        },
    )
    def broker_or_real_gate(*args, **kwargs):
        if args or kwargs.get("skip_contradictions") or kwargs.get("skip_lifecycle"):
            return original_paper_entry_allowed(*args, **kwargs)
        return {"safe": True, "paper_entry_allowed": True, "blockers": []}

    monkeypatch.setattr(state_guard, "paper_entry_allowed", broker_or_real_gate)


def _setup_clean(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [])
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json(
        "daily_state.json",
        {"date": today, "trades": 0, "paper_trades": 0, "realized_pnl": 0.0},
    )
    storage.write_json("final_30_today.json", {"date": today, "final_30_lock_status": "LOCKED"})
    _write_active_paper_session_state()
    _mock_active_paper_session(monkeypatch)
    _install_broker_boundary(monkeypatch)
    storage.write_json(
        "orders.json",
        [{"order_id": "ORDER-DUMMY", "symbol": "TCS", "direction": "BUY", "status": "CLOSED"}],
    )
    storage.write_json(
        "positions.json",
        [{"position_id": "ORDER-DUMMY", "order_id": "ORDER-DUMMY", "symbol": "TCS", "direction": "BUY", "status": "CLOSED"}],
    )
    storage.write_json(
        "paper_transaction_journal.json",
        {
            "status": "COMMITTED",
            "transaction_id": "TXN-DUMMY",
            "order_id": "ORDER-DUMMY",
            "position_id": "ORDER-DUMMY",
            "symbol": "TCS",
            "direction": "BUY",
        },
    )


def _setup_without_journal(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    storage.write_json("positions.json", [])
    storage.write_json("orders.json", [])
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json(
        "daily_state.json",
        {"date": today, "trades": 0, "paper_trades": 0, "realized_pnl": 0.0},
    )
    storage.write_json("final_30_today.json", {"date": today, "final_30_lock_status": "LOCKED"})
    _write_active_paper_session_state()
    _mock_active_paper_session(monkeypatch)
    _install_broker_boundary(monkeypatch)


# -- paper_entry_allowed() unit tests --


def test_paper_entry_allowed_safe_with_journal(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    gate = paper_entry_allowed(_cfg(), skip_contradictions=True)
    assert gate["safe"] is True
    assert gate["paper_entry_allowed"] is True
    assert gate["blockers"] == []


def test_paper_entry_allowed_safe_without_journal(monkeypatch, tmp_path):
    _setup_without_journal(monkeypatch, tmp_path)
    gate = paper_entry_allowed(_cfg(), skip_contradictions=True)
    assert gate["safe"] is True
    assert gate["paper_entry_allowed"] is True


def test_paper_entry_allowed_unsafe_live_flag(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    gate = paper_entry_allowed(_cfg(allow_live_trading=True))
    assert gate["safe"] is False
    assert "ALLOW_LIVE_TRADING_TRUE" in gate["blockers"]


def test_paper_entry_allowed_unsafe_live_order_enabled(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    gate = paper_entry_allowed(_cfg(dhan_live_order_enabled=True))
    assert gate["safe"] is False
    assert "LIVE_ORDER_ENABLED_TRUE" in gate["blockers"]


def test_paper_entry_allowed_unsafe_trading_mode(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    gate = paper_entry_allowed(_cfg(trading_mode="LIVE"))
    assert gate["safe"] is False
    assert "LIVE_NOT_ALLOWED_FALSE" in gate["blockers"]


def test_paper_entry_allowed_schema_blocker_stale_date(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    storage.write_json("final_30_today.json", {"date": "2000-01-01", "status": "LOCKED"})
    gate = paper_entry_allowed(_cfg())
    assert not any("RUNTIME_SCHEMA_STALE_TRADING_DATE" in b for b in gate["blockers"])
    diagnostics = gate.get("runtime_schema_diagnostics") or []
    final30 = next(
        (
            row
            for row in diagnostics
            if isinstance(row, dict) and row.get("file_name") == "final_30_today.json"
        ),
        {},
    )
    assert final30.get("freshness_class") == "PREVIOUS_SESSION"
    assert final30.get("can_block_today") is False
    assert final30.get("can_greenlight_today") is False


def test_paper_entry_allowed_schema_blocker_missing_file(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    import os
    final30 = tmp_path / "final_30_today.json"
    if final30.exists():
        final30.unlink()
    gate = paper_entry_allowed(_cfg(), skip_contradictions=True)
    assert gate["safe"] is False
    assert any("RUNTIME_SCHEMA_MISSING_CRITICAL" in b for b in gate["blockers"])


def test_paper_entry_allowed_transaction_blocker_failed(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    from datetime import datetime, timezone
    storage.write_json("paper_transaction_journal.json", {
        "transaction_id": "TXN-FAIL",
        "transaction_type": "PAPER_ENTRY_ORDER_POSITION",
        "status": "FAILED",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    })
    gate = paper_entry_allowed(_cfg())
    assert gate["safe"] is False
    assert any("PAPER_TRANSACTION" in b for b in gate["blockers"])


def test_paper_entry_allowed_transaction_blocker_pending_stale(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    from datetime import datetime, timezone
    storage.write_json("paper_transaction_journal.json", {
        "transaction_id": "TXN-PEND",
        "transaction_type": "PAPER_ENTRY_ORDER_POSITION",
        "status": "PENDING",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "order_id": "oid-missing",
        "position_id": "pid-missing",
    })
    gate = paper_entry_allowed(_cfg())
    assert gate["safe"] is False
    assert any("PAPER_TRANSACTION" in b for b in gate["blockers"])


def test_paper_entry_allowed_real_broker_path_unsafe(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    storage.write_json("positions.json", [{"symbol": "RELIANCE", "status": "OPEN", "real_broker_order_path_called": True}])
    gate = paper_entry_allowed(_cfg())
    assert gate["safe"] is False
    assert "REAL_BROKER_ORDER_PATH_CALLED_TRUE" in gate["blockers"]


def test_paper_entry_allowed_credentials_printed_unsafe(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    storage.write_json("orders.json", [{"order_id": "O1", "status": "FILLED", "credentials_printed": True}])
    gate = paper_entry_allowed(_cfg())
    assert gate["safe"] is False
    assert "CREDENTIALS_PRINTED_TRUE" in gate["blockers"]


def test_paper_entry_allowed_warning_contradiction_non_blocking():
    from app.runtime_contradictions import RuntimeContradiction, runtime_contradiction_blockers
    warnings = [
        RuntimeContradiction(code="CONTRADICTION_LEGACY_SESSION_WITH_CANONICAL", severity="WARNING", message="test", source_a="a", source_b="b"),
        RuntimeContradiction(code="CONTRADICTION_SCHEMA_BLOCKERS_WITH_TMUX_ACTIVE", severity="WARNING", message="test", source_a="a", source_b="b"),
    ]
    blockers = runtime_contradiction_blockers(warnings)
    assert blockers == []


def test_paper_entry_allowed_skip_contradictions_param(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    gate = paper_entry_allowed(_cfg(), skip_contradictions=True)
    assert gate["safe"] is True
    assert gate["runtime_contradictions"] == []


def test_paper_entry_allowed_blocks_stale_fast_monitor(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    storage.write_json(
        "positions.json",
        [
            {
                "order_id": "OPEN-1",
                "mode": "PAPER",
                "status": "OPEN",
                "symbol": "INFY",
                "direction": "BUY",
                "entry_price": 100.0,
                "stop_loss": 99.0,
                "target": 102.0,
                "quantity": 1,
            }
        ],
    )

    gate = paper_entry_allowed(_cfg(), skip_contradictions=True)

    assert gate["paper_entry_allowed"] is False
    assert "FAST_MONITOR_STALE" in gate["blockers"]
    assert gate["monitor_blocking_new_entries"] is True


# -- paper_broker place_order gate block tests --


def _candidate(**overrides):
    base = {
        "candidate_id": "CAND-PAPER-ENTRY-ALLOWED",
        "symbol": "RELIANCE",
        "direction": "BUY",
        "entry_price": 2500,
        "stop_loss": 2480,
        "target": 2550,
        "strategy": "MOMENTUM",
        "confidence": 80,
        "rr": 2.5,
    }
    base.update(overrides)
    return base


def _risk(**overrides):
    base = {"quantity": 10, "risk_per_share": 20}
    base.update(overrides)
    return base


def test_paper_broker_place_order_gate_safe(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    storage.write_json("final_30_today.json", {"date": today, "final_30_lock_status": "LOCKED"})

    from app.paper_broker import place_order

    out = place_order(_candidate(), _risk())
    assert out.get("blocked") is not True


def test_paper_broker_place_order_gate_blocks_live_flag(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    from app.paper_broker import place_order
    import app.state_guard as sg
    mock_gate = {
        "safe": False, "blockers": ["ALLOW_LIVE_TRADING_TRUE"], "paper_entry_allowed": False,
        "safety_flags_safe": False, "safety_blockers": ["ALLOW_LIVE_TRADING_TRUE"],
        "paper_transaction_blocker": None, "runtime_schema_blockers": [],
        "runtime_contradictions": [],
    }
    monkeypatch.setattr(sg, "paper_entry_allowed", lambda *a, **kw: mock_gate)

    out = place_order(_candidate(), _risk())
    assert out["blocked"] is True
    assert out["status"] == "PAPER_ENTRY_BOUNDARY_BLOCKED"
    assert out["entry_rejected_reason"] == "ALLOW_LIVE_TRADING_TRUE"


def test_paper_broker_place_order_gate_blocks_transaction_failed(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    from app.paper_broker import place_order
    import app.state_guard as sg
    mock_gate = {
        "safe": False, "blockers": ["PAPER_TRANSACTION_PAPER_TRANSACTION_RECOVERY_REQUIRED"],
        "paper_entry_allowed": False,
        "safety_flags_safe": True, "safety_blockers": [],
        "paper_transaction_blocker": "PAPER_TRANSACTION_RECOVERY_REQUIRED",
        "runtime_schema_blockers": [], "runtime_contradictions": [],
    }
    monkeypatch.setattr(sg, "paper_entry_allowed", lambda *a, **kw: mock_gate)

    out = place_order(_candidate(), _risk())
    assert out["blocked"] is True
    assert out["status"] == "PAPER_ENTRY_BOUNDARY_BLOCKED"


# -- canonical_paper_auto_approval gate block tests --


def test_canonical_auto_approval_running_date_scoped_gate_allows_when_safe(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    today = "2026-06-12"
    state = {"enabled": True, "status": "RUNNING", "date": today, "paper_only": True, "session_id": "PS-TEST", "session_generation": 7}
    out = canonical_paper_auto_approval(_cfg(), state=state, today=today)
    assert out["paper_auto_approval"] == RUNNING_DATE_SCOPED
    assert out["can_place_paper_order"] is True


def test_canonical_auto_approval_gate_does_not_block_dry_run(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    today = "2026-06-12"
    state = {"enabled": False, "status": "PAPER_AUTO_APPROVAL_DRY_RUN_PASS", "date": today, "dry_run": True}
    out = canonical_paper_auto_approval(_cfg(allow_live_trading=True), state=state, today=today)
    assert out["paper_auto_approval"] != RUNNING_DATE_SCOPED
    assert out["can_place_paper_order"] is False
    assert "PAPER_ENTRY_GATE_BLOCKED" not in str(out.get("paper_auto_approval_blocker") or "")


def test_canonical_auto_approval_gate_blocks_transaction_failed(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    from datetime import datetime, timezone
    storage.write_json("paper_transaction_journal.json", {
        "transaction_id": "TXN-BLOCK",
        "transaction_type": "PAPER_ENTRY_ORDER_POSITION",
        "status": "FAILED",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    })
    today = "2026-06-12"
    state = {"enabled": True, "status": "RUNNING", "date": today, "paper_only": True, "session_id": "PS-TEST", "session_generation": 7}
    out = canonical_paper_auto_approval(_cfg(), state=state, today=today)
    assert out["paper_auto_approval"] == AMBIGUOUS_BLOCKED
    assert "PAPER_ENTRY_GATE_BLOCKED" in str(out.get("paper_auto_approval_blocker") or "")


def test_canonical_auto_approval_gate_blocks_live_order_enabled(monkeypatch, tmp_path):
    _setup_clean(monkeypatch, tmp_path)
    today = "2026-06-12"
    state = {"enabled": True, "status": "RUNNING", "date": today, "paper_only": True, "session_id": "PS-TEST", "session_generation": 7}
    out = canonical_paper_auto_approval(_cfg(dhan_live_order_enabled=True), state=state, today=today)
    assert out["paper_auto_approval"] == AMBIGUOUS_BLOCKED
    assert out["can_place_paper_order"] is False
