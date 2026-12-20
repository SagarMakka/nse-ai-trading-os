from __future__ import annotations

import hashlib
import base64
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from app.config import ROOT


CANONICAL_CLIENT_ID_KEY = "DHAN_CLIENT_ID"
CANONICAL_ACCESS_TOKEN_KEY = "DHAN_ACCESS_TOKEN"
TOKEN_EXPIRING_SOON_SECONDS = 30 * 60


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _fingerprint(token: str) -> str | None:
    if not token:
        return None
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class DhanAuthConfig:
    client_id: str
    access_token: str
    config_source: str
    loaded_at: str
    wrong_access_token_key_present: bool

    @property
    def client_id_present(self) -> bool:
        return bool(self.client_id)

    @property
    def token_present(self) -> bool:
        return bool(self.access_token)

    @property
    def token_length(self) -> int:
        return len(self.access_token)

    @property
    def token_dot_count(self) -> int:
        return self.access_token.count(".")

    @property
    def token_fingerprint_hash(self) -> str | None:
        return _fingerprint(self.access_token)

    @property
    def token_malformed(self) -> bool:
        return bool(self.access_token) and self.token_dot_count != 2

    def sanitized(self) -> dict[str, Any]:
        return {
            "client_id_present": self.client_id_present,
            "token_present": self.token_present,
            "token_length": self.token_length,
            "token_dot_count": self.token_dot_count,
            "token_fingerprint_hash": self.token_fingerprint_hash,
            "config_source": self.config_source,
            "loaded_at": self.loaded_at,
            "wrong_access_token_key_present": self.wrong_access_token_key_present,
        }


def load_dhan_auth_config(*, reload_env: bool = False, config_source: str | Path | None = None) -> DhanAuthConfig:
    if config_source is not None:
        source = Path(config_source)
    elif str(os.getenv("NSE_TEST_MODE", "")).strip().lower() in {"1", "true", "yes", "on"}:
        configured = os.getenv("NSE_TEST_ENV_FILE", "").strip()
        if not configured:
            raise RuntimeError("NSE_TEST_MODE requires NSE_TEST_ENV_FILE")
        source = Path(configured).resolve()
    else:
        source = ROOT / ".env"
    if reload_env:
        try:
            load_dotenv(source, override=True)
        except Exception:
            pass
    return DhanAuthConfig(
        client_id=os.getenv(CANONICAL_CLIENT_ID_KEY, "").strip(),
        access_token=os.getenv(CANONICAL_ACCESS_TOKEN_KEY, "").strip(),
        config_source=str(source),
        loaded_at=_utc_now(),
        wrong_access_token_key_present=bool(os.getenv("ACCESS_TOKEN", "").strip()) and not bool(os.getenv(CANONICAL_ACCESS_TOKEN_KEY, "").strip()),
    )


def token_fingerprint_hash(token: str | None) -> str | None:
    return _fingerprint(str(token or "").strip())


def _decode_jwt_payload(token: str) -> dict[str, Any] | None:
    parts = str(token or "").strip().split(".")
    if len(parts) != 3 or not parts[1]:
        return None
    payload = parts[1] + ("=" * (-len(parts[1]) % 4))
    try:
        decoded = base64.urlsafe_b64decode(payload.encode("ascii"))
        data = json.loads(decoded.decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def token_expiry_status(
    token: str | None,
    *,
    now: datetime | None = None,
    expiring_soon_seconds: int = TOKEN_EXPIRING_SOON_SECONDS,
) -> dict[str, Any]:
    text = str(token or "").strip()
    if not text:
        return {"status": "MISSING", "exp": None, "seconds_to_expiry": None}
    payload = _decode_jwt_payload(text)
    if not payload or "exp" not in payload:
        return {"status": "UNKNOWN", "exp": None, "seconds_to_expiry": None}
    try:
        exp = int(payload["exp"])
    except Exception:
        return {"status": "UNKNOWN", "exp": None, "seconds_to_expiry": None}
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    seconds = int(exp - current.astimezone(timezone.utc).timestamp())
    if seconds <= 0:
        status = "EXPIRED"
    elif seconds <= int(expiring_soon_seconds):
        status = "EXPIRING_SOON"
    else:
        status = "OK"
    return {"status": status, "exp": exp, "seconds_to_expiry": seconds}
