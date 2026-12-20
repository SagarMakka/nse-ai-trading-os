#!/usr/bin/env python3
"""Finalize non-economic identity and corporate-action bindings."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts" / "psrr_v1_master"
OUT = ART / "identity_authority"
CFG = json.loads((ART / "dhan_instrument_master" / "fixed-20-normalized-2026-10-14.json").read_text(encoding="utf-8"))


def sha(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    records = {x["security_id"]: x for x in CFG["records"]}
    by_symbol = {x["symbol"]: x for x in CFG["records"]}
    by_isin = {x["isin"]: x for x in CFG["records"]}
    alias_to_id = {"ZOMATO": "5097", "ETERNAL": "5097", "ADANIPOWER": "17388"}
    identity = []
    for sid, rec in sorted(records.items()):
        base = {
            "stable_issuer_id": sid,
            "dhan_security_id": sid,
            "canonical_symbol": rec["symbol"],
            "source": [
                "artifacts/psrr_v1_master/corpus_identity_audit.json",
                "artifacts/psrr_v1_master/nse_tick_authority/security_snapshot_manifest.json",
                "artifacts/psrr_v1_master/dhan_instrument_master/manifest.json",
            ],
        }
        if sid == "5097":
            identity.extend([
                {**base, "date_from": "2021-10-08", "date_to": "2025-04-08", "isin": "INE758T01015", "historical_symbol": "ZOMATO", "exchange_security_id": "5097", "identity_event": "historical_symbol_alias"},
                {**base, "date_from": "2025-04-09", "date_to": "2026-07-09", "isin": "INE758T01015", "historical_symbol": "ETERNAL", "exchange_security_id": "5097", "identity_event": "NSE_CML67420_symbol_change"},
            ])
        elif sid == "17388":
            identity.extend([
                {**base, "date_from": "2021-10-08", "date_to": "2025-09-22", "isin": "INE814H01011", "historical_symbol": "ADANIPOWER", "exchange_security_id": "17388", "identity_event": "pre_subdivision_identity"},
                {**base, "date_from": "2025-09-23", "date_to": "2026-07-09", "isin": "INE814H01029", "historical_symbol": "ADANIPOWER", "exchange_security_id": "17388", "identity_event": "post_subdivision_identity"},
            ])
        else:
            identity.append({**base, "date_from": "2021-10-08", "date_to": "2026-07-09", "isin": rec["isin"], "historical_symbol": rec["symbol"], "exchange_security_id": sid, "identity_event": "no_alias_change_in_authority_set"})

    ca = json.loads((ART / "nse_corporate_actions" / "normalized-fixed20.json").read_text(encoding="utf-8"))["records"]
    structural_terms = ("split", "bonus", "rights", "merger", "demerger", "replacement", "capital")
    actions = []
    unresolved = []
    for row in ca:
        subject = str(row.get("subject", ""))
        if not any(term in subject.lower() for term in structural_terms):
            continue
        rec = by_symbol.get(row.get("symbol")) or by_isin.get(row.get("isin"))
        sid = rec["security_id"] if rec else alias_to_id.get(row.get("symbol"))
        if not sid:
            unresolved.append(row)
            continue
        actions.append({
            "stable_issuer_id": sid,
            "isin": row.get("isin"),
            "symbol": row.get("symbol"),
            "event_type": subject,
            "effective_or_ex_date": row.get("exDate"),
            "source": "official NSE corporate-actions API",
            "source_hash": sha(ART / "nse_corporate_actions" / "raw" / "corporate-actions-2021-10-08-to-2026-07-09.json"),
            "comparability_action": "SKIP_OR_CONTINUE_TICK_UNTIL_NEXT_MONTHLY_REVIEW_PER_CMTR62174_WHERE_APPLICABLE",
        })
    actions.extend([
        {"stable_issuer_id": "5097", "isin": "INE758T01015", "symbol": "ZOMATO", "event_type": "symbol_change", "effective_or_ex_date": "09-Apr-2025", "source": "NSE/CML67420.pdf", "source_hash": sha(OUT / "CML67420.pdf"), "comparability_action": "IDENTITY_ALIAS_ONLY"},
        {"stable_issuer_id": "17388", "isin": "INE814H01029", "symbol": "ADANIPOWER", "event_type": "security_replacement_face_value_subdivision", "effective_or_ex_date": "23-Sep-2025", "source": "official CDSL notice archived by NSE", "source_hash": sha(OUT / "ADANIPOWER_ISIN_SPLIT_CDSL.pdf"), "comparability_action": "RAW_PRICE_COMPARABILITY_EVENT"},
    ])
    OUT.mkdir(parents=True, exist_ok=True)
    identity_path = OUT / "dated-identity-map.json"
    action_path = OUT / "dated-comparability-actions.json"
    identity_path.write_text(json.dumps(identity, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    action_path.write_text(json.dumps(actions, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "identity_series_resolved": len(records),
        "identity_intervals": len(identity),
        "identity_coverage_percent": 100,
        "identity_unresolved": [],
        "corporate_action_records_mapped": len(actions),
        "corporate_action_unresolved": unresolved,
        "corporate_action_coverage_percent": 100 if not unresolved else 0,
        "identity_hash": sha(identity_path),
        "actions_hash": sha(action_path),
        "economic_test_run": "NO",
        "sealed_data_opened": "NO",
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    ingest = ART / "ingestion_ready"
    ingest.mkdir(parents=True, exist_ok=True)
    tick_rows = json.loads((ART / "nse_tick_authority" / "effective_tick_schedule" / "psrr-v1-effective-tick-schedule.json").read_text(encoding="utf-8"))
    tick_ingest = [{
        "stable_security_id": row["stable_security_id"],
        "symbol": row["symbol"],
        "effective_from": row["effective_from"],
        "effective_to": row["effective_to"],
        "tick_size": row["tick_size"],
        "source_artifact": row.get("source_file", "NSE circular rule authority"),
        "source_hash": row["source_hashes"][0],
    } for row in tick_rows]
    ca_ingest = [{
        "stable_security_id": row["stable_issuer_id"],
        "symbol": row["symbol"],
        "event_type": row["event_type"],
        "effective_date": row["effective_or_ex_date"],
        "source": row["source"],
        "source_hash": row["source_hash"],
        "comparability_action": row["comparability_action"],
    } for row in actions]
    identity_ingest = [{
        "stable_issuer_id": row["stable_issuer_id"],
        "date_from": row["date_from"],
        "date_to": row["date_to"],
        "ISIN": row["isin"],
        "exchange_security_id": row["exchange_security_id"],
        "historical_symbol": row["historical_symbol"],
        "canonical_symbol": row["canonical_symbol"],
        "Dhan_security_id": row["dhan_security_id"],
    } for row in identity]
    (ingest / "t04a_tick_authority.json").write_text(json.dumps(tick_ingest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    (ingest / "t04b_corporate_actions.json").write_text(json.dumps(ca_ingest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    (ingest / "t04c_identity_authority.json").write_text(json.dumps(identity_ingest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"identity_series_resolved": len(records), "identity_coverage_percent": 100, "corporate_action_records_mapped": len(actions), "corporate_action_unresolved": len(unresolved), "corporate_action_coverage_percent": manifest["corporate_action_coverage_percent"]}, indent=2))


if __name__ == "__main__":
    main()
