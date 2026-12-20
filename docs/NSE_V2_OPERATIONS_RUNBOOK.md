# NSE Engine V2 operations runbook

Production runs read-only Dhan market data and local paper accounting. The
default service mode is `OBSERVE`; the alpha release gate is expected to be
blocked while the research program is closed.

## Operator commands

```text
nse start
nse stop
nse restart        # use systemctl restart nse-v2.service on Linux
nse status
nse doctor
nse logs
nse mode
nse research status
```

`nse start` acquires the owner lock, validates SQLite, starts the supervisor,
and exposes live health. `nse doctor` is read-only. `nse status` is derived from
the live owner and SQLite, never from a stale PID file.

Expected current state:

```text
MODE=OBSERVE
EDGE_PROVEN=NO
AUTO_ENTRY=BLOCKED
REASON=NO_VALID_ALPHA_RELEASE
```

## Safety rules

- Never set a live execution mode; no live mode is accepted by configuration.
- Never create an alpha manifest with `edge_proven=true` without sealed
  authorization and result hashes.
- Never delete `owner.lock`, the SQLite database, or the sealed directory.
- Use `nse halt` for an immediate durable entry block; investigate before
  `nse resume`.
- During `CLOSING_AUCTION`, new ordinary entries are blocked. CAS bars are not
  ordinary continuous-session inputs.
- Inspect `journalctl -u nse-v2.service` and `nse doctor` before changing files.

## Recovery

On crash, systemd restarts the single process. SQLite recovery reconstructs
sessions, open paper positions, and protective plans. A corrupt or incompatible
database blocks startup; do not repair it by hand. Take a filesystem backup,
diagnose, and restore through the documented migration path.

## Release boundary

Paper infrastructure may run indefinitely in OBSERVE mode. Autonomous entries
remain impossible until a future research release supplies a valid immutable
manifest and `EDGE_PROVEN=true`.
