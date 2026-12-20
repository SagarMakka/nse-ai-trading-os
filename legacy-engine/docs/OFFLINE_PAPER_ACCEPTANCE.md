# Offline Paper Acceptance

Use this before the next market-open validation to prove the paper pipeline with deterministic fixtures.

Safety rules:
- Never run raw Codex from another root; use `nse-codex`.
- Never enable live trading.
- Never modify or print Dhan credentials.
- Offline acceptance must not call Dhan.
- Fixture data is isolated in a temporary data directory and is not production runtime state.

Command:

```bash
env PYTHONPATH=. venv/bin/python scripts/paper_acceptance_check.py --offline-fixtures
```

Expected final verdict:

```text
OFFLINE_PAPER_PIPELINE_ACCEPTANCE_PASS
```

The check proves:
- dynamic NSE_EQ universe selection evaluates 50 fixture symbols
- at least 15 symbols have LTP and candles
- quote, depth, volume, and spread parsing are represented
- missing quote/depth with valid candle volume is partial OK, not low liquidity
- one valid strategy candidate is generated
- required trading agents approve the candidate
- risk, compliance, and capital status pass
- a paper order opens a paper position
- exit simulation closes the position and calculates PnL
- open positions return to zero
- live flags remain blocked

Paper auto-approval remains stopped by default. The offline check uses a temp-only test execution gate for paper lifecycle validation and cannot run against production state.
