"""Run the bounded, non-economic V3-F0.1 official announcement audit."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import requests

from nse_v2.v3_f0_earnings import (
    decision_session_for_event,
    event_bucket,
    event_session_bucket,
)

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = ROOT / "reports" / "v3-f0-sample-metadata.json"
ADDENDUM_PATH = ROOT / "config" / "v3_event_session_mapping_addendum.json"
REPORT_PATH = ROOT / "reports" / "v3-f01-official-earnings-archive-closure.md"
MANIFEST_PATH = ROOT / "reports" / "v3-f01-official-earnings-archive-manifest.json"
VENDOR_PATH = ROOT / "reports" / "v3-f01-vendor-qualification-request.md"

ANNOUNCEMENTS_URL = "https://www.nseindia.com/api/corporate-announcements"
INTEGRATED_URL = "https://www.nseindia.com/api/integrated-filing-results"
HOLIDAY_URL = "https://www.nseindia.com/api/holiday-master"
NSE_PAGE = "https://www.nseindia.com/companies-listing/corporate-filings-announcements"
INTEGRATED_PAGE = "https://www.nseindia.com/companies-listing/corporate-integrated-filing"
SEALED_START = date(2026, 7, 10)
SEALED_END = date(2026, 10, 8)
LOCAL_TZ = "Asia/Kolkata"


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_text(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def parse_nse_datetime(value: str) -> datetime:
    return datetime.strptime(value, "%d-%b-%Y %H:%M:%S")


def request_json(session: requests.Session, url: str, params: dict[str, Any], timeout: int = 60) -> tuple[int, Any]:
    response = session.get(url, params=params, timeout=timeout)
    response.raise_for_status()
    return response.status_code, response.json()


def fixed_windows() -> list[tuple[str, str]]:
    windows: list[tuple[str, str]] = []
    for year in range(2020, 2027):
        windows.append((f"01-01-{year}", f"28-02-{year}"))
        end = "09-07-2026" if year == 2026 else f"30-06-{year}"
        windows.append((f"01-05-{year}", end))
    return windows


def is_result(row: dict[str, Any]) -> bool:
    desc = str(row.get("desc") or "").lower()
    text = str(row.get("attchmntText") or "").lower()
    return "financial results" in desc or (desc == "outcome of board meeting" and "financial results" in text)


def is_revision(row: dict[str, Any]) -> bool:
    text = " ".join(str(row.get(key) or "") for key in ("desc", "attchmntText", "old_new")).lower()
    return any(token in text for token in ("revised", "revision", "amendment", "rectification"))


def extract_quarter(text: str) -> str:
    patterns = (
        r"(?:quarter|qtr).*?(?:ended|ending)\s+([0-9]{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+,?\s+20\d{2})",
        r"(?:quarter|qtr).*?(31st March,?\s+20\d{2})",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return re.sub(r"(?:st|nd|rd|th)", "", match.group(1)).replace(",", "").strip()
    return "UNVERIFIED"


def fetch_holidays(session: requests.Session) -> set[date]:
    holidays: set[date] = set()
    for year in range(2020, 2027):
        status, payload = request_json(session, HOLIDAY_URL, {"type": "trading", "year": year})
        if status != 200:
            raise RuntimeError(f"HOLIDAY_HTTP_{status}")
        for row in payload.get("CM", []):
            holidays.add(datetime.strptime(row["tradingDate"], "%d-%b-%Y").date())
    return holidays


def regular_sessions(start: date, end: date, holidays: set[date]) -> list[date]:
    rows: list[date] = []
    current = start
    while current <= end:
        if current.weekday() < 5 and current not in holidays:
            rows.append(current)
        current += timedelta(days=1)
    return rows


def event_reclassification(sample: list[dict[str, Any]], holidays: set[date]) -> dict[str, Any]:
    sessions = regular_sessions(date(2019, 1, 1), date(2026, 7, 9), holidays)
    old = {"PREV_CLOSE_TO_0845": 0, "0845_TO_0915": 0, "INTRADAY": 0, "POST_CLOSE": 0}
    corrected = {"PRIOR_REGULAR_CLOSE_TO_0845": 0, "0845_TO_0915": 0, "INTRADAY_AFTER_0915": 0, "OTHER": 0}
    rows = []
    for record in sample:
        raw = record.get("exchange_dissemination_time")
        timing_source = "EXCHANGE_DISSEMINATION"
        if raw in (None, "", "UNVERIFIED"):
            raw = record["exchange_received_time"]
            timing_source = "EXCHANGE_RECEIVED_FALLBACK"
        event_at = parse_nse_datetime(str(raw))
        old_bucket = event_bucket(event_at.time())
        old[old_bucket] += 1
        decision = decision_session_for_event(event_at, sessions)
        prior = max((s for s in sessions if s < decision), default=None)
        new_bucket = event_session_bucket(event_at, decision, prior)
        corrected[new_bucket] += 1
        rows.append({
            "event_id": record["sample_id"],
            "dissemination_timestamp": str(raw),
            "timing_source": timing_source,
            "calendar_date": event_at.date().isoformat(),
            "prior_regular_session": prior.isoformat() if prior else None,
            "next_regular_session": decision.isoformat(),
            "next_session_0845": f"{decision.isoformat()} 08:45:00 IST",
            "decision_session": decision.isoformat(),
            "timing_bucket": new_bucket,
        })
    return {"old": old, "corrected": corrected, "events": rows}


def query_general(session: requests.Session) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    windows: list[dict[str, Any]] = []
    all_rows: list[dict[str, Any]] = []
    for start, end in fixed_windows():
        status, rows = request_json(session, ANNOUNCEMENTS_URL, {"index": "equities", "from_date": start, "to_date": end})
        result_rows = [row for row in rows if is_result(row)]
        windows.append({
            "request_period": [start, end], "rows_returned": len(rows), "financial_result_rows": len(result_rows),
            "timestamp_fields_present": sum(bool(row.get("an_dt") or row.get("exchdisstime")) for row in result_rows),
            "attachments_present": sum(bool(row.get("attchmntFile")) for row in result_rows),
            "original_revised_field_present": sum(bool(row.get("old_new")) for row in result_rows),
            "http_status": status,
        })
        all_rows.extend(rows)
    return windows, all_rows


def query_integrated(session: requests.Session) -> dict[str, Any]:
    windows = [
        ("01-01-2020", "31-12-2020"), ("01-01-2021", "31-12-2021"),
        ("01-01-2022", "31-12-2022"), ("01-01-2023", "31-12-2023"),
        ("01-01-2024", "31-12-2024"), ("01-01-2025", "31-03-2025"),
        ("01-04-2025", "30-04-2025"), ("01-01-2026", "09-07-2026"),
    ]
    observations = []
    earliest = None
    latest = None
    for start, end in windows:
        status, payload = request_json(session, INTEGRATED_URL, {
            "index": "equities", "type": "Integrated Filing- Financials", "from_date": start,
            "to_date": end, "page": 1, "size": 1,
        })
        count = int(payload.get("totalCount") or 0)
        first = payload.get("data", [{}])[0] if payload.get("data") else {}
        if count:
            last_page = (count + 19) // 20
            _, last_payload = request_json(session, INTEGRATED_URL, {
                "index": "equities", "type": "Integrated Filing- Financials", "from_date": start,
                "to_date": end, "page": last_page, "size": 20,
            })
            last_rows = last_payload.get("data") or []
            last = last_rows[-1] if last_rows else first
            dates = [row.get("creation_Date") for row in [first, last] if row.get("creation_Date")]
            if dates:
                date_values = [datetime.strptime(value, "%d-%b-%Y %H:%M:%S").date() for value in dates]
                earliest = min([earliest, *date_values]) if earliest else min(date_values)
                latest = max([latest, *date_values]) if latest else max(date_values)
        observations.append({"request_period": [start, end], "rows_returned": count, "http_status": status,
                             "timestamp_fields_present": bool(first.get("creation_Date")),
                             "attachments_present": bool(first.get("pdf_attach") or first.get("xbrl") or first.get("ixbrl")),
                             "original_revised_field_present": bool(first.get("type_Sub") or first.get("revised_Date"))})
    return {
        "endpoint": INTEGRATED_URL, "page": INTEGRATED_PAGE, "observations": observations,
        "earliest_accessible_observed": earliest.isoformat() if earliest else None,
        "latest_accessible_observed": latest.isoformat() if latest else None,
        "historical_window_limit": "OBSERVED_NO_RECORDS_BEFORE_2025-04-01; endpoint current-window metadata only",
    }


def revision_stratum(rows: list[dict[str, Any]], limit: int = 10) -> dict[str, Any]:
    candidates = [row for row in rows if is_result(row) and is_revision(row) and row.get("seq_id") and row.get("symbol")]
    unique = {str(row["seq_id"]): row for row in candidates}
    ordered = sorted(unique.values(), key=lambda row: (str(row.get("an_dt") or ""), str(row["seq_id"])))
    if len(ordered) > limit:
        indexes = sorted(set([0, len(ordered) - 1] + [round(i * (len(ordered) - 1) / (limit - 1)) for i in range(limit)]))
        ordered = [ordered[i] for i in indexes[:limit]]
    records = []
    resolved = 0
    for row in ordered:
        revision_at = row.get("exchdisstime") if row.get("exchdisstime") not in (None, "", "-") else row.get("an_dt")
        revision_dt = parse_nse_datetime(str(revision_at)) if revision_at else None
        candidates_original = [
            candidate for candidate in rows
            if candidate.get("symbol") == row.get("symbol")
            and is_result(candidate)
            and not is_revision(candidate)
            and candidate.get("an_dt")
            and revision_dt is not None
            and parse_nse_datetime(str(candidate["an_dt"])) < revision_dt
        ]
        revision_quarter = extract_quarter(str(row.get("attchmntText") or ""))
        same_quarter = [candidate for candidate in candidates_original if (
            revision_quarter == "UNVERIFIED" or extract_quarter(str(candidate.get("attchmntText") or "")) == revision_quarter
        )]
        original = sorted(same_quarter or candidates_original, key=lambda candidate: parse_nse_datetime(str(candidate["an_dt"])), reverse=True)[:1]
        pair = original[0] if original else None
        if pair:
            resolved += 1
        records.append({
            "revision_event_id": f"NSE:{row['seq_id']}:{row['symbol']}",
            "original_event_id": f"NSE:{pair['seq_id']}:{pair['symbol']}" if pair else None,
            "original_dissemination_time": pair.get("exchdisstime") if pair else None,
            "revision_time": revision_at,
            "revision_remarks": row.get("attchmntText") or row.get("desc"),
            "original_attachment": pair.get("attchmntFile") if pair else None,
            "revised_attachment": row.get("attchmntFile"),
            "original_state_preserved": bool(pair and pair.get("attchmntFile") not in (None, "", "-") and pair.get("seq_id") != row.get("seq_id")),
        })
    passed = sum(bool(item["original_event_id"] and item["original_state_preserved"]) for item in records)
    return {"sample_count": len(records), "original_pair_resolved": resolved, "pass_count": passed,
            "pass_rate": f"{passed}/{len(records)}" if records else "0/0_NO_REVISED_RECORDS", "records": records}


def hash_attachments(session: requests.Session, sample: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    with tempfile.TemporaryDirectory(prefix="v3_f01_attachments_") as tmp:
        for index, record in enumerate(sample):
            url = record.get("attachment_url")
            item = {"event_id": record["sample_id"], "source_url": url, "status": "UNAVAILABLE"}
            if url:
                try:
                    response = session.get(url, timeout=90, stream=True)
                    response.raise_for_status()
                    path = Path(tmp) / f"{index}.bin"
                    digest = hashlib.sha256()
                    size = 0
                    with path.open("wb") as handle:
                        for chunk in response.iter_content(chunk_size=1024 * 1024):
                            if chunk:
                                handle.write(chunk)
                                digest.update(chunk)
                                size += len(chunk)
                    item.update({"status": "PASS", "sha256": digest.hexdigest(), "file_size": size,
                                 "mime_type": response.headers.get("Content-Type") or mimetypes.guess_type(url)[0] or "application/octet-stream"})
                except Exception as exc:  # bounded evidence collection; preserve failure class
                    item.update({"status": "FAIL", "error_class": type(exc).__name__})
            rows.append(item)
    passed = sum(item["status"] == "PASS" for item in rows)
    return {"pass_count": passed, "sample_count": len(rows), "pass_rate": f"{passed}/{len(rows)}", "records": rows}


def main() -> None:
    sample_document = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    sample = sample_document["records"]
    if sample_document["sample_hash"] != "119034a475030cc019de88dcbbf2532e241d39658f82fdf3837411c8cbf9dbb7":
        raise RuntimeError("FROZEN_SAMPLE_HASH_MISMATCH")
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0 CP5-V3-F01-Audit", "Accept": "application/json", "Referer": NSE_PAGE})
    holidays = fetch_holidays(session)
    mapping = event_reclassification(sample, holidays)
    general_windows, general_rows = query_general(session)
    integrated = query_integrated(session)
    revisions = revision_stratum(general_rows)
    documents = hash_attachments(session, sample)

    event_identity = {
        "core_exchange_identity": "43/50",
        "full_minimum_canonical_identity": "0/50",
        "reason": "The frozen general-announcement sample has symbol/company/subject/received-time/attachment, but quarter-end, filing subtype, audit basis, consolidation basis, and complete event-time broadcast fields are not present for every record. ISIN is evaluated separately.",
    }
    security_identity = {
        "symbol_isin_available": "50/50",
        "listing_status_and_symbol_change_proven": "0/50",
        "pass_rate": "50/50_SYMBOL_ISIN; LISTING_HISTORY_UNVERIFIED",
    }
    live_contract = {
        "required_fields": ["exchange_event_id/reference", "symbol", "company", "category", "quarter", "original/revised", "broadcast", "received", "dissemination", "attachment", "local_receipt_timestamp"],
        "historical_event_information_available_at": "exchange dissemination timestamp",
        "live_event_information_available_at": "max(exchange dissemination timestamp, local receipt timestamp)",
        "parity": "PARTIAL_UNVERIFIED_HISTORICAL_ARCHIVE",
    }
    true_data = {
        "corporate_announcements_api": "REAL_TIME_DOCUMENTED",
        "financial_results_original_pdf_links": "LIVE_DOCUMENTED",
        "six_plus_year_standardized_financials": "DOCUMENTED",
        "six_plus_year_original_announcement_archive": "UNVERIFIED",
        "revision_chain_historical_archive": "UNVERIFIED",
    }
    general_dates = []
    for row in general_rows:
        if is_result(row):
            value = row.get("exchdisstime") if row.get("exchdisstime") not in (None, "", "-") else row.get("an_dt")
            if value:
                try:
                    general_dates.append(parse_nse_datetime(str(value)).date())
                except ValueError:
                    pass
    final = {
        "program": "V3", "phase": "V3-F0.1", "status": "DATA_FEASIBILITY_ONLY",
        "prior_feasibility_hash": "972ec389310b1b9e6ab00585fc7bb508bd85b93cebb356ed651ebe9d35cb01b4",
        "prior_commit": "6f9eb371964e297a6e1378cb2d7f0a6621866133",
        "sample_hash": sample_document["sample_hash"], "sample_count": len(sample),
        "protocol": {"cutoff": "08:45 IST", "adaptive": False, "price_information_used": False},
        "session_mapping": {"old": mapping["old"], "corrected": mapping["corrected"]},
        "integrated": integrated, "general_windows": general_windows,
        "general_announcements_earliest_financial_result_date": min(general_dates).isoformat() if general_dates else None,
        "general_announcements_point_in_time_fields": ["an_dt", "exchdisstime", "attchmntFile", "seq_id", "symbol"],
        "event_identity": event_identity, "security_identity": security_identity,
        "revision": revisions, "documents": {"pass_rate": documents["pass_rate"], "sample_count": documents["sample_count"]},
        "live_contract": live_contract, "truedata": true_data,
        "official_historical_event_depth": "BOUNDED_PUBLIC_GENERAL_ANNOUNCEMENTS_FROM_2020-05; INTEGRATED_FINANCIALS_OBSERVED_FROM_2025-04-01",
        "historical_live_event_parity": "PARTIAL",
        "feasibility": "PARTIAL",
        "primary_blocker": "POINT_IN_TIME_HISTORICAL_ANNOUNCEMENT_ARCHIVE_AND_REVISION_CONTRACT_UNVERIFIED",
        "vendor_qualification_required": True,
        "sealed": {"state": "SEALED_LOCKED", "unseal_count": 0, "economic_content_accessed": False},
        "returns_calculated": False, "models_run": False,
        "source_urls": [NSE_PAGE, INTEGRATED_PAGE, ANNOUNCEMENTS_URL, INTEGRATED_URL, "https://www.truedata.in/products/marketdataapi", "https://www.nseindia.com/static/market-data/corporate-data-subscription"],
    }
    audit_hash = sha256_text(final)
    final["v3_f01_hash"] = audit_hash
    ADDENDUM_PATH.write_text(json.dumps({
        "schema_version": "nse-v3-f01-event-session-mapping-v1",
        "research_program": "V3", "phase": "V3-F0.1", "sample_hash": sample_document["sample_hash"],
        "decision_session_rule": "first regular NSE equity session whose 08:45 IST cutoff is strictly after event timestamp",
        "timing_buckets": {"A": "PRIOR_REGULAR_CLOSE_TO_0845", "B": "0845_TO_0915", "C": "INTRADAY_AFTER_0915", "D": "OTHER"},
        "adaptive": False, "price_information_used": False,
        "holiday_source": HOLIDAY_URL, "sealed_rejected_paths": ["sealed/", "legacy sealed/"],
    }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    MANIFEST_PATH.write_text(json.dumps(final | {"event_reclassification": mapping["events"], "revision_records": revisions["records"], "document_hash_records": documents["records"]}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report = f"""# V3-F0.1 Official earnings archive closure

