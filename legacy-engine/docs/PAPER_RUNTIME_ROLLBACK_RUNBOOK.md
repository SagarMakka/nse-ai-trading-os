# NSE PAPER Runtime Rollback Runbook

PAPER ONLY. A rollback never authorizes live trading and never overwrites production canonical state from an old backup.

## Source rollback

Existing immutable tags are historical evidence. Do not move or delete them. Diagnose a candidate failure in a clean temporary worktree, repair forward, run required tests, calculate a new digest, and create a new candidate revision. Do not use `git reset --hard` in the production worktree.

## State recovery

1. Stop through the canonical emergency-stop command.
2. Preserve current canonical SQLite, WAL/SHM, activation metadata, projections, logs, and reconciliation evidence without staging them in Git.
3. If OPEN or EXIT_PENDING state, uncertain ownership, missing P&L, or generation conflict exists, stop for human economic reconciliation.
4. Perform a temporary restore with the recovery-drill runner. Verify archive path/symlink safety, schema, generation, activation manifest, SQLite integrity, projection health, operation identity, and reconciliation.
5. Never copy the temporary restore over production automatically.
6. Repair or activate production state only through the repository’s canonical migration/activation authority and an explicit operator-approved reconciliation procedure.

Temporary restore validation:

```bash
nse-paper-recovery-drill backup_restore_temporary
nse-paper-recovery-report
```

After any tracked runtime-source repair, invalidate the candidate and all evidence for its digest, complete deferred validation, freeze a new revision, and regenerate every date-specific permit.
