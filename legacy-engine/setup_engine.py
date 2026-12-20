from pathlib import Path

ROOT = Path("/root/nse-trading-engine")
APP = ROOT / "app"
DATA = ROOT / "data"
LOGS = ROOT / "logs"

APP.mkdir(parents=True, exist_ok=True)
DATA.mkdir(parents=True, exist_ok=True)
LOGS.mkdir(parents=True, exist_ok=True)

files = {}

files["requirements.txt"] = """python-dotenv==1.0.1
requests==2.32.3
fastapi==0.115.0
uvicorn==0.30.6
"""

files[".env"] = """TRADING_MODE=PAPER
ALLOW_LIVE_TRADING=false
ENGINE_INTERVAL_SECONDS=60

MAX_TRADES_PER_DAY=3
PAPER_MAX_TRADES_PER_DAY=10
MAX_OPEN_POSITIONS=1
PAPER_MAX_OPEN_POSITIONS=10
MAX_RISK_PER_TRADE=500
MAX_DAILY_LOSS=1500
MIN_CONFIDENCE=70
MIN_RR=1.2

SYMBOLS=RELIANCE,INFY,HDFCBANK,ICICIBANK,SBIN,TCS

DHAN_CLIENT_ID=
DHAN_ACCESS_TOKEN=
"""

files["app/__init__.py"] = ""

files["app/storage.py"] = '''import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

DEFAULTS = {
    "positions.json": [],
    "orders.json": [],
    "trade_journal.json": [],
    "audit_log.json": [],
    "market_snapshots.json": [],
    "daily_state.json": {"date": None, "trades": 0, "realized_pnl": 0, "halted": False},
    "mode_state.json": {"TRADING_MODE": "PAPER"},
    "kill_switch.json": {"halted": False, "reason": ""},
}

def ensure():
    DATA.mkdir(parents=True, exist_ok=True)
    for name, value in DEFAULTS.items():
        path = DATA / name
        if not path.exists():
            path.write_text(json.dumps(value, indent=2))

def read_json(name, default):
    ensure()
    try:
        return json.loads((DATA / name).read_text())
    except Exception:
        return default

def write_json(name, data):
    ensure()
    (DATA / name).write_text(json.dumps(data, indent=2, default=str))

def append_json(name, item):
    data = read_json(name, [])
    if not isinstance(data, list):
        data = []
    data.append(item)
    write_json(name, data)
'''

files["app/config.py"] = '''import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv
from app.storage import read_json

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

def b(name, default=False):
    return str(os.getenv(name, str(default))).lower() in {"true", "1", "yes", "y"}

def i(name, default):
    try:
        return int(os.getenv(name, default))
    except Exception:
        return default

def f(name, default):
    try:
        return float(os.getenv(name, default))
    except Exception:
        return default

@dataclass
class Config:
    trading_mode: str
    allow_live_trading: bool
    interval: int
    max_trades_per_day: int
    paper_max_trades_per_day: int
    max_open_positions: int
    paper_max_open_positions: int
    max_risk_per_trade: float
    max_daily_loss: float
    min_confidence: int
    min_rr: float
    symbols: list
    dhan_client_id: str
    dhan_access_token: str

def load_config():
    mode_state = read_json("mode_state.json", {"TRADING_MODE": os.getenv("TRADING_MODE", "PAPER")})
    mode = str(mode_state.get("TRADING_MODE", "PAPER")).upper()
    if mode not in {"PAPER", "LIVE"}:
        mode = "PAPER"

    symbols = [s.strip().upper() for s in os.getenv("SYMBOLS", "RELIANCE,INFY").split(",") if s.strip()]

    return Config(
        trading_mode=mode,
        allow_live_trading=b("ALLOW_LIVE_TRADING", False),
        interval=i("ENGINE_INTERVAL_SECONDS", 60),
        max_trades_per_day=i("MAX_TRADES_PER_DAY", 3),
        paper_max_trades_per_day=i("PAPER_MAX_TRADES_PER_DAY", 10),
        max_open_positions=i("MAX_OPEN_POSITIONS", 1),
        paper_max_open_positions=i("PAPER_MAX_OPEN_POSITIONS", 10),
        max_risk_per_trade=f("MAX_RISK_PER_TRADE", 500),
        max_daily_loss=f("MAX_DAILY_LOSS", 1500),
        min_confidence=i("MIN_CONFIDENCE", 70),
        min_rr=f("MIN_RR", 1.2),
        symbols=symbols,
        dhan_client_id=os.getenv("DHAN_CLIENT_ID", ""),
        dhan_access_token=os.getenv("DHAN_ACCESS_TOKEN", ""),
    )
'''

