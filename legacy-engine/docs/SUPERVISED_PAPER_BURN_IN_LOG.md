# Supervised Canonical PAPER Burn-In Log

This tracked log contains sanitized session summaries only. Raw reconciliation
reports, controller state, provider payloads, trade records, and logs belong
under `/root/nse-trading-engine-backups/paper-burn-in/` with restricted
permissions and are never committed.

Frozen candidate: `paper-burn-in-candidate-r3`.

Frozen runtime-source digest:
`bcc1a1f99baf6fc540e1635cfa4aaf341b18edc5cd27a7756b49851ba6b2f645`.

| Session | IST date | Candidate tag / digest | Outcome | Natural evidence | Reconciliation | Full pytest | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Attempt 1 | 2026-07-15 | `paper-burn-in-candidate-r2` / `e55ba5d6e30d2b64eb34957df403d9a94d615884c82324458addc86d9aed5f96` | Not counted | Startup exited before any valid supervised session | Not qualifying | — | Runtime-source nested-start defect found; zero cycles and zero orders; r2 invalidated. |
| — | — | `paper-burn-in-candidate-r3` / `bcc1a1f99baf6fc540e1635cfa4aaf341b18edc5cd27a7756b49851ba6b2f645` | Awaiting first qualifying supervised session | — | Pre-session pending | — | New r3 candidate prepared after lifecycle repair and requalification. |

For each future authorized session, record only: session number, IST date,
candidate tag and digest, clean/blocked outcome, high-level natural market
evidence, reconciliation verdict/issue-code count, full-test result, and any
operator-visible blocker. Never include symbols, credentials, provider
payloads, order identifiers, raw P&L records, or raw reports.
