# CP2 — Paperclip Agent OS Shadow Mode & Legacy 41 Agent Isolation Banner

## Purpose

CP2 builds the first **safe Paperclip Agent OS shadow layer** over the existing
NSE paper trading engine. It creates a 14-agent shadow council that observes
market/session facts and produces shadow votes and verdicts — without executing
any action.

CP2 is **observation and trace only**. No order path, exit path, halt path,
runtime authority, or Broker/Dhan integration is changed.

## 14-Agent Shadow Council

The CP2 Paperclip Agent OS consists of exactly **14 canonical agents**:

| # | Agent ID | Role |
|---|----------|------|
| 1 | council_orchestrator | COORDINATOR |
| 2 | data_freshness | GUARDIAN |
| 3 | market_regime | ADVISORY |
| 4 | strategy_selection | ADVISORY |
| 5 | entry_quality | ADVISORY |
| 6 | liquidity | ADVISORY |
| 7 | risk | BLOCKING |
| 8 | capital | BLOCKING |
| 9 | compliance_scope_kill_switch | BLOCKING |
| 10 | entry_committee | DECISION |
| 11 | position_protection | GUARDIAN |
| 12 | exit_committee | DECISION |
| 13 | journal_reporting | REPORTING |
| 14 | learning_research | REPORTING |

Rules:

- One vote per canonical agent role.
- Old DB duplicate/historical agents cannot vote.
- No unknown DB agent can vote.
- No registry-only/decorative agent can vote.
- All CP2 votes are `SHADOW_ONLY`.
- Every vote has `action_effect=NONE`.

## Fact Packet

The fact packet is a deterministic, sanitized, immutable JSON structure built
from runtime state (or synthetic fixture data for testing). It contains:

- `schema_version`, `fact_id`, `fact_hash`
- `issued_at_ist`, `expires_at_ist`
- `run_id`, `session_id`, `cycle_id`
- `market_phase`, `final30_lock_id`, `final30_lock_hash`
- `final30_symbols`, `symbol_facts`, `position_facts`
- `order_facts`, `risk_limit_facts`, `provider_readiness_facts`
- `runtime_blockers`
- `allowed_action_scope` = `["SHADOW_ONLY"]`
- `source` = `"CP2_SHADOW"`

The fact packet builder:

- Redacts secrets (tokens, credentials, auth headers).
- Produces deterministic canonical JSON hashing.
- Same facts produce the same hash.
- Scope is Final30 only.

## Shadow Votes

Each of the 14 canonical agents produces a shadow vote:

- `AGENT_ID`, `AGENT_NAME`, `AGENT_VERSION`
- `fact_id`, `fact_hash`, `phase`
- `vote`: APPROVE / REJECT / VETO / ABSTAIN / REPORT
- `confidence`, `reason_codes`, `warnings`, `blockers`
- `action_effect` = `"NONE"`
- `shadow_only` = `true`

Deterministic logic per agent:

- **Data Freshness**: Vetoes if fact packet timestamp is stale (>300s).
- **Compliance**: Vetoes if symbols outside Final30 scope or provider not ready.
- **Risk/Capital**: Shadow approval/rejection using sanitized risk limit facts.
- **Entry Committee**: Aggregates votes into ENTER_SHADOW / NO_TRADE_SHADOW.
- **Exit Committee**: Aggregates position facts into EXIT_SHADOW / HOLD_SHADOW.
- **Learning/Reporting**: REPORT / ADVISORY only.

## Shadow Verdict

The shadow verdict aggregates all agent votes into a single deterministic result:

- `ENTER_SHADOW` — all conditions nominal for entry.
- `NO_TRADE_SHADOW` — veto, rejection, or insufficient quorum.
- `EXIT_SHADOW` — exit conditions triggered.
- `HOLD_SHADOW` — no exit trigger for open positions.
- `REPORT_ONLY` — insufficient quorum.

The verdict:

- Can never execute an action (`action_effect=NONE`).
- Is deterministic.
- Excludes unknown/duplicate agents from quorum calculation.
- Does not allow old UI DB records as valid voting agents.

## Legacy 41 Agent Handling

The old Paperclip UI shows approximately 41 agent records. In CP2:

1. **Not deleted** — records are preserved for audit.
2. **Not mutated** — no DB writes, no migrations, no quarantine.
3. **Not runtime authority** — old agents are `IGNORED_FOR_RUNTIME_AUTHORITY`.
4. **Display-level isolation** — the daily operator dashboard shows only the
   14-agent CP2 council. Legacy agents appear in a collapsed banner.
5. **Cannot vote** — old DB agents are excluded from CP2 shadow council voting.

### Why Old 41 Are Not Deleted Yet

- Records may contain historical audit/display data.
- Removal without understanding is unsafe.
- CP9 will handle cleanup: backup → read-only export → classify → human approval → quarantine/delete.

## Dashboard Integration

The CP2 dashboard section shows:

- **Paperclip Agent OS Shadow Mode** — status: `SHADOW_ONLY`
- **Council**: 14 canonical agents (listed)
- **Legacy Paperclip DB agents**: `IGNORED_FOR_RUNTIME_AUTHORITY`
- Latest fact hash, shadow verdict, veto/blockers, agent votes summary
- Disclaimer: no orders can be placed from CP2 shadow verdicts

The dashboard is display-only. It reads from `data/paperclip_shadow/latest_*.json`
if present. It does not query the Paperclip DB.

## What CP2 Proves

1. The 14-agent Paperclip Agent OS shadow council can observe facts and vote.
2. Fact packets are deterministic, sanitized, and hash-verifiable.
3. The shadow verdict aggregates votes consistently.
4. Legacy 41 agents can be display-isolated without deletion.
5. CP2 runs in strict `SHADOW_ONLY` mode with no side effects.

## What CP2 Does Not Change

| Aspect | Not Changed |
|--------|-------------|
| Order execution path | ❌ Not touched |
| Exit execution path | ❌ Not touched |
| Kill-switch enforcement | ❌ Not touched |
| Risk engine behavior | ❌ Not touched |
| Paper broker behavior | ❌ Not touched |
| Position manager behavior | ❌ Not touched |
| Agent bridge behavior | ❌ Not touched |
| Dhan integration | ❌ Not touched |
| .env or credentials | ❌ Not read/printed |
| Paperclip DB | ❌ Not mutated |
| Old 41 agents | ❌ Not deleted |
| Runtime authority | ❌ Shadow only |

## Next Checkpoints

- **CP3**: Paperclip Signed Shadow Verdict Protocol + Nonce Validation Layer (implemented).
- **CP4**: Entry Committee shadow enforcement hardening with signed verdict consumption.
- **CP5-CP8**: Additional shadow council features, vote scoping, and non-bypassable kernels.
- **CP9**: Safe Paperclip DB cleanup (backup → export → classify → human approval → quarantine/delete).

## File Reference

| File | Purpose |
|------|---------|
| `app/paperclip_agent_os.py` | 14-agent CP2 council definitions |
| `app/paperclip_fact_packet.py` | Deterministic fact packet builder |
| `app/paperclip_shadow_council.py` | Shadow vote creation per agent |
| `app/paperclip_shadow_verdict.py` | Verdict aggregation from votes |
| `app/paperclip_shadow_store.py` | Atomic JSON artifact storage |
| `scripts/paperclip_shadow_once.py` | CLI entry point (run once) |
| `app/paperclip_dashboard.py` | Dashboard with CP2 section |
| `docs/PAPERCLIP_AGENT_OS_CP2.md` | This document |
