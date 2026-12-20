from __future__ import annotations

from types import SimpleNamespace

from app import storage
from app.candidate_normalizer import INCOMPLETE_DATA_REASON, normalize_candidates
import app.universe_scanner as scanner


def test_normalize_candidates_accepts_strings_dicts_mixed_empty_and_none():
    assert normalize_candidates(None) == []
    assert normalize_candidates([]) == []
    rows = normalize_candidates(["KAYA", {"symbol": "AURUM", "ltp": 10.5}, None, {"no_symbol": True}])
    assert rows == [
        {"symbol": "KAYA", "candidate_normalization_applied": True},
        {"symbol": "AURUM", "ltp": 10.5, "candidate_normalization_applied": True},
    ]


def test_scanner_universe_handles_symbol_only_candidates(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    monkeypatch.setattr(
        scanner,
        "scan_universe",
        lambda _cfg, cache_only=False: {
            "selected_candidates": ["KAYA", {"symbol": "AURUM", "ltp": 12.3, "turnover": 1000000}],
            "candidates": ["KAYA", {"symbol": "AURUM", "ltp": 12.3, "turnover": 1000000}],
        },
    )

    out = scanner.scanner_universe_for_strategy(SimpleNamespace(nse_scanner_enabled=True, nse_scanner_final_count=10))
    assert out["symbols"] == ["KAYA", "AURUM"]
    assert out["meta"][0]["skip_reason"] == INCOMPLETE_DATA_REASON
    assert out["meta"][1]["skip_reason"] is None
