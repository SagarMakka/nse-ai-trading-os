# PAPER Startup Stabilization Architecture

## Authoritative operator flow

1. `nse-start` owns credential collection, paper-mode enforcement, daily rollover,
   engine readiness, adaptive-universe preparation, and the final guarded session
   launch.
2. `nse-market-open-validation --paper --no-auto-approval` is the authoritative
   read-only market-open proof. It may report readiness or an exact current
   blocker; it never enables paper approval.
3. `nse-auto-healer --status` is read-only. `nse-auto-healer --once` executes one
   safe-autonomous V2 recovery cycle after paper-safety validation.
4. `nse-paper-watch --once` is the running-session and position-monitoring view.
5. `nse-start-now` is the staged local startup implementation. It selects one
   relevant repair, rebuilds truth after repair, and only then evaluates the
   final paper-session gate.

## Ownership hierarchy

| Level | Owner | Blocking policy |
| --- | --- | --- |
| 0 Paper safety | `state_guard`, `broker_router` | Always hard-block unsafe live flags or a reachable real-order path. |
| 1 Environment/credentials | startup CLI, provider auth classification | Missing/invalid credentials require operator action. Never auto-clear a current auth failure. |
| 2 Previous-day state | daily rollover, morning cleanup | Archive/neutralize stale metadata. Corrupt critical position/order state remains fatal. |
| 3 Provider/session | `provider_readiness`, Dhan cache/session policy | Warming and cooldown wait/retry; auth and hard provider failures require action. Trading requires trading-ready, not merely validation-usable, data. |
| 4 Adaptive universe | `adaptive_universe` | Weak base data may use bounded fallback. No full-market runtime scan. |
| 5 Final30 | `final30_guard`, `universe_discovery` | Current, locked, exactly 30, bounded runtime universe. |
| 6 Market session | exchange calendar | Closed/preopen is waiting, not failure. |
| 7 Paper broker/positions | paper broker, position monitor | Open positions require healthy monitoring. Paper state is never repaired through broker order paths. |
| 8 Contradictions/runtime | runtime guards | Current contradictions and duplicate ownership block; historical display state does not. |
| 9 Auto-healer | canonical healer/V2 | One stage-relevant repair. Status paths never mutate. |
| 10 Final decision | startup final gate | A stopped session is launch-ready when levels 0-9 pass; it is not itself a health blocker. |

## Blocker dispositions

- **Hard blocker:** unsafe live flags, kill switch, corrupt critical state,
  duplicate runtime ownership, current runtime contradiction, unsafe open-position
  monitoring, provider auth failure, or invalid current Final30.
- **Wait/retry:** market not open, provider warming, active cooldown, or bounded
  discovery still progressing.
- **Auto-repair:** expired cooldown metadata, stale previous-day session/war-room
  metadata, safe legacy runtime cleanup, regenerable adaptive/Final30 artifacts,
  and stale monitor heartbeat when a safe local check can prove recovery.
- **Warning only:** weak fallback base universe, non-blocking credential-backup
  hygiene, historical audit state, and broad-universe freshness outside Final30.
- **Lifecycle state:** stopped paper approval and a stopped canonical session are
  normal before the final launch gate and must not be escalated by the healer.

The system remains PAPER-only. Recovery may repair local state and bounded market
data readiness, but it may not enable live trading, bypass paper-entry safety,
approve an unsafe session, or expand runtime scanning beyond the adaptive bounded
universe and Final30 policy.
