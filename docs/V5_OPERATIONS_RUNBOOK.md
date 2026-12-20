# V5 operations runbook

1. Run `python -m nse_v5.cli preflight` and retain the machine output.
2. Run `python -m nse_v5.cli dry-run` before enabling a collector.
3. Start only `nse-v5-master.service` and its V5 children.
4. Confirm raw frames, normalized events, incidents, and manifests are under
   `/var/lib/nse-v5`; never point V5 at `/var/lib/nse-v2`.
5. On a disconnect, let the bounded supervisor reconnect. Do not backfill.
6. If disk, clock, schema, or subscription QA fails, close the session as
   invalid and preserve its evidence.
7. No command in this runbook authorizes an order, PAPER entry, alpha test, or
   sealed-data access.