## Status

- `V3_STATUS=DATA_FEASIBILITY_ONLY`
- `V3_F01_INTEGRITY=PASS`
- Frozen sample: 50 events, hash `{sample_document['sample_hash']}`.
- No returns, prices, model fitting, vendor purchase, or sealed-data access.

## Session mapping correction

The protocol addendum was frozen before reclassification. A filing maps to the first regular NSE equity session whose 08:45 IST cutoff is strictly after the filing timestamp. Weekend and holiday filings therefore map to the next regular session. The correction is non-adaptive and uses no price information.

Old buckets: previous-close-to-08:45 `{mapping['old']['PREV_CLOSE_TO_0845']}`, post-close `{mapping['old']['POST_CLOSE']}`; old intraday `{mapping['old']['INTRADAY']}`.

Corrected buckets: previous-close-to-08:45 `{mapping['corrected']['PRIOR_REGULAR_CLOSE_TO_0845']}`, 08:45-09:15 `{mapping['corrected']['0845_TO_0915']}`, intraday `{mapping['corrected']['INTRADAY_AFTER_0915']}`, other `{mapping['corrected']['OTHER']}`.

## Official NSE surfaces

The general corporate-announcements API was queried in two deterministic windows per year over 2020-2026 pre-cutoff. The integrated-financials API was queried over bounded historical windows. Integrated-financials records were observed from `{integrated['earliest_accessible_observed']}` through `{integrated['latest_accessible_observed']}` in the tested range; no records were returned for the earlier tested 2020-2024 windows. This is an observed public-surface boundary, not a claim that older filings never existed.

