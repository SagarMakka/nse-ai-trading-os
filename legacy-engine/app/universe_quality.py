from __future__ import annotations

from typing import Any

from app.universe_buckets import bucket_breakdown, bucket_diversity_ok, valid_nse_eq_symbol


def quality_report(rows: list[dict[str, Any]], *, min_size: int, target_size: int, max_size: int) -> dict[str, Any]:
    symbols = [str(row.get("symbol") or "").upper() for row in rows]
    unique_count = len(set(symbols))
    invalid = [s for s in symbols if not valid_nse_eq_symbol(s)]
    bucket_counts = bucket_breakdown(rows)
    size_score = min(40.0, len(rows) / max(1, target_size) * 40.0)
    diversity_score = 25.0 if bucket_diversity_ok(rows) else min(15.0, len(bucket_counts) * 4.0)
    liquidity_score = min(20.0, sum(float(row.get("liquidity_score") or 0.0) for row in rows) / max(1, len(rows)) / 5.0)
    continuity_score = min(15.0, sum(float(row.get("continuity_score") or 0.0) for row in rows) / max(1, len(rows)) / 4.0)
    score = round(size_score + diversity_score + liquidity_score + continuity_score, 2)
    blockers: list[str] = []
    if len(rows) < min_size:
        blockers.append("BASE_UNIVERSE_BELOW_MIN_SIZE")
    if len(rows) > max_size:
        blockers.append("BASE_UNIVERSE_ABOVE_MAX_SIZE")
    if unique_count != len(rows):
        blockers.append("DUPLICATE_SYMBOLS")
    if invalid:
        blockers.append("INVALID_NSE_EQ_SYMBOLS")
    if not bucket_diversity_ok(rows):
        blockers.append("BUCKET_DIVERSITY_WEAK")
    return {
        "quality_score": score,
        "quality_status": "PASS" if not blockers and score >= 45.0 else "WEAK",
        "symbol_count": len(rows),
        "unique_symbol_count": unique_count,
        "target_size": target_size,
        "min_size": min_size,
        "max_size": max_size,
        "bucket_breakdown": bucket_counts,
        "bucket_diversity_ok": bucket_diversity_ok(rows),
        "invalid_symbols": invalid[:50],
        "blockers": blockers,
    }

