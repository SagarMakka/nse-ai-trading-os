from __future__ import annotations

import json
import os
import stat
from pathlib import Path


def test_active_pytest_cache_is_unique_external_and_private(request) -> None:
    repository = Path(__file__).resolve().parents[1]
    cache_root = request.config.cache._cachedir.resolve()  # noqa: SLF001
    run_root = cache_root.parent

    assert repository not in (cache_root, *cache_root.parents)
    assert run_root.name.startswith("run-")
    assert cache_root.name == "cache"
    assert stat.S_IMODE(run_root.stat().st_mode) == 0o700
    assert os.environ.get("NSE_PYTEST_CACHE_DIR") == str(cache_root)


def test_debug_cache_seed_preserves_last_failed_without_secret_state(
    tmp_path: Path,
) -> None:
    from tests.pytest_bootstrap.pytest_cache_isolation import seed_debug_cache

    previous = tmp_path / "previous" / "cache"
    destination = tmp_path / "next" / "cache"
    values = previous / "v" / "cache"
    values.mkdir(parents=True)
    (values / "lastfailed").write_text(
        json.dumps({"tests/test_example.py::test_failure": True}),
        encoding="utf-8",
    )
    (values / "nodeids").write_text(
        json.dumps(["tests/test_example.py::test_failure"]),
        encoding="utf-8",
    )
    (previous / "provider-secret").write_text("must-not-copy", encoding="utf-8")

    seed_debug_cache(previous, destination)

    assert json.loads((destination / "v" / "cache" / "lastfailed").read_text()) == {
        "tests/test_example.py::test_failure": True
    }
    assert json.loads((destination / "v" / "cache" / "nodeids").read_text()) == [
        "tests/test_example.py::test_failure"
    ]
    assert not (destination / "provider-secret").exists()
