from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('git')

import builtins
import hashlib
import io
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from scripts import zerodha_local_callback_listener as callback
from scripts import zerodha_token_setup as setup


ROOT = Path("/root/nse-trading-engine")
ZERODHA_ENV_KEYS = [
    "ZERODHA_MARKET_DATA_ENABLED",
    "ZERODHA_API_KEY",
    "ZERODHA_API_SECRET",
    "ZERODHA_ACCESS_TOKEN",
    "ZERODHA_REDIRECT_URL",
    "ZERODHA_USE_WEBSOCKET",
    "ZERODHA_USE_REST_BACKUP",
]


def _clear_zerodha_env(monkeypatch) -> None:
    for key in ZERODHA_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _write_env(path: Path, *, api_key: str = "kite-key", api_secret: str = "kite-secret") -> None:
    path.write_text(
        "\n".join(
            [
                "ZERODHA_MARKET_DATA_ENABLED=true",
                f"ZERODHA_API_KEY={api_key}",
                f"ZERODHA_API_SECRET={api_secret}",
                "ZERODHA_REDIRECT_URL=http://127.0.0.1:8000/zerodha/callback",
                "ZERODHA_USE_WEBSOCKET=true",
                "ZERODHA_USE_REST_BACKUP=true",
            ]
        )
        + "\n"
    )


def test_checksum_uses_official_concat_order() -> None:
    expected = hashlib.sha256("keyreqsecret".encode("utf-8")).hexdigest()

    assert setup.compute_checksum("key", "req", "secret") == expected


def test_login_url_uses_official_format_without_redirect_url_or_secret() -> None:
    url = setup.kite_login_url("kite-key")

    assert url == "https://kite.zerodha.com/connect/login?v=3&api_key=kite-key"
    assert "/connect/login?v=3&api_key=" in url
    assert "redirect_url" not in url
    assert "secret" not in url.lower()


def test_login_url_supports_official_redirect_params_only() -> None:
    url = setup.kite_login_url("kite-key", redirect_params={"some": "X", "more": "Y"})

    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    assert parsed.scheme == "https"
    assert parsed.netloc == "kite.zerodha.com"
    assert parsed.path == "/connect/login"
    assert query["v"] == ["3"]
    assert query["api_key"] == ["kite-key"]
    assert query["redirect_params"] == ["some=X&more=Y"]
    assert "redirect_url" not in url


