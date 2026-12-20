#!/usr/bin/env python3
from __future__ import annotations

import argparse
import getpass
import io
import os
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import urlparse

from app.zerodha_instruments import refresh_zerodha_instruments, zerodha_instruments_cache_current
from scripts.zerodha_local_callback_listener import (
    DEFAULT_HOST,
    DEFAULT_PATH,
    DEFAULT_PORT,
    ZERODHA_CALLBACK_TOKEN_READY,
    build_callback_server,
    serve_one_callback,
)
from scripts.zerodha_preflight import ZERODHA_BACKUP_READY, build_zerodha_preflight_report, format_report
from scripts.zerodha_token_setup import (
    PROJECT_ROOT,
    ZERODHA_AUTH_REQUIRED,
    ZERODHA_LOGIN_SESSION_EXPIRED,
    ZERODHA_REQUEST_TOKEN_INVALID,
    ZERODHA_TOKEN_READY,
    exchange_request_token,
    kite_login_url,
    load_zerodha_env,
    upsert_env_value,
    validate_profile,
    zerodha_cli_config_from_env,
)
from scripts.zerodha_redirect import parse_final_redirect_url


EXPECTED_REDIRECT_URL = "http://127.0.0.1:18765/zerodha/callback"

ZERODHA_ACCESS_TOKEN_UPDATED = "ZERODHA_ACCESS_TOKEN_UPDATED"
ZERODHA_CALLBACK_NOT_LOCAL_TO_BROWSER = "ZERODHA_CALLBACK_NOT_LOCAL_TO_BROWSER"
ZERODHA_REQUEST_TOKEN_REQUIRED = "ZERODHA_REQUEST_TOKEN_REQUIRED"
ZERODHA_PROVIDER_ERROR = "ZERODHA_PROVIDER_ERROR"


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


def _cfg_value(cfg: Any, name: str) -> str:
    return str(getattr(cfg, name, "") or "").strip()


def official_login_url_ok(login_url: str, api_key: str) -> bool:
    return login_url == kite_login_url(api_key) and "redirect_url=" not in login_url


def redirect_url_matches_expected(redirect_url: str) -> bool:
    return redirect_url.strip() == EXPECTED_REDIRECT_URL


def callback_requires_operator_machine(redirect_url: str) -> bool:
    parsed = urlparse(redirect_url or "")
    return parsed.hostname in {"127.0.0.1", "localhost"}


def config_missing_reasons(cfg: Any) -> list[str]:
    reasons: list[str] = []
    if not _bool(getattr(cfg, "zerodha_market_data_enabled", False)):
        reasons.append("ZERODHA_MARKET_DATA_ENABLED")
    if not _cfg_value(cfg, "zerodha_api_key"):
        reasons.append("ZERODHA_API_KEY")
    if not _cfg_value(cfg, "zerodha_api_secret"):
        reasons.append("ZERODHA_API_SECRET")
    if not _cfg_value(cfg, "zerodha_redirect_url"):
        reasons.append("ZERODHA_REDIRECT_URL")
    return reasons


def auth_config_ready(cfg: Any) -> bool:
    return not config_missing_reasons(cfg)


