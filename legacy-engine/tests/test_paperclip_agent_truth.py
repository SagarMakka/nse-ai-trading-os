from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.paperclip_agent_truth import (
    classify_paperclip_agents,
    summarize_agent_truth,
    normalize_agent_name,
    CANONICAL_OFFICIAL,
    CANONICAL_ALIAS,
    DUPLICATE_CANONICAL,
    DB_ONLY_HISTORICAL,
    ADVISORY_ONLY,
    DISPLAY_ONLY,
    DISABLED_FOR_TRADING,
    RUNTIME_EXECUTED_CORE,
    UNMAPPED,
    UNKNOWN,
    CANONICAL_CODE_COUNT,
)


def test_normalize_agent_name_basic():
    assert normalize_agent_name("Chief Trading Officer") == "chieftradingofficer"
    assert normalize_agent_name("CTO") == "cto"


def test_normalize_agent_name_special_chars():
    assert normalize_agent_name("Compliance & Kill Switch Agent") == "compliancekillswitchagent"


def test_normalize_agent_name_case():
    assert normalize_agent_name("chief trading OFFICER") == "chieftradingofficer"


def test_classify_paperclip_agents_canonical():
    records = [
        {"agent_name": "Chief Trading Officer"},
        {"agent_name": "Risk Sovereign Agent"},
    ]
    result = classify_paperclip_agents(records)
    classes = [c["classification"] for c in result["classifications"]]
    assert classes == [RUNTIME_EXECUTED_CORE, RUNTIME_EXECUTED_CORE]


def test_classify_paperclip_agents_duplicate():
    records = [
        {"agent_name": "Chief Trading Officer"},
        {"agent_name": "Chief Trading Officer"},
    ]
    result = classify_paperclip_agents(records)
    classes = [c["classification"] for c in result["classifications"]]
    assert classes[0] in {CANONICAL_OFFICIAL, RUNTIME_EXECUTED_CORE}
    assert classes[1] == DUPLICATE_CANONICAL


def test_classify_paperclip_agents_cmo_ux():
    records = [
        {"agent_name": "CMO"},
        {"agent_name": "UXDesigner"},
    ]
    result = classify_paperclip_agents(records)
    classes = [c["classification"] for c in result["classifications"]]
    for cls in classes:
        assert cls == DISABLED_FOR_TRADING


def test_classify_paperclip_agents_cmo_via_status():
    records = [
        {"agent_name": "Marketing Person", "status": "DISABLED"},
    ]
    result = classify_paperclip_agents(records)
    cls = result["classifications"][0]["classification"]
    assert cls in {DISABLED_FOR_TRADING, UNMAPPED}


def test_classify_paperclip_agents_unmapped():
    records = [
        {"agent_name": "Totally Unknown Agent"},
        {"agent_name": "Some Old Historical Role"},
    ]
    result = classify_paperclip_agents(records)
    classes = [c["classification"] for c in result["classifications"]]
    for cls in classes:
        assert cls in {UNMAPPED, UNKNOWN}


def test_classify_paperclip_agents_alias():
    records = [
        {"agent_name": "CEO"},
    ]
    result = classify_paperclip_agents(records)
    cls = result["classifications"][0]["classification"]
    assert cls == CANONICAL_ALIAS


def test_classifier_emits_each_non_duplicate_category_deterministically():
    records = [
        {"agent_name": "Instrument Scope Guard Agent"},
        {"agent_name": "CEO"},
        {"agent_name": "Runtime Guardian"},
        {"agent_name": "Dashboard Observer", "status": "DISPLAY_ONLY"},
        {"agent_name": "CMO"},
        {"agent_name": "Old Researcher", "status": "ARCHIVED"},
        {"agent_name": "Unmapped New Role", "status": "ENABLED"},
        {"agent_name": ""},
    ]
    classes = [
        item["classification"]
        for item in classify_paperclip_agents(records)["classifications"]
    ]
    assert classes == [
        CANONICAL_OFFICIAL,
        CANONICAL_ALIAS,
        ADVISORY_ONLY,
        DISPLAY_ONLY,
        DISABLED_FOR_TRADING,
        DB_ONLY_HISTORICAL,
        UNMAPPED,
        UNKNOWN,
    ]


