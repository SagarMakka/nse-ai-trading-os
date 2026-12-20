"""Minimal Dhan TOTP authentication boundary.

Only the documented Dhan token endpoint receives secret query parameters. The
request is built in memory with a direct TLS session, no redirects, no proxy
inheritance, and no logging. Access tokens are returned to the caller only.
"""
import base64
import getpass
import hashlib
import hmac
import os
import secrets
import time
import threading
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path

import requests

AUTH_FILE = Path("/etc/nse-v2/dhan-auth.env")
AUTH_HOST = "auth.dhan.co"
AUTH_PATH = "/app/generateAccessToken"
AUTH_URL = f"https://{AUTH_HOST}{AUTH_PATH}"
PROFILE_URL = "https://api.dhan.co/v2/profile"
TOKEN_CACHE = Path("/var/lib/nse-v2/auth/dhan-token")
_TOKEN_LOCK = threading.Lock()


class AuthError(RuntimeError):
    def __init__(self, code, message="authentication failed"):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class DhanLongLivedCredentials:
    client_id: str
    pin: str
    totp_secret: str


def _session():
    session = requests.Session()
    session.trust_env = False
    session.verify = True
    session.max_redirects = 0
    return session


def _read(path=AUTH_FILE):
    values = {}
    try:
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    except (FileNotFoundError, PermissionError):
        return None
    if not all(values.get(k) for k in ("DHAN_CLIENT_ID", "DHAN_PIN", "DHAN_TOTP_SECRET")):
        return None
    return DhanLongLivedCredentials(values["DHAN_CLIENT_ID"], values["DHAN_PIN"], values["DHAN_TOTP_SECRET"])


def load_credentials():
    return _read()