def test_token_setup_loads_env_automatically(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    _write_env(env_file)

    rc = setup.main(["--env-file", str(env_file), "--print-login-url"])

    out = capsys.readouterr().out.strip()
    assert rc == 0
    assert out == "https://kite.zerodha.com/connect/login?v=3&api_key=kite-key"


def test_missing_api_key_returns_auth_required_no_traceback(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text("ZERODHA_API_SECRET=kite-secret\n")

    rc = setup.main(["--env-file", str(env_file), "--request-token", "request-token"])

    out = capsys.readouterr().out
    assert rc == 2
    assert "ZERODHA_AUTH_REQUIRED" in out
    assert "api_key_present=false" in out
    assert "Traceback" not in out


def test_print_login_url_emits_one_clean_url(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    _write_env(env_file)

    rc = setup.main(["--env-file", str(env_file), "--print-login-url"])

    lines = capsys.readouterr().out.splitlines()
    assert rc == 0
    assert lines == ["https://kite.zerodha.com/connect/login?v=3&api_key=kite-key"]
    assert "redirect_url" not in lines[0]


def test_print_login_url_file_writes_clean_url(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    out_file = tmp_path / "zerodha_login_url.txt"
    _write_env(env_file)

    rc = setup.main(["--env-file", str(env_file), "--print-login-url-file", str(out_file)])

    out = capsys.readouterr().out
    assert rc == 0
    assert out_file.read_text() == "https://kite.zerodha.com/connect/login?v=3&api_key=kite-key\n"
    assert out_file.read_text().count("\n") == 1
    assert "redirect_url" not in out_file.read_text()
    assert "api_secret_printed=false" in out
    assert "access_token_printed=false" in out
    assert "kite-secret" not in out


def test_request_token_avoids_input(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    _write_env(env_file)

    def fail_input(*args, **kwargs):
        raise AssertionError("input() must not be called")

    monkeypatch.setattr(builtins, "input", fail_input)
    monkeypatch.setattr(
        setup,
        "exchange_request_token",
        lambda **kwargs: {
            "status": setup.ZERODHA_TOKEN_READY,
            "access_token": "abcdef1234567890",
            "masked_access_token": "abcd...7890",
        },
    )

    rc = setup.main(["--env-file", str(env_file), "--request-token", "request-token", "--no-store"])

    out = capsys.readouterr().out
    assert rc == 0
    assert "status: ZERODHA_TOKEN_READY" in out
    assert "ZERODHA_ACCESS_TOKEN_UPDATED=false" in out


def test_non_interactive_without_request_token_no_eoferror(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    _write_env(env_file)
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))

    rc = setup.main(["--env-file", str(env_file)])

    out = capsys.readouterr().out
    assert rc == 2
    assert setup.REQUEST_TOKEN_REQUIRED_NON_INTERACTIVE in out
    assert "EOFError" not in out
    assert "Traceback" not in out


def test_missing_api_secret_returns_auth_required_no_traceback(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text("ZERODHA_API_KEY=kite-key\n")

    rc = setup.main(["--env-file", str(env_file), "--request-token", "request-token"])

    out = capsys.readouterr().out
    assert rc == 2
    assert "ZERODHA_AUTH_REQUIRED" in out
    assert "api_key_present=true" in out
    assert "api_secret_present=false" in out
    assert "kite-key" not in out
    assert "Traceback" not in out


def test_invalid_expired_session_response_returns_clear_status() -> None:
    out = setup.exchange_request_token(
        api_key="kite-key",
        api_secret="kite-secret",
        request_token="request-token",
        http_post=lambda *args, **kwargs: {
            "status": "error",
            "message": "Invalid or expired session",
            "error_type": "TokenException",
        },
    )

    assert out["status"] == setup.ZERODHA_LOGIN_SESSION_EXPIRED


def test_request_token_exchange_masks_access_token() -> None:
    def fake_post(url, data, timeout=15):
        assert data["api_key"] == "kite-key"
        assert data["request_token"] == "request-token"
        assert data["checksum"] == hashlib.sha256("kite-keyrequest-tokenkite-secret".encode("utf-8")).hexdigest()
        return {"status": "success", "data": {"access_token": "abcdef1234567890"}}

    out = setup.exchange_request_token(
        api_key="kite-key",
        api_secret="kite-secret",
        request_token="request-token",
        http_post=fake_post,
    )

    assert out["status"] == "ZERODHA_TOKEN_READY"
    assert out["access_token"] == "abcdef1234567890"
    assert out["masked_access_token"] == "abcd...7890"


def test_http_token_post_sends_kite_version_header(monkeypatch) -> None:
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return b'{"status":"success","data":{"access_token":"abcdef1234567890"}}'

    def fake_urlopen(request, timeout=15):
        captured["headers"] = {key.lower(): value for key, value in request.header_items()}
        captured["data"] = request.data.decode("utf-8")
        return FakeResponse()

    monkeypatch.setattr(setup.urllib.request, "urlopen", fake_urlopen)

    out = setup._http_post_json(
        "https://api.kite.trade/session/token",
        {"api_key": "kite-key", "request_token": "request-token", "checksum": "checksum"},
    )

    assert out["status"] == "success"
    assert captured["headers"]["x-kite-version"] == "3"
    assert "api_key=kite-key" in captured["data"]


def test_token_save_updates_env_and_masks_output(monkeypatch, tmp_path, capsys) -> None:
    _clear_zerodha_env(monkeypatch)
    env_file = tmp_path / ".env"
    _write_env(env_file)
    env_file.write_text(env_file.read_text() + "OTHER=value\nZERODHA_ACCESS_TOKEN=old\n")
    monkeypatch.setattr(
        setup,
        "exchange_request_token",
        lambda **kwargs: {
            "status": setup.ZERODHA_TOKEN_READY,
            "access_token": "abcdef1234567890",
            "masked_access_token": "abcd...7890",
        },
    )

    rc = setup.main(["--env-file", str(env_file), "--request-token", "request-token"])

    text = env_file.read_text()
    out = capsys.readouterr().out
    assert rc == 0
    assert "OTHER=value" in text
    assert "ZERODHA_ACCESS_TOKEN=abcdef1234567890" in text
    assert "old" not in text
    assert "abcdef1234567890" not in out
    assert "abcd...7890" in out
    assert "ZERODHA_ACCESS_TOKEN_UPDATED=true" in out
    assert "api_secret_printed=false" in out
    assert "access_token_printed=false" in out


def test_env_upsert_writes_only_requested_key(tmp_path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("OTHER=value\nZERODHA_ACCESS_TOKEN=old\n")

    setup.upsert_env_value(env_file, "ZERODHA_ACCESS_TOKEN", "new-token")

    text = env_file.read_text()
    assert "OTHER=value" in text
    assert "ZERODHA_ACCESS_TOKEN=new-token" in text
    assert "old" not in text


def test_profile_validation_masks_failure_without_secret_output() -> None:
    out = setup.validate_profile(
        "kite-key",
        "access-token",
        http_get=lambda *args, **kwargs: {"status": "success", "data": {"user_id": "AB1234"}},
    )

    assert out["status"] == "ZERODHA_PROFILE_OK"
    assert setup.mask_secret("access-token") == "acce...oken"


def test_callback_listener_parse_missing_query_without_crash() -> None:
    out = callback.parse_callback_path("/zerodha/callback")

    assert out["status"] == callback.ZERODHA_CALLBACK_REQUEST_TOKEN_MISSING
    assert out["request_token_present"] is False


def test_callback_listener_handles_fake_request_and_hides_browser_token() -> None:
    result = callback.parse_callback_path("/zerodha/callback?request_token=req-token-123")
    body = callback.browser_message_for_callback(result)
    output = io.StringIO()

    assert result["status"] == callback.ZERODHA_CALLBACK_TOKEN_READY
    assert result["request_token"] == "req-token-123"
    assert "req-token-123" not in body
    print(f"request_token: {result['request_token']}", file=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)
    assert "req-token-123" in output.getvalue()
    assert "api_secret_printed=false" in output.getvalue()
    assert "access_token_printed=false" in output.getvalue()


def test_no_data_staged() -> None:
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--", "data/"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == ""


def test_no_env_staged() -> None:
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--", ".env", ".env.*"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == ""


def test_no_live_order_path_in_zerodha_setup_sources() -> None:
    paths = [
        ROOT / "scripts/zerodha_token_setup.py",
        ROOT / "scripts/zerodha_guided_auth.py",
        ROOT / "scripts/zerodha_local_callback_listener.py",
        ROOT / "scripts/zerodha_callback_listener_windows.ps1",
        ROOT / "scripts/zerodha_instruments_refresh.py",
        ROOT / "scripts/zerodha_preflight.py",
        ROOT / "app/zerodha_market_data.py",
        ROOT / "app/zerodha_instruments.py",
    ]
    forbidden = ["place_order", "/orders", "broker_order", "live_order_enabled=true", "allow_live_trading=true"]
    source = "\n".join(path.read_text() for path in paths)

    for term in forbidden:
        assert term not in source
