# PAPER Day Controller Runbook

Daily startup remains:

```bash
cd /root/nse-trading-engine
source venv/bin/activate
nse-start
```

The day controller exposes the deterministic paper lifecycle:

`BOOTSTRAP -> PREMARKET_ARMED -> WAIT_FOR_MARKET_OPEN -> MARKET_OPEN_DETECTED -> PROVIDER_WARMUP -> PROVIDER_FRESH_ENOUGH -> ADAPTIVE_UNIVERSE_DISCOVERY_RUNNING -> ADAPTIVE_UNIVERSE_DISCOVERY_COMPLETE -> FINAL30_LOCKED -> PAPER_SESSION_STARTING -> PAPER_SESSION_RUNNING -> FAST_MONITOR_RUNNING -> PAPER_ORDER_READY -> PAPER_POSITION_MONITORING -> EOD_NO_NEW_ENTRIES -> EOD_FORCE_SQUAREOFF -> SESSION_CLOSED_CLEAN -> NEXT_SESSION_READY`

Inspect state:

```bash
nse-day-controller --status
```

Run one controller/healer pass:

```bash
nse-day-controller
```

Market-open simulation:

```bash
simulation_root="$(mktemp -d /tmp/nse-day-controller-simulation.XXXXXX)"
nse-day-controller --status --simulate-market-open --state-root "$simulation_root"
```

`--state-root` is mandatory for simulation and must name a new or previously
marked dedicated directory outside the repository. It is rejected on normal
production-status commands.

Hard rules:

- final30 must be current-day, exactly 30 unique symbols, and locked from fresh provider data.
- cache fallback and stale cache are diagnostics only, not trading readiness.
- runtime cycles use locked final30 after lock.
- paper session starts only after provider and final30 gates pass.
- fast monitor remains independent of the strategy cycle.
- no new entries after the configured no-entry time.
- EOD force squareoff remains enabled for paper positions.
- live flags must stay false.

Operator intervention is required only when status reports `RED_ESCALATE` or `BLACK_HALT`, or when Dhan/provider auth, exchange data, server clock, disk, dependency, or source-code faults prevent safe self-healing.