def generate_totp(secret, at=None):
    compact = secret.replace(" ", "").upper()
    try:
        key = base64.b32decode(compact + "=" * ((8 - len(compact) % 8) % 8))
    except Exception as exc:
        raise AuthError("INVALID_TOTP_SECRET", "invalid TOTP configuration") from exc
    counter = int((time.time() if at is None else at) // 30)
    digest = hmac.new(key, counter.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    return str((int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF) % 1_000_000).zfill(6)


def _response_error(response, fallback):
    if response.status_code in (401, 403):
        return AuthError("AUTH_REJECTED", fallback)
    if response.status_code == 429:
        return AuthError("RATE_LIMITED", fallback)
    if response.status_code >= 500:
        return AuthError("SERVER_ERROR", fallback)
    return AuthError("AUTH_PROTOCOL_ERROR", fallback)


def generate_access_token(credentials):
    # Dhan's documented protocol requires these exact query parameters. Do not
    # build a printable URL, log the request, follow redirects, or expose errors.
    # Avoid the final few seconds of a TOTP step; a retry always waits for a
    # distinct step rather than replaying a broker-rejected code.
    remaining = 30 - (int(time.time()) % 30)
    if remaining > 20:
        time.sleep(remaining + 2)
    params = {"dhanClientId": credentials.client_id, "pin": credentials.pin,
              "totp": generate_totp(credentials.totp_secret)}
    try:
        response = _session().post(AUTH_URL, params=params, timeout=(5, 15), allow_redirects=False)
    except requests.RequestException as exc:
        raise AuthError("NETWORK_ERROR", "Dhan authentication network failure") from exc
    if response.status_code != 200:
        raise _response_error(response, "Dhan token generation rejected")
    try:
        payload = response.json()
        if isinstance(payload, dict) and str(payload.get("status", "")).lower() not in {"", "success"}:
            raise AuthError("AUTH_REMOTE_REJECTED", "Dhan token generation was rejected")
        token = payload["accessToken"]
        expiry = payload.get("expiryTime")
    except AuthError:
        raise
    except (ValueError, KeyError, TypeError) as exc:
        raise AuthError("AUTH_RESPONSE_SCHEMA_ERROR", "Dhan token response schema invalid") from exc
    if not isinstance(token, str) or not token:
        raise AuthError("AUTH_PROTOCOL_ERROR", "Dhan token response invalid")
    return token, expiry


def validate_profile(token):
    try:
        response = _session().get(PROFILE_URL, headers={"access-token": token},
                                  timeout=(5, 15), allow_redirects=False)
    except requests.RequestException as exc:
        raise AuthError("NETWORK_ERROR", "Dhan profile network failure") from exc
    if response.status_code != 200:
        raise _response_error(response, "Dhan profile rejected token")
    try:
        payload = response.json()
        if not isinstance(payload, dict):
            raise AuthError("PROFILE_RESPONSE_SCHEMA_ERROR", "Dhan profile response schema invalid")
        return payload
    except ValueError as exc:
        raise AuthError("PROFILE_RESPONSE_SCHEMA_ERROR", "Dhan profile response invalid") from exc


def _load_runtime_token(path=TOKEN_CACHE):
    try:
        expiry, token = path.read_text().splitlines()[:2]
        if datetime.fromisoformat(expiry).astimezone(timezone.utc) <= datetime.now(timezone.utc):
            return None
        return token
    except (OSError, ValueError):
        return None


def _save_runtime_token(token, expiry, path=TOKEN_CACHE):
    if not expiry:
        return
    try:
        parsed = datetime.fromisoformat(str(expiry).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}")
        temporary.write_text(parsed.astimezone(timezone.utc).isoformat() + "\n" + token + "\n")
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        try:
            import grp
            os.chown(path, 0, grp.getgrnam("nse").gr_gid)
        except (KeyError, PermissionError):
            pass
        os.chmod(path, 0o600)
    except (OSError, ValueError):
        pass
def acquire_token():
    with _TOKEN_LOCK:
        credentials = load_credentials()
        if credentials is None:
            raise AuthError("AUTH_REQUIRED", "Dhan long-lived credentials unavailable")
        cached = _load_runtime_token()
        if cached:
            try:
                validate_profile(cached)
                return credentials.client_id, cached, "cached"
            except AuthError:
                Path(TOKEN_CACHE).unlink(missing_ok=True)
        last = None
        for attempt in range(3):
            try:
                token, expiry = generate_access_token(credentials)
                validate_profile(token)
                _save_runtime_token(token, expiry)
                return credentials.client_id, token, expiry
            except AuthError as exc:
                last = exc
                if exc.code in {"AUTH_REMOTE_REJECTED", "AUTH_RESPONSE_SCHEMA_ERROR", "NETWORK_ERROR", "SERVER_ERROR", "RATE_LIMITED"} and attempt < 2:
                    time.sleep(max(1, 30 - (int(time.time()) % 30) + 2))
                    continue
                raise
        raise last or AuthError("AUTH_RETRY_EXHAUSTED", "Dhan authentication retries exhausted")


def save_interactive(path=AUTH_FILE, input_fn=input, secret_fn=getpass.getpass):
    client_id = input_fn("Dhan Client ID: ").strip()
    pin = secret_fn("Dhan PIN (hidden): ").strip()
    seed = secret_fn("Dhan TOTP shared secret (hidden): ").strip().replace(" ", "").upper()
    if not client_id or len(pin) != 6 or not pin.isdigit() or not seed:
        raise AuthError("INVALID_AUTH_INPUT", "invalid Dhan authentication input")
    credentials = DhanLongLivedCredentials(client_id, pin, seed)
    # Validate before writing anything. The returned token is intentionally not retained.
    token, expiry = generate_access_token(credentials)
    validate_profile(token)
    _save_runtime_token(token, expiry)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}")
    try:
        temporary.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary.write_text(f"DHAN_CLIENT_ID={client_id}\nDHAN_PIN={pin}\nDHAN_TOTP_SECRET={seed}\n")
        os.chmod(temporary, 0o640)
        os.replace(temporary, path)
        try:
            import grp
            os.chown(path, 0, grp.getgrnam("nse").gr_gid)
        except (KeyError, PermissionError):
            pass
        os.chmod(path, 0o640)
    finally:
        temporary.unlink(missing_ok=True)
