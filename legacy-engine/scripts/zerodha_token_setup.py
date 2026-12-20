#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import getpass
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.error import HTTPError, URLError
from scripts.zerodha_redirect import parse_final_redirect_url


KITE_API_BASE = "https://api.kite.trade"
KITE_LOGIN_URL = "https://kite.zerodha.com/connect/login"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
ZERODHA_ENV_KEYS = frozenset(
    {
        "ZERODHA_MARKET_DATA_ENABLED",
        "ZERODHA_API_KEY",
        "ZERODHA_API_SECRET",
        "ZERODHA_ACCESS_TOKEN",
        "ZERODHA_REDIRECT_URL",
        "ZERODHA_PROVIDER_ROLE",
        "ZERODHA_USE_WEBSOCKET",
        "ZERODHA_USE_REST_BACKUP",
        "ZERODHA_LTP_STALE_SECONDS",
        "ZERODHA_CANDLE_STALE_SECONDS",
    }
)
ZERODHA_TOKEN_READY = "ZERODHA_TOKEN_READY"
ZERODHA_AUTH_REQUIRED = "ZERODHA_AUTH_REQUIRED"
ZERODHA_LOGIN_SESSION_EXPIRED = "ZERODHA_LOGIN_SESSION_EXPIRED"
ZERODHA_REQUEST_TOKEN_INVALID = "ZERODHA_REQUEST_TOKEN_INVALID"
ZERODHA_PROVIDER_ERROR = "ZERODHA_PROVIDER_ERROR"
REQUEST_TOKEN_REQUIRED_NON_INTERACTIVE = "REQUEST_TOKEN_REQUIRED_NON_INTERACTIVE"


class ZerodhaSetupError(Exception):
    def __init__(
        self,
        status: str,
        *,
        message: str = "",
        error_type: str = "",
        http_status: int | None = None,
    ) -> None:
        super().__init__(status)
        self.status = status
        self.message = message
        self.error_type = error_type
        self.http_status = http_status


def mask_secret(value: str | None) -> str:
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 8:
        return "***"
    return f"{text[:4]}...{text[-4:]}"


def locate_project_root(start: Path | None = None) -> Path:
    current = (start or Path(__file__)).resolve()
    if current.is_file():
        current = current.parent
    for candidate in (current, *current.parents):
        if (candidate / "app").is_dir() and (candidate / "scripts").is_dir():
            return candidate
    return PROJECT_ROOT


def _strip_inline_comment(value: str) -> str:
    quote: str | None = None
    escaped = False
    out: list[str] = []
    for idx, char in enumerate(value):
        if escaped:
            out.append(char)
            escaped = False
            continue
        if char == "\\":
            out.append(char)
            escaped = True
            continue
        if char in {"'", '"'}:
            quote = None if quote == char else char if quote is None else quote
            out.append(char)
            continue
        if char == "#" and quote is None and (idx == 0 or value[idx - 1].isspace()):
            break
        out.append(char)
    return "".join(out).strip()


def _parse_env_assignment(line: str) -> tuple[str, str] | None:
    text = line.strip()
    if not text or text.startswith("#"):
        return None
    if text.startswith("export "):
        text = text[len("export ") :].strip()
    if "=" not in text:
        return None
    key, raw_value = text.split("=", 1)
    key = key.strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        return None
    value = _strip_inline_comment(raw_value.strip())
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        value = value[1:-1]
    return key, value


def load_zerodha_env(env_file: Path | str | None = None, *, override: bool = False) -> dict[str, str]:
    path = Path(env_file) if env_file else locate_project_root() / ".env"
    loaded: dict[str, str] = {}
    try:
        lines = path.read_text().splitlines()
    except FileNotFoundError:
        return loaded
    except OSError:
        return loaded
    for line in lines:
        parsed = _parse_env_assignment(line)
        if not parsed:
            continue
        key, value = parsed
        if key not in ZERODHA_ENV_KEYS:
            continue
        loaded[key] = value
        if override or key not in os.environ:
            os.environ[key] = value
    return loaded


def _env_bool(name: str, default: bool = False) -> bool:
    return str(os.getenv(name, str(default))).strip().lower() in {"1", "true", "yes", "y", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)).strip())
    except Exception:
        return default


