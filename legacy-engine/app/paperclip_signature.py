from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Protocol

FIXTURE_SIGNING_KEY = b"cp3-fixture-signing-key-do-not-use-in-production"
FIXTURE_SIGNER_ID = "cp3-fixture-signer-v1"
FIXTURE_KEY_ID = "cp3-fixture-hmac-sha256-key-v1"
FIXTURE_ALGORITHM = "HMAC-SHA256"


# These fields are excluded to avoid circular input. Every authority-relevant
# envelope field, including full votes, remains authenticated.
EXCLUDED_SIGNING_FIELDS = frozenset({"signature", "signed_payload_hash"})


def build_canonical_signing_payload(payload: dict[str, Any]) -> bytes:
    core = {k: v for k, v in payload.items() if k not in EXCLUDED_SIGNING_FIELDS}
    canonical = json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return canonical.encode("utf-8")


def compute_signing_hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(build_canonical_signing_payload(payload)).hexdigest()


class PaperclipSignatureProvider(Protocol):
    def sign(self, payload: dict[str, Any]) -> str:
        ...

    def key_id(self) -> str:
        ...

    def algorithm(self) -> str:
        ...

    def signer_id(self) -> str:
        ...


class PaperclipSignatureVerifier(Protocol):
    def verify(self, payload: dict[str, Any], signature: str) -> bool:
        ...

    def key_id(self) -> str:
        ...

    def algorithm(self) -> str:
        ...


class FixtureHmacSigner:
    def __init__(self, key: bytes = FIXTURE_SIGNING_KEY) -> None:
        self._key = key

    def sign(self, payload: dict[str, Any]) -> str:
        data = build_canonical_signing_payload(payload)
        return hmac.new(self._key, data, hashlib.sha256).hexdigest()

    def key_id(self) -> str:
        return FIXTURE_KEY_ID

    def algorithm(self) -> str:
        return FIXTURE_ALGORITHM

    def signer_id(self) -> str:
        return FIXTURE_SIGNER_ID


class FixtureHmacVerifier:
    def __init__(self, key: bytes = FIXTURE_SIGNING_KEY) -> None:
        self._key = key

    def verify(self, payload: dict[str, Any], signature: str) -> bool:
        data = build_canonical_signing_payload(payload)
        expected = hmac.new(self._key, data, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)

    def key_id(self) -> str:
        return FIXTURE_KEY_ID

    def algorithm(self) -> str:
        return FIXTURE_ALGORITHM
