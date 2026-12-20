"""Run the exact frozen CP5 G3-F1 development experiment on Windows."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nse_v2.cp5_g3_f1_execution import execute, write_artifacts


def main() -> None:
    bundle = execute()
    write_artifacts(bundle)
    output = bundle["output"]
    print(json.dumps({
        "status": output["g3_f1_status"],
        "best_spec": output["best_g3_f1_spec"],
        "result_hash": output["cp5_g3_f1_execution_result_hash"],
        "inner_model_fits": output["inner_model_fits"],
        "inner_policy_parameter_evaluations": output["inner_policy_parameter_evaluations"],
        "outer_final_fits": output["outer_final_fits"],
        "budget_exceeded": output["g3_f1_experiment_budget_exceeded"],
        "sealed_economic_content_accessed": output["sealed_economic_content_accessed"],
        "post_cutoff_data_used": output["post_cutoff_data_used"],
        "runtime_seconds": output["runtime_seconds"],
    }, sort_keys=True))


if __name__ == "__main__":
    main()
