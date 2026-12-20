from app.storage import ensure
from app.config import load_config
from app.risk_engine import validate
from app.broker_router import place_order
from app.storage import read_json
from datetime import datetime
from zoneinfo import ZoneInfo

def main():
    ensure()
    cfg = load_config()

    if cfg.trading_mode != "PAPER":
        print("SMOKE_TEST_BLOCKED: trading mode must be PAPER")
        return

    fake_market = {
        "market_open": True,
        "session": "TEST_OPEN",
        "reason": "Smoke test only"
    }

    candidate = {
        "candidate_id": f"SMOKE-{datetime.now(ZoneInfo('Asia/Kolkata')).date().isoformat()}-RELIANCE",
        "symbol": "RELIANCE",
        "direction": "BUY",
        "strategy": "SMOKE_TEST",
        "entry_price": 1350.0,
        "stop_loss": 1345.0,
        "target": 1360.0,
        "confidence": 80,
        "rr": 2.0,
        "change_pct": 0.25,
    }

    risk = validate(candidate, fake_market, cfg)
    print("RISK:", risk)

    if not risk.get("approved"):
        print("ORDER_NOT_CREATED")
        return

    order = place_order(candidate, risk, cfg)
    print("ORDER:", order)
    print("POSITIONS:", read_json("positions.json", []))

if __name__ == "__main__":
    main()
