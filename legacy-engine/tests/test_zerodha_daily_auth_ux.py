from __future__ import annotations

import io
from types import SimpleNamespace

import pytest

from scripts import zerodha_auth_manager as manager
from scripts import zerodha_guided_auth as guided
from scripts import zerodha_local_callback_listener as listener
from scripts import zerodha_token_setup as token_setup
from scripts.zerodha_redirect import parse_final_redirect_url


REDIRECT = "http://127.0.0.1:18765/zerodha/callback"


def _cfg():
    return SimpleNamespace(
        zerodha_market_data_enabled=True,
        zerodha_api_key="public-kite-key",
        zerodha_api_secret="fixture-api-secret",
        zerodha_access_token="",
        zerodha_redirect_url=REDIRECT,
    )


def test_help_is_parser_only_and_does_not_load_auth_configuration(monkeypatch, capsys):
    def forbidden_load(*_args, **_kwargs):
        raise AssertionError("help must not load auth configuration")

    monkeypatch.setattr(manager, "load_cfg", forbidden_load)
    with pytest.raises(SystemExit) as result:
        manager.main(["--help"])
    assert result.value.code == 0
    assert "--paste-redirect" in capsys.readouterr().out


def test_primary_parser_has_no_raw_request_token_argv_option():
    with pytest.raises(SystemExit) as result:
        manager.build_parser().parse_args(["--request-token"])
    assert result.value.code == 2


@pytest.mark.parametrize("parser", [manager.build_parser, guided.build_parser, token_setup.build_parser])
def test_supported_auth_parsers_do_not_accept_token_argv(parser):
    with pytest.raises(SystemExit) as result:
        parser().parse_args(["--request-token"])
    assert result.value.code == 2


def test_callback_server_is_loopback_only(monkeypatch):
    calls = []

    class FakeServer:
        def __init__(self, address, *_args, **_kwargs):
            calls.append(address)

    monkeypatch.setattr(listener, "_CallbackHTTPServer", FakeServer)
    listener.build_callback_server("127.0.0.1", 0)
    assert calls == [("127.0.0.1", 0)]
    with pytest.raises(ValueError, match="loopback only"):
        listener.build_callback_server("0.0.0.0", 0)


def test_callback_listener_output_is_redacted_and_wait_is_bounded():
    class FakeServer:
        result = {
            "status": listener.ZERODHA_CALLBACK_TOKEN_READY,
            "request_token": "callback-secret-never-output",
            "path_ok": True,
            "state_ok": True,
        }

        def handle_request(self):
            assert self.timeout == 45

    output = io.StringIO()
    result = listener.serve_one_callback(FakeServer(), timeout=45, output=output)
    assert result["request_token"] == "callback-secret-never-output"
    assert "callback-secret-never-output" not in output.getvalue()
    assert "request_token_printed=false" in output.getvalue()


def test_redirect_url_parser_checks_origin_path_token_and_state():
    token, status = parse_final_redirect_url(
        REDIRECT + "?request_token=fixture-request-token&state=nonce-1",
        expected_redirect_url=REDIRECT,
        expected_state="nonce-1",
    )
    assert (token, status) == ("fixture-request-token", manager.ZERODHA_CALLBACK_TOKEN_READY)
    assert parse_final_redirect_url(
        "http://127.0.0.1:18765/wrong?request_token=x",
        expected_redirect_url=REDIRECT,
    )[0] == ""
    assert parse_final_redirect_url(
        REDIRECT + "?request_token=x&state=wrong",
        expected_redirect_url=REDIRECT,
        expected_state="right",
    )[1] == "ZERODHA_AUTH_STATE_MISMATCH"
    assert parse_final_redirect_url(
        REDIRECT + "?request_token=&request_token=x",
        expected_redirect_url=REDIRECT,
    )[0] == ""
    assert not listener.callback_success({"status": listener.ZERODHA_CALLBACK_TOKEN_READY, "request_token_present": True, "path_ok": False})
    assert not listener.callback_success({"status": listener.ZERODHA_CALLBACK_TOKEN_READY, "request_token_present": True, "path_ok": True, "state_ok": False})


def test_paste_fallback_hides_input_and_never_prints_token():
    output = io.StringIO()
    token = "fixture-request-token-never-output"
    rc, status, extracted = manager.capture_pasted_redirect(
        cfg=_cfg(),
        options=manager.AuthRuntimeOptions(use_redirect_params=False),
        output=output,
        prompt_fn=lambda _prompt: REDIRECT + f"?request_token={token}",
    )
    assert rc == 0
    assert status == manager.ZERODHA_CALLBACK_TOKEN_READY
    assert extracted == token
    assert token not in output.getvalue()
    assert "request_token_printed=false" in output.getvalue()


