from __future__ import annotations

from types import SimpleNamespace

from scripts import zerodha_auth_manager as manager


def _cfg(**overrides):
    base = {
        "zerodha_market_data_enabled": True,
        "zerodha_api_key": "kite-key",
        "zerodha_api_secret": "kite-secret",
        "zerodha_access_token": "access-token-secret",
        "zerodha_redirect_url": "http://127.0.0.1:18765/zerodha/callback",
        "zerodha_use_websocket": True,
        "zerodha_use_rest_backup": True,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _installer() -> str:
    return manager.build_windows_installer_script(
        cfg=_cfg(),
        options=manager.AuthRuntimeOptions(),
        server_host="192.0.2.10",
        server_user="root",
    )


def test_desktop_installer_creates_desktop_and_start_menu_shortcuts() -> None:
    script = _installer()

    assert "$ShortcutPath = Join-Path $DesktopPath \"Zerodha Daily Auth.lnk\"" in script
    assert "$StartMenuShortcutPath = Join-Path $StartMenuDir \"Zerodha Daily Auth.lnk\"" in script
    assert "$Shortcut.TargetPath = $TargetPath" in script
    assert "$StartMenuShortcut.TargetPath = $TargetPath" in script
    assert "$Shortcut.WorkingDirectory = $InstallDir" in script
    assert "$StartMenuShortcut.WorkingDirectory = $InstallDir" in script


def test_desktop_installer_installs_app_and_fallback_helper_only_as_backup() -> None:
    script = _installer()

    assert "$AppPath = Join-Path $InstallDir \"zerodha_daily_auth_app.py\"" in script
    assert "$ExePath = Join-Path $InstallDir \"ZerodhaDailyAuth.exe\"" in script
    assert "$FallbackPath = Join-Path $InstallDir \"zerodha_daily_auth_fallback.ps1\"" in script
    assert "script_mode_fallback:" in script
    assert "fallback_helper_path:" in script
    assert "$Shortcut.TargetPath = \"powershell.exe\"" not in script


def test_desktop_installer_uses_fixed_port_and_rejects_other_port() -> None:
    script = _installer()

    assert "[int]$Port = 18765" in script
    assert "if ($Port -ne 18765)" in script
    assert "callback_url: http://127.0.0.1:18765/zerodha/callback" in script


def test_desktop_installer_writes_config_json_without_bom() -> None:
    script = _installer()
    static_installer = manager.windows_desktop_app_source_dir().joinpath("install_windows_app.ps1").read_text(encoding="utf-8")

    for installer_text in (script, static_installer):
        assert "$NoBomUtf8 = New-Object System.Text.UTF8Encoding $false" in installer_text
        assert "$ConfigJson = $Config | ConvertTo-Json -Depth 4" in installer_text
        assert "[System.IO.File]::WriteAllText($ConfigPath, $ConfigJson, $NoBomUtf8)" in installer_text
        assert "$Config | ConvertTo-Json -Depth 4 | Set-Content -Encoding UTF8 -Path $ConfigPath" not in installer_text


def test_desktop_installer_contains_no_secret_values() -> None:
    script = _installer()
    lowered = script.lower()

    assert "kite-secret" not in script
    assert "access-token-secret" not in script
    assert "authorization:" not in lowered
    assert "api_secret" not in lowered
    assert "access_token" not in lowered