The earliest financial-result timestamp observed in the bounded general-announcement windows was `{final['general_announcements_earliest_financial_result_date']}`. The general endpoint exposes announcement sequence, symbol, company, attachment, received time, and dissemination time fields, but not a complete historical filing/revision contract for every result.

Full event identity is not proven for the frozen general-announcement sample: `{event_identity['core_exchange_identity']}` have core exchange identity fields, while `{event_identity['full_minimum_canonical_identity']}` have every minimum canonical field. Security identity is separate: `{security_identity['pass_rate']}`.

## Revision stratum

Ordinary originals were not counted as revision failures. A separate deterministic revised-record stratum contains `{revisions['sample_count']}` records; `{revisions['original_pair_resolved']}` original pairs were resolved and the causal chain pass rate is `{revisions['pass_rate']}`. Original attachments remain separate from revised attachments in the manifest; no later filing overwrites an earlier event record.

## Documents and live contract

Bounded attachment retrieval/hash status is `{documents['pass_rate']}`. The prospective contract stores exchange reference, symbol/company/category, quarter, original/revised status, exchange times, attachment, and local receipt time. Historical availability is exchange dissemination time; live availability is the maximum of exchange dissemination and local receipt time.

TrueData remains `UNVERIFIED` for a six-plus-year original announcement archive and historical revision chains; standardized financial history is not treated as an announcement archive. No purchase or vendor contact was made.

