# Adaptive Universe Runbook

## Default Flow

`nse-start` runs in PAPER mode and uses `ADAPTIVE_DEFAULT` by default. It loads
`data/base_universe_next_day.json`, validates quality, arms premarket/market-open
supervision, and never live-scans all NSE equity symbols by default.

## Modes

- `ADAPTIVE_DEFAULT`: EOD base universe plus current-day activation and injection.
- `FULL_FORCED`: only through `nse-full-universe-discovery --force --paper`.
- `FALLBACK_LIQUID`: static/liquid metadata, previous final30, and learning watchlist.
- `PROGRESSIVE_PARTIAL`: 10-29 current-day validated symbols can be paper-tradable.
- `SAFE_BLOCKED`: no valid base/current-day lock; new entries remain blocked.

## Commands

- `nse-eod-build-next-universe`
- `nse-build-active-universe`
- `nse-opportunity-injection --once --paper`
- `nse-full-universe-discovery --force --paper`
- `nse-market-open-validation --paper --audit-only`
- `nse-market-open-validation --paper --hydrate-and-validate` (explicit controlled hydration)
- `nse-auto-healer --once`
- `nse-paper-check`
- `nse-paper-watch --once`

## Data Truth Model

Previous-day data can only build the base universe. Current-day fresh LTP and
candle validation are required for `PARTIAL_FINAL_LOCK`, `FINAL30_LOCKED`, and
paper entries. Cache fallback is diagnostic only and is never tradable.

Event/news injection is optional. Local files such as `data/news_watchlist.json`
or `data/results_calendar.json` may add symbols to the injection pool, but event
symbols are watchlist-only until they pass current-day market validation and the
lock policy permits them.

## Safety

The implementation is paper-only. It keeps live order flags disabled, does not
print Dhan credentials, and does not call the real broker order path. Risk,
position sizing, stop loss, target, EOD square-off, max trades, final30 gates,
fast monitor, and freshness gates remain in force.
