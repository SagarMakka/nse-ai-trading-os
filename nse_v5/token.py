from __future__ import annotations

from nse_v2.auth import AuthError, acquire_token, load_credentials


def credential_status() -> dict[str, bool]:
    credentials = load_credentials()
    return {"client_id_available": bool(credentials and credentials.client_id),
            "pin_available": bool(credentials and credentials.pin),
            "totp_secret_available": bool(credentials and credentials.totp_secret)}


def acquire_status() -> dict[str, str | bool]:
    try:
        client_id, token, _ = acquire_token()
        return {"token_available": bool(token), "profile_validated": True,
                "client_id_present": bool(client_id)}
    except AuthError as exc:
        return {"token_available": False, "profile_validated": False, "error_code": exc.code}