def build_guided_diagnostics(
    cfg: Any,
    *,
    profile_validator: Any | None = None,
    instrument_cache_checker: Any | None = None,
) -> dict[str, Any]:
    api_key = _cfg_value(cfg, "zerodha_api_key")
    redirect_url = _cfg_value(cfg, "zerodha_redirect_url")
    access_token = _cfg_value(cfg, "zerodha_access_token")
    login_url = kite_login_url(api_key) if api_key else ""
    diagnostics: dict[str, Any] = {
        "enabled": _bool(getattr(cfg, "zerodha_market_data_enabled", False)),
        "api_key_present": bool(api_key),
        "api_secret_present": bool(_cfg_value(cfg, "zerodha_api_secret")),
        "redirect_url_present": bool(redirect_url),
        "redirect_url_matches_expected": redirect_url_matches_expected(redirect_url),
        "expected_redirect_url": EXPECTED_REDIRECT_URL,
        "login_url_official": official_login_url_ok(login_url, api_key) if api_key else False,
        "redirect_url_query_present": "redirect_url=" in login_url,
        "callback_must_run_on_operator_machine": callback_requires_operator_machine(redirect_url),
        "server_side_callback_can_catch_windows_browser": False if callback_requires_operator_machine(redirect_url) else None,
        "access_token_present": bool(access_token),
        "access_token_status": "-",
        "instruments_cache_current": False,
        "api_secret_printed": False,
        "access_token_printed": False,
    }
    missing = config_missing_reasons(cfg)
    if missing:
        diagnostics["status"] = ZERODHA_AUTH_REQUIRED
        diagnostics["missing_config"] = missing
    elif diagnostics["callback_must_run_on_operator_machine"]:
        diagnostics["status"] = ZERODHA_CALLBACK_NOT_LOCAL_TO_BROWSER
    else:
        diagnostics["status"] = ZERODHA_REQUEST_TOKEN_REQUIRED

    checker = instrument_cache_checker or zerodha_instruments_cache_current
    try:
        diagnostics["instruments_cache_current"] = bool(checker())
    except Exception as exc:
        diagnostics["instruments_cache_status_error_type"] = type(exc).__name__

    if access_token and api_key:
        validator = profile_validator or validate_profile
        profile = validator(api_key, access_token)
        profile_status = str(profile.get("status") or ZERODHA_PROVIDER_ERROR)
        if profile_status == "ZERODHA_PROFILE_OK":
            diagnostics["access_token_status"] = ZERODHA_TOKEN_READY
        elif profile_status in {ZERODHA_AUTH_REQUIRED, ZERODHA_LOGIN_SESSION_EXPIRED, ZERODHA_REQUEST_TOKEN_INVALID}:
            diagnostics["access_token_status"] = ZERODHA_LOGIN_SESSION_EXPIRED
            diagnostics["status"] = ZERODHA_LOGIN_SESSION_EXPIRED
        else:
            diagnostics["access_token_status"] = profile_status
    return diagnostics


def print_guided_instructions(login_url: str, diagnostics: dict[str, Any], *, output: TextIO) -> None:
    print("ZERODHA_GUIDED_AUTH", file=output)
    print("credential_boundary: Enter Zerodha login credentials only on official kite.zerodha.com. This script never sees those credentials.", file=output)
    print("credential_storage=false", file=output)
    print("credential_automation=false", file=output)
    if login_url:
        print(f"login_url: {login_url}", file=output)
    print(f"status: {diagnostics.get('status')}", file=output)
    print(f"enabled: {str(diagnostics.get('enabled')).lower()}", file=output)
    print(f"api_key_present: {str(diagnostics.get('api_key_present')).lower()}", file=output)
    print(f"api_secret_present: {str(diagnostics.get('api_secret_present')).lower()}", file=output)
    print(f"redirect_url_present: {str(diagnostics.get('redirect_url_present')).lower()}", file=output)
    print(f"redirect_url_matches_expected: {str(diagnostics.get('redirect_url_matches_expected')).lower()}", file=output)
    print(f"login_url_official: {str(diagnostics.get('login_url_official')).lower()}", file=output)
    print(f"redirect_url_query_present: {str(diagnostics.get('redirect_url_query_present')).lower()}", file=output)
    print(f"callback_must_run_on_operator_machine: {str(diagnostics.get('callback_must_run_on_operator_machine')).lower()}", file=output)
    print(f"server_side_callback_can_catch_windows_browser: {str(diagnostics.get('server_side_callback_can_catch_windows_browser')).lower()}", file=output)
    print(f"access_token_present: {str(diagnostics.get('access_token_present')).lower()}", file=output)
    print(f"access_token_status: {diagnostics.get('access_token_status')}", file=output)
    print(f"instruments_cache_current: {str(diagnostics.get('instruments_cache_current')).lower()}", file=output)
    print("windows_callback_helper: scripts/zerodha_callback_listener_windows.ps1", file=output)
    print("fallback: run nse-zerodha-auth --paste-redirect and paste the final redirect URL into hidden input", file=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)


def print_auth_required(cfg: Any, diagnostics: dict[str, Any], *, output: TextIO) -> None:
    print(ZERODHA_AUTH_REQUIRED, file=output)
    print(f"enabled: {str(diagnostics.get('enabled')).lower()}", file=output)
    print(f"api_key_present: {str(bool(_cfg_value(cfg, 'zerodha_api_key'))).lower()}", file=output)
    print(f"api_secret_present: {str(bool(_cfg_value(cfg, 'zerodha_api_secret'))).lower()}", file=output)
    print(f"redirect_url_present: {str(bool(_cfg_value(cfg, 'zerodha_redirect_url'))).lower()}", file=output)
    print(f"missing_config: {','.join(diagnostics.get('missing_config') or [])}", file=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)