def zerodha_cli_config_from_env() -> SimpleNamespace:
    return SimpleNamespace(
        zerodha_market_data_enabled=_env_bool("ZERODHA_MARKET_DATA_ENABLED", False),
        zerodha_api_key=os.getenv("ZERODHA_API_KEY", "").strip(),
        zerodha_api_secret=os.getenv("ZERODHA_API_SECRET", "").strip(),
        zerodha_access_token=os.getenv("ZERODHA_ACCESS_TOKEN", "").strip(),
        zerodha_redirect_url=os.getenv("ZERODHA_REDIRECT_URL", "").strip(),
        zerodha_provider_role=os.getenv("ZERODHA_PROVIDER_ROLE", "backup").strip().lower(),
        zerodha_use_websocket=_env_bool("ZERODHA_USE_WEBSOCKET", True),
        zerodha_use_rest_backup=_env_bool("ZERODHA_USE_REST_BACKUP", True),
        zerodha_ltp_stale_seconds=_env_int("ZERODHA_LTP_STALE_SECONDS", 5),
        zerodha_candle_stale_seconds=_env_int("ZERODHA_CANDLE_STALE_SECONDS", 1800),
    )


def kite_login_url(api_key: str, *, redirect_params: dict[str, str] | None = None) -> str:
    params = [("v", "3"), ("api_key", api_key)]
    if redirect_params:
        params.append(("redirect_params", urllib.parse.urlencode(redirect_params)))
    return f"{KITE_LOGIN_URL}?{urllib.parse.urlencode(params)}"


def _kite_error_status(message: str = "", error_type: str = "", *, default: str = ZERODHA_AUTH_REQUIRED) -> str:
    text = f"{message} {error_type}".lower()
    if "session" in text or "expired" in text:
        return ZERODHA_LOGIN_SESSION_EXPIRED
    if "request_token" in text or "request token" in text:
        return ZERODHA_REQUEST_TOKEN_INVALID
    if "token" in text and "invalid" in text:
        return ZERODHA_LOGIN_SESSION_EXPIRED
    if "api_key" in text or "api key" in text or "checksum" in text:
        return ZERODHA_AUTH_REQUIRED
    return default


def compute_checksum(api_key: str, request_token: str, api_secret: str) -> str:
    return hashlib.sha256(f"{api_key}{request_token}{api_secret}".encode("utf-8")).hexdigest()


def _http_post_json(url: str, data: dict[str, str], *, timeout: int = 15) -> dict[str, Any]:
    payload = urllib.parse.urlencode(data).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"X-Kite-Version": "3"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8")
        except Exception:
            pass
        parsed_error: dict[str, Any] = {}
        try:
            decoded = json.loads(raw)
            parsed_error = decoded if isinstance(decoded, dict) else {}
        except Exception:
            pass
        message = str(parsed_error.get("message") or raw or exc.reason or "")
        error_type = str(parsed_error.get("error_type") or "")
        raise ZerodhaSetupError(
            _kite_error_status(message, error_type, default=ZERODHA_PROVIDER_ERROR),
            message=message,
            error_type=error_type,
            http_status=exc.code,
        ) from None
    except URLError as exc:
        raise ZerodhaSetupError(ZERODHA_PROVIDER_ERROR, message=str(exc.reason), error_type=type(exc).__name__) from None
    try:
        parsed = json.loads(raw)
    except Exception as exc:
        raise ZerodhaSetupError(
            ZERODHA_PROVIDER_ERROR,
            message="invalid_json_response",
            error_type=type(exc).__name__,
        ) from None
    return parsed if isinstance(parsed, dict) else {}


def _http_get_json(url: str, *, api_key: str, access_token: str, timeout: int = 15) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"token {api_key}:{access_token}",
            "X-Kite-Version": "3",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
    parsed = json.loads(raw)
    return parsed if isinstance(parsed, dict) else {}


