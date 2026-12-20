# Total Self-Heal Runbook

Run:

```bash
curl -s http://127.0.0.1:8080/paperclip/self-heal/status
```

Status meanings:

- `PASS`: no critical blockers found.
- `WARN`: paper diagnostics may continue, but operator should review warnings.
- `BLOCKED`: do not start paper session until blockers are resolved.
- `ERROR`: audit failed safely.
- `NO_VALID_SETUP_BUT_SYSTEM_READY`: valid no-trade state; system is ready but no setup exists.
- `READINESS_ENDPOINT_TIMEOUT`: readiness exceeded the bounded response time; run operator doctor.

The self-heal audit checks:

- project root and wrong-root risk
- VS Code and Codex launcher setup
- Python venv
- runtime health and required routes
- Paperclip issue-runner
- agent hierarchy and forbidden actions
- Dhan data and cooldown state
- candle pipeline readiness
- state JSON files
- orders and positions
- risk/compliance/scope
- live safety flags
- morning startup script

Safe local cleanup is dry-run by default:

```bash
curl -s -X POST http://127.0.0.1:8080/paperclip/self-heal/run \
  -H 'Content-Type: application/json' \
  -d '{"mode":"audit_only","dry_run":true}'
```

Self-heal never enables live trading, never places orders, never modifies credentials, and never bypasses Dhan cooldown.

Operator doctor:

```bash
env PYTHONPATH=. venv/bin/python scripts/operator_doctor.py --paper
```

The doctor checks readiness latency, cache state, cooldown, paper auto-approval, paper positions, JSON state files, disk space, and live safety flags without placing orders or calling live execution paths.
