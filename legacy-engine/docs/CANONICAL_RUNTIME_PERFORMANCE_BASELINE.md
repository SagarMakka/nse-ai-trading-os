# Canonical Runtime Performance Baseline

Phase 4 uses the deterministic offline harness
`scripts/benchmark_canonical_runtime.py`. It creates an external temporary
state root, temporary SQLite database, fixture projections, a 2,000-row
instrument master, and a 4,000-row bounded history. It never imports provider,
broker, API-server, or runtime-launcher code, and it starts no process.

The baseline run used five measured iterations after one warm-up. Values are
milliseconds and are descriptive baselines, not pass/fail thresholds.

| Operation | Median | p95 |
| --- | ---: | ---: |
| Canonical status + integrity | 6.301 | 9.247 |
| Read-only reconciliation | 0.066 | 0.082 |
| Cached status service | 0.176 | 0.184 |
| Cached API GET-handler service (no server) | 3.735 | 3.990 |
| Mocked monitor typed-ExitQuote evaluation | 0.010 | 0.013 |
| Canonical entry import transaction | 33.928 | 33.928 |
| EXIT_PENDING + close/P&L transaction | 43.492 | 43.492 |
| JSON projection | 106.798 | 106.798 |
| Final30 canonical projection | 0.015 | 0.017 |
| Bounded history tail reader | 24.873 | 28.530 |
| Instrument-master indexed lookup | 0.000 | 0.000 |
| Startup-smoke fixture preflight | 5.093 | 5.232 |

Observed peak memory for canonical status/integrity was 141,547 bytes. The
fixture SQLite database was 131,072 bytes and its JSON projections totalled
2,926 bytes. No pathology was demonstrated: history reading is explicitly
bounded, instrument lookup is indexed, and all measured work stayed within the
temporary fixture root. No optimization was made.

## Test-order incident

The first Phase 4 full-suite run exposed a harness regression: it reassigned
the module-global status-summary data root without restoring it, so a later
session-state test read a stale fixture. The harness now restores that value in
`finally`, and a regression test proves restoration. This was test isolation,
not a production runtime defect.

## R2 requalification baseline

After the one-start pre-burn-in repair campaign, Phase 4 was rerun on the final
repaired source using the same deterministic offline harness. The run used five
measured iterations after one warm-up and wrote raw evidence outside the
repository at
`/root/nse-trading-engine-backups/one-start-completion-campaign/reports/phase4-runtime-performance-baseline-r2.json`.

| Operation | Median | p95 |
| --- | ---: | ---: |
| Canonical status + integrity | 5.962 | 6.842 |
| Read-only reconciliation | 0.257 | 0.273 |
| Cached status service | 0.214 | 0.235 |
| Cached API GET-handler service (no server) | 11.795 | 15.371 |
| Mocked monitor typed-ExitQuote evaluation | 0.009 | 0.012 |
| Canonical entry import transaction | 417.173 | 417.173 |
| EXIT_PENDING + close/P&L transaction | 429.827 | 429.827 |
| JSON projection | 128.151 | 128.151 |
| Final30 canonical projection | 0.017 | 0.019 |
| Bounded history tail reader | 22.693 | 23.648 |
| Instrument-master indexed lookup | 0.000 | 0.000 |
| Startup-smoke fixture preflight | 6.016 | 6.518 |

Observed peak memory for canonical status/integrity was 151,834 bytes. The
fixture SQLite database was 139,264 bytes and its JSON projections totalled
5,549 bytes. The harness remained fixture-only: no provider, broker, API
server, runtime launcher, network, or market session was started. The results
are descriptive baselines only; no optimization was made because no
production-blocking pathology was demonstrated.

## R3 requalification baseline

After the Phase 6 Session-1 non-counted startup attempt exposed and repaired
the lifecycle nested-start defect, Phase 4 was rerun on the repaired source
using the same deterministic offline harness. The run used five measured
iterations after one warm-up and wrote raw evidence outside the repository at
`/root/nse-trading-engine-backups/one-start-completion-campaign/reports/phase4-runtime-performance-baseline-r3.json`.

| Operation | Median | p95 |
| --- | ---: | ---: |
| Canonical status + integrity | 21.138 | 24.458 |
| Read-only reconciliation | 0.319 | 1.951 |
| Cached status service | 0.200 | 1.003 |
| Cached API GET-handler service (no server) | 18.918 | 20.365 |
| Mocked monitor typed-ExitQuote evaluation | 0.010 | 0.012 |
| Canonical entry import transaction | 1334.659 | 1334.659 |
| EXIT_PENDING + close/P&L transaction | 1357.842 | 1357.842 |
| JSON projection | 293.024 | 293.024 |
| Final30 canonical projection | 0.016 | 0.018 |
| Bounded history tail reader | 53.849 | 56.276 |
| Instrument-master indexed lookup | 0.000 | 0.000 |
| Startup-smoke fixture preflight | 16.633 | 16.745 |

Observed peak memory for canonical status/integrity was 151,834 bytes. The
fixture SQLite database was 139,264 bytes and its JSON projections totalled
5,549 bytes. The harness remained fixture-only: no provider, broker, API
server, runtime launcher, network, or market session was started. The results
are descriptive baselines only; no optimization was made.
