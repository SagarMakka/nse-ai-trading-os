"""Run the one frozen PSRR-V1 development economic evaluation.

This consumes only the already-certified T13 lifecycle ledger plus the
accepted development-session index.  It does not regenerate candidates or
search parameters.
"""
from __future__ import annotations

import hashlib
import json
import pickle
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "artifacts/psrr_v1_master/execution/canonical_execution_ledger.json"
CORPUS = ROOT / "artifacts/v4_s2_full_replay/prepared_corpus.pkl"
PARITY = ROOT / "artifacts/psrr_v1_master/parity/full_lifecycle_parity.json"
T14 = ROOT / "artifacts/psrr_v1_master/causality/t14_full_certification.json"
OUT = ROOT / "artifacts/psrr_v1_master/economics/t15_frozen_development.json"
REPORT = ROOT / "reports/psrr-v1-t15-frozen-development-evaluation-20261014.md"

BLOCKS = {
    "B1": ("2021-10-08", "2022-12-15"),
    "B2": ("2022-12-16", "2024-02-22"),
    "B3": ("2024-02-23", "2025-05-01"),
    "B4": ("2025-05-02", "2026-07-09"),
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def d(v: object) -> Decimal:
    return Decimal(str(v))


def mean(values: list[Decimal]) -> Decimal | None:
    return sum(values, Decimal("0")) / Decimal(len(values)) if values else None


def bps(value: Decimal, notional: Decimal) -> Decimal:
    return value / notional * Decimal("10000")


def pf(values: list[Decimal]) -> Decimal | None:
    positive = sum((x for x in values if x > 0), Decimal("0"))
    negative = abs(sum((x for x in values if x < 0), Decimal("0")))
    return positive / negative if negative else None


def max_dd(ends: list[Decimal]) -> Decimal:
    peak = None
    worst = Decimal("0")
    for value in ends:
        peak = value if peak is None or value > peak else peak
        if peak:
            worst = max(worst, Decimal("1") - value / peak)
    return worst


def main() -> int:
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    parity = json.loads(PARITY.read_text(encoding="utf-8"))
    t14 = json.loads(T14.read_text(encoding="utf-8"))
    if parity.get("event_driven_replay_parity") != "PASS_FULL_LIFECYCLE" or t14.get("status") != "PASS_FULL":
        raise SystemExit("T15_RELEASE_BLOCKED_PRE_ECONOMIC_GATE")
    with CORPUS.open("rb") as stream:
        _corpus, calendar = pickle.load(stream)

    trades = ledger["trades"]
    trade_rows = []
    by_block = defaultdict(list)
    issuer_net = defaultdict(Decimal)
    for row in trades:
        notional = d(row["position_notional"])
        primary = d(row["primary_net_pnl"])
        stress = d(row["stress_net_pnl"])
        item = {
            "candidate_id": row["candidate_id"], "session": row["session"], "issuer": row["issuer"],
            "symbol": row["symbol"], "direction": row["direction"], "notional": str(notional),
            "gross_pnl": row["gross_pnl"], "primary_net_pnl": row["primary_net_pnl"], "stress_net_pnl": row["stress_net_pnl"],
            "primary_bps": str(bps(primary, notional)), "stress_bps": str(bps(stress, notional)),
        }
        trade_rows.append(item)
        issuer_net[row["issuer"]] += primary
        for name, (lo, hi) in BLOCKS.items():
            if lo <= row["session"] <= hi:
                by_block[name].append(item)
                break

    daily_by_session = {row["session"]: row for row in ledger["daily"]}
    session_dates = sorted(k.isoformat() if hasattr(k, "isoformat") else str(k) for k in calendar)
    nav_p = Decimal("1000000")
    nav_s = Decimal("1000000")
    daily = []
    for session in session_dates:
        row = daily_by_session.get(session)
        start_p, start_s = nav_p, nav_s
        primary_net = d(row["primary_net"]) if row else Decimal("0")
        stress_net = d(row["stress_net"]) if row else Decimal("0")
        nav_p += primary_net
        nav_s += stress_net
        daily.append({
            "session": session, "start_nav_primary": str(start_p), "end_nav_primary": str(nav_p),
            "start_nav_stress": str(start_s), "end_nav_stress": str(nav_s),
            "primary_net": str(primary_net), "stress_net": str(stress_net),
            "primary_return": str(nav_p / start_p - Decimal("1")),
            "stress_return": str(nav_s / start_s - Decimal("1")),
            "trade_session": row is not None and primary_net != 0,
        })

    primary_bps = [d(r["primary_bps"]) for r in trade_rows]
    stress_bps = [d(r["stress_bps"]) for r in trade_rows]
    gross_bps = [bps(d(r["gross_pnl"]), d(r["notional"])) for r in trade_rows]
    block_metrics = {}
    for name in BLOCKS:
        rows = by_block[name]
        block_metrics[name] = {
            "trades": len(rows),
            "primary_expectancy_bps": None if not rows else str(mean([d(r["primary_bps"]) for r in rows])),
            "stress_expectancy_bps": None if not rows else str(mean([d(r["stress_bps"]) for r in rows])),
            "primary_net_pnl": str(sum((d(r["primary_net_pnl"]) for r in rows), Decimal("0"))),
        }
    best_issuer = max(issuer_net, key=lambda k: issuer_net[k]) if issuer_net else None
    remaining = [r for r in trade_rows if r["issuer"] != best_issuer]
    result = {
        "stage": "T15_ONE_FROZEN_DEVELOPMENT_ECONOMIC_EVALUATION",
        "status": "COMPLETED",
        "strategy_id": "PREVIOUS_SESSION_RANGE_REJECTION_V1",
        "development_window": ["2021-10-08", "2026-07-09"],
        "trade_count": len(trades),
        "active_sessions": len({r["session"] for r in trades}),
        "unique_issuers": len({r["issuer"] for r in trades}),
        "gross_expectancy_bps": None if not gross_bps else str(mean(gross_bps)),
        "primary_net_expectancy_bps": None if not primary_bps else str(mean(primary_bps)),
        "stress_net_expectancy_bps": None if not stress_bps else str(mean(stress_bps)),
        "primary_profit_factor": None if pf([d(r["primary_net_pnl"]) for r in trade_rows]) is None else str(pf([d(r["primary_net_pnl"]) for r in trade_rows])),
        "stress_profit_factor": None if pf([d(r["stress_net_pnl"]) for r in trade_rows]) is None else str(pf([d(r["stress_net_pnl"]) for r in trade_rows])),
        "primary_total_net_pnl": str(sum((d(r["primary_net_pnl"]) for r in trade_rows), Decimal("0"))),
        "stress_total_net_pnl": str(sum((d(r["stress_net_pnl"]) for r in trade_rows), Decimal("0"))),
        "primary_ending_nav": daily[-1]["end_nav_primary"], "stress_ending_nav": daily[-1]["end_nav_stress"],
        "primary_max_drawdown_fraction": str(max_dd([d(r["end_nav_primary"]) for r in daily])),
        "stress_max_drawdown_fraction": str(max_dd([d(r["end_nav_stress"]) for r in daily])),
        "block_metrics": block_metrics,
        "positive_blocks": sum(d(block_metrics[n]["primary_net_pnl"]) > 0 for n in BLOCKS),
        "issuer_primary_net_pnl": {k: str(v) for k, v in sorted(issuer_net.items())},
        "best_profitable_issuer": best_issuer,
        "remove_best_issuer_expectancy_bps": None if not remaining else str(mean([d(r["primary_bps"]) for r in remaining])),
        "execution_incident_count": sum(1 for e in ledger["events"] if e.get("event") == "EXIT_UNRESOLVED"),
        "rejection_counts": {k: sum(1 for e in ledger["events"] if e.get("decision") == k) for k in sorted({e.get("decision") for e in ledger["events"] if e.get("decision")})},
        "trades": trade_rows,
        "daily": daily,
        "parity_sha256": sha(PARITY), "t14_sha256": sha(T14), "ledger_sha256": sha(LEDGER),
        "sealed_data_opened": "NO", "real_order_path_disabled": "YES", "auto_entry_hard_blocked": "YES",
        "economic_test_run": "ONE_FROZEN_RUN",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    REPORT.write_text(
        "# PSRR-V1 T15 frozen development evaluation — 2026-10-14\n\n"
        "This is the sole economic development evaluation released after the\n"
        "full T13/T14 pre-economic gate. No parameter search or alternative run\n"
        "was performed. Detailed machine-readable evidence is in the artifact.\n\n"
        f"- Artifact SHA-256: `{sha(OUT)}`\n- Trades: `{len(trades)}`\n"
        f"- Active sessions: `{result['active_sessions']}`\n- Issuers: `{result['unique_issuers']}`\n"
        f"- Primary expectancy (bps/trade): `{result['primary_net_expectancy_bps']}`\n"
        f"- Stress expectancy (bps/trade): `{result['stress_net_expectancy_bps']}`\n"
        f"- Primary profit factor: `{result['primary_profit_factor']}`\n"
        f"- Positive blocks: `{result['positive_blocks']}`\n"
        f"- Primary max drawdown: `{result['primary_max_drawdown_fraction']}` fraction\n"
        f"- Best issuer removed expectancy (bps/trade): `{result['remove_best_issuer_expectancy_bps']}`\n"
        "- Sealed data: not accessed.\n- Real-order path: disabled.\n",
        encoding="utf-8",
    )
    print("T15_DEVELOPMENT_ECONOMIC_TEST=COMPLETED_ONE_FROZEN_RUN")
    print(f"T15_ARTIFACT_SHA256={sha(OUT)}")
    print(f"T15_TRADES={len(trades)}")
    print(f"T15_ACTIVE_SESSIONS={result['active_sessions']}")
    print(f"T15_UNIQUE_ISSUERS={result['unique_issuers']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
