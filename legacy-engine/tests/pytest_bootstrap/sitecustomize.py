"""Install the NSE pytest filesystem guard in child Python interpreters."""

from __future__ import annotations

import os
import sys

if str(os.getenv("NSE_TEST_MODE", "")).strip().lower() in {"1", "true", "yes", "on"}:
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    if os.getenv("PYTHONPYCACHEPREFIX"):
        sys.pycache_prefix = os.environ["PYTHONPYCACHEPREFIX"]
    sys.dont_write_bytecode = True
    from app.pytest_isolation_guard import install_pytest_filesystem_guard
    from nse_test_containment import install_test_containment

    install_pytest_filesystem_guard(os.environ["NSE_REPOSITORY_ROOT"])
    install_test_containment(os.environ["NSE_REPOSITORY_ROOT"])
