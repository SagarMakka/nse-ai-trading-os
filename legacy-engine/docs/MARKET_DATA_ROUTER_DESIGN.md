# Market Data Router Design

## 1. Existing data flow problems

The existing PAPER runtime has several independently computed market-data
truth paths. `trade_data_readiness`, `verified_final30_snapshot`,
`provider_readiness`, `runtime_truth_graph`, `paper_watch`, and the position
monitor each inspect Dhan/cache state differently. That lets contradictory
states survive, for example fresh LTP with missing candles, fresh candles with
stale LTP, Final30 locked while trade-data readiness stays 0/20, or post-entry
provider degradation being treated as an entry problem while an open position
needs exit protection.

## 2. Why single-provider/cache truth is fragile

Dhan is one market-data source, not the system's market-data truth. Local cache
is also not truth unless its per-symbol timestamps prove freshness. A global
provider status can be stale while one symbol is current, or a cache timestamp
can be current while one symbol's LTP/candles are missing. The system must
evaluate quote and candle freshness per symbol and then classify whether the
failure is locally repairable, a provider failover case, a disagreement, or a
true external blocker.

## 3. Router architecture

`MarketDataRouter` is the canonical read/evaluate layer. Callers pass a bounded
symbol list. The router collects quotes and candles from enabled providers,
normalizes them into typed evidence, selects the safest usable source per
symbol, and returns a `MarketDataRouterReport`.

The router is provider-agnostic:

- Dhan provider: primary, bounded, uses existing Dhan functions.
- Backup provider: disabled interface by default, no fake data.
- Cache provider: read-only local cache evidence.
- Derived LTP candle provider: advisory only unless a PAPER-only rule explicitly
  allows it.

## 4. Provider interface

Providers expose:

- `name`
- `get_ltp(symbols) -> dict`
- `get_candles(symbols, interval, lookback) -> dict`
- `health() -> ProviderHealth`

Provider results may be native dataclasses or provider-shaped dictionaries. The
router normalizes them and never requires a full NSE scan.

## 5. Per-symbol freshness contract

For each symbol the router computes:

- selected quote, source, age, fresh/stale/missing reason
- selected candle set, source, age, required count, fresh/stale/missing reason
- selected LTP provider and candle provider
- provider disagreement and consensus status
- entry readiness and exit-monitor readiness

Freshness is per symbol. Cache-level timestamps only apply when no stronger
per-symbol timestamp exists.

## 6. Entry readiness contract

New entry readiness requires:

- quote fresh and usable for entry
- candles fresh and usable for entry
- no blocking provider price disagreement
- no security/protection blocker supplied by the caller
- bounded Final30/active symbol scope

Cache or backup data may be selected only when it is current enough and
configured/enabled. Stale cache never creates tradable readiness.

## 7. Exit-monitor readiness contract

Open-position monitoring is separated from new-entry readiness. Exit monitoring
requires fresh quote evidence for the open position symbol. Candle freshness may
help diagnostics but cannot replace missing LTP for monitor protection unless a
future explicitly approved PAPER-only fallback defines that rule.

## 8. Provider failover policy

The router prefers a fresh primary provider. If the primary quote or candles are
stale/missing, it can select a fresh backup provider. Cache is considered only
when current. If no enabled provider has fresh usable data, the report carries
an exact blocker and the bounded next action, such as Final30 LTP refresh,
Final30 candle hydration, or true external provider blocker.

## 9. Provider reliability scorecard

The router emits an advisory provider reliability scorecard with each report.
It counts LTP/candle success, missing, and stale outcomes, backup selections,
monitor stale events, Final30 repair events, auth errors, and rate-limit
signals. Repeated stale/missing LTP or provider auth/rate-limit errors mark the
provider degraded with a demotion reason. The scorecard is advisory by default
and blocks only when an explicit reliability blocking setting is enabled.

## 10. Provider disagreement policy

When multiple fresh providers return prices that differ beyond the configured
bps threshold, the router blocks new entries. For open-position monitoring the
router emits a warning and keeps exit protection conservative; if there is no
reliable consensus or fresh selected quote, the open-position fail-safe takes
over.

## 11. Open-position stale-LTP fail-safe

When open PAPER positions exist, each symbol must have:

- fresh quote usable for exit monitoring
- fresh fast-monitor heartbeat
- stop loss and target attached
- no duplicate open position
- no duplicate exit in progress

Soft stale LTP blocks new entries and requests bounded refresh for the open
symbol. Hard stale LTP selects the PAPER stale-monitor square-off fail-safe.
The square-off path is PAPER-only and uses existing paper position lifecycle
code. It must not call a live broker path and must not fabricate an exit price.

## 12. Final30 integration

Final30 trade-data readiness consumes router evidence. A locked Final30 symbol
is ready only when the router proves quote and candle freshness. If Dhan LTP is
stale but backup LTP is fresh, the selected LTP source is backup and the symbol
can count toward readiness. If no provider has fresh data, the exact blocker is
preserved.

## 13. Startup coordinator integration

Startup evidence includes router counts, selected providers, router status,
provider disagreement count, and next router action. Coordinator repair
selection uses these facts before generic provider warmup. LTP gaps select
Final30 LTP refresh; candle gaps select Final30 candle hydration; true provider
failures select external blocker.

## 14. Auto-healer integration

Auto-healer consumes the same startup/router evidence. It must not report
WAIT_RETRY when the router has identified a bounded safe repair. It reports
state changes only after router evidence or verified snapshot evidence changes.

## 15. Operator command integration

Operator commands display bounded router status:

- selected LTP provider
- selected candle provider
- provider disagreement
- usable-for-entry count
- usable-for-exit-monitor count
- open-position monitor fail-safe state
- provider reliability status, demotion reason, and backup use count

Display paths remain read-only and bounded to Final30/open-position symbols.

## 16. Test plan

Tests cover primary/backup/cache selection, stale primary failover, stale all
providers, provider disagreement, Final30 readiness through backup data, stale
open-position soft/hard fail-safe behavior, pre-entry protection gating,
startup/action selection, scorecard demotion/advisory behavior, and operator
display boundedness.

## 17. Remaining external risks

The router cannot prevent real provider outages, auth failures, entitlement
failures, IP allowlist failures, network failures, or exchange feed delays. It
can only classify them precisely, block false readiness, select safe bounded
repair where available, and keep PAPER open-position protection from silently
degrading.
