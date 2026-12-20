#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, TextIO
from urllib.parse import parse_qs, urlparse


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 18765
DEFAULT_PATH = "/zerodha/callback"

ZERODHA_CALLBACK_TOKEN_READY = "ZERODHA_CALLBACK_TOKEN_READY"
ZERODHA_CALLBACK_REQUEST_TOKEN_MISSING = "ZERODHA_CALLBACK_REQUEST_TOKEN_MISSING"
ZERODHA_CALLBACK_TIMEOUT = "ZERODHA_CALLBACK_TIMEOUT"
ZERODHA_CALLBACK_BIND_FAILED = "ZERODHA_CALLBACK_BIND_FAILED"


def mask_secret(value: str | None) -> str:
    text = str(value or "")
    if not text:
        return ""
    if len(text) <= 8:
        return "***"
    return f"{text[:4]}...{text[-4:]}"


def parse_callback_path(
    raw_path: str,
    *,
    expected_path: str = DEFAULT_PATH,
    expected_state: str | None = None,
) -> dict[str, Any]:
    parsed = urlparse(raw_path)
    query = parse_qs(parsed.query, keep_blank_values=True)
    token = str((query.get("request_token") or [""])[0]).strip()
    state = str((query.get("state") or [""])[0]).strip()
    state_ok = True if expected_state is None else state == expected_state
    status = ZERODHA_CALLBACK_TOKEN_READY if token else ZERODHA_CALLBACK_REQUEST_TOKEN_MISSING
    return {
        "status": status,
        "path": parsed.path,
        "path_ok": parsed.path == expected_path,
        "state": state,
        "state_ok": state_ok,
        "request_token": token,
        "request_token_present": bool(token),
    }


def callback_success(result: dict[str, Any]) -> bool:
    return bool(result.get("request_token_present") and result.get("path_ok") and result.get("state_ok", True))


def browser_message_for_callback(result: dict[str, Any]) -> str:
    if callback_success(result):
        return "Zerodha request_token captured. Return to the local terminal to exchange it.\n"
    return "Zerodha callback received, but request_token was missing. Return to the local terminal.\n"


class _CallbackHTTPServer(HTTPServer):
    allow_reuse_address = True

    def __init__(
        self,
        *args: Any,
        callback_path: str = DEFAULT_PATH,
        expected_state: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.callback_path = callback_path
        self.expected_state = expected_state
        self.result: dict[str, Any] | None = None

    def get_request(self) -> tuple[Any, Any]:
        request, client_address = super().get_request()
        # Bound a client that connects but never sends a complete HTTP request.
        request.settimeout(max(1, int(self.timeout or 30)))
        return request, client_address


def callback_handler_class() -> type[BaseHTTPRequestHandler]:
    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server API
            result = parse_callback_path(  # type: ignore[attr-defined]
                self.path,
                expected_path=self.server.callback_path,
                expected_state=self.server.expected_state,
            )
            self.server.result = result  # type: ignore[attr-defined]
            ok = callback_success(result)
            status_code = 200 if ok else 400
            body = browser_message_for_callback(result)
            payload = body.encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: Any) -> None:
            return

    return CallbackHandler


def build_callback_server(
    host: str,
    port: int,
    *,
    callback_path: str = DEFAULT_PATH,
    expected_state: str | None = None,
) -> _CallbackHTTPServer:
    if str(host).strip() != "127.0.0.1":
        raise ValueError("Zerodha callback listener must bind to loopback only")
    return _CallbackHTTPServer(
        (host, port),
        callback_handler_class(),
        callback_path=callback_path,
        expected_state=expected_state,
    )


def serve_one_callback(
    server: _CallbackHTTPServer,
    *,
    timeout: int,
    output: TextIO = sys.stdout,
    show_request_token: bool = False,
) -> dict[str, Any]:
    server.timeout = timeout
    server.handle_request()
    result = server.result or {"status": ZERODHA_CALLBACK_TIMEOUT, "request_token": "", "request_token_present": False}
    token = str(result.get("request_token") or "")
    print(f"status: {result.get('status')}", file=output)
    print(f"request_token_present={str(bool(token)).lower()}", file=output)
    if token:
        # A request_token is a one-time credential; never reveal even a masked form.
        print("request_token_printed=false", file=output)
    if result.get("state") or result.get("state_ok") is False:
        print(f"state_ok={str(bool(result.get('state_ok'))).lower()}", file=output)
    print("api_secret_printed=false", file=output)
    print("access_token_printed=false", file=output)
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Capture the Zerodha request_token on the operator machine.")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Bind host. Keep 127.0.0.1 for the registered redirect URL.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Bind port. Default matches the registered redirect URL.")
    parser.add_argument("--path", default=DEFAULT_PATH, help="Expected callback path.")
    parser.add_argument("--timeout", type=int, default=180, help="Seconds to wait for one callback.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    print("ZERODHA_LOCAL_CALLBACK_LISTENER")
    print("must_run_on_same_machine_as_browser=true")
    print(f"listen_url: http://{args.host}:{args.port}{args.path}")
    print("browser_message_hides_request_token=true")
    try:
        server = build_callback_server(args.host, args.port, callback_path=args.path)
    except (OSError, ValueError) as exc:
        print(f"status: {ZERODHA_CALLBACK_BIND_FAILED}")
        print(f"error_type: {type(exc).__name__}")
        print("api_secret_printed=false")
        print("access_token_printed=false")
        return 2
    try:
        result = serve_one_callback(server, timeout=max(1, args.timeout))
    finally:
        server.server_close()
    return 0 if callback_success(result) else 2


if __name__ == "__main__":
    raise SystemExit(main())
