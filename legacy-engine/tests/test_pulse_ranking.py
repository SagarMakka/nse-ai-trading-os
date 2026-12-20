from __future__ import annotations


def test_pulse_ranking_higher_pulse_moves_a_validated_row_up():
    from app.adaptive_universe import _rank_validated_active_universe

    rows = [
        {"symbol": "BASE_FIRST", "pulse_score": 10.0, "ltp": 500.0},
        {"symbol": "PULSE_FIRST", "pulse_score": 80.0, "ltp": 100.0},
    ]

    ranked = _rank_validated_active_universe(rows)

    assert [row["symbol"] for row in ranked] == ["PULSE_FIRST", "BASE_FIRST"]
    assert ranked[0]["composite_score"] > ranked[1]["composite_score"]


def test_pulse_ranking_preserves_existing_order_when_pulse_absent():
    from app.adaptive_universe import _rank_validated_active_universe

    rows = [
        {"symbol": "BASE_FIRST", "ltp": 100.0},
        {"symbol": "BASE_SECOND", "ltp": 900.0},
        {"symbol": "BASE_THIRD", "ltp": 500.0},
    ]

    ranked = _rank_validated_active_universe(rows)

    assert [row["symbol"] for row in ranked] == ["BASE_FIRST", "BASE_SECOND", "BASE_THIRD"]
    assert [row["composite_score"] for row in ranked] == [0.0, 0.0, 0.0]


def test_pulse_ranking_keeps_unvalidated_pulse_rows_outside_ranked_rows():
    from app.adaptive_universe import _attach_pulse_scores, _rank_validated_active_universe

    validated = [{"symbol": "VALIDATED", "ltp": 100.0}]
    pulse_rows = [
        {"symbol": "VALIDATED", "pulse_score": 20.0, "evidence": [], "warnings": []},
        {"symbol": "UNVALIDATED", "pulse_score": 99.0, "evidence": [], "warnings": []},
    ]

    attached = _attach_pulse_scores(validated, pulse_rows)
    ranked = _rank_validated_active_universe(attached)

    assert [row["symbol"] for row in ranked] == ["VALIDATED"]


def test_pulse_ranking_ties_use_original_validated_order():
    from app.adaptive_universe import _rank_validated_active_universe

    rows = [
        {"symbol": "FIRST", "pulse_score": 50.0, "ltp": 100.0},
        {"symbol": "SECOND", "pulse_score": 50.0, "ltp": 500.0},
    ]

    ranked = _rank_validated_active_universe(rows)

    assert [row["symbol"] for row in ranked] == ["FIRST", "SECOND"]


def test_attach_pulse_scores_ignores_malformed_pulse_rows():
    from app.adaptive_universe import _attach_pulse_scores

    validated = [{"symbol": "A", "ltp": 100.0}]

    attached = _attach_pulse_scores(
        validated,
        [
            "bad",
            None,
            {"symbol": "A", "pulse_score": 70.0, "evidence": ["ok"], "warnings": []},
        ],
    )

    assert attached == [
        {
            "symbol": "A",
            "ltp": 100.0,
            "pulse_score": 70.0,
            "pulse_evidence": ["ok"],
            "pulse_warnings": [],
        }
    ]
