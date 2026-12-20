from app.config import load_config
from app.kill_switch import status as kill_status
from app.instruments import find_security_ids

def readiness_matrix():
    cfg = load_config()

    try:
        symbol_map = find_security_ids(cfg.symbols)
        instruments_ready = len(symbol_map.get("missing", [])) == 0
    except Exception as e:
        symbol_map = {"mapping": {}, "missing": cfg.symbols, "error": str(e)}
        instruments_ready = False

    kill = kill_status()

    checks = {
        "paper_ready": {
            "ready": True,
            "reason": "Paper engine, risk engine, paper broker, journal, and API are available."
        },
        "instrument_mapping_ready": {
            "ready": instruments_ready,
            "reason": "All symbols mapped to Dhan security IDs." if instruments_ready else f"Missing symbols: {symbol_map.get('missing')}"
        },
        "dhan_credentials_ready": {
            "ready": bool(cfg.dhan_client_id and cfg.dhan_access_token),
            "reason": "Dhan credentials present." if bool(cfg.dhan_client_id and cfg.dhan_access_token) else "Dhan client ID or access token missing."
        },
        "dhan_data_ready": {
            "ready": cfg.data_provider == "DHAN" and bool(cfg.dhan_client_id and cfg.dhan_access_token),
            "reason": "DATA_PROVIDER=DHAN and credentials present." if cfg.data_provider == "DHAN" and bool(cfg.dhan_client_id and cfg.dhan_access_token) else "Currently using DEMO data or Dhan credentials missing."
        },
        "live_mode_switch_ready": {
            "ready": bool(cfg.live_approval_code),
            "reason": "LIVE_APPROVAL_CODE is set." if cfg.live_approval_code else "LIVE_APPROVAL_CODE missing. Live mode cannot be enabled safely."
        },
        "live_order_gate_ready": {
            "ready": bool(cfg.allow_live_trading and cfg.dhan_live_order_enabled),
            "reason": "Live order flags enabled." if bool(cfg.allow_live_trading and cfg.dhan_live_order_enabled) else "ALLOW_LIVE_TRADING and/or DHAN_LIVE_ORDER_ENABLED are false."
        },
        "kill_switch_clear": {
            "ready": not kill.get("halted"),
            "reason": "Kill switch is clear." if not kill.get("halted") else f"Kill switch active: {kill.get('reason')}"
        }
    }

    live_blockers = [name for name, result in checks.items() if name != "paper_ready" and not result["ready"]]
    static_live_gates_ready = len(live_blockers) == 0

    return {
        "readiness_type": "NSE_TRADING_ENGINE_READINESS_MATRIX",
        "current_mode": cfg.trading_mode,
        "data_provider": cfg.data_provider,
        "symbols": cfg.symbols,
        "symbol_map": symbol_map,
        "checks": checks,
        "paper_trading_ready": checks["paper_ready"]["ready"],
        "live_static_gates_ready": static_live_gates_ready,
        "live_trading_ready": False,
        "live_blockers": live_blockers,
        "final_status": "LIVE_REQUIRES_OPERATOR_APPROVAL" if static_live_gates_ready else "PAPER_ONLY_SAFE",
        "important_note": "Static live gates are report-only. Live execution requires preflight, live-readiness review, explicit operator approval, and a separate activation command."
    }
