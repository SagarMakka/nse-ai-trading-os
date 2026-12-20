"""Generate the bounded V3 E3 quote-data feasibility audit.

This audit is intentionally non-economic.  It inventories the locally
available source contracts and corpus metadata; it does not request market
data, inspect outcomes, or calculate strategy quantities.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = ROOT.parent
REPORTS = ROOT / "reports"
DATA = PROJECT_ROOT / "data"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def canonical_hash(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def main() -> None:
    corpus_manifest_path = DATA / "manifests" / "cp5_pre_cutoff_corpus_manifest.json"
    intraday_path = DATA / "universe" / "intraday_feasibility.json"
    ranking_path = DATA / "universe" / "ranking_stage_a.json"
    dhan_path = ROOT / "nse_v2" / "adapters" / "dhan.py"

    corpus = read_json(corpus_manifest_path)
    intraday = read_json(intraday_path)
    ranking = read_json(ranking_path)

    quote_name_candidates = []
    for path in DATA.rglob("*"):
        if path.is_file() and any(token in path.name.lower() for token in ("quote", "bidask", "marketdepth", "level1")):
            quote_name_candidates.append(str(path.relative_to(PROJECT_ROOT)))

    source_evidence = {
        "dhan_adapter_sha256": sha256_file(dhan_path),
        "dhan_live_fields_exposed_by_project_adapter": ["security_id", "price_minor", "ltt", "volume"],
        "dhan_live_best_bid_available": False,
        "dhan_live_best_ask_available": False,
        "dhan_historical_endpoints_used_by_adapter": ["/v2/charts/intraday", "/v2/charts/historical"],
        "dhan_historical_bid_ask_available": False,
        "official_nse_historical_quote_archive_verified": False,
        "local_quote_file_name_candidates": sorted(quote_name_candidates),
        "local_quote_sample_rows": 0,
    }

    universe_evidence = {
        "prior_e2_admission_hash": "1af42582110fc18abf623fed5e93815e21f2bb887341feb4a26af32b6426dd46",
        "prior_e2_admission_commit": "4658c20805ac49a2c390141c865a0fab8d727a23",
        "stage_a_candidate_count": ranking.get("candidate_count", 100),
        "stage_a_is_point_in_time_parent_universe": False,
        "known_intraday_corpus_symbols": corpus.get("symbol_count", 20),
        "known_intraday_corpus_start": corpus.get("common_start_date", "2021-10-08"),
        "known_intraday_corpus_end": corpus.get("pre_cutoff_end_date", "2026-07-09"),
        "intraday_feasibility_gate": intraday.get("gate", "FAIL_UNVERIFIED"),
        "credentials_present_for_historical_provider": intraday.get("credentials_present", False),
    }

    audit = {
        "audit_id": "V3_E3_QUOTE_DATA_FEASIBILITY",
        "candidate": "QUOTE_CONFIRMED_LIQUIDITY_SHOCK_REVERSION",
        "scope": "data feasibility only; no returns, backtest, model, or sealed access",
        "historical_period_requested": {"start": "2022-07-01", "end": "2026-07-09", "warmup": True},
        "historical_best_bid_ask_source": "NONE_QUALIFIED",
        "historical_quote_start_date": None,
        "historical_quote_end_date": None,
        "live_best_bid_ask_source": "NONE_QUALIFIED_IN_CURRENT_DHAN_ADAPTER",
        "historical_live_quote_parity": "FAIL",
        "e3_point_in_time_universe_feasibility": "FAIL",
        "quote_quality_sample": {
            "quote_sample_count": 0,
            "invalid_quote_count": 0,
            "duplicate_quote_count": 0,
            "stale_quote_count": 0,
            "interpretation": "No historical quote source was available to sample; zero is not a quality pass.",
        },
        "same_clock_spread_history_feasible": "NO",
        "storage_estimate": "NOT_ESTIMATED_NO_QUALIFIED_QUOTE_SOURCE",
        "acquisition_estimate": "NOT_ESTIMATED_NO_QUALIFIED_QUOTE_SOURCE",
        "paid_data_required": True,
        "estimated_historical_cost": "NOT_QUOTED_NO_PURCHASE",
        "estimated_recurring_cost": "NOT_QUOTED_NO_PURCHASE",
        "commercial_feasibility": "UNVERIFIED_NO_PURCHASE",
        "primary_blocker": "NO_HISTORICAL_BEST_BID_ASK_ARCHIVE_WITH_DEFENSIBLE_LIVE_PARITY; POINT_IN_TIME_TOP_100_UNIVERSE_UNAVAILABLE",
        "e3_data_feasibility": "FAIL",
        "e3_state": "CLOSED_DATA_UNQUALIFIED",
        "strategy_council_initial_screen_status": "NO_EXPERT_REACHED_ECONOMIC_TEST",
        "safety": {
            "legacy_v2_sealed_holdout": "RETAIN_LOCKED",
            "sealed_unseal_count": 0,
            "sealed_economic_content_accessed": False,
            "edge_proven": False,
            "paper_auto_ready": False,
            "auto_entry_hard_blocked": True,
            "meta_selector_state": "NOT_ALLOWED_YET",
        },
        "source_evidence": source_evidence,
        "universe_evidence": universe_evidence,
    }

    audit_hash = canonical_hash(audit)
    manifest = {
        **audit,
        "V3_E3_DATA_FEASIBILITY_HASH": audit_hash,
        "generated_by": "scripts/run_v3_e3_quote_feasibility.py",
    }
    manifest_path = REPORTS / "v3-e3-quote-data-feasibility-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    report = f"""# V3 E3 Quote-Data Feasibility Audit

