# Paperclip Agent Truth — Canonical Agent Manifest & Classification

## Problem

The old Paperclip issue-board UI (port `13100`) shows approximately **41 agents enabled**,
while the NSE trading engine code defines around **15 canonical governance agents**
in `DEFAULT_AGENT_REGISTRY` (plus additional system-layer agents in `AGENT_LAYER_BY_NAME`).
Actual runtime execution involves fewer core components.

This confusion can lead operators to believe the old Paperclip UI DB is authoritative
for trading agent governance, which is incorrect.

## Why Old UI Shows 41 Agents

Checkpoint 1 did **not** inspect or classify the recovered PostgreSQL agent records.
A persistent UI registry can generally contain:

- **Historical agents** no longer present in code
- **Duplicate entries** (same canonical agent with slightly different names)
- **Display-only roles** (CMO, UXDesigner — `DISABLED_FOR_TRADING`)
- **Advisory-only roles** (non-blocking, informational)
- **Unmapped records** that were created by prior UI usage or experiments
- **Actual canonical agents** that do map to code

These are classification possibilities, not a measured breakdown of the old database.
The displayed count of ~41 does **not** establish 41 runtime trading agents.

## Why Code Has 15 Canonical (DEFAULT_AGENT_REGISTRY) + Additional System Agents

The `DEFAULT_AGENT_REGISTRY` in `app/war_room_os.py` defines 15 agents that form
the core **War Room trading governance system**:

| Count | Agent | Activation |
|-------|-------|-----------|
| 1 | Chief Trading Officer | DAILY_CORE |
| 2 | CTO | DAILY_CORE |
| 3 | Market Scanner Agent | DAILY_CORE |
| 4 | Market Regime Classifier Agent | DAILY_CORE |
| 5 | Strategy Arbiter Agent | DAILY_CORE |
| 6 | Risk Sovereign Agent | DAILY_CORE |
| 7 | Capital Allocation Agent | DAILY_CORE |
| 8 | Compliance & Kill Switch Agent | DAILY_CORE |
| 9 | Broker Gateway Agent | DAILY_CORE |
| 10 | Trade Journal Agent | DAILY_CORE |
| 11 | Market Close Performance Email/Delivery Agent | DAILY_CORE |
| 12 | EOD Square-Off Agent | DAILY_CORE |
| 13 | Instrument Scope Guard Agent | CONDITIONAL_SPECIALIST |
| 14 | CMO | DISABLED_FOR_TRADING |
| 15 | UXDesigner | DISABLED_FOR_TRADING |

Beyond these, `AGENT_LAYER_BY_NAME` and the institutional hierarchy reference
additional system/infrastructure agents:

- **System Safety Layer** (Level 0): Runtime Guardian, Exchange Calendar Guardian,
  Dhan Provider Guardian, Kill Switch, Compliance Guard
- **Strategy Layer** (Level 2): Quant Research Lead, Strategy Intelligence Engine
- **Execution Layer** (Level 4): Paper Execution Gate, Live Readiness Approver,
  Live Incident Commander
- **Reporting reference**: Strategy Evolution Agent

The canonical manifest in `app/paperclip_manifest.py` includes **all** of these
with proper runtime classification.

## Why Actual Runtime Executes Even Fewer Components

Runtime execution relies on a subset of agents that have static call-path evidence:

1. **agent_bridge**: The candidate creation/approval/execution pipeline
2. **risk_engine**: Risk validation for candidates
3. **strategy_intelligence**: Strategy evaluation and candidate generation
4. **war_room_os**: Governance (voting, decisions, agent registry, phase management)
5. **paper_broker**: Actual paper order placement (not an agent itself)
6. **preflight/self_heal**: Health checks and hierarchy validation

Agents like "Market Close Performance Email/Delivery Agent" or "EOD Square-Off Agent"
are defined in the registry but may not execute every cycle.

Agents with `DISABLED_FOR_TRADING` (CMO, UXDesigner) are explicitly prevented
from participating in any trading workflow.

## Three Categories of Agent Records

### 1. Paperclip UI DB Agents (~41)
Approximately 41 records shown by the old UI. Their actual category breakdown was
not inspected in this checkpoint. **Not execution authority by default.**

### 2. Canonical Manifest Agents (26)
Pure-Python manifest derived from code evidence. Includes:

