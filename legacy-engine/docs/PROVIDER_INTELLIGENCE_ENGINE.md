# Provider Intelligence Engine

## Why It Exists

The trading engine now has multiple market-data paths: Dhan as the configured primary, Zerodha as a backup/rest provider, Zerodha WebSocket for monitoring, and cache-derived fallbacks for closed-session visibility. Provider Intelligence turns these facts into rolling evidence so provider decisions are data-driven instead of based on one failed tick or one successful refresh.

The engine is advisory by default. It can guide router ordering and operator reports, but it does not weaken startup gates, strategy gates, risk controls, position limits, or order permissions.

## Dhan And Zerodha Responsibilities

- Dhan remains the configured primary provider where current runtime policy says so.
- Zerodha can provide backup LTP, 5-minute historical candles, and WebSocket/open-position monitoring evidence.
- Cache providers remain read-only diagnostics and are not promoted to a live trading data source.
- Provider Intelligence scores each provider separately for LTP, candles, WebSocket, Final30 readiness, and monitor safety.

## Provider Scoring Model

Each `ProviderObservation` records provider name, data type, symbol, timestamp, success/fresh/stale/missing state, latency, selected-source usage, backup usage, and error classifications. Auth, entitlement, rate-limit, network, and mapping failures are classified separately.

Provider Intelligence intentionally publishes two separate judgments:

- `long_term_score`: rolling historical reliability for a provider/data type.
- `operational_availability`: current usability for routing and startup decisions.

The long-term score can remain low after older auth failures, missing LTP, or missing candles. That score is still visible for confidence and advisory ranking, but it is not by itself a current outage. Operational availability is derived from current active blockers and the most recent readiness evidence.

Scores are generated per provider and data type:

- LTP: success, freshness, latency, and monitor safety.
- Candle: success, freshness, stale rate, and latency.
- WebSocket/monitor: success, freshness, monitor stale events, and latency.
- Final30: success, freshness, latency, and monitor safety.

The final score is conservative:

- Auth and entitlement errors create an immediate external blocker.
- Rate limiting degrades the provider and recommends cooldown/backup use.
- Mapping errors are provider-specific warnings.
- Monitor stale events strongly penalize monitor and WebSocket scores.
- Insufficient evidence produces `OBSERVE_ONLY`, not provider promotion.

## Operational Availability Policy

Operational availability is one of:

- `READY`: current evidence or strong rolling evidence says the provider/data type is usable.
- `RECOVERED`: an older blocker or low score exists, but newer successful readiness evidence has cleared the current blocker.
- `DEGRADED`: current rate-limit, cooldown, current readiness failure, or monitor degradation prevents ready status.
- `BLOCKED`: current auth or entitlement failure prevents use.
- `UNKNOWN`: no current blocker exists, but readiness is not proven.

A provider with current successful Zerodha preflight evidence for LTP and candles must not be marked unavailable solely because older observations were bad. In that case `low_score_is_historical_only=true`, historical incidents remain visible, and the role may be `OBSERVE_ONLY` or `BACKUP`, but not `DISABLED` due only to `LOW_PROVIDER_SCORE`.

Current auth, entitlement, and rate-limit blockers still override immediately. A later success is required before those blockers can move to recovered history.

## Rolling Window And Session Model

The default rolling window is 5 sessions. History is compacted to the last 30 sessions by default. Automatic role recommendations require both a minimum observation count and a minimum session count, unless a severe external blocker such as auth or entitlement failure is observed.

The runtime storage file is:

`data/provider_intelligence_history.json`

It is written atomically through the project storage layer. Missing or corrupt history fails safe as empty evidence and causes `PROVIDER_INTELLIGENCE_OBSERVE`.

## Data-Type-Specific Selection

Provider Intelligence produces one selection decision per data function:

- LTP
- CANDLE
- WEBSOCKET
- FINAL30
- MONITOR

When evidence is insufficient, the router keeps configured provider priority. When evidence is sufficient and the configured primary is degraded while the backup is healthy, the router may prefer the backup for that data type and reports the reason.

## Demotion And Promotion Policy

The engine does not demote a provider after one miss. Demotion requires enough rolling evidence or a severe external blocker. Promotion requires enough sessions and a clearly better score. Both are reported with reasons and confidence.

