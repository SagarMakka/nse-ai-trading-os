"""Undo an accidental second completed-label shift in the replay cache."""
from __future__ import annotations

import pickle
from datetime import datetime, timedelta
from pathlib import Path

PATH = Path("artifacts/v4_s2_full_replay/prepared_corpus_causal_startlabel.pkl")


def main() -> None:
    with PATH.open("rb") as handle:
        days, nifty = pickle.load(handle)
    fixed = {}
    for day, values in nifty.items():
        fixed[day] = {}
        for label, close in values.items():
            stamp = datetime.strptime(label, "%H:%M") - timedelta(minutes=5)
            fixed[day][stamp.strftime("%H:%M")] = close
    with PATH.open("wb") as handle:
        pickle.dump((days, fixed), handle, protocol=pickle.HIGHEST_PROTOCOL)
    print({"output": str(PATH), "days": len(fixed)})


if __name__ == "__main__":
    main()