files["app/journal.py"] = '''from datetime import datetime, timezone
from app.storage import append_json

def now():
    return datetime.now(timezone.utc).isoformat()

def audit(event, payload):
    append_json("audit_log.json", {"time": now(), "event": event, "payload": payload})

def trade(event, payload):
    append_json("trade_journal.json", {"time": now(), "event": event, "payload": payload})
'''

files["app/market_session.py"] = '''from datetime import datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

def market_status():
    now = datetime.now(IST)
    if now.weekday() >= 5:
        return {"market_open": False, "session": "CLOSED", "reason": "Weekend", "time_ist": str(now)}

    t = now.time()
    if time(9, 15) <= t <= time(15, 20):
        return {"market_open": True, "session": "OPEN", "reason": "Market open", "time_ist": str(now)}
    if time(9, 0) <= t < time(9, 15):
        return {"market_open": False, "session": "PRE_OPEN", "reason": "Pre-open", "time_ist": str(now)}
    if time(15, 20) < t <= time(15, 30):
        return {"market_open": False, "session": "CLOSING", "reason": "Closing window", "time_ist": str(now)}
    return {"market_open": False, "session": "CLOSED", "reason": "Market closed", "time_ist": str(now)}
'''

files["app/data_provider.py"] = '''import random
from datetime import datetime, timezone
from app.storage import read_json, write_json
from app.journal import audit

BASE = {
    "RELIANCE": 1350,
    "INFY": 1450,
    "HDFCBANK": 1580,
    "ICICIBANK": 1120,
    "SBIN": 820,
    "TCS": 3900,
}

def get_snapshot(symbols):
    snapshots = read_json("market_snapshots.json", [])
    last = snapshots[-1]["prices"] if snapshots else {}

    prices = {}
    for s in symbols:
        base = float(last.get(s, BASE.get(s, 1000)))
        prices[s] = round(max(1, base + random.uniform(-0.4, 0.5)), 2)

    snap = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": "DEMO_DATA",
        "prices": prices,
    }
    snapshots.append(snap)
    write_json("market_snapshots.json", snapshots[-500:])
    audit("MARKET_SNAPSHOT", snap)
    return snap
'''

files["app/strategy_engine.py"] = '''from app.storage import read_json

def generate_signal(symbols):
    snapshots = read_json("market_snapshots.json", [])
    if len(snapshots) < 5:
        return {"decision": "NO_TRADE", "reason": "Need minimum 5 snapshots", "candidate": None}

    best = None

    for symbol in symbols:
        prices = [s["prices"].get(symbol) for s in snapshots[-5:] if symbol in s.get("prices", {})]
        if len(prices) < 5:
            continue

        change_pct = ((prices[-1] - prices[0]) / prices[0]) * 100

        if abs(change_pct) < 0.04:
            continue

        direction = "BUY" if change_pct > 0 else "SELL"
        entry = prices[-1]

        if direction == "BUY":
            sl = round(entry * 0.9975, 2)
            target = round(entry * 1.0040, 2)
        else:
            sl = round(entry * 1.0025, 2)
            target = round(entry * 0.9960, 2)

        risk = abs(entry - sl)
        reward = abs(target - entry)
        rr = round(reward / risk, 2) if risk else 0
        confidence = min(85, 65 + int(abs(change_pct) * 100))

        candidate = {
            "symbol": symbol,
            "direction": direction,
            "strategy": "DEMO_MOMENTUM",
            "entry_price": round(entry, 2),
            "stop_loss": sl,
            "target": target,
            "confidence": confidence,
            "rr": rr,
            "change_pct": round(change_pct, 4),
        }

        if best is None or candidate["confidence"] > best["confidence"]:
            best = candidate

    if not best:
        return {"decision": "NO_TRADE", "reason": "No valid setup", "candidate": None}

    return {"decision": "CANDIDATE_FOUND", "reason": "Demo momentum setup found", "candidate": best}
'''

files["app/kill_switch.py"] = '''from app.storage import read_json, write_json
from app.journal import audit

def status():
    return read_json("kill_switch.json", {"halted": False, "reason": ""})

def is_halted():
    return bool(status().get("halted"))

def halt(reason="Manual halt"):
    payload = {"halted": True, "reason": reason}
    write_json("kill_switch.json", payload)
    audit("KILL_SWITCH_HALTED", payload)

def resume():
    payload = {"halted": False, "reason": ""}
    write_json("kill_switch.json", payload)
    audit("KILL_SWITCH_RESUMED", payload)
'''

