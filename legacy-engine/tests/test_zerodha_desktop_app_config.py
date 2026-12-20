from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from scripts import zerodha_auth_manager as manager


ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "windows" / "zerodha_daily_auth_app" / "zerodha_daily_auth_app.py"
CONFIG_TEMPLATE = ROOT / "windows" / "zerodha_daily_auth_app" / "config.template.json"


def _load_app():
    spec = importlib.util.spec_from_file_location("zerodha_daily_auth_app_config", APP_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_config_template_uses_registered_port_and_path() -> None:
    config = json.loads(CONFIG_TEMPLATE.read_text(encoding="utf-8"))

    assert config["callback_host"] == "127.0.0.1"
    assert config["callback_port"] == 18765
    assert config["callback_path"] == "/zerodha/callback"
    assert config["auto_stop_code_process"] is False
    assert config["auto_stop_stale_helper"] is True


def test_app_config_loads_without_bom_from_user_profile_style_file_without_secret_fields(tmp_path) -> None:
    app = _load_app()
    config_file = tmp_path / "config.json"
    config_file.write_text(
        json.dumps(
            {
                "server_host": "server.example",
                "api_key": "kite-key",
                "api_secret": "must-not-load",
                "access_token": "must-not-load",
                "callback_port": 18765,
                "callback_path": "/zerodha/callback",
            }
        ),
        encoding="utf-8",
    )

    cfg = app.load_config(config_file)

    assert cfg["server_host"] == "server.example"
    assert cfg["api_key"] == "kite-key"
    assert cfg["callback_port"] == 18765
    assert cfg["callback_path"] == "/zerodha/callback"
    assert "api_secret" not in cfg
    assert "access_token" not in cfg


def test_app_config_loads_with_utf8_bom(tmp_path) -> None:
    app = _load_app()
    config_file = tmp_path / "config.json"
    payload = {
        "server_host": "server.example",
        "api_key": "kite-key",
        "callback_port": 18765,
        "callback_path": "/zerodha/callback",
    }
    config_file.write_bytes(b"\xef\xbb\xbf" + json.dumps(payload).encode("utf-8"))

    cfg = app.load_config(config_file)

    assert cfg["server_host"] == "server.example"
    assert cfg["api_key"] == "kite-key"
    assert cfg["callback_port"] == 18765
    assert cfg["callback_path"] == "/zerodha/callback"


def test_app_config_invalid_json_returns_safe_config_read_failure(tmp_path) -> None:
    app = _load_app()
    config_file = tmp_path / "config.json"
    config_file.write_text("{not-json", encoding="utf-8")

    with pytest.raises(app.ConfigReadError) as exc_info:
        app.load_config(config_file)

    message = str(exc_info.value)
    assert app.CONFIG_READ_FAILED in message
    assert "JSONDecodeError" in message
    assert str(config_file) in message
    assert "Next action:" in message
    assert "request_token" not in message
    assert "api_secret" not in message
    assert "access_token" not in message


def test_server_desktop_config_uses_port_18765_and_stdin_command() -> None:
    cfg = type("Cfg", (), {"zerodha_api_key": "kite-key"})()

    config = manager.build_windows_desktop_config(
        cfg=cfg,
        options=manager.AuthRuntimeOptions(),
        server_host="192.0.2.10",
        server_user="root",
    )

    assert config["callback_port"] == 18765
    assert config["callback_path"] == "/zerodha/callback"
    assert config["api_key"] == "kite-key"
    assert "nse-zerodha-auth --request-token-stdin --complete" in config["remote_auth_command"]
    assert "api_secret" not in config
    assert "access_token" not in config
