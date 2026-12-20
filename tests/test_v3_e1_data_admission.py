"""Structural tests for the fail-closed V3-E1 admission audit."""

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "config" / "v3_e1_point_in_time_eps_contract.json"
MANIFEST = ROOT / "reports" / "v3-e1-data-admission-manifest.json"
PROVENANCE = ROOT / "reports" / "v3-e1-50-filing-provenance-audit.json"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_admission_contract_preserves_frozen_sample_and_forbidden_substitutions():
    contract = load_json(CONTRACT)
    assert contract["frozen_sample_count"] == 50
    assert contract["frozen_sample_hash"] == (
        "119034a475030cc019de88dcbbf2532e241d39658f82fdf3837411c8cbf9dbb7"
    )
    forbidden = " ".join(contract["forbidden_substitutions"]).lower()
    assert "standalone" in forbidden
    assert "basic" in forbidden
    assert "later restated" in forbidden


def test_admission_manifest_is_non_economic_and_fail_closed():
    manifest = load_json(MANIFEST)
    assert manifest["status"] in {"PASS", "DATA_UNQUALIFIED", "INCONCLUSIVE"}
    assert manifest["sample_count"] == 50
    assert manifest["sample_hash"] == (
        "119034a475030cc019de88dcbbf2532e241d39658f82fdf3837411c8cbf9dbb7"
    )
    assert manifest["returns_calculated"] is False
    assert manifest["backtest_run"] is False
    assert manifest["models_run"] is False
    assert manifest["price_or_return_fields_read"] is False
    assert manifest["economic_access_barrier"] == "PASS"
    assert manifest["sealed"] == {
        "economic_content_accessed": False,
        "state": "SEALED_LOCKED",
        "unseal_count": 0,
    }


def test_provenance_records_do_not_contain_economic_outcomes():
    payload = load_json(PROVENANCE)
    records = payload["records"]
    assert payload["sample_count"] == 50
    assert payload["sample_hash"] == (
        "119034a475030cc019de88dcbbf2532e241d39658f82fdf3837411c8cbf9dbb7"
    )
    assert len(records) == 50
    forbidden = {"return", "returns", "pnl", "profit_factor", "drawdown", "expectancy"}
    for record in records:
        assert not forbidden.intersection(record)