files["app/risk_engine.py"] = '''from datetime import datetime
from zoneinfo import ZoneInfo
from app.storage import read_json, write_json
from app.kill_switch import is_halted

IST = ZoneInfo("Asia/Kolkata")

def daily_state():
    today = datetime.now(IST).date().isoformat()
    state = read_json("daily_state.json", {})
    if state.get("date") != today:
        state = {"date": today, "trades": 0, "realized_pnl": 0, "halted": False}
        write_json("daily_state.json", state)
    return state

def validate(candidate, market, cfg):
    if is_halted():
        return {"approved": False, "reason": "Kill switch active"}

    if not market.get("market_open"):
        return {"approved": False, "reason": f"Market not open: {market.get('session')}"}

    if not candidate:
        return {"approved": False, "reason": "No candidate"}

    state = daily_state()
    if state.get("trades", 0) >= cfg.max_trades_per_day:
        return {"approved": False, "reason": "Max trades per day reached"}

    if state.get("realized_pnl", 0) <= -abs(cfg.max_daily_loss):
        return {"approved": False, "reason": "Max daily loss breached"}

    positions = read_json("positions.json", [])
    open_positions = [p for p in positions if p.get("status") == "OPEN"]

    if len(open_positions) >= cfg.max_open_positions:
        return {"approved": False, "reason": "Max open positions reached"}

    if any(p.get("symbol") == candidate["symbol"] for p in open_positions):
        return {"approved": False, "reason": "Duplicate symbol position blocked"}

    if candidate.get("confidence", 0) < cfg.min_confidence:
        return {"approved": False, "reason": "Confidence below threshold"}

    if candidate.get("rr", 0) < cfg.min_rr:
        return {"approved": False, "reason": "Reward:risk below threshold"}

    risk_per_share = abs(candidate["entry_price"] - candidate["stop_loss"])
    qty = max(1, int(cfg.max_risk_per_trade / risk_per_share))

    return {
        "approved": True,
        "reason": "Risk approved",
        "quantity": qty,
        "risk_per_share": round(risk_per_share, 2),
        "max_loss": cfg.max_risk_per_trade,
    }
'''

files["app/paper_broker.py"] = '''from uuid import uuid4
from app.storage import read_json, write_json
from app.journal import trade, audit

def place_order(candidate, risk):
    order_id = "PAPER-" + uuid4().hex[:10].upper()

    order = {
        "order_id": order_id,
        "mode": "PAPER",
        "symbol": candidate["symbol"],
        "direction": candidate["direction"],
        "entry_price": candidate["entry_price"],
        "stop_loss": candidate["stop_loss"],
        "target": candidate["target"],
        "quantity": risk["quantity"],
        "strategy": candidate["strategy"],
        "status": "FILLED",
    }

    position = dict(order)
    position["position_id"] = order_id
    position["status"] = "OPEN"
    position["exit_price"] = None
    position["exit_reason"] = None
    position["pnl"] = 0

    orders = read_json("orders.json", [])
    positions = read_json("positions.json", [])

    orders.append(order)
    positions.append(position)

    write_json("orders.json", orders)
    write_json("positions.json", positions)

    trade("PAPER_ORDER_FILLED", order)
    audit("PAPER_POSITION_OPENED", position)
    return order
'''

files["app/dhan_broker.py"] = '''from app.journal import audit

def health(cfg):
    ok = bool(cfg.dhan_client_id and cfg.dhan_access_token)
    return {
        "broker": "DHAN",
        "connected": ok,
        "reason": "Credentials present" if ok else "Dhan credentials missing",
    }

def place_order(candidate, risk, cfg):
    payload = {
        "mode": "LIVE",
        "blocked": True,
        "reason": "Live order execution blocked in Phase-1 skeleton",
        "candidate": candidate,
        "risk": risk,
    }
    audit("LIVE_ORDER_BLOCKED_PHASE_1", payload)
    return payload
'''

files["app/broker_router.py"] = '''from app.paper_broker import place_order as paper_order
from app.dhan_broker import place_order as dhan_order
from app.journal import audit

def place_order(candidate, risk, cfg):
    if cfg.trading_mode == "PAPER":
        return paper_order(candidate, risk)

    if cfg.trading_mode == "LIVE":
        if not cfg.allow_live_trading:
            result = {"blocked": True, "reason": "LIVE requested but ALLOW_LIVE_TRADING=false"}
            audit("LIVE_ORDER_BLOCKED", result)
            return result
        return dhan_order(candidate, risk, cfg)

    result = {"blocked": True, "reason": "Unknown mode"}
    audit("ORDER_BLOCKED_UNKNOWN_MODE", result)
    return result
'''

