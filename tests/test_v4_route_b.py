import json
from pathlib import Path

import pytest

from nse_v2.v4_route_b_screen import STRATEGIES, assert_economic_access_allowed, spec_hashes


ROOT = Path(__file__).resolve().parents[1]


def test_route_b_has_exactly_five_frozen_specs():
    assert [x[1] for x in STRATEGIES] == [
        "V4_S1_ORB_RVOL_CONTINUATION_V1",
        "V4_S2_BAR_VWAP_EXTREME_REVERSION_V1",
        "V4_S3_CROSS_SECTIONAL_RELATIVE_STRENGTH_V1",
        "V4_S4_OPENING_GAP_FADE_V1",
        "V4_S5_LATE_DAY_INTRADAY_MOMENTUM_V1",
    ]
    lock = json.loads((ROOT / "config/v4_route_b_lock.json").read_text())
    assert spec_hashes(ROOT) == lock["spec_hashes"]


def test_economic_access_requires_clean_locked_ancestry():
    assert_economic_access_allowed(ROOT)


def test_sealed_holdout_is_not_a_route_b_input():
    program = json.loads((ROOT / "config/v4_route_b_program.json").read_text())
    assert program["safety"]["sealed_access"] is False
    assert program["safety"]["edge_proven"] is False
    assert program["safety"]["auto_entry_hard_blocked"] is True


def test_result_route_is_development_only():
    result = json.loads((ROOT / "manifests/v4-route-b-result-manifest.json").read_text())
    assert result["route_b_result"] == "NO_DEVELOPMENT_STRATEGY_PASSED"
    assert all(v["status"] == "NO_ROBUST_EDGE" for v in result["results"].values())
    assert result["safety"]["edge_proven"] is False
