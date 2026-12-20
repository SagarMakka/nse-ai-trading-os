"""Fail-closed state isolation for synthetic/fixture command-line tools."""

from __future__ import annotations

import argparse
import os
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Iterator, Sequence

from app import storage


def _enabled(name: str) -> bool:
    return str(os.getenv(name, "")).strip().lower() in {"1", "true", "yes", "on"}


@contextmanager
def fixture_cli_state_context(
    argv: Sequence[str],
    *,
    purpose: str,
    fixture_required: bool = False,
) -> Iterator[Path | None]:
    """Route fixture CLI artifacts to an explicit, external isolated state root.

    Production fixture invocations must provide ``--state-root``.  Pytest may
    inherit the mandatory external root installed by ``tests/conftest.py`` so
    existing subprocess-based CLI tests remain isolated without bespoke flags.
    """
    preflight = argparse.ArgumentParser(add_help=False)
    preflight.add_argument("--fixture", action="store_true")
    preflight.add_argument("--state-root")
    args, _ = preflight.parse_known_args(list(argv))

    if "-h" in argv or "--help" in argv:
        with nullcontext(None) as root:
            yield root
        return

    fixture_mode = bool(args.fixture or fixture_required)
    if args.state_root and not fixture_mode:
        preflight.error("--state-root is only valid with --fixture")

    if not fixture_mode:
        with nullcontext(None) as root:
            yield root
        return

    if args.state_root:
        root = storage.validate_isolated_state_root(
            args.state_root,
            purpose=purpose,
        )
    elif _enabled(storage.TEST_MODE_ENV):
        root = storage.validate_isolated_state_root(
            storage.get_state_root(),
            purpose=f"{purpose} (pytest inherited root)",
        )
    else:
        preflight.error(
            f"--state-root is required for {purpose} outside pytest"
        )

    with storage.state_root_context(root, purpose=purpose) as active_root:
        yield active_root
