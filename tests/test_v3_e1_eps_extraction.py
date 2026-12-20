from nse_v2.v3_e1_eps_extraction import (
    classify_pdf_eps_text,
    extract_xbrl_current_quarter,
    formula_inputs_complete,
    select_original_as_of,
)


def _fact(**overrides):
    value = {
        "value": "1.25",
        "concept": "ConsolidatedDilutedEPS",
        "context_id": "ctx-q",
        "period_start": "2024-01-01",
        "period_end": "2024-03-31",
        "unit": "INR/share",
        "consolidated": True,
        "diluted": True,
        "quarterly": True,
        "available_at": "2024-05-01T08:00:00",
        "source_hash": "a" * 64,
    }
    value.update(overrides)
    return value


def test_xbrl_selection_requires_one_explicit_fact_and_period():
    fact = extract_xbrl_current_quarter([_fact()], period_end="2024-03-31", as_of="2024-05-02T00:00:00")
    assert fact is not None
    assert extract_xbrl_current_quarter([_fact(diluted=False)], period_end="2024-03-31", as_of="2024-05-02T00:00:00") is None
    assert extract_xbrl_current_quarter([_fact(), _fact(context_id="duplicate")], period_end="2024-03-31", as_of="2024-05-02T00:00:00") is None


def test_pdf_classifier_refuses_cumulative_and_ambiguous_text():
    assert classify_pdf_eps_text("Consolidated earnings per share - diluted for three months ended") == "DIRECT_EXPLICIT_PASS"
    assert classify_pdf_eps_text("Consolidated diluted EPS for six months ended") == "CUMULATIVE_ONLY"
    assert classify_pdf_eps_text("EPS disclosed") == "AMBIGUOUS"
    assert classify_pdf_eps_text("") == "DOCUMENT_UNREADABLE"


def test_revision_selection_preserves_original_as_of_cutoff():
    records = [
        {"status": "ORIGINAL", "available_at": "2024-05-01T08:00:00", "value": "old"},
        {"status": "REVISED", "available_at": "2024-06-01T08:00:00", "value": "new"},
    ]
    assert select_original_as_of(records, as_of="2024-05-15T00:00:00")["value"] == "old"
    assert formula_inputs_complete({"q": 1, **{f"q-{n}": 1 for n in range(1, 13)}})
    assert not formula_inputs_complete({"q": 1})
