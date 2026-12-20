# CP5 Data Foundation

## VPS health classification

`nse-v2.service` was observed active/running with database `READY`, post-close state, paper-only operation, zero positions, and entries blocked. Transient Dhan WebSocket network errors recovered to `RUNNING`; this is classified as benign current-state degradation. The VPS was not modified.

## Raw-data policy

The five transfer-manifest SHA-256 values and byte sizes are re-verified before ingest. Raw CSVs are opened read-only and are never rewritten. Invalid rows are excluded without repair or forward filling. Duplicate timestamps fail closed by excluding all rows at a duplicated timestamp; none were observed.

## Normalization and scientific freeze

The deterministic ingest is implemented in `nse_v2.data_foundation` and launched by `scripts/ingest_raw.py`. The freeze is launched by `scripts/freeze_cp5_data.py`. It validates the exact eight-column schema, UTF-8-SIG encoding, IST timestamps, ordering, numeric finiteness, OHLC invariants, volume, symbol identity, and duplicate policy.

Session interpretation is `Asia/Kolkata`, with completed/end-labelled one-minute timestamps in the regular-session candidate window `09:16:00..15:30:00 IST`. The freeze calendar covers `2021-07-01..2026-07-09`, with 68 official weekday closure observations, 5 documented known market closures, 13 observed special sessions, and zero unexplained exchange-wide weekday absences. Calendar evidence is based on NSE holiday and special-session circulars for 2021–2026.

The canonical output is symbol-partitioned Parquet with a fixed schema, Zstandard compression, deterministic row order, and read-back schema/row-count validation. Intermediate JSONL.GZ files are removed only after successful Parquet validation. Continuity windows require every expected valid minute and never forward-fill or synthesize bars; eligible future horizons are 5, 15, 30, and 60 minutes.

## Deterministic outputs

- Freeze manifest: `C:\NSE2-CP5\manifests\cp5-ingest-manifest-v2.json`
- Freeze report: `C:\NSE2-CP5\reports\cp5-data-quality-report-v2.json`
- Canonical normalized data: `C:\NSE2-CP5\data\processed\raw_1min\parquet\`
- Raw source: 2,336,247 rows and 149,908,762 bytes.
- Canonical Parquet: 2,336,177 rows and 37,933,496 bytes.
- Freeze dataset manifest hash: `c08dd6e283d113a2fc37e0ce4c858210b8643f0765a0586477c1918fb8f5175b`

Seventy rows are excluded, all due to negative volume; normalized negative-volume rows are zero and quarantined invalid rows are 70. There are zero duplicate rows, zero duplicate timestamps, zero OHLC invariant violations, 2,442 intra-session missing minutes, 223 isolated gap events, 33 consecutive gap events, 89 maximum consecutive missing minutes, 507 symbol-specific missing minutes, and 423 exchange-wide synchronized missing minutes. TCS has a source-unavailable session on `2021-08-04`; no synthetic session is created. There are 38 >=5% open-to-prior-close review candidates: 34 normal large moves, 4 10–20% review candidates, and zero >=20% corporate-action/data-error candidates. No price adjustment was applied.

Parquet output was regenerated twice from the same raw inputs. All per-symbol Parquet SHA-256 values and the freeze manifest hash matched exactly (`INGEST_DETERMINISTIC=YES`).

## Validation and scope boundary

Nine standard-library unit tests pass, including raw-hash verification, deterministic repeatability, raw immutability, calendar classification, gap classification, Parquet round-trip schema validation, timestamp semantics, schema failure, invalid-row fail-closed behavior, duplicate handling, session classification, and no-future-field checks. Compile checks, `git diff --check`, secret scan, and large-file checks pass. The optional `pytest` runner is not installed; tests run through `unittest` without installing dependencies.

No universe expansion, fresh download, holdout definition, feature engineering, LightGBM installation, model training, model selection, production modification, or `PAPER_AUTO` change is included.
