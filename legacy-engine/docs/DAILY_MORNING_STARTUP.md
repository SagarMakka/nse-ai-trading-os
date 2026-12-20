# Daily Morning Startup

Run one command:

```bash
venv/bin/python scripts/morning_startup.py --paper --core-only
```

The command forces PAPER mode, stops supervisor and paper auto-approval, restarts the engine, checks runtime and Paperclip health, checks the NSE calendar, and runs one guarded core data warmup only when the market is open and cooldown is clear.

Expected safety:

- `LIVE_NOT_ALLOWED=true`
- `live_order_enabled=false`
- `allow_live_trading=false`
- paper auto-approval remains `STOPPED`

If market is closed, startup returns `MARKET_CLOSED_SAFE` and does not call Dhan.

If Dhan cooldown is active, startup returns `PROVIDER_COOLDOWN_ACTIVE` and does not retry.

If LTP is fresh but candles are missing, startup blocks with `CANDLES_MISSING` or `CORE_LTP_ONLY`.
