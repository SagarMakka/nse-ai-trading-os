from __future__ import annotations


def test_offline_performance_harness_uses_isolated_fixture(tmp_path):
    from scripts import status_summary
    from scripts.benchmark_canonical_runtime import run

    before = status_summary.DATA
    report = run(fixture_root=tmp_path / "fixture", iterations=3)

    assert report["fixture"]["network"] == "not imported or called"
    assert report["fixture"]["api_server"] == "not started"
    assert report["growth_indicators"]["sqlite_bytes"] > 0
    assert set(report["metrics"]) >= {
        "canonical_status_integrity", "read_only_reconciliation",
        "cached_api_get_handler_service", "json_projection",
        "exit_pending_and_close_pnl_transaction",
    }
    assert status_summary.DATA == before


def test_exit_cycle_uses_complete_canonical_close_evidence(monkeypatch, tmp_path):
    from app.canonical_execution_store import CanonicalExecutionStore
    from scripts import benchmark_canonical_runtime

    captured: dict[str, object] = {}
    original_commit_exit = CanonicalExecutionStore.commit_exit

    def capture_commit_exit(self, exit_intent_id, *, expected_generation, result, idempotency_key, fault=None):
        captured["root"] = str(self.path.parent)
        captured["result"] = dict(result)
        return original_commit_exit(
            self,
            exit_intent_id,
            expected_generation=expected_generation,
            result=result,
            idempotency_key=idempotency_key,
            fault=fault,
        )

    def isolated_mkdtemp(*, prefix: str, dir=None):
        root = tmp_path / prefix.rstrip("-")
        root.mkdir()
        return str(root)

    monkeypatch.setattr(benchmark_canonical_runtime.tempfile, "mkdtemp", isolated_mkdtemp)
    monkeypatch.setattr(CanonicalExecutionStore, "commit_exit", capture_commit_exit)

    benchmark_canonical_runtime._exit_cycle()

    result = captured["result"]
    assert captured["root"].startswith(str(tmp_path))
    assert result["exit_price"] == 101.0
    assert result["exit_fill_price"] == 101.0
    assert result["gross_pnl"] == 1.0
    assert result["paper_charges"] == 0.0
    assert result["net_pnl"] == 1.0
    assert result["exit_quote"]["price"] == 101.0
    assert result["exit_quote"]["evidence_id"] == "QUOTE:PERF:CLOSE"
