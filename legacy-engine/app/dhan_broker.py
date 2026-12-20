"""Dhan broker compatibility surface for this PAPER-only repository.

Real broker order execution is intentionally unavailable at the lowest layer.
The public functions remain so older diagnostics and imports fail closed instead
of acquiring execution authority from mutable configuration.
"""

from __future__ import annotations

from typing import Any

from app.journal import audit


LIVE_ORDER_EXECUTION_STATUS = "LIVE_ORDER_EXECUTION_HARD_DISABLED"
LIVE_ORDER_EXECUTION_REASON = "REAL_DHAN_ORDER_EXECUTION_DISABLED_IN_PAPER_ONLY_REPOSITORY"


class LiveOrderExecutionDisabled(RuntimeError):
    """Raised when legacy code attempts to construct a real Dhan order."""


def health(cfg: Any) -> dict[str, Any]:
    """Report Dhan credential presence without advertising order capability."""

    credentials_present = bool(
        getattr(cfg, "dhan_client_id", "") and getattr(cfg, "dhan_access_token", "")
    )
    return {
        "broker": "DHAN",
        "connected": credentials_present,
        "data_provider": getattr(cfg, "data_provider", None),
        "live_order_enabled": False,
        "allow_live_trading": False,
        "configured_live_order_enabled": bool(getattr(cfg, "dhan_live_order_enabled", False)),
        "configured_allow_live_trading": bool(getattr(cfg, "allow_live_trading", False)),
        "execution_supported": False,
        "execution_status": LIVE_ORDER_EXECUTION_STATUS,
        "reason": LIVE_ORDER_EXECUTION_REASON,
    }


def build_order_payload(candidate: Any, risk: Any, cfg: Any) -> dict[str, Any]:
    """Compatibility hook that permanently refuses live payload construction."""

    del candidate, risk, cfg
    raise LiveOrderExecutionDisabled(LIVE_ORDER_EXECUTION_REASON)


def place_order(candidate: Any, risk: Any, cfg: Any) -> dict[str, Any]:
    """Unconditionally refuse real Dhan order submission.

    This function deliberately contains no HTTP client, endpoint, payload
    construction, credential use, or configuration-controlled execution branch.
    """

    del candidate, risk, cfg
    result = {
        "broker": "DHAN",
        "mode": "LIVE",
        "blocked": True,
        "status": LIVE_ORDER_EXECUTION_STATUS,
        "reason": LIVE_ORDER_EXECUTION_REASON,
        "paper_only": True,
        "execution_supported": False,
        "real_broker_order_path_called": False,
        "credentials_printed": False,
        "audit_recorded": True,
    }
    try:
        audit("LIVE_ORDER_EXECUTION_HARD_DISABLED", result)
    except Exception:
        # Audit storage availability must never change the fail-closed result.
        result["audit_recorded"] = False
    return result