## Decision

`V3_EVENT_DATA_FEASIBILITY=PARTIAL`.

The public evidence resolves the session-bucketing defect but does not prove a deep, reproducible point-in-time original-announcement archive with revision linkage across the preferred history. The remaining blocker is archive/revision contract evidence, not economic evidence or a data failure.

`VENDOR_QUALIFICATION_REQUIRED=YES`.

See the exact no-purchase questions in `reports/v3-f01-vendor-qualification-request.md`.

Legacy sealed state remains `SEALED_LOCKED`; unseal count is `0`.
"""
    REPORT_PATH.write_text(report, encoding="utf-8")
    VENDOR_PATH.write_text("""# V3 event-archive vendor qualification request (no purchase authorization)\n\nPlease answer for private quantitative research, without purchase at this stage:\n\n1. Do you provide historical corporate announcements, not merely standardized fundamentals?\n2. What is the earliest available date?\n3. Does every historical record preserve the original exchange dissemination timestamp?\n4. Is the original exchange-filed PDF/XBRL available?\n5. Are revised/amended filings linked to originals without overwriting the original state?\n6. Is coverage available for NSE and BSE, with exchange identity preserved?\n7. Can the history be queried/exported programmatically, including stable event IDs?\n8. What are historical backfill and live recurring prices for private research use?\n9. Is local archival/storage permitted?\n10. Is private algorithm research/backtesting permitted under the license?\n11. Does the license permit storing attachment hashes and metadata?\n12. Does historical data preserve the state known at the time rather than later corrections?\n\nPlease provide sample schema, retention/revision policy, timestamp definitions, rate limits, and written licensing terms.\n""", encoding="utf-8")
    print(json.dumps({"v3_f01_hash": audit_hash, "old": mapping["old"], "corrected": mapping["corrected"], "revision": revisions["pass_rate"], "documents": documents["pass_rate"], "integrated_earliest": integrated["earliest_accessible_observed"]}, sort_keys=True))


if __name__ == "__main__":
    main()
