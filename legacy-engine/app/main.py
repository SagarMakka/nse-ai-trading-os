import argparse
import time
from app.config import load_config
from app.storage import ensure
from app.market_session import market_status
from app.data_provider import get_snapshot
from app.strategy_engine import generate_signal
from app.risk_engine import validate
from app.position_manager import update_positions
from app.journal import audit
from app.agent_bridge import create_candidate

def run_cycle():
    ensure()
    cfg = load_config()

    market = market_status()
    snapshot = get_snapshot(cfg.symbols)
    # The generation-owned position monitor supplies typed ExitQuote evidence.
    # A raw snapshot remains diagnostic and cannot authorize an irreversible exit.
    positions = update_positions(snapshot["prices"], exit_quotes={})
    signal = generate_signal(cfg.symbols)

    result = {
        "mode": cfg.trading_mode,
        "market_status": market,
        "snapshot_source": snapshot["source"],
        "position_update": positions,
        "signal": signal,
        "action": "NO_TRADE",
        "order": None,
    }

    if signal["decision"] != "CANDIDATE_FOUND":
        audit("CYCLE_NO_TRADE", result)
        return result

    risk = validate(signal["candidate"], market, cfg)
    result["risk"] = risk

    if not risk.get("approved"):
        result["action"] = "REJECTED_BY_RISK"
        audit("CYCLE_RISK_REJECTED", result)
        return result

    bridge_candidate = create_candidate(signal["candidate"], risk, cfg)
    result["action"] = "CANDIDATE_PENDING_APPROVAL"
    result["agent_bridge_candidate"] = bridge_candidate
    audit("CYCLE_CANDIDATE_QUEUED", result)
    return result

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()

    cfg = load_config()
    print("NSE TRADING ENGINE STARTED")
    print(f"Mode: {cfg.trading_mode}")
    print(f"Interval: {cfg.interval} seconds")

    if args.once:
        print(run_cycle())
        return

    while True:
        print(run_cycle())
        time.sleep(cfg.interval)

if __name__ == "__main__":
    main()

# NSE-50: ensure Strategy Learning Engine routes are present in active app.main runtime.
try:
    from app.learning_route_mount import mount_learning_routes
    mount_learning_routes(app)
except Exception as exc:
    print(f"[NSE50] failed to mount learning routes: {exc}")
