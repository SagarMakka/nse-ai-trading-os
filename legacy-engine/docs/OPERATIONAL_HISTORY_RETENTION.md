# Operational history retention and release reproducibility

This project does not delete existing operational histories automatically.

Declared retention policies:

- `war_room_audit.json`: keep last 10,000 rows after explicit compaction.
- `strategy_selection_reports.json`: keep last 2,000 rows after explicit compaction.
- `paper_session_cycles.jsonl`: keep last 20,000 rows after explicit compaction.

Dry-run compaction:

```bash
python scripts/compact_history.py
```

Apply compaction only after operator review:

```bash
python scripts/compact_history.py --apply
```

The apply mode writes an archive copy before replacing the active file with the retained tail. Do not run apply during market runtime.

Release reproducibility:

```bash
python scripts/verify_release_manifest.py
```

Runtime dependencies are in `requirements-runtime.txt`; dev/test dependencies are in `requirements-dev.txt`; Windows build tooling is in `requirements-windows-build.txt`. Startup must not install packages.
