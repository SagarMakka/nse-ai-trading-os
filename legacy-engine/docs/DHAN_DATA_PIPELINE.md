# Dhan Data Pipeline

Dhan is the primary provider for:

- bundled LTP: `/v2/marketfeed/ltp`
- intraday candles: `/v2/charts/intraday`

Shared state files:

- `data/dhan_market_snapshot.json`
- `data/dhan_ltp_cache.json`
- `data/dhan_candle_cache.json`
- `data/dhan_provider_state.json`

Normal startup uses core-first mode:

- `RELIANCE`
- `INFY`
- `HDFCBANK`
- `ICICIBANK`
- `SBIN`
- `TCS`

No fake candles are allowed. LTP-only data must not be marked candle-ready. Missing core candles block strategy selection. Missing full-universe candles are a warning in core-first mode and a blocker only in full-universe mode.

Dhan anti-spam rules:

- no Dhan calls on exchange holidays or outside NSE market session
- no immediate retry after HTTP 429 or Dhan code 805
- cooldown is persisted in `dhan_provider_state.json`
- diagnostics default to dry-run
