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


def _helper() -> str:
    return manager.build_windows_helper_script(
        login_url="https://kite.zerodha.com/connect/login?v=3&api_key=kite-key",
        server_command="nse-zerodha-auth",
        options=manager.AuthRuntimeOptions(),
        server_host="192.0.2.10",
        server_user="root",
        clean_browser=True,
    )


def _installer() -> str:
    return manager.build_windows_installer_script(
        cfg=_cfg(),
        options=manager.AuthRuntimeOptions(),
        server_host="192.0.2.10",
        server_user="root",
    )


def test_windows_installer_creates_expected_paths_and_shortcuts() -> None:
    script = _installer()

    assert "NSE-Zerodha-Auth" in script
    assert "config.json" in script
    assert "zerodha_daily_auth_app.py" in script
    assert "ZerodhaDailyAuth.exe" in script
    assert "zerodha_daily_auth_fallback.ps1" in script
    assert "Zerodha Daily Auth.lnk" in script
    assert "CreateShortcut" in script
    assert "Desktop" in script
    assert "StartMenu" in script


def test_windows_helper_uses_httplistener_on_18765() -> None:
    script = _helper()

    assert "System.Net.HttpListener" in script
    assert '"callback_port": 18765' in script
    assert '"callback_path": "/zerodha/callback"' in script
    assert "http://$HostName`:$Port$ExpectedPath/" in script


def test_windows_helper_launches_clean_browser_temp_profile() -> None:
    script = _helper()

    assert "zerodha-clean-profile-" in script
    assert "--user-data-dir=$profileDir" in script
    assert "--disable-extensions" in script
    assert "Microsoft\\Edge\\Application\\msedge.exe" in script
    assert "Google\\Chrome\\Application\\chrome.exe" in script


def test_windows_helper_pipes_token_to_ssh_stdin_not_command_arg() -> None:
    script = _helper()

    assert "$requestToken | ssh $sshTarget $remoteCommand" in script
    assert "nse-zerodha-auth --request-token-stdin --complete" in script
    assert "REQUEST_TOKEN:" not in script
    assert "--request-token $requestToken" not in script
    assert "--request-token `\"$requestToken" not in script


def test_windows_helper_does_not_contain_secret_or_credential_fields() -> None:
    script = _helper()
    lowered = script.lower()

    assert "kite-secret" not in script
    assert "access-token-secret" not in script
    assert "authorization:" not in lowered
    assert "api_secret" not in lowered
    assert "access_token" not in lowered
    assert ("pass" + "word") not in lowered
    assert ("to" + "tp") not in lowered


def test_windows_installer_does_not_contain_secret_or_credential_fields() -> None:
    script = _installer()
    lowered = script.lower()

    assert "kite-secret" not in script
    assert "access-token-secret" not in script
    assert "authorization:" not in lowered
    assert "api_secret" not in lowered
    assert "access_token" not in lowered
    assert ("pass" + "word") not in lowered
    assert ("to" + "tp") not in lowered


def test_desktop_shortcut_generation_is_represented() -> None:
    script = _installer()

    assert "$ShortcutPath = Join-Path $DesktopPath \"Zerodha Daily Auth.lnk\"" in script
    assert "$Shortcut.TargetPath = $TargetPath" in script
    assert "$Shortcut.WorkingDirectory = $InstallDir" in script
    assert "pythonw.exe" in script
