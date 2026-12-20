import asyncio
import hashlib
import json
from datetime import date, datetime, timedelta, timezone

from nse_v2.intelligence import BarEvidence, MarketSnapshot, ProviderFailure, SymbolSnapshot
from nse_v2.local_quant import (
    COST_MODEL_VERSION,
    FEATURE_NAMES,
    FEATURE_SCHEMA_VERSION,
    LocalQuantProvider,
    MODEL_VERSION,
    TARGET_SCHEMA_VERSION,
    _future_targets,
    Bar,
)


def make_snapshot():
    newest = datetime(2026, 1, 5, 10, 30, tzinfo=timezone.utc)
    bars = []
    for index in range(13):
        start = newest - timedelta(minutes=index * 5 + 5)
        end = start + timedelta(minutes=5)
        bars.append(BarEvidence("5m", start.isoformat(), end.isoformat(),
                                10000, 10020, 9990, 10010, 100.0,
                                f"ABC:5m:{start.isoformat()}"))
    item = SymbolSnapshot(
        "ABC", "NSE:EQUITY:ABC", 10010, newest.isoformat(), newest.isoformat(),
        0.0, True, (), {}, tuple(bars), (), tuple(bar.evidence_ref for bar in bars),
    )
    return MarketSnapshot(
        "cycle-test", "2026-01-05", newest.isoformat(), newest.isoformat(), "OPEN", "HEALTHY",
        "universe", ("ABC",), (item,), {}, "hash",
    )


def write_artifact(path):
    model = {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "target_schema_version": TARGET_SCHEMA_VERSION,
        "model_version": MODEL_VERSION,
        "feature_names": list(FEATURE_NAMES),
        "feature_means": [0.0] * len(FEATURE_NAMES),
        "feature_scales": [1.0] * len(FEATURE_NAMES),
        "coefficients": [0.01] + [0.0] * len(FEATURE_NAMES),
        "residual_std": 0.001,
        "learned_stop_bps": 50.0,
        "learned_target_bps": 80.0,
        "threshold_bps": 0.0,
        "round_trip_cost_bps": 20.0,
        "cost_model_version": COST_MODEL_VERSION,
        "approved_for_paper_auto": False,
    }
    path.write_text(json.dumps(model, sort_keys=True) + "\n")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    path.with_suffix(".manifest.json").write_text(json.dumps({
        "model_version": MODEL_VERSION,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "sha256": digest,
    }) + "\n")


def test_missing_model_fails_closed_without_network(tmp_path):
    provider = LocalQuantProvider(tmp_path / "missing.json")
    assert provider.ready is False
    assert provider.error_code == "MODEL_ARTIFACT_MISSING"
    try:
        asyncio.run(provider.decide(make_snapshot()))
    except ProviderFailure as exc:
        assert exc.code == "MODEL_ARTIFACT_MISSING"
    else:
        raise AssertionError("missing local model unexpectedly produced a decision")


def test_local_provider_returns_structured_intent_and_never_approves_paper_auto(tmp_path):
    artifact = tmp_path / "model.json"
    write_artifact(artifact)
    provider = LocalQuantProvider(artifact)
    result = asyncio.run(provider.decide(make_snapshot()))
    assert provider.ready is True
    assert provider.paper_auto_approved is False
    assert result["decision"] == "PROPOSE"
    assert result["proposals"][0]["side"] == "BUY"
    assert "quantity" not in result["proposals"][0]
    assert provider.last_diagnostics["artifact_sha256"]


def test_future_path_cannot_cross_session_boundary():
    start = datetime(2026, 1, 5, 15, 25, tzinfo=timezone.utc)
    bars = [Bar("ABC", start, 100, 101, 99, 100, 1)]
    bars.extend(Bar("ABC", start + timedelta(days=1), 100, 101, 99, 100, 1) for _ in range(6))
    try:
        _future_targets(bars, 0)
    except ValueError as exc:
        assert str(exc) == "INCOMPLETE_FUTURE_PATH"
    else:
        raise AssertionError("cross-session labels were accepted")
