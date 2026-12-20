# S2 prospective shadow operations

The S2 confirmation process is isolated under the candidate-hash namespace:

`prospective/s2/6b0c89cc186ac29ba31a06b414c985b2e921b3e8d75afcb49820c376b10270b5/`

The coordinator is `scripts/v4_s2_prospective_shadow.py`. Before each session it
verifies the frozen strategy, candidate, protocol, universe, calendar, code,
and safety contract, then writes an immutable session manifest. It refuses to
run when the worktree or any protected hash has drifted.

The namespace is separate from `/var/lib/nse-v2` and from all development
artifacts. Its `raw`, `signals`, `cp3`, `fills`, `daily`, `manifests`,
`incidents`, and `runtime` directories are append-only evidence locations.

The selected host is the VPS. The existing `nse-v2.service` remains a separate
read-only OBSERVE process and is not modified by this activation. The checked-in
`systemd/nse-v2-s2-shadow-preflight.service` is a one-shot, fail-closed
pre-market gate; it does not own the production process or database. The shadow
coordinator has no order client, no production database path, and no authority
to enable automatic paper entry.

The pre-market dry run is executed with:

```text
python scripts/v4_s2_prospective_shadow.py --dry-run --date YYYY-MM-DD
```

The first admissible session is the first regular NSE session after the
protocol freeze and a passing dry run. No session before that boundary may be
backfilled.

Operational invariants remain hard-coded:

```text
EDGE_PROVEN=NO
PAPER_AUTO_READY=NO
AUTO_ENTRY_HARD_BLOCKED=YES
REAL_ORDER_PATH_DISABLED=YES
SEALED_UNSEAL_COUNT=0
```
