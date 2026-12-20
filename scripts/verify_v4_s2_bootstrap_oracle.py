from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np


ROOT = Path(r"C:\NSE2-CP5")
INPUT = ROOT / "routeb_s2_corrected_certification.json"
OUTPUT = ROOT / "routeb_s2_bootstrap_oracle.json"
SEED = 20261012
REPLICATIONS = 10000


def independent_bootstrap(values: np.ndarray, block: int, rng: np.random.Generator) -> np.ndarray:
    n = len(values)
    starts = rng.integers(0, max(1, n - block + 1), size=(REPLICATIONS, int(math.ceil(n / block))))
    output = np.empty(REPLICATIONS, dtype=float)
    for row_number, row in enumerate(starts):
        sample = np.concatenate([values[index:index + block] for index in row])[:n]
        output[row_number] = sample.mean() * 10000.0
    return output


def main() -> None:
    result = json.loads(INPUT.read_text(encoding="utf-8"))["result"]
    values = np.asarray([float(row["daily_nav_return"]) for row in result["daily_nav_ledger"]], dtype=float)
    rng = np.random.default_rng(SEED)
    primary = independent_bootstrap(values, 5, rng)
    sensitivity = independent_bootstrap(values, 20, rng)
    output = {
        "input_series": "DAILY_NAV_RETURN",
        "rows": int(len(values)),
        "seed": SEED,
        "replications": REPLICATIONS,
        "primary_block_sessions": 5,
        "sensitivity_block_sessions": 20,
        "reference_99pct_lower_bound_bps": float(np.quantile(primary, 0.01)),
        "sensitivity_20_session_lower_bound_bps": float(np.quantile(sensitivity, 0.01)),
        "primary_distribution": {
            "mean_bps": float(primary.mean()),
            "std_bps": float(primary.std()),
            "min_bps": float(primary.min()),
            "p01_bps": float(np.quantile(primary, 0.01)),
            "p05_bps": float(np.quantile(primary, 0.05)),
            "p50_bps": float(np.quantile(primary, 0.50)),
            "p95_bps": float(np.quantile(primary, 0.95)),
            "p99_bps": float(np.quantile(primary, 0.99)),
            "max_bps": float(primary.max()),
        },
    }
    OUTPUT.write_text(json.dumps(output, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(output, sort_keys=True))


if __name__ == "__main__":
    main()