Recommended roles:

- `PRIMARY`: healthy enough to prefer.
- `BACKUP`: usable but not strong enough to lead.
- `DISABLED`: externally blocked or too degraded.
- `OBSERVE_ONLY`: not enough evidence.

## External Blockers

External blockers are separated from code-owned problems:

- Auth or entitlement failure: operator must fix provider authorization/account access.
- Rate limit: wait for cooldown or use backup.
- Network failure: provider/network path degraded.
- Mapping failure: provider-specific symbol/instrument mapping issue.

`DATA_PROVIDER_UNAVAILABLE` can only be emitted when a required data type has no currently usable provider and there is current blocker/readiness-failure evidence. It must not be emitted when active incidents are empty, `provider_degraded_reason` is empty, and the issue is only historical low score.

Correct non-blocking alternatives include:

- `BACKUP_READY_OBSERVE`
- `PROVIDER_READY_OBSERVE`
- `HISTORICAL_SCORE_LOW_BUT_CURRENT_READY`
- `COLLECT_MORE_PROVIDER_EVIDENCE`
- `USE_CURRENT_READY_PROVIDER`

## Operator Reporting

Use:

```bash
env PYTHONPATH=. venv/bin/python scripts/provider_intelligence_report.py --human
```

Optional JSON:

```bash
env PYTHONPATH=. venv/bin/python scripts/provider_intelligence_report.py --json
```

The report shows selected providers by data type, operational availability, long-term scores, stale/missing counts, current active incidents, historical/recovered incidents, external blockers, and the exact next operator action.

## Router Integration

`MarketDataRouter` records bounded observations while it fetches LTP and candles. It persists observations after selected sources are known, so `backup_used_count` and selected-source evidence are accurate.

The router report exposes:

- `provider_intelligence_summary`
- `selected_ltp_provider`
- `selected_candle_provider`
- `selected_monitor_provider`
- `operational_availability`
- `low_score_is_historical_only`
- `usable_as_backup_now`
- `usable_for_router_now`
- `backup_provider_available`
- `backup_provider_used`
- `enough_evidence`
- `recommended_operator_action`

Provider Intelligence never marks data ready unless the provider returned real usable market data.

Historical low score can lower confidence and priority, but it cannot disable a currently preflight-ready backup provider. Startup may warn about the long-term score, but it must not globally block when a required Zerodha backup is currently ready. If required Zerodha auth is currently expired, startup blocks with `RUN_ZERODHA_DAILY_AUTH_DESKTOP_APP` and tells the operator to double-click `Zerodha Daily Auth`; the command-line auth flow remains a fallback.

## Recovery Invariants

`validate_provider_intelligence_invariants(report)` returns warning codes for impossible states without crashing normal runtime paths. Tests assert these sentinels:

- Active incidents empty plus `DATA_PROVIDER_UNAVAILABLE`.
- Current preflight ready plus `DISABLED` due only to `LOW_PROVIDER_SCORE`.
- Recovered auth and active `PROVIDER_AUTH_ERROR` at the same time.
- Backup available but all selected providers unavailable without an active blocker.

## Safety Rules

- Advisory by default.
- No live order path.
- No secret printing.
- No `.env` staging.
- No `data/**` staging.
- No full live NSE scan.
- No fake market data.
- No safety gate override.

## Test Plan

Coverage includes:

- Scoring improves with successful observations.
- Stale LTP and missing candles reduce scores.
- WebSocket/monitor stale events penalize monitor score.
- Auth and rate-limit errors become precise blockers.
- Insufficient evidence keeps configured primary.
- Multiple bad sessions can demote primary.
- Healthy backup is selected only with enough evidence.
- Both degraded returns data-provider unavailable.
- Storage compaction bounds history.
- Corrupt history fails safe.
- Router exposes provider intelligence summary.
- Paper-watch and status output include provider intelligence fields.

## Remaining External Risks

- Provider outages and exchange holidays can reduce evidence volume.
- Broker API semantics can change.
- Network failures can look provider-side until repeated evidence separates them.
- Operator must still maintain valid broker credentials and official Zerodha auth.