def test_callback_timeout_falls_back_to_same_redirect_and_preserves_state(monkeypatch):
    class FakeServer:
        def server_close(self):
            pass

    token = "fixture-request-token-never-output"
    monkeypatch.setattr(manager.secrets, "token_urlsafe", lambda _size: "one-time-state")
    monkeypatch.setattr(manager, "check_port", lambda *_args: manager.PortStatus("127.0.0.1", 18765, False, "PORT_AVAILABLE"))
    monkeypatch.setattr(manager, "build_callback_server", lambda *_args, **_kwargs: FakeServer())
    monkeypatch.setattr(
        manager,
        "serve_one_callback",
        lambda *_args, **_kwargs: {"status": manager.ZERODHA_CALLBACK_TIMEOUT, "request_token": ""},
    )
    monkeypatch.setattr(manager.sys, "stdin", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(manager.sys, "stderr", SimpleNamespace(isatty=lambda: True))
    monkeypatch.setattr(
        manager.getpass,
        "getpass",
        lambda _prompt: REDIRECT + f"?request_token={token}&state=one-time-state",
    )
    output = io.StringIO()

    rc, status, extracted = manager.capture_callback_request_token(
        cfg=_cfg(),
        options=manager.AuthRuntimeOptions(timeout_seconds=1, use_redirect_params=True),
        output=output,
    )
    assert rc == 0
    assert status == manager.ZERODHA_CALLBACK_TOKEN_READY
    assert extracted == token
    assert "request_token_present=true" in output.getvalue()
    assert token not in output.getvalue()
    assert "one-time-state" in output.getvalue()  # state is embedded in the login URL


@pytest.mark.parametrize("negative_evidence", [{"path_ok": False}, {"path_ok": True, "state_ok": False}])
def test_callback_negative_path_or_state_cannot_yield_request_token(monkeypatch, negative_evidence):
    class FakeServer:
        def server_close(self):
            pass

    leaked_candidate = "must-not-be-accepted-token"
    monkeypatch.setattr(manager.secrets, "token_urlsafe", lambda _size: "expected-state")
    monkeypatch.setattr(manager, "check_port", lambda *_args: manager.PortStatus("127.0.0.1", 18765, False, "PORT_AVAILABLE"))
    monkeypatch.setattr(manager, "build_callback_server", lambda *_args, **_kwargs: FakeServer())
    monkeypatch.setattr(
        manager,
        "serve_one_callback",
        lambda *_args, **_kwargs: {
            "status": manager.ZERODHA_CALLBACK_TOKEN_READY,
            "request_token": leaked_candidate,
            "path_ok": True,
            "state_ok": True,
            **negative_evidence,
        },
    )
    monkeypatch.setattr(manager.sys, "stdin", SimpleNamespace(isatty=lambda: False))
    monkeypatch.setattr(manager.sys, "stderr", SimpleNamespace(isatty=lambda: False))
    output = io.StringIO()

    rc, _status, request_token = manager.capture_callback_request_token(
        cfg=_cfg(),
        options=manager.AuthRuntimeOptions(use_redirect_params=True),
        output=output,
    )
    assert rc == 2
    assert request_token == ""
    assert leaked_candidate not in output.getvalue()


def test_final_redirect_mismatch_never_yields_token():
    token, status = parse_final_redirect_url(
        "https://attacker.example/zerodha/callback?request_token=fixture-token",
        expected_redirect_url=REDIRECT,
    )
    assert token == ""
    assert status == "ZERODHA_REDIRECT_URL_MISMATCH"


def test_exchange_failure_preserves_existing_token_and_is_not_retried(tmp_path, monkeypatch):
    monkeypatch.delenv("ZERODHA_ACCESS_TOKEN", raising=False)
    env_file = tmp_path / "auth.env"
    env_file.write_text("ZERODHA_ACCESS_TOKEN=previous-token\n")
    calls = []
    output = io.StringIO()

    rc, _status = guided.exchange_and_store(
        cfg=_cfg(),
        request_token="request-token-fixture",
        env_file=env_file,
        output=output,
        exchange_fn=lambda **_kwargs: calls.append("called") or {"status": "ZERODHA_PROVIDER_ERROR"},
    )
    assert rc == 2
    assert calls == ["called"]
    assert env_file.read_text() == "ZERODHA_ACCESS_TOKEN=previous-token\n"
    assert "request-token-fixture" not in output.getvalue()
    assert "fixture-api-secret" not in output.getvalue()


def test_successful_store_reports_status_without_token_fragments(tmp_path, monkeypatch):
    monkeypatch.delenv("ZERODHA_ACCESS_TOKEN", raising=False)
    env_file = tmp_path / "auth.env"
    output = io.StringIO()
    access_token = "fixture-access-token-never-output"

    rc, _status = guided.exchange_and_store(
        cfg=_cfg(),
        request_token="request-token-fixture",
        env_file=env_file,
        output=output,
        exchange_fn=lambda **_kwargs: {"status": "ZERODHA_TOKEN_READY", "access_token": access_token},
    )
    assert rc == 0
    assert access_token not in output.getvalue()
    assert f"ZERODHA_ACCESS_TOKEN={access_token}" in env_file.read_text()
    assert env_file.stat().st_mode & 0o777 == 0o600
    assert "access_token_value_printed=false" in output.getvalue()
