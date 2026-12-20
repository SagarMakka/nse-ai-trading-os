from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git')

import json
import subprocess
from datetime import datetime, timezone

from app import provider_intelligence as pi
from app import storage
from app.provider_intelligence import (
    LTP,
    PROVIDER_INTELLIGENCE_HISTORY_FILE,
    build_observation,
    compact_provider_intelligence_history,
    read_provider_intelligence_history,
    record_provider_observations,
)


def _observation(day: int):
    return build_observation(
        provider_name="dhan",
        data_type=LTP,
        symbol="RELIANCE",
        success=True,
        fresh=True,
        timestamp=datetime(2026, 7, day, 5, 0, tzinfo=timezone.utc),
    )


def test_compaction_keeps_history_bounded(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    observations = [_observation(day) for day in range(1, 32)]

    history = record_provider_observations(observations, keep_sessions=30)

    assert history["sessions_retained"] == 30
    assert len(history["observations"]) == 30
    assert history["observations"][0]["session_date"] == "2026-07-02"


def test_corrupt_history_file_fails_safe(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    (tmp_path / PROVIDER_INTELLIGENCE_HISTORY_FILE).write_text("{not json")

    history = read_provider_intelligence_history()

    assert history["observations"] == []
    assert "PROVIDER_INTELLIGENCE_HISTORY_CORRUPT" in history["warnings"]


def test_compact_tolerates_non_dict_rows() -> None:
    history = compact_provider_intelligence_history({"observations": [{"session_date": "2026-07-01"}, "bad"]})

    assert history["observation_count"] == 1


def test_large_history_read_and_record_are_bounded(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(storage, "DATA", tmp_path)
    monkeypatch.setattr(pi, "PROVIDER_INTELLIGENCE_MAX_READ_BYTES", 512)
    monkeypatch.setattr(pi, "PROVIDER_INTELLIGENCE_TAIL_READ_BYTES", 32_000)
    monkeypatch.setattr(pi, "PROVIDER_INTELLIGENCE_MAX_OBSERVATIONS", 50)
    storage.ensure()
    rows = [
        pi.provider_observation_to_dict(_observation((idx % 28) + 1))
        for idx in range(250)
    ]
    (tmp_path / PROVIDER_INTELLIGENCE_HISTORY_FILE).write_text(json.dumps({"version": 1, "observations": rows}, indent=2))

    history = record_provider_observations([_observation(31)], keep_sessions=30)

    assert history["observation_count"] <= 50
    assert len(history["observations"]) <= 50
    assert any("PROVIDER_INTELLIGENCE_HISTORY" in warning for warning in history["warnings"])


def test_no_data_or_env_staged() -> None:
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only"],
        cwd="/root/nse-trading-engine",
        capture_output=True,
        text=True,
        check=False,
    )
    staged = result.stdout.splitlines()

    assert not any(path.startswith("data/") for path in staged)
    assert not any(path == ".env" or path.startswith(".env.") for path in staged)
