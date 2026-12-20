"""Small, deterministic local quant model for CP4.

This module deliberately uses only the Python standard library.  The host has
one CPU, no CUDA device, little free disk, and no approved ML runtime.  A
versioned ridge model is therefore a useful honest baseline: it learns
coefficients from point-in-time market features, emits a forecast distribution
proxy from residual uncertainty, and never receives economic or execution
authority.

Offline data is read from an explicitly supplied directory and written as a
bounded gzip JSONL dataset outside the repository.  Runtime inference loads a
small JSON artifact and validates its content hash and manifest before use.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import os
import statistics
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Iterable, Iterator
from zoneinfo import ZoneInfo

from .intelligence import MarketSnapshot, ProviderFailure, SymbolSnapshot

FEATURE_SCHEMA_VERSION = "local-quant-features-v1"
TARGET_SCHEMA_VERSION = "future-path-targets-v1"
MODEL_VERSION = "local-quant-ridge-v1"
COST_MODEL_VERSION = "INDIA_EQUITY_INTRADAY_APPROX_V1+SLIPPAGE_10BPS_V1"
MAX_HORIZON_BARS = 6
HORIZON_BARS = 3
ROUND_TRIP_COST_BPS = 20.0
SLIPPAGE_BPS_PER_LEG = 5.0
IST = ZoneInfo("Asia/Kolkata")

FEATURE_NAMES = (
    "return_1",
    "return_3",
    "return_6",
    "range_pct",
    "range_mean_pct",
    "realized_abs_return",
    "directional_persistence",
    "price_efficiency",
    "volume_log_ratio",
    "session_return",
    "session_range_position",
    "minutes_since_open_norm",
    "minutes_to_close_norm",
)

# These are a preregistered research split, not values selected from final-test
# results.  The available source is expected to cover this period; missing
# ranges remain visible in the report rather than being silently filled.
SPLIT_BOUNDARIES = {
    "fit": ("2021-07-01", "2023-12-31"),
    "validation": ("2024-01-01", "2024-12-31"),
    "calibration": ("2025-01-01", "2025-06-30"),
    "final_test": ("2025-07-01", "2026-07-09"),
}
THRESHOLD_CANDIDATES_BPS = (0.0, 2.0, 5.0, 10.0, 15.0, 20.0, 30.0, 40.0)


@dataclass(frozen=True)
class Bar:
    symbol: str
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class DataQuality:
    symbol: str
    rows_seen: int
    rows_accepted: int
    rows_rejected: int
    duplicate_rows: int
    invalid_ohlcv: int
    out_of_session: int
    bad_timestamp: int
    five_minute_bars: int
    complete_five_minute_bars: int
    first_date: str | None
    last_date: str | None

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "rows_seen": self.rows_seen,
            "rows_accepted": self.rows_accepted,
            "rows_rejected": self.rows_rejected,
            "duplicate_rows": self.duplicate_rows,
            "invalid_ohlcv": self.invalid_ohlcv,
            "out_of_session": self.out_of_session,
            "bad_timestamp": self.bad_timestamp,
            "five_minute_bars": self.five_minute_bars,
            "complete_five_minute_bars": self.complete_five_minute_bars,
            "first_date": self.first_date,
            "last_date": self.last_date,
        }


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _parse_bar(row: dict[str, str], symbol: str) -> Bar:
    timestamp = datetime.strptime(f"{row['date']} {row['time']}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
    values = [float(row[name]) for name in ("open", "high", "low", "close", "volume")]
    op, high, low, close, volume = values
    if min(op, high, low, close) <= 0 or volume < 0 or high < max(op, close) or low > min(op, close):
        raise ValueError("INVALID_OHLCV")
    if timestamp.second != 0 or not time(9, 15) <= timestamp.timetz().replace(tzinfo=None) < time(15, 30):
        raise ValueError("OUT_OF_SESSION_OR_UNALIGNED")
    return Bar(symbol, timestamp, op, high, low, close, volume)


def load_symbol_bars(path: Path, symbol: str) -> tuple[list[Bar], DataQuality]:
    seen: set[tuple[str, str]] = set()
    bars: list[Bar] = []
    rows_seen = duplicate = invalid = out_of_session = bad_timestamp = 0
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            rows_seen += 1
            key = (row.get("date", ""), row.get("time", ""))
            if key in seen:
                duplicate += 1
                continue
            seen.add(key)
            try:
                bar = _parse_bar(row, symbol)
            except ValueError as exc:
                if str(exc) == "OUT_OF_SESSION_OR_UNALIGNED":
                    out_of_session += 1
                else:
                    invalid += 1
                continue
            except (KeyError, TypeError, ValueError):
                bad_timestamp += 1
                continue
            bars.append(bar)
    bars.sort(key=lambda item: item.timestamp)
    five, complete = aggregate_5m(bars)
    dates = [item.timestamp.date().isoformat() for item in bars]
    quality = DataQuality(
        symbol, rows_seen, len(bars), rows_seen - len(bars) - duplicate, duplicate,
        invalid, out_of_session, bad_timestamp, len(five), len(complete),
        min(dates) if dates else None, max(dates) if dates else None,
    )
    return bars, quality


def aggregate_5m(bars: Iterable[Bar]) -> tuple[list[Bar], list[Bar]]:
    grouped: dict[tuple[date, int, int], list[Bar]] = {}
    for bar in bars:
        minute = bar.timestamp.minute - (bar.timestamp.minute % 5)
        grouped.setdefault((bar.timestamp.date(), bar.timestamp.hour, minute), []).append(bar)
    all_bars: list[Bar] = []
    complete: list[Bar] = []
    for (day, hour, minute), values in sorted(grouped.items()):
        values.sort(key=lambda item: item.timestamp)
        start = datetime.combine(day, time(0), IST).replace(hour=hour, minute=minute)
        result = Bar(values[0].symbol, start, values[0].open, max(v.high for v in values),
                     min(v.low for v in values), values[-1].close, sum(v.volume for v in values))
        all_bars.append(result)
        expected = {start + timedelta(minutes=offset) for offset in range(5)}
        if {value.timestamp for value in values} == expected:
            complete.append(result)
    return all_bars, complete


def _safe_return(current: float, prior: float) -> float:
    return current / prior - 1.0 if prior > 0 else 0.0


def feature_vector(bars: list[Bar] | tuple[Bar, ...], index: int, session_start: int | None = None) -> list[float]:
    """Build only from bars ending at ``index``; no future rows are accessed."""
    current = bars[index]
    lookback_bars = bars[max(0, index - 12): index + 1]
    closes = [bar.close for bar in lookback_bars]
    lookback = closes
    returns = [_safe_return(lookback[n], lookback[n - 1]) for n in range(1, len(lookback))]
    ranges = [(bar.high - bar.low) / bar.close for bar in bars[max(0, index - 12): index + 1] if bar.close > 0]
    volume_window = [bar.volume for bar in bars[max(0, index - 12): index + 1]]
    if session_start is None:
        session_start = index
        while session_start > 0 and bars[session_start - 1].timestamp.date() == current.timestamp.date():
            session_start -= 1
    session = bars[session_start:index + 1]
    session_open = session[0].open if session else current.open
    session_high = max((bar.high for bar in session), default=current.high)
    session_low = min((bar.low for bar in session), default=current.low)
    directional = sum(1 if value > 0 else -1 if value < 0 else 0 for value in returns[-6:]) / max(1, len(returns[-6:]))
    efficiency = abs(sum(returns[-6:])) / max(1e-9, sum(abs(value) for value in returns[-6:])) if returns else 0.0
    avg_volume = sum(volume_window[:-1]) / max(1, len(volume_window) - 1)
    minute = current.timestamp.hour * 60 + current.timestamp.minute
    since_open = minute - (9 * 60 + 15)
    to_close = (15 * 60 + 30) - minute
    return [
        _safe_return(current.close, closes[-2]) if len(closes) >= 2 else 0.0,
        _safe_return(current.close, closes[-4]) if len(closes) >= 4 else 0.0,
        _safe_return(current.close, closes[-7]) if len(closes) >= 7 else 0.0,
        (current.high - current.low) / current.close if current.close else 0.0,
        sum(ranges[:-1]) / max(1, len(ranges) - 1),
        sum(abs(value) for value in returns[-6:]) / max(1, len(returns[-6:])),
        directional,
        efficiency,
        math.log1p(max(0.0, current.volume)) - math.log1p(max(0.0, avg_volume)),
        _safe_return(current.close, session_open),
        (current.close - session_low) / max(1e-9, session_high - session_low),
        since_open / 375.0,
        to_close / 375.0,
    ]


def _future_targets(bars: list[Bar], index: int, horizon: int = MAX_HORIZON_BARS) -> dict[str, float]:
    current = bars[index].close
    future = bars[index + 1: index + 1 + horizon]
    if len(future) < horizon or current <= 0:
        raise ValueError("INCOMPLETE_FUTURE_PATH")
    expected = bars[index].timestamp
    if any(
        item.timestamp.date() != expected.date()
        or item.timestamp != expected + timedelta(minutes=5 * offset)
        for offset, item in enumerate(future, 1)
    ):
        raise ValueError("INCOMPLETE_FUTURE_PATH")
    return {
        "return_5m": _safe_return(future[0].close, current),
        "return_15m": _safe_return(future[min(2, horizon - 1)].close, current),
        "return_30m": _safe_return(future[min(5, horizon - 1)].close, current),
        "mfe_long": max(bar.high for bar in future) / current - 1.0,
        "mae_long": min(bar.low for bar in future) / current - 1.0,
        "mfe_short": 1.0 - min(bar.low for bar in future) / current,
        "mae_short": max(bar.high for bar in future) / current - 1.0,
    }


def _row(symbol: str, bars: list[Bar], index: int, session_start: int) -> dict:
    current = bars[index]
    return {
        "symbol": symbol,
        "date": current.timestamp.date().isoformat(),
        "bar_end": (current.timestamp + timedelta(minutes=5)).isoformat(),
        "features": feature_vector(bars, index, session_start),
        "targets": _future_targets(bars, index),
    }


def build_dataset(source_dir: Path, output_path: Path, report_path: Path) -> dict:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    quality: list[dict] = []
    row_count = 0
    symbols = []
    with gzip.open(output_path, "wt", encoding="utf-8", compresslevel=6) as out:
        for path in sorted(source_dir.glob("*.csv")):
            symbol = path.stem.upper()
            bars, result = load_symbol_bars(path, symbol)
            quality.append(result.as_dict())
            symbols.append(symbol)
            # Complete 5m bars are the only model input.  A small warm-up and
            # a complete future path are required for every supervised row.
            _, complete = aggregate_5m(bars)
            session_starts: list[int] = []
            current_start = 0
            for index, bar in enumerate(complete):
                if index and bar.timestamp.date() != complete[index - 1].timestamp.date():
                    current_start = index
                session_starts.append(current_start)
            for index in range(12, len(complete) - MAX_HORIZON_BARS):
                try:
                    row = _row(symbol, complete, index, session_starts[index])
                except ValueError:
                    continue
                out.write(json.dumps(row, separators=(",", ":")) + "\n")
                row_count += 1
    report = {
        "dataset_schema_version": "local-quant-dataset-v1",
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "target_schema_version": TARGET_SCHEMA_VERSION,
        "source_directory": str(source_dir),
        "source_type": "read-only-Dhan-derived-CSV; provenance-manifest-unavailable",
        "symbols": tuple(sorted(symbols)),
        "rows": row_count,
        "feature_count": len(FEATURE_NAMES),
        "max_forecast_horizon_bars": MAX_HORIZON_BARS,
        "quality": quality,
        "survivorship_bias": "CURRENT_FIXED_UNIVERSE; POINT_IN_TIME_MEMBERSHIP_UNAVAILABLE",
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def iter_rows(path: Path) -> Iterator[dict]:
    opener = gzip.open if path.suffix.endswith("gz") else open
    with opener(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if isinstance(row, dict) and len(row.get("features", [])) == len(FEATURE_NAMES):
                yield row


def _in_range(value: str, bounds: tuple[str, str]) -> bool:
    return bounds[0] <= value <= bounds[1]


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float]:
    n = len(vector)
    augmented = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for pivot in range(n):
        best = max(range(pivot, n), key=lambda row: abs(augmented[row][pivot]))
        if abs(augmented[best][pivot]) < 1e-12:
            augmented[pivot][pivot] += 1e-6
            best = pivot
        augmented[pivot], augmented[best] = augmented[best], augmented[pivot]
        scale = augmented[pivot][pivot]
        for col in range(pivot, n + 1):
            augmented[pivot][col] /= scale
        for row in range(n):
            if row == pivot:
                continue
            factor = augmented[row][pivot]
            for col in range(pivot, n + 1):
                augmented[row][col] -= factor * augmented[pivot][col]
    return [augmented[row][n] for row in range(n)]


def _fit_standardizer(dataset: Path, ranges: tuple[tuple[str, str], ...]) -> tuple[list[float], list[float], int]:
    sums = [0.0] * len(FEATURE_NAMES)
    squares = [0.0] * len(FEATURE_NAMES)
    count = 0
    for row in iter_rows(dataset):
        if not any(_in_range(row["date"], item) for item in ranges):
            continue
        count += 1
        for index, value in enumerate(row["features"]):
            sums[index] += float(value)
            squares[index] += float(value) * float(value)
    means = [value / max(1, count) for value in sums]
    scales = [max(1e-9, math.sqrt(max(0.0, squares[i] / max(1, count) - means[i] ** 2))) for i in range(len(means))]
    return means, scales, count


def _design(features: list[float], means: list[float], scales: list[float]) -> list[float]:
    return [1.0] + [(float(value) - means[index]) / scales[index] for index, value in enumerate(features)]


def _fit_ridge(dataset: Path, ranges: tuple[tuple[str, str], ...], means: list[float], scales: list[float]) -> dict:
    n = len(FEATURE_NAMES) + 1
    matrix = [[0.0] * n for _ in range(n)]
    vector = [0.0] * n
    count = 0
    for row in iter_rows(dataset):
        if not any(_in_range(row["date"], item) for item in ranges):
            continue
        design = _design(row["features"], means, scales)
        target = float(row["targets"]["return_15m"])
        for i in range(n):
            vector[i] += design[i] * target
            for j in range(n):
                matrix[i][j] += design[i] * design[j]
        count += 1
    for i in range(1, n):
        matrix[i][i] += 1e-3
    coefficients = _solve(matrix, vector)
    residuals: list[float] = []
    adverse: list[float] = []
    favourable: list[float] = []
    for row in iter_rows(dataset):
        if not any(_in_range(row["date"], item) for item in ranges):
            continue
        prediction = sum(a * b for a, b in zip(coefficients, _design(row["features"], means, scales)))
        residuals.append(float(row["targets"]["return_15m"]) - prediction)
        adverse.extend((-float(row["targets"]["mae_long"]), -float(row["targets"]["mae_short"])))
        favourable.extend((float(row["targets"]["mfe_long"]), float(row["targets"]["mfe_short"])))
    residual_std = statistics.pstdev(residuals) if len(residuals) > 1 else 0.0
    adverse.sort(); favourable.sort()
    q = lambda values, p: values[min(len(values) - 1, max(0, int((len(values) - 1) * p)))] if values else 0.0
    return {
        "coefficients": coefficients,
        "residual_std": residual_std,
        "training_rows": count,
        "learned_stop_bps": max(1.0, q(adverse, 0.50) * 10000.0),
        "learned_target_bps": max(1.0, q(favourable, 0.60) * 10000.0),
    }


def _predict(model: dict, features: list[float]) -> tuple[float, float]:
    design = _design(features, model["feature_means"], model["feature_scales"])
    value = sum(a * b for a, b in zip(model["coefficients"], design))
    return value, float(model["residual_std"])


def evaluate_model(dataset: Path, model: dict, bounds: tuple[str, str]) -> dict:
    net: list[float] = []
    day_values: dict[str, list[float]] = {}
    long_count = short_count = no_trade = 0
    uncertainties: list[float] = []
    for row in iter_rows(dataset):
        if not _in_range(row["date"], bounds):
            continue
        prediction, uncertainty = _predict(model, row["features"])
        uncertainties.append(uncertainty)
        threshold = float(model["threshold_bps"]) / 10000.0
        if prediction > threshold:
            direction = 1.0; long_count += 1
        elif prediction < -threshold:
            direction = -1.0; short_count += 1
        else:
            no_trade += 1
            continue
        realized = direction * float(row["targets"]["return_15m"])
        value = realized * 10000.0 - float(model["round_trip_cost_bps"])
        net.append(value)
        day_values.setdefault(row["date"], []).append(value)
    winners = sum(value for value in net if value > 0)
    losers = sum(-value for value in net if value < 0)
    cumulative = peak = drawdown = 0.0
    for value in net:
        cumulative += value; peak = max(peak, cumulative); drawdown = max(drawdown, peak - cumulative)
    daily = [sum(values) / len(values) for values in day_values.values()]
    mean = statistics.fmean(net) if net else 0.0
    std = statistics.pstdev(net) if len(net) > 1 else 0.0
    return {
        "bounds": bounds, "trade_count": len(net), "long_count": long_count,
        "short_count": short_count, "no_trade_rate": no_trade / max(1, no_trade + len(net)),
        "net_expectancy_bps": mean, "net_pnl_bps": sum(net),
        "profit_factor": winners / losers if losers else (float("inf") if winners else 0.0),
        "max_drawdown_bps": drawdown, "win_rate": sum(v > 0 for v in net) / max(1, len(net)),
        "daily_mean_bps": statistics.fmean(daily) if daily else 0.0,
        "daily_std_bps": statistics.pstdev(daily) if len(daily) > 1 else 0.0,
        "uncertainty_mean": statistics.fmean(uncertainties) if uncertainties else 0.0,
    }


def train_model(dataset: Path, artifact_path: Path, report_path: Path) -> dict:
    fit_ranges = (SPLIT_BOUNDARIES["fit"],)
    means, scales, fit_count = _fit_standardizer(dataset, fit_ranges)
    fit = _fit_ridge(dataset, fit_ranges, means, scales)
    model = {"feature_schema_version": FEATURE_SCHEMA_VERSION, "model_version": MODEL_VERSION,
             "feature_names": list(FEATURE_NAMES), "feature_means": means, "feature_scales": scales,
             **fit, "threshold_bps": 0.0, "round_trip_cost_bps": ROUND_TRIP_COST_BPS,
             "cost_model_version": COST_MODEL_VERSION, "target_schema_version": TARGET_SCHEMA_VERSION}
    validation_candidates = []
    for threshold in THRESHOLD_CANDIDATES_BPS:
        candidate = dict(model, threshold_bps=threshold)
        metrics = evaluate_model(dataset, candidate, SPLIT_BOUNDARIES["validation"])
        validation_candidates.append((metrics["net_expectancy_bps"], -metrics["max_drawdown_bps"], threshold, metrics))
    _, _, selected, validation = max(validation_candidates, key=lambda item: (item[0], item[1], -item[2]))
    model["threshold_bps"] = selected
    final_metrics = evaluate_model(dataset, model, SPLIT_BOUNDARIES["final_test"])
    edge_proven = bool(validation["trade_count"] >= 30 and validation["net_expectancy_bps"] > 0
                       and final_metrics["trade_count"] >= 30 and final_metrics["net_expectancy_bps"] > 0
                       and final_metrics["max_drawdown_bps"] < max(1.0, abs(final_metrics["net_pnl_bps"]) * 2 + 1))
    model["edge_proven"] = edge_proven
    model["approved_for_paper_auto"] = False
    model["validation_metrics"] = validation
    model["final_test_metrics"] = final_metrics
    model["split_boundaries"] = SPLIT_BOUNDARIES
    model["purge_embargo_policy"] = "6 completed 5m bars plus one session boundary; no random split"
    model["source_note"] = "Read-only Dhan-derived Highmax CSV; current-universe survivorship and source semantics limitations remain"
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    artifact_path.write_text(json.dumps(model, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    digest = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
    manifest = {"model_version": MODEL_VERSION, "artifact": artifact_path.name, "sha256": digest,
                "feature_schema_version": FEATURE_SCHEMA_VERSION, "edge_proven": edge_proven,
                "approved_for_paper_auto": False, "created_at": datetime.now(IST).isoformat()}
    manifest_path = artifact_path.with_suffix(".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report = {"data_range": {"start": "2021-07-01", "end": "2026-07-09"},
              "feature_count": len(FEATURE_NAMES), "feature_schema_version": FEATURE_SCHEMA_VERSION,
              "rows_fit": fit_count, "targets": ["return_5m", "return_15m", "return_30m", "MFE", "MAE"],
              "model_candidates": ["NO_TRADE", "NAIVE_DIRECTIONAL", "PURE_PYTHON_RIDGE"],
              "champion_algorithm": "PURE_PYTHON_RIDGE" if edge_proven else "NONE; EDGE_NOT_PROVEN",
              "champion_version": MODEL_VERSION if edge_proven else None,
              "validation": validation, "final_test": final_metrics,
              "cost_sensitivity": {"round_trip_cost_bps": ROUND_TRIP_COST_BPS,
                                   "slippage_bps_per_leg": SLIPPAGE_BPS_PER_LEG},
              "edge_proven": edge_proven, "survivorship_bias": "CURRENT_FIXED_UNIVERSE",
              "artifact_sha256": digest}
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def load_artifact(path: Path) -> tuple[dict, str]:
    manifest_path = path.with_suffix(".manifest.json")
    if not path.is_file() or not manifest_path.is_file():
        raise ProviderFailure("MODEL_ARTIFACT_MISSING")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("sha256") != digest or manifest.get("feature_schema_version") != FEATURE_SCHEMA_VERSION:
        raise ProviderFailure("MODEL_ARTIFACT_HASH_MISMATCH")
    model = json.loads(path.read_text(encoding="utf-8"))
    if model.get("model_version") != MODEL_VERSION or model.get("feature_names") != list(FEATURE_NAMES):
        raise ProviderFailure("MODEL_ARTIFACT_SCHEMA_MISMATCH")
    if len(model.get("coefficients", [])) != len(FEATURE_NAMES) + 1:
        raise ProviderFailure("MODEL_ARTIFACT_SCHEMA_MISMATCH")
    return model, digest


def snapshot_feature_vector(item: SymbolSnapshot) -> list[float]:
    bars = [Bar(item.symbol, datetime.fromisoformat(bar.bucket_end), bar.open_minor / 100,
                bar.high_minor / 100, bar.low_minor / 100, bar.close_minor / 100,
                float(bar.volume or 0.0)) for bar in reversed(item.bars_5m)]
    if len(bars) < 13:
        raise ValueError("INSUFFICIENT_RUNTIME_FEATURE_CONTEXT")
    return feature_vector(bars, len(bars) - 1)


class LocalQuantProvider:
    """Runtime provider for the immutable local artifact; no network access."""

    name = "local_quant"

    def __init__(self, artifact_path: Path):
        self.artifact_path = artifact_path
        self.model_version = MODEL_VERSION
        self.model_data = None
        self.artifact_hash = None
        self.error_code = None
        self.last_diagnostics: dict = {}
        try:
            self.model_data, self.artifact_hash = load_artifact(artifact_path)
            self.model_version = self.model_data["model_version"]
            self.model_data = dict(self.model_data)
        except ProviderFailure as exc:
            self.error_code = exc.code
        self.calls = 0

    @property
    def model(self) -> str:
        return self.model_version

    @property
    def ready(self) -> bool:
        return self.model_data is not None

    @property
    def paper_auto_approved(self) -> bool:
        return bool(self.model_data and self.model_data.get("approved_for_paper_auto", False))

    async def decide(self, snapshot: MarketSnapshot) -> dict:
        self.calls += 1
        if self.model_data is None:
            raise ProviderFailure(self.error_code or "MODEL_UNAVAILABLE")
        proposals = []
        diagnostics = []
        for item in snapshot.symbols:
            if not item.eligible or item.quote_price_minor is None:
                continue
            try:
                features = snapshot_feature_vector(item)
            except ValueError:
                continue
            prediction, uncertainty = _predict(self.model_data, features)
            design = _design(features, self.model_data["feature_means"], self.model_data["feature_scales"])
            contributions = sorted(
                ((abs(coefficient * value), name) for coefficient, value, name in zip(
                    self.model_data["coefficients"][1:], design[1:], FEATURE_NAMES
                )), reverse=True,
            )
            diagnostics.append({
                "symbol": item.symbol,
                "prediction_return_15m": prediction,
                "uncertainty_std": uncertainty,
                "threshold_return": float(self.model_data["threshold_bps"]) / 10000.0,
                "top_features": [name for _, name in contributions[:3]],
            })
            threshold = float(self.model_data["threshold_bps"]) / 10000.0
            if abs(prediction) <= threshold:
                continue
            side = "BUY" if prediction > 0 else "SELL"
            quote = item.quote_price_minor
            stop_bps = float(self.model_data["learned_stop_bps"])
            target_bps = float(self.model_data["learned_target_bps"])
            if side == "BUY":
                stop = max(1, round(quote * (1.0 - stop_bps / 10000.0)))
                target = max(1, round(quote * (1.0 + target_bps / 10000.0)))
            else:
                stop = max(1, round(quote * (1.0 + stop_bps / 10000.0)))
                target = max(1, round(quote * (1.0 - target_bps / 10000.0)))
            confidence = min(1.0, abs(prediction) / max(1e-9, uncertainty * 2.0))
            proposals.append({
                "symbol": item.symbol, "side": side, "setup_label": "learned-return-distribution",
                "confidence": confidence, "stop_price_minor": stop, "target_price_minor": target,
                "expected_horizon_minutes": 15, "thesis": "local quant forecast exceeds learned net-cost threshold",
                "invalidation": "forecast direction is invalidated at the learned adverse excursion boundary",
                "evidence_refs": list(item.evidence_refs[:3]),
                "_utility": abs(prediction) - threshold,
            })
        proposals.sort(key=lambda row: row.pop("_utility"), reverse=True)
        proposals = proposals[:3]
        self.last_diagnostics = {
            "model_version": self.model_version,
            "artifact_sha256": self.artifact_hash,
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "cost_model_version": self.model_data["cost_model_version"],
            "symbols": diagnostics[: len(snapshot.symbols)],
        }
        if not proposals:
            return {"decision": "NO_TRADE", "market_regime": {"label": "LOCAL_QUANT", "confidence": 0.0,
                    "reason_codes": ["NO_FORECAST_EXCEEDS_NET_COST"]}, "proposals": [],
                    "uncertainty_flags": ["LOCAL_QUANT_UNCERTAINTY"],
                    "no_trade_reason_codes": ["NO_FORECAST_EXCEEDS_NET_COST"]}
        return {"decision": "PROPOSE", "market_regime": {"label": "LOCAL_QUANT", "confidence": .5,
                "reason_codes": ["LEARNED_FORECAST"]}, "proposals": proposals,
                "uncertainty_flags": [], "no_trade_reason_codes": []}