def test_authoritative_manifest_status_does_not_automatically_mean_runtime_core():
    result = classify_paperclip_agents([{"agent_name": "Trade Journal Agent"}])
    assert result["classifications"][0]["classification"] == CANONICAL_OFFICIAL


def test_summarize_agent_truth_empty():
    summary = summarize_agent_truth([])
    assert summary["total_records"] == 0
    assert summary["canonical_official_count"] == 0
    assert isinstance(summary["why_ui_count_differs_from_code_count"], str)
    assert len(summary["why_ui_count_differs_from_code_count"]) > 0


def test_summarize_agent_truth_mixed():
    records = [
        {"agent_name": "Chief Trading Officer", "status": "ACTIVE"},
        {"agent_name": "Chief Trading Officer", "status": "ACTIVE"},
        {"agent_name": "CMO", "status": "DISABLED"},
        {"agent_name": "Unknown Historical", "status": "INACTIVE"},
        {"agent_name": "Risk Sovereign Agent", "status": "READY"},
        {"agent_name": "UXDesigner", "status": "DISABLED"},
        {"agent_name": "CEO", "status": "ACTIVE"},
    ]
    summary = summarize_agent_truth(records)
    assert summary["total_records"] == 7
    assert summary["duplicate_count"] >= 1
    assert summary["disabled_for_trading_count"] >= 1
    assert len(summary["unmatched_names"]) >= 1
    assert isinstance(summary["canonical_code_count_meaning"], str)


def test_summarize_agent_truth_explanation_fields():
    summary = summarize_agent_truth([])
    explanation_fields = [
        "why_ui_count_differs_from_code_count",
        "old_ui_db_count_meaning",
        "canonical_code_count_meaning",
        "runtime_execution_meaning",
        "safety_interpretation",
    ]
    for field in explanation_fields:
        assert field in summary, f"Missing explanation field: {field}"
        assert isinstance(summary[field], str)
        assert len(summary[field]) > 0


def test_summarize_includes_code_count():
    summary = summarize_agent_truth([])
    assert summary.get("canonical_matched_from_manifest") is not None


def test_classify_does_not_claim_runtime_without_evidence():
    records = [
        {"agent_name": "Instrument Scope Guard Agent"},
        {"agent_name": "Quant Research Lead"},
        {"agent_name": "Paper Execution Gate"},
        {"agent_name": "CMO"},
        {"agent_name": "UXDesigner"},
    ]
    result = classify_paperclip_agents(records)
    for c in result["classifications"]:
        if c["classification"] == RUNTIME_EXECUTED_CORE:
            assert c["canonical_match"] in {
                "strategy_arbiter_agent", "risk_sovereign_agent", "capital_allocation_agent",
                "compliance_kill_switch_agent", "chief_trading_officer", "cto",
                "market_scanner_agent", "market_regime_classifier_agent",
                "broker_gateway_agent", "trade_journal_agent",
                "market_close_performance_email_agent", "eod_square_off_agent",
                "strategy_intelligence_engine",
            }


def test_summarize_agent_truth_with_forty_one_records():
    records = []
    for i in range(41):
        records.append({"agent_name": f"Agent {i}", "status": "ENABLED"})
    canonical_names = [
        "Chief Trading Officer", "CTO", "Market Scanner Agent", "Market Regime Classifier Agent",
        "Strategy Arbiter Agent", "Risk Sovereign Agent", "Capital Allocation Agent",
        "Compliance & Kill Switch Agent", "Broker Gateway Agent", "Trade Journal Agent",
        "Market Close Performance Email/Delivery Agent", "EOD Square-Off Agent",
        "Instrument Scope Guard Agent", "CMO", "UXDesigner",
    ]
    for i, name in enumerate(canonical_names):
        records[i] = {"agent_name": name, "status": "ENABLED"}

    summary = summarize_agent_truth(records)
    assert summary["total_records"] == 41
    unmapped_count = summary.get("unmapped_count", 0)
    assert unmapped_count <= 26
    assert summary["why_ui_count_differs_from_code_count"] is not None
    assert "41" in summary["old_ui_db_count_meaning"] or "41" in str(summary)
