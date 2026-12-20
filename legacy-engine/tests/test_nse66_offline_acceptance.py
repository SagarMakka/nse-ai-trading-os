from pathlib import Path
import sys

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

from app import storage
from app.offline_acceptance import (
    install_offline_fixtures,
    isolated_offline_environment,
    offline_cfg,
    run_offline_acceptance,
)


def test_offline_fixture_full_paper_pipeline_acceptance_passes():
    result = run_offline_acceptance()
    assert result["final_verdict"] == "OFFLINE_PAPER_PIPELINE_ACCEPTANCE_PASS"
    assert result["symbols_selected"] == 50
    assert result["symbols_evaluated"] == 50
    assert result["ltp_status"] == "READY"
    assert result["candle_status"] == "READY"
    assert result["quote_depth_status"] == "READY"
    assert result["candidate_status"] == "READY"
    assert result["agent_status"] == "APPROVED"
    assert result["risk_status"] == "PASS"
    assert result["compliance_status"] == "PASS"
    assert result["capital_status"] == "PASS"
    assert result["paper_order_status"] == "PLACED"
    assert result["paper_exit_status"] == "CLOSED"
    assert result["open_positions_count"] == 0
    assert result["paper_auto_approval_default"] == "STOPPED"
    assert result["paper_auto_approval_dry_run"]["status"] == "PAPER_AUTO_APPROVAL_DRY_RUN_PASS"
    assert result["real_broker_order_path_called"] is False
    assert result["dhan_calls_attempted"] is False
    assert result["live_flags"]["live_not_allowed"] is True
    assert result["live_flags"]["live_order_enabled"] is False
    assert result["live_flags"]["allow_live_trading"] is False


def test_offline_fixture_candidate_approved_into_paper_order_only():
    result = run_offline_acceptance()
    assert result["candidate_status"] == "READY"
    assert result["agent_status"] == "APPROVED"
    assert result["paper_order_status"] == "PLACED"
    assert result["real_broker_order_path_called"] is False
    assert result["dhan_calls_attempted"] is False
    assert result["live_flags"]["live_order_enabled"] is False
    assert result["live_flags"]["allow_live_trading"] is False


def test_offline_fixture_liquidity_edge_cases():
    cfg = offline_cfg()
    with isolated_offline_environment() as root:
        install_offline_fixtures(root, cfg)
        import app.offline_acceptance as oa
        from app.strategy_intelligence import _symbol_scores
        from app.universe import resolve_dynamic_universe

        oa._patch_runtime(cfg)
        universe = resolve_dynamic_universe(cfg, min_symbols=15, max_symbols=50)
        rows = {row["symbol"]: row for row in _symbol_scores(cfg, universe["symbols"], universe)}

        assert len(universe["symbols"]) > 6
        assert rows["PARTIAL"]["liquidity_status"] == "LIQUIDITY_PARTIAL_OK"
        assert rows["PARTIAL"]["hard_reject"] is False
        assert rows["LOWVOL"]["liquidity_status"] == "LOW_CANDLE_VOLUME"
        assert rows["NOLTP"]["liquidity_status"] == "NO_LTP"
        assert rows["NOCANDLE"]["liquidity_status"] == "NO_CANDLES"
        assert len([r for r in rows.values() if not r.get("hard_reject")]) > 1


def test_offline_fixture_strategy_has_valid_and_weak_setups():
    cfg = offline_cfg()
    with isolated_offline_environment() as root:
        install_offline_fixtures(root, cfg)
        import app.offline_acceptance as oa
        from app.strategy_intelligence import evaluate

        oa._patch_runtime(cfg)
        out = evaluate({"refresh_market_data": False})
        assert out["final_strategy_decision"] == "PROCEED"
        assert out["selected_symbol"] == "RELIANCE"
        assert out["score_breakdown"]["final_strategy_score"] > 45
        rejected = out["selection_report"]["strategies_rejected"]
        assert any(row.get("symbol") == "INFY" and row.get("reason") == "WEAK_SCORE" for row in rejected)


def test_paper_acceptance_check_script_outputs_pass():
    import subprocess

    proc = subprocess.run(
        ["env", "PYTHONPATH=.", sys.executable, "scripts/paper_acceptance_check.py", "--offline-fixtures"],
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert proc.returncode == 0
    assert "OFFLINE_PAPER_PIPELINE_ACCEPTANCE_PASS" in proc.stdout
    assert "DHAN_ACCESS_TOKEN" not in proc.stdout
