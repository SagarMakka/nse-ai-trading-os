# Paper Order Lifecycle

The paper order path must never call the real Dhan order endpoint.

Lifecycle:
1. Dynamic universe selects NSE_EQ symbols.
2. LTP, candles, and optional quote/depth data are checked.
3. Liquidity scoring rejects only hard blockers such as missing LTP, stale data, missing candles, low candle volume, or wide spread when spread exists.
4. Strategy Intelligence creates a candidate only when a real setup exists.
5. Required trading agents review the candidate.
6. Risk, compliance, capital, duplicate-position, max-open-position, and max-trade gates pass.
7. CTO gives paper approval only after all required gates pass.
8. `app.paper_broker.place_order` creates a paper order and open paper position.
9. Position monitoring exits at target, stop, or time exit.
10. Closed positions remain history and do not count as open positions.

Offline validation:

```bash
env PYTHONPATH=. venv/bin/python scripts/paper_acceptance_check.py --offline-fixtures
```

Monday validation:

```bash
env PYTHONPATH=. venv/bin/python scripts/monday_market_validation.py --paper --no-auto-approval
```

Status summary:

```bash
env PYTHONPATH=. venv/bin/python scripts/status_summary.py
```

Paper auto-approval is stopped by default. Use dry-run first and do not enable it when market data, agent approval, risk, compliance, capital, or duplicate-position checks are not passing.
