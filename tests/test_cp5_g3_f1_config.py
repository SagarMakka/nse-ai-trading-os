import json
from pathlib import Path

from nse_v2.cp5_g2_metrics import advancement_gates


ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    return json.loads((ROOT / "config" / name).read_text(encoding="utf-8"))


def test_g3_f1_hypothesis_is_deterministic_and_bounded():
    config = _load("cp5_g3_f1_hypothesis_v1.json")
    assert config["hypothesis_id"] == "CP5_G3_F1_VOLATILITY_REGIME_CONDITIONAL_ALPHA"
    assert config["primary_horizons_minutes"] == [30, 60]
    assert config["base_stock_feature_count"] == 4
    assert config["new_external_feature_count"] == 12
    assert config["total_feature_count"] == 16
    assert config["explicit_symbol_id_feature"] is False
    assert config["model_budget"]["max_model_specifications"] == 4
    assert config["model_budget"]["max_policy_specifications"] == 1
    assert config["validation"]["outer_fold_count"] == 7
    assert config["validation"]["prior_research_exposure"] is True


def test_advancement_gate_semantics_fail_closed_on_empty_metrics():
    checks = advancement_gates({})
    assert checks["all"] is False
    assert all(value is False for name, value in checks.items() if name != "all")


def test_advancement_gate_semantics_are_deterministic():
    metrics = {
        "net20": 5.0,
        "net30": 0.0,
        "profit_factor": 1.15,
        "economic_trades": 300,
        "positive_outer_folds": 5,
        "symbol_contribution": {"top1": 0.35, "top3": 0.55, "pnl_hhi": 0.25, "effective_symbol_count": 4.0},
        "best_month": 0.35,
        "balanced_long_short": {"pass": True},
        "max_drawdown": 5000.0,
        "session_blocks": {"ratio": 0.60},
    }
    first = advancement_gates(metrics)
    second = advancement_gates(metrics)
    assert first == second
    assert first["all"] is True


def test_data_protocol_rejects_post_cutoff_and_sealed_access():
    config = _load("cp5_g3_f1_data_protocol_v1.json")
    assert config["scope"]["development_max_date"] == "2026-07-09"
    assert config["scope"]["post_cutoff_data_used"] is False
    assert config["scope"]["sealed_final_state"] == "SEALED_LOCKED"
    assert config["scope"]["sealed_unseal_count"] == 0
    assert config["scope"]["sealed_economic_content_accessed"] is False
    assert config["acquisition_protocol"]["post_cutoff_request"].endswith("2026-07-09")
    assert config["identity"]["nifty"] == {
        "name": "NIFTY 50", "security_id": "13", "exchange_segment": "IDX_I",
        "instrument": "INDEX", "mapping_version": "cp5-g3-f1-nifty-index-identity-v1",
    }
    assert config["identity"]["india_vix"]["security_id"] == "21"
    assert config["source_contract"]["historical_interval"] == "5m"
    assert "timestamp plus five minutes" in config["source_contract"]["point_in_time_rule"]
    assert "no forward fill" in config["source_contract"]["missingness_policy"]
    assert config["live_parity"]["status"] == "PARTIAL"
    assert {field["field"] for field in config["live_parity"]["fields"]} == {
        "NIFTY level", "India VIX level", "returns and changes",
    }
