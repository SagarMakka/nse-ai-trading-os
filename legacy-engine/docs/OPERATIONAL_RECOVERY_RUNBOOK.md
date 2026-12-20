# NSE PAPER Operational Recovery Runbook

PAPER ONLY. These workflows never authorize live execution. Run operational drills only while canonical economic state is flat and no market runtime is active. All destructive restore work is temporary-root-only.

## Architecture and test evidence

List every declared drill and its safety classification:

```bash
nse-paper-recovery-status
```

Run one deterministic temporary-state drill:

```bash
nse-paper-recovery-drill <drill-id>
```

The catalog covers flat/duplicate starts, stale and reused PIDs, lifecycle/monitor/approval leases, controller and scheduler child failure, projection/WAL recovery, provider degradation, disk warning, emergency stop, reconciliation interruption, temporary backup restore, expired auth, permit identity, and cutoff expiry.

## Operational evidence

Operational drills are distinct from test evidence. Preserve a sanitized JSON result below the external campaign root, then ingest it with:

```bash
cd /root/nse-trading-engine
venv/bin/python scripts/paper_architecture_cli.py recovery-record \
  --drill-id <drill-id> \
  --evidence /root/nse-trading-engine-backups/final-autonomous-completion/restore-drills/<drill-id>/operator-evidence.json \
  --execute
```

The evidence must prove the catalogued expected result, completed cleanup, clean reconciliation, PAPER-only operation, and unchanged production economic state. The engine rejects declarations without these exact facts.

## Recovery boundaries

- Never restore over production canonical SQLite.
- Restore backup drills only into the runner-created temporary root.
- Never clear an OPEN or EXIT_PENDING position as residue.
- Never fabricate P&L, price, quantity, timestamp, generation, or audit history.
- A source-digest mismatch, canonical contradiction, or uncertain position ownership is a human reconciliation gate.
- Use `nse-paper-emergency-stop` for the canonical stop path. Reconcile afterward with `nse-paper-reconcile`.

Aggregate accepted operational evidence with:

```bash
cd /root/nse-trading-engine
venv/bin/python scripts/paper_architecture_cli.py recovery-summarize --execute
nse-paper-recovery-report
```
