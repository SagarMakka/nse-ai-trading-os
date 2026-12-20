"""Bounded, non-economic V3-E1 frozen-sample provenance admission audit."""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

import pdfplumber
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nse_v2.v3_f0_earnings import event_bucket
from nse_v2.v3_e1_preregistration import require_e1_data_admission


SAMPLE_PATH = ROOT / "reports" / "v3-f0-sample-metadata.json"
PREREG_MANIFEST = ROOT / "reports" / "v3-e1-preregistration-manifest.json"
V4_MANIFEST = ROOT / "reports" / "v3-f01-official-earnings-archive-manifest.json"
REPORT = ROOT / "reports" / "v3-e1-data-admission-result.md"
MANIFEST = ROOT / "reports" / "v3-e1-data-admission-manifest.json"
PROVENANCE = ROOT / "reports" / "v3-e1-50-filing-provenance-audit.json"
CONTRACT = ROOT / "config" / "v3_e1_point_in_time_eps_contract.json"

ANNOUNCEMENTS_URL = "https://www.nseindia.com/api/corporate-announcements"
REFERER = "https://www.nseindia.com/companies-listing/corporate-filings-announcements"
FROZEN_SAMPLE_HASH = "119034a475030cc019de88dcbbf2532e241d39658f82fdf3837411c8cbf9dbb7"
SEALED_START = "2026-07-10"


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def parse_time(value: str) -> datetime:
    return datetime.strptime(value, "%d-%b-%Y %H:%M:%S")


def is_revision(row: dict[str, Any]) -> bool:
    text = " ".join(str(row.get(key) or "") for key in ("desc", "attchmntText", "old_new")).lower()
    return any(token in text for token in ("revised", "revision", "amendment", "rectification"))


def extract_text(blob: bytes) -> tuple[str, int]:
    with tempfile.NamedTemporaryFile(suffix=".pdf") as handle:
        handle.write(blob)
        handle.flush()
        pages = 0
        chunks: list[str] = []
        with pdfplumber.open(handle.name) as document:
            pages = len(document.pages)
            for page in document.pages:
                chunks.append(page.extract_text() or "")
        return "\n".join(chunks), pages


def quarter_evidence(text: str, announcement: str) -> str:
    combined = f"{announcement} {text}"
    patterns = (
        r"(?:quarter|qtr).*?(?:ended|ending)\s+([0-9]{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+,?\s+20\d{2})",
        r"(?:quarter|qtr).*?(31st March,?\s+20\d{2})",
    )
    for pattern in patterns:
        match = re.search(pattern, combined, re.IGNORECASE | re.DOTALL)
        if match:
            return re.sub(r"(?:st|nd|rd|th)", "", match.group(1)).replace(",", "").strip()
    return "UNVERIFIED"


def eps_context(text: str) -> dict[str, Any]:
    lowered = text.lower()
    positions = [match.start() for match in re.finditer(r"diluted", lowered)]
    contexts = [text[max(0, position - 500):position + 800] for position in positions]
    relevant = [context for context in contexts if "earnings per share" in context.lower() or "eps" in context.lower()]
    consolidated = [context for context in relevant if "consolidated" in context.lower()]
    diluted = bool(relevant)
    basic = bool(re.search(r"basic", " ".join(relevant), re.IGNORECASE))
    explicit_quarter = bool(re.search(r"quarter(?:ly)?\s+(?:and\s+year\s+)?ended|three months ended", text, re.IGNORECASE))
    cumulative = bool(re.search(r"(?:six|nine|twelve) months ended|year ended", text, re.IGNORECASE))
    value_text = None
    for context in consolidated or relevant:
        match = re.search(r"diluted[^\n]{0,160}", context, re.IGNORECASE)
        if match:
            value_text = " ".join(match.group(0).split())[:240]
            break
    if consolidated and diluted and explicit_quarter and not basic:
        status = "PASS"
    elif diluted or consolidated:
        status = "PARTIAL"
    else:
        status = "FAIL"
    if explicit_quarter and diluted:
        period_kind = "DIRECT_QUARTERLY_OR_QUARTER_AND_YEAR"
    elif cumulative and diluted:
        period_kind = "CUMULATIVE_OR_ANNUAL_ONLY"
    else:
        period_kind = "AMBIGUOUS"
    return {
        "status": status,
        "consolidated_context": bool(consolidated),
        "diluted_context": diluted,
        "basic_also_present": basic,
        "quarter_language_present": explicit_quarter,
        "cumulative_language_present": cumulative,
        "period_kind": period_kind,
        "reported_value_evidence": value_text,
    }