def exchange_and_store(
    *,
    cfg: Any,
    request_token: str,
    env_file: Path,
    no_store: bool = False,
    output: TextIO,
    exchange_fn: Any | None = None,
) -> tuple[int, str]:
    api_key = _cfg_value(cfg, "zerodha_api_key")
    api_secret = _cfg_value(cfg, "zerodha_api_secret")
    if not api_key or not api_secret:
        print(ZERODHA_AUTH_REQUIRED, file=output)
        print(f"api_key_present: {str(bool(api_key)).lower()}", file=output)
        print(f"api_secret_present: {str(bool(api_secret)).lower()}", file=output)
        print("api_secret_printed=false", file=output)
        print("access_token_printed=false", file=output)
        return 2, ZERODHA_AUTH_REQUIRED
    if not request_token:
        print(ZERODHA_REQUEST_TOKEN_REQUIRED, file=output)
        print("next_action: run nse-zerodha-auth to capture the callback and exchange through the existing auth authority", file=output)
        print("api_secret_printed=false", file=output)
        print("access_token_printed=false", file=output)
        return 2, ZERODHA_REQUEST_TOKEN_REQUIRED

    exchanged = (exchange_fn or exchange_request_token)(
        api_key=api_key,
        api_secret=api_secret,
        request_token=request_token.strip(),
    )
    status = str(exchanged.get("status") or ZERODHA_PROVIDER_ERROR)
    if status != ZERODHA_TOKEN_READY:
        print(status, file=output)
        if status == ZERODHA_LOGIN_SESSION_EXPIRED:
            print("next_action: generate a fresh login URL and exchange request_token immediately", file=output)
        elif status == ZERODHA_REQUEST_TOKEN_INVALID:
            print("next_action: start a fresh official login through nse-zerodha-auth; do not replay a one-time token", file=output)
        print("api_secret_printed=false", file=output)
        print("access_token_printed=false", file=output)
        return 2, status

    access_token = str(exchanged.get("access_token") or "")
    if not no_store:
        upsert_env_value(env_file, "ZERODHA_ACCESS_TOKEN", access_token)
        os.environ["ZERODHA_ACCESS_TOKEN"] = access_token
    print(f"status: {ZERODHA_ACCESS_TOKEN_UPDATED}", file=output)
    print("access_token_value_printed=false", file=output)
    print(f"ZERODHA_ACCESS_TOKEN_UPDATED={'false' if no_store else 'true'}", file=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)
    return 0, ZERODHA_ACCESS_TOKEN_UPDATED


