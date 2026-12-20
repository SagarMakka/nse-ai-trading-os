from __future__ import annotations

import inspect
import os
import sys

import conftest as test_hang_guard

from app import storage


_EMPTY_RUNTIME_ENV_NAMES = (
    "ACCESS_TOKEN",
    "DHAN_ACCESS_TOKEN",
    "DHAN_CLIENT_ID",
    "EMAIL_TO",
    "LIVE_APPROVAL_CODE",
    "NSE_API_CONTROL_SCOPES",
    "NSE_API_CONTROL_TOKEN_SHA256",
    "NSE_ENGINE_STARTUP_COMMAND",
    "NSE_OFFLINE_ACCEPTANCE_TEST",
    "NSE_REMOTE_SSH_TARGET",
    "PAPERCLIP_API_KEY",
    "PAPERCLIP_API_URL",
    "PAPERCLIP_COMPANY_ID",
    "SMTP_APP_PASSWORD",
    "SMTP_USER",
    "ZERODHA_ACCESS_TOKEN",
    "ZERODHA_API_KEY",
    "ZERODHA_API_SECRET",
    "ZERODHA_PUBLIC_REDIRECT_URL",
    "ZERODHA_REDIRECT_URL",
)

_SAFE_RUNTIME_ENV = {
    "ACTIVE_POSITION_DHAN_WS_ENABLED": "false",
    "ACTIVE_POSITION_REST_FALLBACK_ENABLED": "false",
    "ACTIVE_POSITION_TICK_FEED_ENABLED": "false",
    "ALLOW_LIVE_TRADING": "false",
    "AUTO_HEALER_SAFE_EXECUTION_ENABLED": "false",
    "DATA_PROVIDER": "DEMO",
    "DHAN_LIVE_ORDER_ENABLED": "false",
    "DHAN_LIVE_TICK_FEED_ENABLED": "false",
    "EMAIL_REPORT_ENABLED": "false",
    "LIVE_NOT_ALLOWED": "true",
    "NSE_API_DOCS_ENABLED": "false",
    "NSE_EXECUTION_STORE_SHADOW_ENABLED": "false",
    "PAPER_AUTO_APPROVAL": "false",
    "TRADING_MODE": "PAPER",
    "ZERODHA_MARKET_DATA_ENABLED": "false",
    "ZERODHA_USE_REST_BACKUP": "false",
    "ZERODHA_USE_WEBSOCKET": "false",
}


def _unsafe_runtime_environment_names() -> list[str]:
    unsafe = [name for name in _EMPTY_RUNTIME_ENV_NAMES if os.environ.get(name)]
    unsafe.extend(
        name
        for name, expected in _SAFE_RUNTIME_ENV.items()
        if os.environ.get(name) != expected
    )
    return sorted(unsafe)


def test_pytest_has_hang_guard_configured() -> None:
    assert test_hang_guard.PYTEST_HANG_GUARD_SECONDS <= 300
    source = inspect.getsource(test_hang_guard._timeout)
    assert "PYTEST_HANG_GUARD_TIMEOUT" in source
    assert "dump_traceback" in source
    assert "os._exit(124)" in source


def test_pytest_conftest_bootstraps_exactly_once() -> None:
    assert sys.modules.get("conftest") is test_hang_guard


def test_pytest_uses_a_dedicated_state_root_for_each_test() -> None:
    current = storage.get_state_root()

    assert current.name.startswith("nse-pytest-case-")
    assert current != test_hang_guard._PYTEST_STATE_ROOT


def test_pytest_neutralizes_host_runtime_environment() -> None:
    assert _unsafe_runtime_environment_names() == []
