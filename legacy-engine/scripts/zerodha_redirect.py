"""Pure validation for the final redirect URL from an interactive Kite login."""
from __future__ import annotations

from urllib.parse import parse_qs, urlparse


def parse_final_redirect_url(
    raw_url: str,
    *,
    expected_redirect_url: str,
    expected_state: str | None = None,
) -> tuple[str, str]:
    """Return the in-memory request token and a safe status, never the URL."""
    try:
        actual = urlparse(str(raw_url or "").strip())
        expected = urlparse(str(expected_redirect_url or "").strip())
        actual_port = actual.port or (443 if actual.scheme == "https" else 80 if actual.scheme == "http" else None)
        expected_port = expected.port or (443 if expected.scheme == "https" else 80 if expected.scheme == "http" else None)
    except ValueError:
        return "", "ZERODHA_REDIRECT_URL_INVALID"
    if not expected.scheme or not expected.hostname or not expected.path:
        return "", "ZERODHA_REDIRECT_CONFIGURATION_INVALID"
    if actual.username is not None or actual.password is not None or actual.fragment:
        return "", "ZERODHA_REDIRECT_URL_INVALID"
    if (actual.scheme, actual.hostname, actual_port, actual.path) != (
        expected.scheme,
        expected.hostname,
        expected_port,
        expected.path,
    ):
        return "", "ZERODHA_REDIRECT_URL_MISMATCH"
    query = parse_qs(actual.query, keep_blank_values=True)
    tokens = query.get("request_token", [])
    if len(tokens) != 1 or not tokens[0].strip():
        return "", "ZERODHA_REQUEST_TOKEN_REQUIRED"
    if expected_state is not None and query.get("state", [""])[0] != expected_state:
        return "", "ZERODHA_AUTH_STATE_MISMATCH"
    return tokens[0].strip(), "ZERODHA_CALLBACK_TOKEN_READY"
