# LTP_DERIVED_CANDLE_FALLBACK_CP8_REPORT

## 1. Final Verdict

**IMPLEMENTED** — CP8 provides a safe, bounded, PAPER-only LTP-derived 5-minute candle fallback. All core functions, quality rules, coverage report, CLI, and 55 tests are implemented.

## 2. Files Added

| File | Lines | Role |
|------|-------|------|
| `app/ltp_derived_candles.py` | ~380 | Core module: datatypes, OHLC aggregation, merge, coverage, CP7 helper |
| `scripts/ltp_derived_candle_check.py` | ~130 | CLI: `--json`, `--human`, `--dry-run` |
| `tests/test_ltp_derived_candles.py` | ~620 | 55 tests across 26 test classes |

## 3. Files Changed

None. All 3 files are new additions. Zero existing files modified.

## 4. Existing Behavior Changed?

**No.** Zero changes to existing application code.

## 5. LTP Sample / Candle Datatypes Implemented

- `LtpSample` — symbol, price, timestamp, source, raw_ref
- `LtpDerivedCandle` — full OHLC with interval, bucket boundaries, quality, warnings, evidence
- `LtpDerivedCoverageReport` — aggregated counts, warnings, next action
- `NativeCandleAvailability` — native candle check result

## 6. OHLC Aggregation Implemented?

**Yes.** `build_ltp_derived_candle()` and `build_ltp_derived_candles()` compute open/high/low/close from LTP samples in the same 5-minute bucket. Invalid prices (None, zero, negative) are excluded. Buckets align to 5-minute UTC boundaries.

## 7. Quality Rules Implemented?

**Yes.** `_evaluate_quality()` applies:

- **GOOD**: sample_count >= 3, latest_age <= 90s
- **THIN**: sample_count == 1, fresh, not strategy-ready
- **STALE**: latest_age > 90s
- **INSUFFICIENT**: sample_count == 2, fresh
- **INVALID**: no valid samples, empty symbol, not in allowlist

## 8. Final30 / Bounded-Symbol Enforcement Implemented?

**Yes.** `build_ltp_derived_candle()` rejects symbols not in `allowed_symbols`. `build_ltp_derived_candles()` enforces `max_symbols` (default 30, hard cap 50). `ltp_samples_from_cache_snapshot()` filters by allowed symbols.

## 9. Native Candle Preference Implemented?

**Yes.** `merge_native_and_ltp_candles()` prefers fresh native Dhan candles. Falls back to LTP-derived only when native is stale/missing and derived quality is GOOD.

## 10. PAPER-Only / Live-Block Guarantee

- `can_use_for_live_strategy` is always False in every code path
- Every candle carries `can_use_for_live_strategy=False`
- Coverage report `decision_from_ltp_derived_coverage()` never references "live" in status/blocker codes
- LTP-derived fallback candles are `source=LTP_DERIVED`
- Fresh native candles remain marked as native when preferred, so fallback is never mislabeled as native

## 11. Provider / Final30 Integration Changed?

**Minimal.** A single helper `decision_from_ltp_derived_coverage()` produces a CP7-compatible dict with `schema_version`, `status`, `blocker_code`, etc. It accepts CP7 `provider_decision_status` and `final30_decision_status` as metadata. No existing CP7/CP2/CP3 code is modified.

## 12. CLI Added?

**Yes.** `scripts/ltp_derived_candle_check.py`:
- `--json` — full JSON output
- `--human` — color-coded summary
- `--dry-run` — limits to 3 symbols for testing
- Reads local cache only, never calls Dhan API, never writes files, never prints secrets

## 13. Tests Run

```
tests/test_ltp_derived_candles.py ........ 55 passed
tests/test_provider_data_contract + related . 189 passed in 2.25s
python -m compileall -q app scripts tests ... OK (no errors)
```

## 14. Safety Confirmation

- `git diff -- app/agent_bridge.py` → no changes
- `git diff -- app/paper_broker.py` → no changes
- `git diff -- app/risk_engine.py` → no changes
- `git diff -- app/dhan_broker.py` → no changes
- `git diff -- app/kill_switch.py` → no changes
- No `.env` access
- No network calls in core module or tests

## 15. Data Files Staged?

**No.** No data files were staged, committed, or modified by any CP8 code.

## 16. Commit Needed?

**No.** Not committing per instructions.

## 17. Next Command for Codex Review

```bash
cd /root/nse-trading-engine && git diff --stat && echo "---" && \
python -m pytest tests/test_ltp_derived_candles.py -q && \
python -m compileall -q app scripts tests && \
echo "---SAFETY---" && \
for f in app/agent_bridge.py app/paper_broker.py app/risk_engine.py app/dhan_broker.py app/kill_switch.py; do \
  git diff -- "$f" || true; \
done && echo "NO_FORBIDDEN_SAFETY_DIFFS"
```
