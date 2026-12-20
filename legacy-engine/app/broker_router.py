from app.paper_broker import place_order as paper_order
from app.journal import audit

# Retained as an inert compatibility hook. The paper-only router never imports
# or invokes the live implementation.
dhan_order = None

def place_order(candidate, risk, cfg):
    mode = str(getattr(cfg, "trading_mode", "")).upper()

    if mode == "PAPER":
        return paper_order(candidate, risk)

    if mode == "LIVE":
        # This deployment is paper-only. Mutable configuration must never make
        # the live order implementation reachable from the shared router.
        result = {"blocked": True, "reason": "LIVE_ROUTE_BLOCKED_BY_PAPER_SAFETY"}
        audit("LIVE_ROUTE_BLOCKED_BY_PAPER_SAFETY", result)
        return result

    result = {"blocked": True, "reason": "Unknown mode"}
    audit("ORDER_BLOCKED_UNKNOWN_MODE", result)
    return result