## Decision

`E3_DATA_FEASIBILITY=FAIL` and `E3_STATE=CLOSED_DATA_UNQUALIFIED`.

This is a data-feasibility result only. No returns, future-price outcomes,
P&L, model, threshold search, or sealed data were accessed.

The current project corpus contains Dhan OHLCV history and a live LTP-style
feed, but no qualified historical best-bid/best-ask archive. The current Dhan
adapter exposes live `security_id`, `price_minor`, `ltt`, and optional volume;
it does not expose best bid, best ask, bid size, or ask size, and its historical
methods are OHLCV chart endpoints. Therefore spread, midpoint, widening, and
normalization cannot be reconstructed with defensible historical/live parity.

The required point-in-time universe is also unavailable: the existing local
research evidence is a 20-symbol OHLCV corpus plus a 100-name stage-A snapshot,
not a survivorship-safe historical Top-300 parent universe from which the
frozen Top-100 E3 universe could be derived.

## Required output

| Field | Value |
|---|---|
| E1_STATE | `CLOSED_DATA_UNQUALIFIED` |
| E2_STATE | `CLOSED_DATA_UNQUALIFIED` |
| E3_CANDIDATE | `QUOTE_CONFIRMED_LIQUIDITY_SHOCK_REVERSION` |
| HISTORICAL_BEST_BID_ASK_SOURCE | `NONE_QUALIFIED` |
| HISTORICAL_QUOTE_START_DATE | `NOT_AVAILABLE` |
| HISTORICAL_QUOTE_END_DATE | `NOT_AVAILABLE` |
| LIVE_BEST_BID_ASK_SOURCE | `NONE_QUALIFIED_IN_CURRENT_DHAN_ADAPTER` |
| HISTORICAL_LIVE_QUOTE_PARITY | `FAIL` |
| E3_POINT_IN_TIME_UNIVERSE_FEASIBILITY | `FAIL` |
| QUOTE_SAMPLE_COUNT | `0` |
| INVALID_QUOTE_COUNT | `0` (no quote sample existed) |
| DUPLICATE_QUOTE_COUNT | `0` (no quote sample existed) |
| STALE_QUOTE_COUNT | `0` (no quote sample existed) |
| SAME_CLOCK_SPREAD_HISTORY_FEASIBLE | `NO` |
| ESTIMATED_QUOTE_ROWS | `NOT_ESTIMATED_NO_QUALIFIED_QUOTE_SOURCE` |
| ESTIMATED_RAW_DISK | `NOT_ESTIMATED_NO_QUALIFIED_QUOTE_SOURCE` |
| ESTIMATED_NORMALIZED_DISK | `NOT_ESTIMATED_NO_QUALIFIED_QUOTE_SOURCE` |
| ESTIMATED_ACQUISITION_TIME | `NOT_ESTIMATED_NO_QUALIFIED_QUOTE_SOURCE` |
| PAID_DATA_REQUIRED | `YES` |
| ESTIMATED_HISTORICAL_COST | `NOT_QUOTED_NO_PURCHASE` |
| ESTIMATED_RECURRING_COST | `NOT_QUOTED_NO_PURCHASE` |
| COMMERCIAL_FEASIBILITY | `UNVERIFIED_NO_PURCHASE` |
| PRIMARY_BLOCKER | `{audit['primary_blocker']}` |
| E3_DATA_FEASIBILITY | `FAIL` |
| E3_STATE | `CLOSED_DATA_UNQUALIFIED` |
| STRATEGY_COUNCIL_INITIAL_SCREEN_STATUS | `NO_EXPERT_REACHED_ECONOMIC_TEST` |

## Source and universe evidence

- Historical Dhan capability verified from the project adapter is chart/OHLCV,
  not historical level-1 quotes.
- The accepted pre-cutoff corpus is OHLCV-only, with 20 static symbols and
  cutoff `2026-07-09`; it is not a quote corpus.
- The existing stage-A universe snapshot has 100 candidates and is not a
  point-in-time parent-universe reconstruction.
- No commercial source was purchased or queried. Pricing and licensing remain
  unverified rather than being guessed.

## Safety state

`LEGACY_V2_SEALED_HOLDOUT=RETAIN_LOCKED`

`SEALED_UNSEAL_COUNT=0`

`SEALED_ECONOMIC_CONTENT_ACCESSED=NO`

`EDGE_PROVEN=NO`

`PAPER_AUTO_READY=NO`

`AUTO_ENTRY_HARD_BLOCKED=YES`

`META_SELECTOR_STATE=NOT_ALLOWED_YET`

## Reproducibility

Manifest: `reports/v3-e3-quote-data-feasibility-manifest.json`

`V3_E3_DATA_FEASIBILITY_HASH={audit_hash}`
"""
    report_path = REPORTS / "v3-e3-quote-data-feasibility.md"
    report_path.write_text(report, encoding="utf-8")
    print(audit_hash)


if __name__ == "__main__":
    main()
