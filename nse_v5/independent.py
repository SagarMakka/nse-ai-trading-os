from __future__ import annotations

from typing import Any

import requests


def quote_snapshot(*, client_id: str, token: str, security_ids: list[str],
                   timeout: float = 10.0) -> dict[str, Any]:
    """Read-only contemporaneous quote snapshot; values are never logged here."""
    response = requests.post("https://api.dhan.co/v2/marketfeed/quote",
                             headers={"Accept": "application/json", "access-token": token, "client-id": client_id,
                                      "Content-Type": "application/json"},
                             json={"NSE_EQ": [int(x) for x in security_ids]}, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    return {"status": "PASS", "instrument_count": len(security_ids),
            "response_is_object": isinstance(payload, dict),
            "raw_value_comparison": "caller_must_compare_without_persisting_economics"}
