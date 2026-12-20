from __future__ import annotations

import importlib.util
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "windows" / "zerodha_daily_auth_app"
APP_PATH = APP_DIR / "zerodha_daily_auth_app.py"


def _load_app():
    spec = importlib.util.spec_from_file_location("zerodha_daily_auth_app_assets", APP_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_desktop_app_assets_exist() -> None:
    expected = {
        "zerodha_daily_auth_app.py",
        "config.template.json",
        "README.md",
        "build_windows_app.ps1",
        "install_windows_app.ps1",
        "ZerodhaDailyAuth.spec",
        "zerodha_daily_auth_fallback.ps1",
    }

    assert expected <= {path.name for path in APP_DIR.iterdir()}


def test_desktop_app_uses_fixed_registered_callback_url() -> None:
    app = _load_app()

    assert app.FIXED_CALLBACK_HOST == "127.0.0.1"
    assert app.FIXED_CALLBACK_PORT == 18765
    assert app.FIXED_CALLBACK_PATH == "/zerodha/callback"
    assert app.callback_url(app.default_config()) == "http://127.0.0.1:18765/zerodha/callback"
    assert app.validate_fixed_callback_config(app.default_config()) == (True, "CALLBACK_CONFIG_OK")


def test_desktop_app_rejects_random_callback_port() -> None:
    app = _load_app()
    cfg = app.default_config()
    cfg["callback_port"] = 19001

    ok, reason = app.validate_fixed_callback_config(cfg)

    assert ok is False
    assert reason == "CALLBACK_PORT_MUST_MATCH_REGISTERED_REDIRECT_18765"


def test_desktop_app_login_url_is_minimal_official_url() -> None:
    app = _load_app()

    assert app.build_login_url("kite-key") == "https://kite.zerodha.com/connect/login?v=3&api_key=kite-key"
    assert "redirect_url" not in app.build_login_url("kite-key")
    assert "redirect_params" not in app.build_login_url("kite-key")


def test_desktop_app_callback_parser_captures_token_without_displaying_it() -> None:
    app = _load_app()

    result = app.parse_callback("/zerodha/callback", "request_token=req-123&status=success")

    assert result.status == app.ZERODHA_CALLBACK_TOKEN_READY
    assert result.request_token == "req-123"


def test_desktop_app_callback_parser_reports_missing_token() -> None:
    app = _load_app()

    result = app.parse_callback("/zerodha/callback", "status=error&error=session_expired")

    assert result.status == app.ZERODHA_CALLBACK_ERROR
    assert result.error == "session_expired"


def test_desktop_app_timeout_path_without_real_listener(monkeypatch) -> None:
    app = _load_app()

    class FakeHTTPServer:
        def __init__(self, *_args, **_kwargs) -> None:
            self.timeout = None

        def handle_request(self) -> None:
            raise AssertionError("timeout test must not wait for a real request")

        def server_close(self) -> None:
            pass

    ticks = iter([0.0, 2.0])
    monkeypatch.setattr(app, "HTTPServer", FakeHTTPServer)
    monkeypatch.setattr(app.time, "monotonic", lambda: next(ticks))

    cfg = app.default_config()
    cfg["timeout_seconds"] = 1
    result = app.wait_for_callback(cfg)

    assert result.status == app.ZERODHA_CALLBACK_TIMEOUT
    assert result.error == app.ZERODHA_AUTHORIZE_NO_REDIRECT
