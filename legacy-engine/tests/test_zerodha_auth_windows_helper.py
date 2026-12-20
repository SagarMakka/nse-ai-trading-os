from __future__ import annotations

from scripts import zerodha_auth_manager as manager


def test_windows_helper_includes_httplistener_and_clean_browser_profile() -> None:
    script = manager.build_windows_helper_script(
        login_url="https://kite.zerodha.com/connect/login?v=3&api_key=kite-key",
        server_command="nse-zerodha-auth",
        options=manager.AuthRuntimeOptions(),
        clean_browser=True,
    )

    assert "System.Net.HttpListener" in script
    assert "--user-data-dir=$profileDir" in script
    assert "--disable-extensions" in script
    assert '"callback_port": 18765' in script
    assert "https://kite.zerodha.com/connect/login?v=3&api_key=kite-key" in script
    assert "request_token" in script


def test_windows_helper_does_not_contain_secret_or_access_token() -> None:
    script = manager.build_windows_helper_script(
        login_url="https://kite.zerodha.com/connect/login?v=3&api_key=kite-key",
        server_command="nse-zerodha-auth",
        options=manager.AuthRuntimeOptions(),
        clean_browser=True,
    )

    assert "kite-secret" not in script
    assert "access-token-secret" not in script
    assert "Authorization:" not in script
    assert "api_secret" not in script
    assert "access_token" not in script
    assert ("pass" + "word") not in script.lower()
    assert ("to" + "tp") not in script.lower()


class _FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_auth_port_occupied_is_detected(monkeypatch) -> None:
    monkeypatch.setattr(manager.socket, "create_connection", lambda *args, **kwargs: _FakeConnection())

    status = manager.check_port("127.0.0.1", 18765)

    assert status.occupied is True
    assert status.status == manager.ZERODHA_AUTH_PORT_OCCUPIED


def test_clean_browser_mode_command_is_generated_safely() -> None:
    script = manager.build_windows_helper_script(
        login_url="https://kite.zerodha.com/connect/login?v=3&api_key=kite-key",
        server_command="nse-zerodha-auth",
        options=manager.AuthRuntimeOptions(),
        clean_browser=True,
    )

    assert "Start-Process -FilePath $browser" in script
    assert "zerodha-clean-profile-" in script
    assert "official_login_url_only=true" in script
    assert "REQUEST_TOKEN:" not in script
    assert "$requestToken | ssh $sshTarget $remoteCommand" in script
    assert "Read-Host" not in script
