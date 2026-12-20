from datetime import datetime, timezone
from pathlib import Path

import pytest

from nse_v2.cp5_g3_f1_protocol import (
    DEVELOPMENT_CUTOFF,
    INDIA_VIX_MAPPING,
    NIFTY_MAPPING,
    completed_bar_available_at,
    enforce_pre_cutoff,
    reject_sealed_path,
    trailing_zscore,
)


def test_canonical_index_mappings_are_frozen():
    assert NIFTY_MAPPING == {
        "name": "NIFTY 50", "security_id": "13", "exchange_segment": "IDX_I",
        "instrument": "INDEX", "version": "cp5-g3-f1-nifty-index-identity-v1",
    }
    assert INDIA_VIX_MAPPING["name"] == "INDIA VIX"
    assert INDIA_VIX_MAPPING["security_id"] == "21"
    assert INDIA_VIX_MAPPING["exchange_segment"] == "IDX_I"
    assert INDIA_VIX_MAPPING["instrument"] == "INDEX"


def test_completed_bar_lag_is_deterministic():
    timestamp = datetime(2024, 6, 3, 9, 15, tzinfo=timezone.utc)
    assert completed_bar_available_at(timestamp).isoformat() == "2024-06-03T09:20:00+00:00"


def test_no_future_normalization_in_trailing_zscore():
    values = [1.0, 2.0, 3.0, 100.0]
    assert trailing_zscore(values, 3)[:2] == [None, None]
    assert trailing_zscore(values, 3)[2] == pytest.approx(1.2247448714)
    earlier = trailing_zscore(values[:3], 3)[2]
    assert earlier == pytest.approx(trailing_zscore(values, 3)[2])


def test_post_cutoff_and_sealed_paths_fail_closed(tmp_path):
    assert enforce_pre_cutoff("2026-07-09") == DEVELOPMENT_CUTOFF
    with pytest.raises(ValueError):
        enforce_pre_cutoff("2026-07-10")
    sealed = tmp_path / "sealed" / "holdout_v1"
    reject_sealed_path(tmp_path / "g3" / "development", sealed)
    with pytest.raises(ValueError):
        reject_sealed_path(sealed / "manifest.json", sealed)
