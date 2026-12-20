# Dual-Provider Canonical Market Data Plane

This repository now has a PAPER-only canonical market-data plane that separates market-data collection from paper-order execution. It keeps Dhan as preferred primary and treats Zerodha as a continuously warm backup/shadow provider. Readiness verifies this plane; it must not become the normal data collector.

## Architecture

Dhan and Zerodha provider events are normalized into independent raw provider tapes. A provider health engine evaluates feed freshness, symbol coverage, bootstrap state, timestamp regressions, silence, and provider disagreement. A deterministic lease arbitrator selects exactly one canonical provider per symbol. Canonical events build local 1-minute candles, and finalized 1-minute candles aggregate into deterministic 5-minute candles.

The SQLite/WAL store contains these logical streams:

- `raw_provider_events`
- `canonical_market_events`
- `provider_health_events`
- `provider_lease_events`
- `candles_1m`
- `candles_5m`
- `instrument_identity_registry`

Legacy JSON projections are compatibility outputs only. They are marked `LEGACY_PROJECTION`, `EMERGENCY_RECOVERY`, and `NON_TRADE_AUTHORIZING`.

## Premarket Lifecycle

1. Refresh or verify Dhan and Zerodha instrument masters.
2. Build the daily canonical identity registry.
3. Subscribe the bounded candidate universe on both providers.
4. Bootstrap both providers with bounded quote/OHLC snapshots.
5. Monitor canonical freshness and candle completion.
6. Run the morning ranking scan only after canonical data quality is ready.
7. Lock Final30.
8. Run daily readiness as a verifier.

Market-data startup does not start the paper runtime and does not consume a Phase-6 permit.

## Commands

```bash
cd /root/nse-trading-engine
source venv/bin/activate
scripts/nse-market-data-plane premarket --date "$(TZ=Asia/Kolkata date +%F)"
scripts/nse-market-data-plane start --paper
scripts/nse-market-data-plane status --json
scripts/nse-market-data-plane health --json
```

`stop` records operator intent for the supervised lifecycle owner. It does not kill processes or tmux sessions.

## Health And Readiness States

Provider states include `HEALTHY`, `DEGRADED`, `PARTIAL_SYMBOL_FAILURE`, `RECONNECTING`, `RECOVERING`, `UNUSABLE`, `AUTH_FAILED`, `MARKET_CLOSED`, and `WARMING_UP`.

Candle states include `CANDLE_BUILDING`, `CANDLE_COMPLETE`, `CANDLE_COMPLETE_NO_TRADES`, `CANDLE_WARMING_UP`, `CANDLE_GAP_PENDING`, `CANDLE_GAP_REPAIRED`, `CANDLE_PROVIDER_SWITCHED`, and `CANDLE_INVALID`.

Readiness states include `READY_REDUNDANT`, `READY_DEGRADED_PRIMARY_ONLY`, `BLOCKED_MARKET_DATA_PLANE_NOT_RUNNING`, `BLOCKED_IDENTITY_REGISTRY`, `BLOCKED_BOTH_PROVIDERS`, `BLOCKED_CANONICAL_DATA_STALE`, `BLOCKED_CANDLE_WARMUP`, `BLOCKED_CANDLE_GAP`, `BLOCKED_FINAL30_TRADE_DATA`, `BLOCKED_PROVIDER_DIVERGENCE`, and `OUTSIDE_SAFE_START_WINDOW`.

## Failover And Gap Repair

Dhan remains preferred while healthy. Zerodha receives a canonical lease only after sustained or emergency Dhan failure for the affected symbol or globally. Recovery back to Dhan requires sustained health and minimum lease duration. Prices are never averaged. Provider switches are audited with reason, health evidence, timestamps, candle-boundary status, and lease generation.

Gap repair is bounded: short grace wait, reconnect/resubscribe, provider REST quote refresh, hot-standby failover, bounded completed-candle historical repair, mark affected symbol unavailable, then block only if coverage drops below policy.

## What Must Never Be Done

Do not enable live trading, start paper runtime from the market-data plane, consume permits during readiness, print credentials, use stale cache as current-session evidence, place orders, call broker order paths, or run repeated unrestricted intraday full-universe scans.

## Morning Operator Sequence

```bash
cd /root/nse-trading-engine
source venv/bin/activate
scripts/nse-market-data-plane premarket --date "$(TZ=Asia/Kolkata date +%F)"
scripts/nse-market-data-plane start --paper
scripts/nse-market-data-plane status --json
venv/bin/python scripts/paper_architecture_cli.py daily-auth-prepare --date "$(TZ=Asia/Kolkata date +%F)" --dhan-status READY --zerodha-status READY --secrets-shared false --execute
venv/bin/python scripts/paper_architecture_cli.py daily-readiness --date "$(TZ=Asia/Kolkata date +%F)" --execute
```

Only after readiness is genuinely ready should the official supervised PAPER start command be used. Operational burn-in, recovery qualification, and unattended pilot evidence must come from real sessions.
