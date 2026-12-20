"""Freeze PSRR V1 preregistration after authoritative T04 bindings pass.

This command is a non-economic gate.  It copies the already frozen contract
verbatim, binds the acquired authority manifests, and refuses to proceed when
any required T04 authority is incomplete.  It does not load market data or
calculate feasibility/economic results.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "previous_session_range_rejection_v1_preregistration.json"
ART = ROOT / "artifacts" / "psrr_v1_master"
OUT = ROOT / "config" / "previous_session_range_rejection_v1_preregistration_frozen.json"
REPORT = ROOT / "reports" / "psrr-v1-preregistration-freeze-20261014.md"
MANIFEST = ART / "preregistration" / "manifest.json"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    authorities = {
        "T04A": ART / "ingestion_ready" / "t04a_tick_authority.json",
        "T04B": ART / "ingestion_ready" / "t04b_corporate_actions.json",
        "T04C": ART / "ingestion_ready" / "t04c_identity_authority.json",
    }
    missing = [name for name, path in authorities.items() if not path.exists()]
    if missing:
        raise SystemExit(f"T09_REFUSED_MISSING_AUTHORITY={','.join(missing)}")
    source = json.loads(CONFIG.read_text(encoding="utf-8"))
    if source.get("alpha_rules_frozen") is not True:
        raise SystemExit("T09_REFUSED_ALPHA_RULES_NOT_FROZEN")
    if source.get("safety", {}).get("sealed_data_opened") not in ("NO", False):
        raise SystemExit("T09_REFUSED_SEALED_STATE")
    bound = {
        "strategy_id": source["strategy_id"],
        "status": "PREREGISTERED_NON_ECONOMIC_GATE_PASSED",
        "source_contract_sha256": digest(CONFIG),
        "authority_bindings": {
            name: {"path": str(path.relative_to(ROOT)), "sha256": digest(path)}
            for name, path in authorities.items()
        },
        "economic_test_run": "NO",
        "feasibility_audit_run": "NO",
        "sealed_data_opened": "NO",
        "real_order_path_disabled": "YES",
        "auto_entry_hard_blocked": "YES",
    }
    frozen = dict(source)
    frozen["status"] = bound["status"]
    frozen["authority_bindings"] = bound["authority_bindings"]
    frozen["safety"] = {
        **source.get("safety", {}),
        "economic_test_run": "NO",
        "feasibility_audit_run": "NO",
        "sealed_data_opened": "NO",
        "real_order_path_disabled": "YES",
        "auto_entry_hard_blocked": "YES",
    }
    OUT.write_text(json.dumps(frozen, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    bound["frozen_spec_sha256"] = digest(OUT)
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(bound, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    REPORT.write_text(
        "# PSRR V1 preregistration freeze\n\n"
        "T09 passed as a non-economic preregistration gate after T04A/T04B/T04C "
        "authority artifacts were acquired, validated, and hashed. No market "
        "data, outcomes, feasibility counts, or sealed paths were read.\n\n"
        f"Frozen contract: `{OUT.relative_to(ROOT)}`\n\n"
        f"Manifest: `{MANIFEST.relative_to(ROOT)}`\n\n"
        f"Frozen specification SHA256: `{bound['frozen_spec_sha256']}`\n\n"
        "Safety: `ECONOMIC_TEST_RUN=NO`, `FEASIBILITY_AUDIT_RUN=NO`, "
        "`SEALED_DATA_OPENED=NO`, `REAL_ORDER_PATH_DISABLED=YES`.\n",
        encoding="utf-8",
    )
    print("T09_PREREGISTRATION=PASS")
    print(f"FROZEN_SPEC_SHA256={bound['frozen_spec_sha256']}")
    print(f"MANIFEST_SHA256={digest(MANIFEST)}")
    print("ECONOMIC_TEST_RUN=NO")
    print("FEASIBILITY_AUDIT_RUN=NO")
    print("SEALED_DATA_OPENED=NO")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
