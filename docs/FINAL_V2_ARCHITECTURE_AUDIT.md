# NSE Engine V2 final architecture audit

Audit baseline: `720b0fadbb38542e86f4e4ec2d395a9bcffc3d8b` plus the safety
completion changes in this release candidate.

| Component | Classification | Evidence / boundary |
|---|---|---|
| CLI and one-process lifecycle | COMPLETE | `nse_v2.cli`, `supervisor`, systemd foreground ownership |
| POSIX owner lock and Unix control socket | COMPLETE | `fcntl.flock`, `SO_PEERCRED`, live-owner status |
| Dhan market-data adapter | COMPLETE | read-only profile/WebSocket adapter; no order methods |
| Fake provider and replay fixtures | COMPLETE | deterministic tests and fault injection |
| SQLite authority and migrations | COMPLETE | schema checksum, WAL, foreign keys, explicit transactions |
| Paper ledger/accounting | COMPLETE | atomic entry/protection, exits, charges, reconciliation |
| CP3 risk authority | COMPLETE | sizing, caps, stale-data, halt, protection checks before ledger |
| Protection and restart recovery | COMPLETE | durable protective plans and crash/restart tests |
| Research/alpha release gate | COMPLETE | immutable manifest validation; missing/false/malformed fails closed |
| OBSERVE/REPLAY/PAPER modes | COMPLETE | explicit mode validation; only PAPER plus valid release can admit entries |
| NSE CAS session awareness | COMPLETE | explicit continuous, auction, post-market states from 2026-08-03 |
| Freshness and session entry boundary | COMPLETE | explicit CURRENT/STALE/MISSING/FUTURE_TIMESTAMP/OUT_OF_SESSION contract plus session gate |
| Dhan/Zerodha failover | COMPLETE-SAFE-BOUNDARY | no second provider is enabled; source disagreement or unavailable backup fails closed rather than mixing bars |
| Supervisor health surface | COMPLETE | process, provider, database, session, protection and gate status |
| Reconciliation | COMPLETE | durable ledger/protection consistency checks at recovery and operation |
| Operator CLI surfaces | COMPLETE | `start`, `status`, `doctor`, `logs`, `mode`, `research` |
| Systemd unit | COMPLETE | single instance, bounded restart, restricted environment, OBSERVE default |
| Structured event logging | COMPLETE | supervisor log records are JSON objects with timestamp, session, mode, component, event and reason fields |
| Production CAS deployment | COMPLETE | release `ad46c26640eac526862eae00b3d1cff4154e9fe3` is deployed through the isolated release tree; post-restart OBSERVE smoke reports explicit `POST_MARKET`/CAS state |
| Autonomous alpha entries | BLOCKED BY DESIGN | no proven edge and no valid release manifest |
| Sealed holdout | LOCKED | unseal count remains zero |

## Architectural authority

`INTELLIGENCE -> CP3 risk -> PAPER LEDGER -> PROTECTION` remains the only
application path. Intelligence has no broker client, cannot choose quantity,
and cannot override the release gate, risk limits, session state, freshness,
halt, or protection requirements. The production system is therefore a safe
paper/observe platform, not an autonomous trading system.

## Remaining engineering boundary

The code is ready for isolated Linux staging. Production installation is
permitted only after Linux tests, systemd validation, observe smoke, and one
restart test pass. No alpha release is permitted without a future, separately
preregistered research program and a valid immutable release manifest.
