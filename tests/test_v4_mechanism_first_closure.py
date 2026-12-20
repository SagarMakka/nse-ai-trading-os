import json
from pathlib import Path


def test_v4_closure_is_non_economic_and_preserves_safety():
    root = Path(__file__).resolve().parents[1]
    state = json.loads((root / "config" / "v4_alpha_research_terminal_state.json").read_text(encoding="utf-8"))
    assert state["final_status"] == "CLOSED_NO_RESEARCH_GRADE_NEW_MECHANISM"
    assert state["development_economic_test_status"] == "NOT_RUN_NO_SELECTED_MECHANISM"
    assert state["sealed_economic_content_accessed"] == "NO"
    assert state["real_order_path_disabled"] == "YES"


def test_v4_mechanism_council_has_no_selected_candidate_or_economic_fields():
    root = Path(__file__).resolve().parents[1]
    council = json.loads((root / "artifacts" / "v4_master" / "mechanism_council.json").read_text(encoding="utf-8"))
    assert council["selected_mechanism"] is None
    assert council["economic_data_read"] is False
    assert council["sealed_data_opened"] is False
    assert len(council["mechanisms"]) == 5
    assert all(item["economic_fields_examined"] is False for item in council["mechanisms"])