def exchange_request_token(
    *,
    api_key: str,
    api_secret: str,
    request_token: str,
    http_post: Any | None = None,
) -> dict[str, Any]:
    if not api_key or not api_secret:
        return {"status": ZERODHA_AUTH_REQUIRED, "access_token": None}
    if not request_token:
        return {"status": ZERODHA_REQUEST_TOKEN_INVALID, "access_token": None}
    checksum = compute_checksum(api_key, request_token, api_secret)
    http_post = http_post or _http_post_json
    try:
        response = http_post(
            f"{KITE_API_BASE}/session/token",
            {
                "api_key": api_key,
                "request_token": request_token,
                "checksum": checksum,
            },
            timeout=15,
        )
    except ZerodhaSetupError as exc:
        return {"status": exc.status, "access_token": None, "error_type": exc.error_type, "http_status": exc.http_status}
    except Exception as exc:
        return {"status": ZERODHA_PROVIDER_ERROR, "access_token": None, "error_type": type(exc).__name__}
    if response.get("status") == "error":
        status = _kite_error_status(str(response.get("message") or ""), str(response.get("error_type") or ""))
        return {"status": status, "access_token": None, "error_type": str(response.get("error_type") or "")}
    data = response.get("data") if isinstance(response.get("data"), dict) else response
    access_token = data.get("access_token") if isinstance(data, dict) else None
    if not access_token:
        return {"status": ZERODHA_AUTH_REQUIRED, "access_token": None}
    return {
        "status": ZERODHA_TOKEN_READY,
        "access_token": str(access_token),
    }


def validate_profile(api_key: str, access_token: str, *, http_get: Any | None = None) -> dict[str, Any]:
    http_get = http_get or _http_get_json
    try:
        response = http_get(f"{KITE_API_BASE}/user/profile", api_key=api_key, access_token=access_token, timeout=15)
        status = response.get("status") or "success"
        return {"status": "ZERODHA_PROFILE_OK" if status == "success" else "ZERODHA_AUTH_REQUIRED"}
    except HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8")
        except Exception:
            pass
        message = raw or str(exc.reason or "")
        status = _kite_error_status(message, "", default=ZERODHA_PROVIDER_ERROR)
        if exc.code in {401, 403}:
            status = ZERODHA_AUTH_REQUIRED
        return {"status": status, "error_type": "HTTPError", "http_status": exc.code}
    except URLError as exc:
        return {"status": ZERODHA_PROVIDER_ERROR, "error_type": type(exc).__name__}
    except Exception as exc:
        return {"status": ZERODHA_PROVIDER_ERROR, "error_type": type(exc).__name__}