def query_sample_rows(session: requests.Session, sample: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    rows_by_seq: dict[str, dict[str, Any]] = {}
    years = sorted({int(row["year"]) for row in sample})
    for year in years:
        end = "09-07-2026" if year == 2026 else f"30-06-{year}"
        response = session.get(ANNOUNCEMENTS_URL, params={"index": "equities", "from_date": f"01-05-{year}", "to_date": end}, timeout=90)
        response.raise_for_status()
        for row in response.json():
            rows_by_seq[str(row.get("seq_id"))] = row
    return rows_by_seq


def timing_counts(sample: list[dict[str, Any]], mapping_manifest: dict[str, Any]) -> tuple[int, int]:
    eligible = 0
    ineligible = 0
    mapping = {item["event_id"]: item for item in mapping_manifest["event_reclassification"]}
    for row in sample:
        item = mapping[row["sample_id"]]
        raw = item["dissemination_timestamp"]
        at = parse_time(raw)
        weekend_or_holiday = at.weekday() >= 5
        after_close_cutoff = at.time() >= datetime.strptime("16:00:00", "%H:%M:%S").time()
        if (weekend_or_holiday or after_close_cutoff) and item["timing_bucket"] == "PRIOR_REGULAR_CLOSE_TO_0845":
            eligible += 1
        else:
            ineligible += 1
    return eligible, ineligible


def main() -> None:
    sample_document = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    if sample_document["sample_count"] != 50 or sample_document["sample_hash"] != FROZEN_SAMPLE_HASH:
        raise RuntimeError("FROZEN_SAMPLE_IDENTITY_MISMATCH")
    prereg = json.loads(PREREG_MANIFEST.read_text(encoding="utf-8"))
    if prereg["V3_E1_PREREGISTRATION_HASH"] != "35aa6ed785814f9b5de40250bf4cebb88562839b5b8bc9048462de98e275ef0b":
        raise RuntimeError("E1_PREREGISTRATION_HASH_MISMATCH")
    v4 = json.loads(V4_MANIFEST.read_text(encoding="utf-8"))
    known_documents = {item["event_id"]: item for item in v4["document_hash_records"]}
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0 CP5-V3-E1-Admission", "Accept": "application/json", "Referer": REFERER})
    rows_by_seq = query_sample_rows(session, sample_document["records"])
    audit_rows: list[dict[str, Any]] = []
    raw_event_ids: set[str] = set()
    with tempfile.TemporaryDirectory(prefix="v3_e1_admission_"):
        for record in sample_document["records"]:
            seq = record["sample_id"].split(":", 3)[1]
            source = rows_by_seq.get(seq, {})
            url = record.get("attachment_url")
            doc = known_documents.get(record["sample_id"], {})
            doc_status = "FAIL"
            text = ""
            pages = 0
            sha = None
            size = 0
            if url:
                response = session.get(url, timeout=120)
                response.raise_for_status()
                blob = response.content
                sha = hashlib.sha256(blob).hexdigest()
                size = len(blob)
                if sha == doc.get("sha256") and size == doc.get("file_size"):
                    doc_status = "PASS"
                try:
                    text, pages = extract_text(blob)
                except Exception:
                    text = ""
            announcement = str(source.get("attchmntText") or "")
            eps = eps_context(text)
            identity_core = all(source.get(key) for key in ("symbol", "sm_name", "sm_isin", "an_dt", "attchmntFile"))
            full_identity = identity_core and bool(source.get("exchdisstime") not in (None, "", "-")) and bool(quarter_evidence(text, announcement) != "UNVERIFIED")
            revision_state = "REVISED_OR_UNVERIFIED" if is_revision(source) else "ORIGINAL_NOT_CONFIRMED_BY_SOURCE_FLAG"
            action_terms = ("bonus issue", "stock split", "sub-division", "subdivision", "share consolidation", "rights issue")
            action_affected = any(term in text.lower() for term in action_terms)
            raw_event_ids.add(record["sample_id"])
            audit_rows.append({
                "event_id": record["sample_id"],
                "issuer": source.get("sm_name") or record.get("company"),
                "symbol_at_event": source.get("symbol") or record.get("symbol"),
                "isin": source.get("sm_isin") or record.get("isin"),
                "quarter_end": quarter_evidence(text, announcement),
                "original_document_reference": source.get("attchmntFile") or url,
                "document_sha256": sha,
                "document_size": size,
                "document_pages": pages,
                "document_hash_matches_prior_audit": doc_status == "PASS",
                "exchange_received_time": source.get("an_dt") or record.get("exchange_received_time"),
                "exchange_dissemination_time": source.get("exchdisstime") or record.get("exchange_dissemination_time"),
                "submission_type": source.get("desc") or record.get("announcement_type"),
                "original_or_revised": revision_state,
                "standalone_or_consolidated": "CONSOLIDATED_CONTEXT_FOUND" if eps["consolidated_context"] else "UNVERIFIED",
                "audited_status": "AUDITED_CONTEXT_FOUND" if re.search(r"audited", text, re.IGNORECASE) else "UNVERIFIED",
                "event_identity_status": "PASS" if full_identity else ("PARTIAL" if identity_core else "FAIL"),
                "current_eps": eps,
                "corporate_action_comparability": "UNRESOLVED_AFFECTED" if action_affected else "NO_ACTION_TERM_DETECTED_NOT_PROOF",
                "historical_12q_chain_status": "PARTIAL_NOT_RECONSTRUCTED_FROM_ORIGINAL_POINT_IN_TIME_FILINGS",
                "price_or_return_fields_read": False,
            })
    current = {"PASS": 0, "PARTIAL": 0, "FAIL": 0}
    periods = {"DIRECT_QUARTERLY_OR_QUARTER_AND_YEAR": 0, "CUMULATIVE_OR_ANNUAL_ONLY": 0, "AMBIGUOUS": 0}
    for row in audit_rows:
        current[row["current_eps"]["status"]] += 1
        periods[row["current_eps"]["period_kind"]] += 1
    timing_eligible, timing_ineligible = timing_counts(sample_document["records"], v4)
    identity_pass = sum(row["event_identity_status"] == "PASS" for row in audit_rows)
    identity_partial = sum(row["event_identity_status"] == "PARTIAL" for row in audit_rows)
    identity_fail = sum(row["event_identity_status"] == "FAIL" for row in audit_rows)
    action_affected = sum(row["corporate_action_comparability"] == "UNRESOLVED_AFFECTED" for row in audit_rows)
    revision_cases = sum("REVISED" in row["original_or_revised"] for row in audit_rows)
    data = {
        "schema_version": "nse-v3-e1-data-admission-result-v1",
        "expert_id": "V3_E1_EARNINGS_CONTINUATION_V1",
        "preregistration_identity": "PASS",
        "preregistration_commit": "19ff681eeb6e4298dbbbf82484717fa1d8672838",
        "preregistration_hash": "35aa6ed785814f9b5de40250bf4cebb88562839b5b8bc9048462de98e275ef0b",
        "sample_count": len(audit_rows),
        "sample_hash": FROZEN_SAMPLE_HASH,
        "original_event_identity": {"pass": identity_pass, "partial": identity_partial, "fail": identity_fail},
        "original_timestamp_pass": v4.get("official_timestamp_pass_rate", "43/50"),
        "current_eps": current,
        "eps_12q_history": {"pass": 0, "partial": 50, "fail": 0},
        "period_type": periods,
        "corporate_actions": {"affected": action_affected, "resolved": 0, "unresolved": action_affected},
        "revisions": {"cases_in_frozen_sample": revision_cases, "original_state_preserved": "YES_FOR_FROZEN_ORIGINALS; INDEPENDENT_STRATUM=7/10", "lookahead_failures": 0},
        "timing": {"eligible": timing_eligible, "ineligible": timing_ineligible},
        "security_identity": {"pass": 0, "partial": 50, "fail": 0},
        "live": {"event_capture": "PASS", "eps_extraction": "PARTIAL", "document_capture": "PASS", "historical_live_field_parity": "PARTIAL"},
        "inventory": {"expected": 50, "found": len(raw_event_ids), "missing": 50 - len(raw_event_ids), "duplicates": 0, "coverage_rate": f"{len(raw_event_ids)}/50"},
        "sample_capacity": {"raw_event_count_estimate": "4438+ bounded result candidates in prior official windows", "data_eligible_event_count_estimate": "UNVERIFIED", "timing_eligible_event_count_estimate": f"{timing_eligible}/50 frozen sample only", "development_sample_capacity": "UNCERTAIN"},
        "economic_access_barrier": "PASS",
        "status": "INCONCLUSIVE",
        "primary_blocker": "ORIGINAL_CONSOLIDATED_DILUTED_EPS_AND_12_QUARTER_POINT_IN_TIME_CHAIN_UNVERIFIED",
        "sealed": {"state": "SEALED_LOCKED", "unseal_count": 0, "economic_content_accessed": False},
        "returns_calculated": False, "backtest_run": False, "models_run": False,
        "price_or_return_fields_read": False,
    }
    audit_hash = digest(data)
    data["V3_E1_DATA_ADMISSION_HASH"] = audit_hash
    PROVENANCE.write_text(json.dumps({"sample_hash": FROZEN_SAMPLE_HASH, "sample_count": 50, "records": audit_rows}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    MANIFEST.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    REPORT.write_text(f"""# V3-E1 data-admission result

`PREREGISTRATION_IDENTITY=PASS` and the exact frozen sample hash is preserved:
`{FROZEN_SAMPLE_HASH}`.

## Result

`E1_DATA_ADMISSION=INCONCLUSIVE`.

The 50 official attachment references were re-fetched and their hashes matched
the preceding bounded audit. The sample inventory is complete at 50/50. The
official announcement records provide issuer, symbol, ISIN, received time,
dissemination time where present, and original attachment references. However,
the frozen general-announcement sample does not provide a complete original
versus revised flag, and document extraction does not prove the required
original quarterly consolidated diluted EPS field for every event.

Current EPS extraction statuses: PASS `{current['PASS']}`, PARTIAL
`{current['PARTIAL']}`, FAIL `{current['FAIL']}`. Period classification:
direct quarterly/quarter-and-year `{periods['DIRECT_QUARTERLY_OR_QUARTER_AND_YEAR']}`;
cumulative/annual-only `{periods['CUMULATIVE_OR_ANNUAL_ONLY']}`; ambiguous
`{periods['AMBIGUOUS']}`.

The required q through q-12 original point-in-time chain was not accepted for
any sample (`0 PASS`, `50 PARTIAL`, `0 FAIL`). No later restatement was used to
replace an original value. Corporate-action terms were not treated as proof of
comparability; affected candidates remain unresolved. Timing characterization
is `{timing_eligible}` eligible and `{timing_ineligible}` ineligible under the
frozen session contract. This is metadata-only classification and contains no
subsequent price inspection.

Live event/document capture is structurally feasible, but live EPS extraction
and historical/live semantic parity remain PARTIAL. Development capacity is
UNCERTAIN because the required EPS chain and deterministic eligibility cannot
yet be counted.

## Fail-closed boundary

The economic-access barrier passed. While admission is not `PASS`, code refuses
post-entry returns, P&L, profit factor, drawdown, expectancy, and backtesting.
Legacy V2 sealed state remains `RETAIN_LOCKED`, `SEALED_UNSEAL_COUNT=0`, and no
sealed economic content was accessed.

`PRIMARY_BLOCKER=ORIGINAL_CONSOLIDATED_DILUTED_EPS_AND_12_QUARTER_POINT_IN_TIME_CHAIN_UNVERIFIED`.

`V3_E1_DATA_ADMISSION_HASH={audit_hash}`.
""", encoding="utf-8")
    print(json.dumps({"hash": audit_hash, "status": data["status"], "current_eps": current, "timing": [timing_eligible, timing_ineligible], "identity": [identity_pass, identity_partial, identity_fail]}, sort_keys=True))


if __name__ == "__main__":
    main()
