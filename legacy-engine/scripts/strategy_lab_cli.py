#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.learning_engine import detect_patterns, ingest_closed_trades, review_cycles
from app.strategy_lab import enable_shadow, generate_hypotheses, hypotheses, promotion_review, run_research_backtests


def _print_hypotheses(payload: dict) -> None:
    print("STRATEGY HYPOTHESES")
    for h in payload.get("hypotheses", []):
        print(f"- {h.get('hypothesis_id')}: {h.get('name')} [{h.get('status')}]")
    if not payload.get("hypotheses"):
        print("- none")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PAPER-only Strategy Innovation Lab.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    lab = sub.add_parser("lab")
    lab.add_argument("--date", required=True)
    hyp = sub.add_parser("hypotheses")
    hyp.add_argument("--json", action="store_true")
    bt = sub.add_parser("backtest")
    bt.add_argument("--strategy-id", required=True)
    bt.add_argument("--from", dest="date_from", required=True)
    bt.add_argument("--to", dest="date_to", required=True)
    sh = sub.add_parser("shadow")
    sh.add_argument("--strategy-id", required=True)
    sh.add_argument("--enable", action="store_true", required=True)
    pr = sub.add_parser("promote")
    pr.add_argument("--strategy-id", required=True)
    pr.add_argument("--paper-only", action="store_true", required=True)
    pr.add_argument("--manual-review", action="store_true", required=True)
    args = parser.parse_args(argv)

    if args.cmd == "lab":
        events = ingest_closed_trades(args.date)
        reviews, _rejected, _missed = review_cycles(args.date)
        patterns = detect_patterns(events, reviews)
        out = generate_hypotheses(patterns, events, args.date)
        run_research_backtests(out, events, args.date)
        print("STRATEGY LAB")
        print(f"date: {args.date}")
        print(f"hypotheses_created: {len(out)}")
        print("status: RESEARCH_ONLY")
        return 0
    if args.cmd == "hypotheses":
        payload = hypotheses()
        if args.json:
            print(json.dumps(payload, indent=2, default=str))
        else:
            _print_hypotheses(payload)
        return 0
    if args.cmd == "backtest":
        events = [e for e in ingest_closed_trades(None) if args.date_from <= str(e.get("date")) <= args.date_to]
        payload = hypotheses()
        selected = [h for h in payload.get("hypotheses", []) if h.get("hypothesis_id") == args.strategy_id]
        out = run_research_backtests(selected, events, args.date_to)
        print(json.dumps(out, indent=2, default=str))
        return 0
    if args.cmd == "shadow":
        print(json.dumps(enable_shadow(args.strategy_id), indent=2, default=str))
        return 0
    if args.cmd == "promote":
        print(json.dumps(promotion_review(args.strategy_id, manual_review=args.manual_review), indent=2, default=str))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