def run_complete_steps(
    cfg: Any,
    *,
    output: TextIO,
    refresh_fn: Any | None = None,
    preflight_fn: Any | None = None,
) -> tuple[int, str]:
    refresh_fn = refresh_fn or refresh_zerodha_instruments
    preflight_fn = preflight_fn or build_zerodha_preflight_report
    try:
        refresh_report = refresh_fn(cfg)
        print(f"instruments_refresh_status: {refresh_report.get('status')}", file=output)
        preflight_report = preflight_fn(cfg)
        print("preflight:", file=output)
        print(format_report(preflight_report), file=output)
    except Exception as exc:
        print(f"status: {ZERODHA_PROVIDER_ERROR}", file=output)
        print(f"error_type: {type(exc).__name__}", file=output)
        print("api_secret_printed=false", file=output)
        print("access_token_printed=false", file=output)
        return 2, ZERODHA_PROVIDER_ERROR
    status = str(preflight_report.get("status") or ZERODHA_PROVIDER_ERROR)
    return (0 if status == ZERODHA_BACKUP_READY else 2), status


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Safe guided Zerodha Kite Connect auth workflow.", allow_abbrev=False)
    parser.add_argument("--manual", action="store_true", help="Print safe operator steps and diagnostics.")
    parser.add_argument("--paste-redirect", action="store_true", help="Paste the final redirect URL into hidden input.")
    parser.add_argument("--listen-local", action="store_true", help="Start a local callback listener on this machine.")
    parser.add_argument("--complete", action="store_true", help="After token exchange, refresh instruments and run preflight.")
    parser.add_argument("--timeout", type=int, default=180, help="Seconds to wait in --listen-local mode.")
    parser.add_argument("--env-file", default=str(PROJECT_ROOT / ".env"), help="Zerodha env file to load/update.")
    parser.add_argument("--no-store", action="store_true", help="Do not write the access token to disk.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    env_file = Path(args.env_file)
    load_zerodha_env(env_file, override=False)
    cfg = zerodha_cli_config_from_env()
    api_key = _cfg_value(cfg, "zerodha_api_key")
    login_url = kite_login_url(api_key) if api_key else ""
    try:
        diagnostics = build_guided_diagnostics(cfg)
    except Exception as exc:
        diagnostics = {"status": ZERODHA_PROVIDER_ERROR, "error_type": type(exc).__name__}

    if args.manual:
        print_guided_instructions(login_url, diagnostics, output=os.sys.stdout)
        return 0 if auth_config_ready(cfg) else 2

    if not auth_config_ready(cfg):
        print_auth_required(cfg, diagnostics, output=os.sys.stdout)
        return 2

    request_token = ""
    if args.paste_redirect:
        if not os.sys.stdin.isatty() or not os.sys.stderr.isatty():
            print("status: ZERODHA_REDIRECT_URL_REQUIRED")
            print("hidden_input_available=false")
            return 2
        try:
            raw_redirect = getpass.getpass("Paste final redirect URL (hidden): ")
        except (EOFError, KeyboardInterrupt):
            raw_redirect = ""
        request_token, redirect_status = parse_final_redirect_url(
            raw_redirect,
            expected_redirect_url=_cfg_value(cfg, "zerodha_redirect_url"),
        )
        if not request_token:
            print(f"status: {redirect_status}")
            print("request_token_printed=false")
            return 2
    if not request_token and args.listen_local:
        print_guided_instructions(login_url, diagnostics, output=os.sys.stdout)
        print(f"listener_url: http://{DEFAULT_HOST}:{DEFAULT_PORT}{DEFAULT_PATH}")
        try:
            server = build_callback_server(DEFAULT_HOST, DEFAULT_PORT, callback_path=DEFAULT_PATH)
        except OSError as exc:
            print(f"status: {ZERODHA_CALLBACK_NOT_LOCAL_TO_BROWSER}")
            print(f"listener_error_type: {type(exc).__name__}")
            print("next_action: run scripts/zerodha_callback_listener_windows.ps1 on the Windows browser machine")
            print("api_secret_printed=false")
            print("access_token_printed=false")
            return 2
        try:
            hidden_listener_output = io.StringIO()
            result = serve_one_callback(
                server,
                timeout=max(1, int(args.timeout)),
                output=hidden_listener_output,
                show_request_token=False,
            )
        finally:
            server.server_close()
        request_token = str(result.get("request_token") or "").strip()
        if result.get("status") != ZERODHA_CALLBACK_TOKEN_READY or not request_token:
            print(f"status: {ZERODHA_REQUEST_TOKEN_REQUIRED}")
            print("fallback: rerun nse-zerodha-auth --paste-redirect and paste the final redirect URL when prompted")
            print("api_secret_printed=false")
            print("access_token_printed=false")
            return 2
        print(f"callback_status: {ZERODHA_CALLBACK_TOKEN_READY}")
        print("request_token_value_printed=false")

    if not request_token:
        print_guided_instructions(login_url, diagnostics, output=os.sys.stdout)
        print(f"status: {ZERODHA_REQUEST_TOKEN_REQUIRED}")
        print("fallback: rerun nse-zerodha-auth --paste-redirect and paste the final redirect URL when prompted")
        return 2

    rc, status = exchange_and_store(
        cfg=cfg,
        request_token=request_token,
        env_file=env_file,
        no_store=bool(args.no_store),
        output=os.sys.stdout,
    )
    if rc != 0:
        return rc
    if args.complete:
        refreshed_cfg = zerodha_cli_config_from_env()
        complete_rc, _complete_status = run_complete_steps(refreshed_cfg, output=os.sys.stdout)
        return complete_rc
    return 0 if status == ZERODHA_ACCESS_TOKEN_UPDATED else 2


if __name__ == "__main__":
    raise SystemExit(main())
