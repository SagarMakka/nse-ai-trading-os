# Morning Prevention Matrix

`nse-start-now` is the only startup control plane. `nse-paper-tail --human` is
the operator monitor. Operator-facing next actions are normalized by
`app.startup_control_plane.canonical_next_action` and never direct the operator
to the legacy `nse-start` path.

## Control Hierarchy

| Layers | Canonical owner | Policy |
|---|---|---|
| 0-3 | safety, credentials, environment, calendar | Unsafe or unknown fails closed. Credentials are prompted with hidden input and retained only in process memory. |
| 4-6 | state hygiene, provider, Final30 | Deterministic cleanup and bounded Final30-only refresh are allowed. Runtime scan count must equal 30. |
| 7-9 | position protection, session, approval | Open-position protection precedes ownership changes. Approval is current-day and requires canonical session ownership. |
| 10-11 | contradictions and entry gate | INFO/WARNING remain non-blocking; ENTRY_BLOCKING/FATAL/unknown block. |
| 12-14 | startup, healer, surfaces | Startup coordinates; healer repairs only; surfaces display canonical facts. |

## Disposition Matrix

| Prevention IDs | Issue classes | Disposition |
|---|---|---|
| 1-6 | credentials/auth/secrecy | Valid continues; missing/expired securely prompts; auth failure prompts; network/rate limit waits; values are never persisted or printed. |
| 7-15 | environment/dependencies | Pinned repair is automatic; disk, permission, tmux, and non-repairable dependency failures require one exact manual action. |
| 16-21 | IST calendar/time | Pre-market waits; closed/holiday does not start; unknown/time contradiction fails closed. |
| 22-31 | provider | Only `CORE_DATA_READY` is tradeable; closed provider is not required; bounded retries apply; auth and network are distinct. |
| 32-39 | Final30/universe | Lock, date, mapping, count 30, and runtime scan 30 are mandatory. Broad-universe quality advisories remain warnings. |
| 40-50 | session/approval | Closed approval suspends; safe market-open startup starts/reuses the owner and activates approval; duplicates and stale heartbeat block. |
| 51-59 | position protection | No blind restart with positions. Monitor, SL, EOD, duplicate, and order-position inconsistencies block current risk. |
| 60-65 | contradictions | Explicit severity parsing; unknown fails closed; closed provider warning becomes information only. |
| 66-71 | auto-healer | Status is read-only; once obeys canonical safety and rebuilds facts; it cannot make a blocked gate green. |
| 72-82 | start-now/validation | Startup is idempotent and post-action verified. Validation with `--no-auto-approval` is audit-only. |
| 83-90 | operator surfaces | Human output is non-JSON, safety-visible, one-screen, and has exactly one `NEXT_ACTION`. |
| 91-99 | execution/state | Journal recovery and duplicate limits fail closed. Corrupt, partial, or missing state is classified; runtime data is never committed. |
| 100-105 | no-trade/strategy | A reasoned no-trade is success when readiness is green. Data-caused absence remains blocking. |
| 106-113 | hard safety/consistency | Live flags, credential output, broker path, and cross-surface disagreement hard block. Status commands do not mutate. |
| 114-120 | scope/future runtime | Final30-only runtime is enforced; unknown enums fail closed; post-repair and post-crash facts are rebuilt. |
| 121-130 | lifecycle/retry/resume | Approval ownership is enforced; retries are bounded; exhaustion is manual; checkpoint shape stores no secrets; healer cannot override the gate. |

The executable catalog is `tests/test_morning_prevention_matrix.py`. Detailed
subsystem tests remain the source of truth for broker, position, provider,
session, approval, healer, validation, and monitor behavior.