def upsert_env_value(path: Path, key: str, value: str) -> None:
    lines: list[str] = []
    if path.exists():
        lines = path.read_text().splitlines()
    replaced = False
    out: list[str] = []
    assignment_re = re.compile(rf"^\s*(?:export\s+)?{re.escape(key)}\s*=")
    for line in lines:
        if assignment_re.match(line):
            out.append(f"{key}={value}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.append(f"{key}={value}")
    path.write_text("\n".join(out) + "\n")
    try:
        path.chmod(0o600)
    except Exception:
        pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Set up Zerodha Kite market-data access token.", allow_abbrev=False)
    parser.add_argument("--print-login-url", action="store_true", help="Print only the clean Kite login URL and exit.")
    parser.add_argument("--print-login-url-file", help="Write the clean Kite login URL to a file and exit.")
    parser.add_argument(
        "--with-redirect-params",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Append official Kite redirect_params. Repeat for multiple values.",
    )
    parser.add_argument("--paste-redirect", action="store_true", help="Paste the final redirect URL into hidden input.")
    parser.add_argument("--env-file", default=str(PROJECT_ROOT / ".env"), help="Secrets file to update.")
    parser.add_argument("--manual", action="store_true", help="Print manual operator instructions and exit.")
    parser.add_argument("--no-store", action="store_true", help="Do not write the access token to disk.")
    return parser


def parse_redirect_params(values: list[str]) -> dict[str, str]:
    params: dict[str, str] = {}
    for raw in values:
        if "=" not in raw:
            raise ZerodhaSetupError(ZERODHA_REQUEST_TOKEN_INVALID, message="redirect_params must use KEY=VALUE")
        key, value = raw.split("=", 1)
        key = key.strip()
        if not key:
            raise ZerodhaSetupError(ZERODHA_REQUEST_TOKEN_INVALID, message="redirect_params key is required")
        params[key] = value
    return params


def _login_url_for_args(api_key: str, args: argparse.Namespace) -> str:
    return kite_login_url(api_key, redirect_params=parse_redirect_params(args.with_redirect_params or []))


def _print_manual(login_url: str) -> None:
    print("ZERODHA_MANUAL_SETUP")
    print("1. Generate a fresh official Kite Connect login URL and open it immediately:")
    print("   env PYTHONPATH=. venv/bin/python scripts/zerodha_token_setup.py --print-login-url-file /tmp/zerodha_login_url.txt")
    print("2. Copy the URL from /tmp/zerodha_login_url.txt into a browser.")
    print("3. Complete Kite login, then run the supported one-command flow:")
    print("   nse-zerodha-auth (or nse-zerodha-auth --paste-redirect if callback forwarding is unavailable)")
    print("4. Refresh instruments and run preflight:")
    print("   env PYTHONPATH=. venv/bin/python scripts/zerodha_instruments_refresh.py")
    print("   env PYTHONPATH=. venv/bin/python scripts/zerodha_preflight.py")
    print(f"login_url: {login_url}")


def _redirect_url_from_operator() -> tuple[str, str | None]:
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        return "", REQUEST_TOKEN_REQUIRED_NON_INTERACTIVE
    try:
        raw_url = getpass.getpass("Paste final redirect URL (hidden): ")
        token, status = parse_final_redirect_url(
            raw_url,
            expected_redirect_url=os.getenv("ZERODHA_REDIRECT_URL", "").strip(),
        )
        return (token, None) if token else ("", status)
    except (EOFError, KeyboardInterrupt):
        return "", REQUEST_TOKEN_REQUIRED_NON_INTERACTIVE


def _print_token_failure(status: str) -> None:
    print(status)
    if status == ZERODHA_LOGIN_SESSION_EXPIRED:
        print("next_action: generate a fresh login URL and retry immediately")
    elif status == REQUEST_TOKEN_REQUIRED_NON_INTERACTIVE:
        print("command: nse-zerodha-auth --paste-redirect")
    elif status == ZERODHA_REQUEST_TOKEN_INVALID:
        print("next_action: run nse-zerodha-auth --paste-redirect and paste the final redirect URL into hidden input")
    print("api_secret_printed=false")
    print("access_token_printed=false")


def _print_auth_required(*, api_key: str, api_secret: str) -> None:
    print(ZERODHA_AUTH_REQUIRED)
    print(f"api_key_present={str(bool(api_key)).lower()}")
    print(f"api_secret_present={str(bool(api_secret)).lower()}")
    print("api_secret_printed=false")
    print("access_token_printed=false")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_zerodha_env(Path(args.env_file), override=False)
    api_key = os.getenv("ZERODHA_API_KEY", "").strip()
    api_secret = os.getenv("ZERODHA_API_SECRET", "").strip()
    if not api_key:
        _print_auth_required(api_key=api_key, api_secret=api_secret)
        return 2
    try:
        login_url = _login_url_for_args(api_key, args)
    except ZerodhaSetupError as exc:
        _print_token_failure(exc.status)
        return 2
    if args.print_login_url:
        print(login_url)
        return 0
    if args.print_login_url_file:
        out_path = Path(args.print_login_url_file)
        out_path.write_text(login_url + "\n")
        try:
            out_path.chmod(0o600)
        except Exception:
            pass
        print("ZERODHA_LOGIN_URL_FILE_WRITTEN=true")
        print(f"login_url_file: {out_path}")
        print("api_secret_printed=false")
        print("access_token_printed=false")
        return 0
    if args.manual:
        _print_manual(login_url)
        print("api_secret_printed=false")
        print("access_token_printed=false")
        return 0
    if not api_secret:
        _print_auth_required(api_key=api_key, api_secret=api_secret)
        return 2
    if args.paste_redirect and sys.stdin.isatty():
        print(f"login_url: {login_url}")
        print("open_login_url_immediately=true")
        print("redirect_page_note: paste the final redirect URL when prompted; input will be hidden")
    request_token, token_error = _redirect_url_from_operator()
    if token_error:
        _print_token_failure(token_error)
        return 2
    if not request_token:
        _print_token_failure(ZERODHA_REQUEST_TOKEN_INVALID)
        return 2
    exchanged = exchange_request_token(api_key=api_key, api_secret=api_secret, request_token=request_token)
    if exchanged["status"] != ZERODHA_TOKEN_READY:
        _print_token_failure(str(exchanged["status"]))
        return 2
    access_token = str(exchanged["access_token"])
    if not args.no_store:
        upsert_env_value(Path(args.env_file), "ZERODHA_ACCESS_TOKEN", access_token)
    print(f"status: {ZERODHA_TOKEN_READY}")
    print("access_token_value_printed=false")
    print(f"ZERODHA_ACCESS_TOKEN_UPDATED={'false' if args.no_store else 'true'}")
    print("api_secret_printed=false")
    print("access_token_printed=false")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
