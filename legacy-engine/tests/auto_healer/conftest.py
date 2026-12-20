from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.auto_healer_v2.config import HealerConfig


def write_json(path: Path, payload: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str))
    return path


@pytest.fixture
def healer_config_safe(tmp_path):
    return HealerConfig(reports_root=tmp_path / "reports" / "auto_healer", state_dir=tmp_path / "data", max_action_timeout_seconds=5, api_budget_max_calls=3, corrupted_dir_max_mb=1)


@pytest.fixture
def mock_provider():
    class Provider:
        is_ready = True
        fresh_ltp_count = 30
        fresh_candle_count = 30
        call_count = 0

    return Provider()


@pytest.fixture
def mock_tmux():
    class Tmux:
        sessions = {}
        respawn_count = 0

    return Tmux()


@pytest.fixture
def mock_risk_state(tmp_path):
    return write_json(
        tmp_path / "risk_state.json",
        {
            "trading_mode": "PAPER",
            "live_order_enabled": False,
            "allow_live_trading": False,
            "sl_breach_detected": True,
            "sl_breach_amount_rs": 0,
            "planned_max_loss_rs": 500,
            "actual_session_loss_rs": 490,
            "sl_breach_tolerance_pct": 0.02,
            "price_direction_confirms_sl_breach": False,
            "breach_confirmed_by_live_price": False,
            "risk_parameters": {"confidence": 70, "liquidity": 100000, "sl_pct": 0.005},
        },
    )


@pytest.fixture
def mock_final30_state(tmp_path):
    yesterday = (datetime.now() - timedelta(days=1)).date().isoformat()
    return write_json(
        tmp_path / "final30_state.json",
        {
            "final30_lock_date": yesterday,
            "final30_is_target_day_lock": False,
            "final30_validated_symbol_count": 30,
            "final30_min_required_symbols": 30,
            "final30_last_validation_ts": yesterday,
            "final30_stale_threshold_minutes": 30,
            "runtime_entries_blocked_until_final30_locked": True,
        },
    )


@pytest.fixture
def mock_eod_state(tmp_path):
    return write_json(tmp_path / "eod_state.json", {"eod_reconciled_ok": True, "open_positions_count": 0, "pending_exits_count": 0, "stale_positions_count": 0, "duplicate_risk_count": 0, "risk_pass": True})


@pytest.fixture
def safety_state(tmp_path):
    return write_json(tmp_path / "safety_state.json", {"trading_mode": "PAPER", "live_order_enabled": False, "allow_live_trading": False, "real_broker_order_path_called": False})


@pytest.fixture
def context_factory(healer_config_safe, safety_state):
    from app.auto_healer_v2.schemas import HealContext

    def build(**kwargs):
        return HealContext(
            config=kwargs.pop("config", healer_config_safe),
            current_issues=kwargs.pop("current_issues", []),
            root_cause_clusters=[],
            completed_actions=set(),
            action_attempt_counts={},
            state_files={"safety": safety_state, **kwargs.pop("state_files", {})},
            is_dry_run=kwargs.pop("is_dry_run", False),
            is_plan_only=kwargs.pop("is_plan_only", False),
            market_state="CLOSED",
            trading_date=datetime.now().date().isoformat(),
            run_id="RUN-20260611-test0000",
        )

    return build