| Runtime Status | Count | Meaning |
|---------------|-------|---------|
| AUTHORITATIVE | 13 | Engine-side governance identities; not all execute every runtime path |
| ADVISORY_ONLY | 5 | System safety layer agents (guardians) |
| REGISTRY_ONLY | 4 | Defined in code but not runtime-executed as agents |
| DISABLED_FOR_TRADING | 4 | CMO, UXDesigner, Live Readiness Approver, Live Incident Commander |
| **Total** | **26** | Full canonical manifest |

### 3. Runtime-Executed Core (subset of AUTHORITATIVE)
Agents with demonstrable static call-path evidence. This is a **subset** of
the AUTHORITATIVE manifest entries. The exact runtime set depends on
daily phase, market state, and active sessions.

The current explicit code-evidenced runtime-core set contains six identities:
Chief Trading Officer, Strategy Arbiter Agent, Risk Sovereign Agent,
Capital Allocation Agent, Compliance & Kill Switch Agent, and Strategy
Intelligence Engine. Manifest authority alone does not establish runtime execution.

## Why We Must Not Delete Old DB Agents Immediately

- Deleting DB records would be **destructive without understanding** what each record represents.
- Some DB records may be referenced by old Paperclip issue-board business logic.
- The DB is a **separate service** (PostgreSQL managed by Paperclip server), not part of the NSE engine.
- Safe cleanup requires: verified backup → human approval → quarantined deletion.
- This is planned for a **future checkpoint** (Checkpoint 5) after Entry Committee and vote scoping.

## Why Paperclip UI DB Must Not Be Considered Execution Authority

The old Paperclip issue-board is a **recovered historical service**. It runs independently
on port `13100` with its own PostgreSQL database. The NSE trading engine communicates
with it via REST API only when environment variables are configured.

The canonical agent truth comes from:
1. `app/paperclip_manifest.py` — pure-Python canonical manifest
2. `app/paperclip_agent_truth.py` — deterministic classification
3. `scripts/paperclip_agent_truth_report.py` — read-only report script
4. `app/war_room_os.py` — DEFAULT_AGENT_REGISTRY, AGENT_LAYER_BY_NAME, REPORTING_CHAIN

## Why Runtime Classification Requires Code Call-Path Proof

`RUNTIME_EXECUTED_CORE` classification is not inferred from:
- Old Paperclip UI registry status
- Agent being present in the DB
- Agent having an "ENABLED" flag

It is based on **static code call-path evidence**:
- Direct imports in runtime pipeline files
- Function calls in `agent_bridge`, `risk_engine`, `strategy_intelligence`
- References in `war_room_os` governance functions (`_materialize_registry`, `vote`, `decide`)
- Presence in `preflight.agent_health_matrix` or `self_heal.check_agent_hierarchy`

## Operator Summary

```
If Paperclip UI shows 41 agents, do not assume all 41 run trading.
Use scripts/paperclip_agent_truth_report.py for the static canonical truth report.
The recovered PostgreSQL records remain unclassified in this checkpoint.
The old UI is a recovered historical issue-board.
The canonical agent truth must come from app/paperclip_manifest.py.
Actual paper orders must remain gated by PAPER safety and future Entry Committee.
```

## Quick Reference

| File | Purpose |
|------|---------|
| `app/paperclip_manifest.py` | Canonical agent identities (pure data) |
| `app/paperclip_agent_truth.py` | Deterministic classification of agent records |
| `scripts/paperclip_agent_truth_report.py` | Static-by-default CLI; explicit read-only SQLite inspection with `--db` |
| `docs/PAPERCLIP_AGENT_TRUTH.md` | This document |

## CP2 — Paperclip Agent OS Shadow Mode

CP2 introduced the Paperclip Agent OS shadow layer:

- **14-agent shadow council** replaces the old 41-agent UI display for operator clarity.
- **Fact packet builder** produces deterministic, sanitized fact packets.
- **Shadow votes** from 14 canonical agents only (old agents ignored for runtime authority).
- **Shadow verdict** aggregates votes into ENTER_SHADOW / NO_TRADE_SHADOW / EXIT_SHADOW / HOLD_SHADOW.
- **Display-level isolation**: dashboard shows only 14 CP2 agents; legacy agents collapsed with `IGNORED_FOR_RUNTIME_AUTHORITY`.
- Legacy 41 records are preserved (not deleted, not mutated) — cleanup is CP9 only.

See `docs/PAPERCLIP_AGENT_OS_CP2.md` for full details.

## Future Plan

- **CP3**: Entry Committee shadow enforcement hardening
- **CP4**: Vote scoping and non-bypassable kernels
- **CP5-CP8**: Additional shadow council features
- **CP9**: Safe Paperclip DB cleanup (backup → export → classify → human approval → quarantine/delete)