files["app/position_manager.py"] = '''from app.storage import read_json, write_json
from app.journal import trade, audit

def update_positions(prices):
    positions = read_json("positions.json", [])
    changed = False
    closed = []

    for p in positions:
        if p.get("status") != "OPEN":
            continue

        price = prices.get(p["symbol"])
        if price is None:
            continue

        direction = p["direction"]
        exit_reason = None

        if direction == "BUY":
            pnl = round((price - p["entry_price"]) * p["quantity"], 2)
            if price <= p["stop_loss"]:
                exit_reason = "STOP_LOSS"
            elif price >= p["target"]:
                exit_reason = "TARGET"
        else:
            pnl = round((p["entry_price"] - price) * p["quantity"], 2)
            if price >= p["stop_loss"]:
                exit_reason = "STOP_LOSS"
            elif price <= p["target"]:
                exit_reason = "TARGET"

        p["pnl"] = pnl

        if exit_reason:
            p["status"] = "CLOSED"
            p["exit_price"] = price
            p["exit_reason"] = exit_reason
            closed.append(p)
            trade("POSITION_CLOSED", p)
            audit("POSITION_CLOSED", p)

            state = read_json("daily_state.json", {})
            state["trades"] = int(state.get("trades", 0)) + 1
            state["realized_pnl"] = round(float(state.get("realized_pnl", 0)) + pnl, 2)
            write_json("daily_state.json", state)

        changed = True

    if changed:
        write_json("positions.json", positions)

    open_positions = [p for p in positions if p.get("status") == "OPEN"]
    return {"closed_positions": closed, "open_positions": open_positions}
'''

files["app/mode_manager.py"] = '''import argparse
from app.storage import write_json, read_json
from app.journal import audit

def set_mode(mode):
    mode = mode.upper()
    if mode not in {"PAPER", "LIVE"}:
        raise ValueError("Mode must be PAPER or LIVE")
    write_json("mode_state.json", {"TRADING_MODE": mode})
    audit("TRADING_MODE_CHANGED", {"TRADING_MODE": mode})
    print(f"TRADING_MODE={mode}")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["paper", "live", "status"])
    args = parser.parse_args()

    if args.command == "paper":
        set_mode("PAPER")
    elif args.command == "live":
        set_mode("LIVE")
    else:
        print(read_json("mode_state.json", {"TRADING_MODE": "PAPER"}))

if __name__ == "__main__":
    main()
'''

files["app/api_server.py"] = '''from fastapi import FastAPI
from app.config import load_config
from app.storage import read_json
from app.kill_switch import status as kill_status
from app.dhan_broker import health as dhan_health

app = FastAPI(title="NSE Trading Engine")

@app.get("/health")
def health():
    cfg = load_config()
    return {
        "status": "OK",
        "trading_mode": cfg.trading_mode,
        "kill_switch": kill_status(),
        "broker_health": dhan_health(cfg),
    }

@app.get("/positions")
def positions():
    return read_json("positions.json", [])

@app.get("/orders")
def orders():
    return read_json("orders.json", [])

@app.get("/journal")
def journal():
    return read_json("trade_journal.json", [])

@app.get("/audit")
def audit():
    return read_json("audit_log.json", [])

@app.get("/daily-state")
def daily_state():
    return read_json("daily_state.json", {})
'''

files["app/main.py"] = '''import argparse
import time
from app.config import load_config
from app.storage import ensure
from app.market_session import market_status
from app.data_provider import get_snapshot
from app.strategy_engine import generate_signal
from app.risk_engine import validate
from app.broker_router import place_order
from app.position_manager import update_positions
from app.journal import audit

def run_cycle():
    ensure()
    cfg = load_config()

    market = market_status()
    snapshot = get_snapshot(cfg.symbols)
    positions = update_positions(snapshot["prices"])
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

    order = place_order(signal["candidate"], risk, cfg)
    result["action"] = "ORDER_ROUTED"
    result["order"] = order
    audit("CYCLE_ORDER_ROUTED", result)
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
'''

files["README.md"] = """# NSE Trading Engine

Default mode: PAPER.

Commands:
python3 -m app.main --once
python3 -m app.mode_manager status
python3 -m app.mode_manager paper
python3 -m app.mode_manager live
uvicorn app.api_server:app --host 0.0.0.0 --port 8080
"""

for path, content in files.items():
    file_path = ROOT / path
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(content)

print("ENGINE_FILES_CREATED_OK")
print(ROOT)
print("Files:", len(files))
