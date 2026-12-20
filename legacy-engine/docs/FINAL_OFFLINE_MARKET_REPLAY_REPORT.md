# Final Offline Market-Day Replay Report

Verdict: **OFFLINE_MARKET_REPLAY_PASS_TEST_VERIFIED_ONLY**

This report records deterministic test evidence. It is not a real-market
session, supervised burn-in session, automated observation session, or
unattended pilot session.

## Qualified source

- Commit: `db6b3fb117c2cefdb828ed09964b883713b2d500`
- Engineering tag: `final-engineering-market-event-authority-v1`
- Runtime-source digest:
  `ef0181504b317662ded33845e820e57fc042e984f616cec43e5c44479ac891cd`
- Replay date resolved for evidence: `2026-07-21` IST

## Isolation and determinism

The matrix ran serially under `TZ=Asia/Kolkata`, `LC_ALL=C.UTF-8`, and
`PYTHONHASHSEED=0`. Pytest's deny-by-default containment assigned isolated
temporary state to every case and prohibited provider network, runtime,
broker-order, production SQLite, production log, and production-state access.
The end-to-end fixture captures one UTC clock when its test begins and reuses it
for two complete lifecycle executions; scenario-specific recovery fixtures use
fixed or injected clocks. Capturing at test execution prevents full-suite
collection time from aging otherwise-valid market evidence beyond its TTL.

The identical 45-node matrix ran twice:

- pass 1: `45 passed in 44.31s`, exit 0;
- pass 2: `45 passed in 45.36s`, exit 0.

The pass/fail outcomes were equivalent. Production `data/**`, production logs,
and `.env` metadata were unchanged. `.env` content was not read. No permit was
created or consumed and no runtime was started.

The final engineering-certificate full suite initially exposed a replay-fixture
isolation defect: the replay clock had been captured during collection and aged
beyond the market-data TTL before these tests ran. The clock is now captured
when each test begins and reused within that test. The exact tests then passed
(`2 passed`), the complete replay matrix passed (`45 passed`), and the single
permitted corrective serial full suite passed with `7413 passed, 167 warnings`
in `2295.20s`.

## Scenario matrix

| ID | Scenario | Result |
| --- | --- | --- |
| REPLAY-01 | Healthy no-trade/no-order observation | PASS |
| REPLAY-02 | Healthy PAPER entry | PASS |
| REPLAY-03 | Normal target exit | PASS |
| REPLAY-04 | Normal stop-loss exit | PASS |
| REPLAY-05 | Dhan primary data | PASS |
| REPLAY-06 | Dhan unavailable, valid Zerodha backup | PASS |
| REPLAY-07 | Both providers unavailable | PASS |
| REPLAY-08 | Material provider disagreement | PASS |
| REPLAY-09 | Wrong-date, future, and stale evidence | PASS |
| REPLAY-10 | Completed-candle enforcement | PASS |
| REPLAY-11 | Monitor ownership before first entry | PASS |
| REPLAY-12 | Duplicate entry delivery | PASS |
| REPLAY-13 | Duplicate exit delivery | PASS |
| REPLAY-14 | `EXIT_PENDING` restart replay | PASS |
| REPLAY-15 | P&L idempotency | PASS |
| REPLAY-16 | EOD close | PASS |
| REPLAY-17 | Next-day rollover | PASS |
| REPLAY-18 | API unauthorized mutation | PASS |
| REPLAY-19 | API pure query | PASS |
| REPLAY-20 | Final30 replacement blocking | PASS |
| REPLAY-21 | Projection failure | PASS |
| REPLAY-22 | SQLite WAL backup/restart | PASS |
| REPLAY-23 | Disk-space/inode warning checks | PASS |
| REPLAY-24 | Runtime restart while flat | PASS |
| REPLAY-25 | Emergency stop while flat | PASS |
| REPLAY-26 | Session-controller interruption | PASS |
| REPLAY-27 | Missing/corrupt activation marker | PASS |
| REPLAY-28 | Missing/corrupt canonical database | PASS |
| REPLAY-29 | Backup restore to an empty temporary root | PASS |
| REPLAY-30 | History compaction concurrency/lock ownership | PASS |

The exact scenario-to-node mapping and restricted logs are stored outside Git
under the final autonomous completion campaign root.

## End-to-end lifecycle evidence

The fixed-clock acceptance replay completed this canonical sequence in isolated
state:

`candidate → approval consensus → PAPER order → OPEN position → typed target exit → CLOSED position → net P&L/audit`

The replay asserted one order, one closed position, zero open positions, no Dhan
network call, no real-broker path, and permanent PAPER-only flags. Running that
lifecycle twice produced the same stable summary.

## Limitation

All evidence in this report is `TEST_VERIFIED_ONLY`. It cannot count toward the
five required real supervised NSE PAPER sessions or the three limited
unattended PAPER pilot sessions.
