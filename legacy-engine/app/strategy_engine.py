from app.storage import read_json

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
