"""Read-only documentation/deactivation sanity checks; no economic execution."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START_COMMIT = "249b705ddf68bf38caf0b1757a283abe8a098cc4"


def load(relative):
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--require-clean", action="store_true")
    args = parser.parse_args()
    state = load("config/v4_route_b_terminal_state.json")
    evidence = load("reports/v4-route-b-s2-deactivation-evidence.json")
    production = load("reports/v4-route-b-production-status-at-closure.json")
    assert state["strategies"] == {f"S{i}": "NO_ROBUST_EDGE" for i in range(1, 6)}
    assert state["final_pass_count"] == 0 and state["final_fail_count"] == state["valid_economic_test_count"] == 5
    assert state["s2"]["max_drawdown_percent"] == 57.63453728069229
    assert all(x["ActiveState"] == "inactive" for x in evidence["units_after"].values())
    for name in ("nse-v2-s2-shadow-session.timer", "nse-v2-s2-shadow-preflight.timer"):
        assert evidence["units_after"][name]["UnitFileState"] == "disabled"
    assert evidence["production_before"] == evidence["production_after"]
    assert production["mode"] == "OBSERVE" and production["auto_entry"] == "BLOCKED"
    assert production["paper_only"] is True and production["trading_enabled"] is False
    assert production["alpha_release_gate"]["entry_allowed"] is False
    assert production["paper"]["positions"] == 0
    for name in ("warmup_sessions_valid", "prospective_economic_sessions", "prospective_completed_trades", "prospective_unique_issuers"):
        assert evidence[name] == state["s2"][name] == 0
    assert all(value == "NOT_REQUIRED_AFTER_DEVELOPMENT_FAILURE" for value in state["no_longer_required"].values())
    assert state["sealed"]["confirmation"] == "INTENTIONALLY_NOT_CONSUMED"
    assert state["sealed"]["sealed_unseal_count"] == 0 and state["sealed"]["sealed_economic_content_accessed"] is False
    assert state["engine"]["auto_entry_hard_blocked"] is True
    assert state["engine"]["real_order_path_disabled"] is True
    assert state["engine"]["edge_proven"] is False and state["engine"]["paper_auto_ready"] is False
    for path in ("config/v4_s2_prospective_shadow_runtime.json", "config/v4_s2_shadow_runtime.json", "config/v4_s2_warmup_runtime_contract.json"):
        runtime = load(path)
        assert runtime["enabled"] is False
        assert runtime["runtime_status"] == "ARCHIVED_NOT_AUTHORIZED_AFTER_DEVELOPMENT_FAILURE"
    frozen = [
        "config/v4_route_b_lock.json", "config/v4_route_b_program_v1.json",
        "config/v4_s2_bar_vwap_extreme_reversion_v1.json",
        "config/v4_s2_prospective_candidate.json", "config/v4_s2_prospective_confirmation.json",
        "config/cp5_universe_v1.json", "nse_v2", "systemd",
    ]
    assert not subprocess.check_output(["git", "diff", START_COMMIT, "--", *frozen], cwd=ROOT), "Frozen code/contracts changed"
    assert hashlib.sha256((ROOT / "config/v4_s2_bar_vwap_extreme_reversion_v1.json").read_bytes()).hexdigest() == "a9c2cf88d59e161c00773f053a2d7762a8102b7d24f238714931ac8b050357c2"
    assert hashlib.sha256((ROOT / "config/v4_s2_prospective_confirmation.json").read_bytes()).hexdigest() == "cf78aa79e475f3ddfb66a495a2ea4ccebd2334909accd29927b9b6808803f8d8"
    for name, value in state["commits"].items():
        if name.endswith("_commit") and isinstance(value, str):
            assert len(value) == 40
            subprocess.run(["git", "cat-file", "-e", value + "^{commit}"], cwd=ROOT, check=True)
        if name.endswith("_commits"):
            for commit in value:
                assert len(commit) == 40
                subprocess.run(["git", "cat-file", "-e", commit + "^{commit}"], cwd=ROOT, check=True)
    subprocess.run(["git", "diff", "--check"], cwd=ROOT, check=True)
    clean = not subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT).strip()
    if args.require_clean:
        assert clean, "Repository must be clean before final tagging"
    print(json.dumps({"closure_sanity": "PASS", "s2_units": "DISABLED_INACTIVE", "production_non_interference": "PASS", "runtime_configurations": "ARCHIVED_DISABLED", "frozen_code_and_contracts": "UNCHANGED", "sealed_access": "NONE", "economic_recomputation": "NONE", "worktree_clean": clean}, sort_keys=True))


if __name__ == "__main__":
    main()
