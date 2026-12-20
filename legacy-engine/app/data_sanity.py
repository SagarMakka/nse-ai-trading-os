PRICE_RANGES = {
    "RELIANCE": (800, 4000),
    "INFY": (700, 3000),
    "HDFCBANK": (400, 2500),
    "ICICIBANK": (500, 2500),
    "SBIN": (300, 1500),
    "TCS": (1500, 6000),
}

def validate_price_snapshot(snapshot):
    prices = snapshot.get("prices", {})
    source = snapshot.get("source", "")

    violations = []

    for symbol, price in prices.items():
        if symbol not in PRICE_RANGES:
            continue

        low, high = PRICE_RANGES[symbol]

        try:
            p = float(price)
        except Exception:
            violations.append({
                "symbol": symbol,
                "price": price,
                "reason": "Price is not numeric"
            })
            continue

        if p < low or p > high:
            violations.append({
                "symbol": symbol,
                "price": p,
                "allowed_range": [low, high],
                "reason": "Price outside expected sanity range"
            })

    return {
        "source": source,
        "valid": len(violations) == 0,
        "violations": violations,
    }
