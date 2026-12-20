import json
from pathlib import Path

from nse_v2.cp5_research_foundation import sha256_value


REPO = Path(__file__).parents[1]
EXPECTED_HASH = "0bd9fe0b65c8769ff10ac4e5140ecd5f9beb0178135d73f6233e2feb671ecb80"


def test_g3_feasibility_manifest_is_deterministic_and_partial():
    config = json.loads(
        (REPO / "config" / "cp5_g3_information_candidates_v1.json").read_text(
            encoding="utf-8"
        )
    )
    manifest = json.loads(
        (REPO / "reports" / "cp5-g3-information-feasibility-manifest.json").read_text(
            encoding="utf-8"
        )
    )
    identity = dict(manifest)
    identity.pop("feasibility_hash")
    assert sha256_value(identity) == EXPECTED_HASH
    assert config["hash"] == EXPECTED_HASH
    assert manifest["feasibility"] == "PARTIAL"
    assert manifest["recommended_information_set"] == "G3-A"
    assert manifest["g3_results_exist"] is False
    assert manifest["sealed_final_state"] == "SEALED_LOCKED"
    assert manifest["sealed_unseal_count"] == 0
    assert manifest["sealed_economic_content_accessed"] is False
    assert manifest["post_cutoff_data_used"] is False

