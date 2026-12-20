from __future__ import annotations

# TEST-002: each collected case in this module explicitly receives only these
# validated child-command profiles; all other subprocess forms remain denied.
import pytest as _pytest_containment

pytestmark = _pytest_containment.mark.allow_subprocess('python')

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import storage
from app.paperclip_entry_gate_store import write_gate_check


def test_pytest_state_root_is_external_and_mandatory() -> None:
    root = storage.get_state_root()

    assert os.environ[storage.TEST_MODE_ENV].lower() == "true"
    assert root == Path(os.environ[storage.STATE_ROOT_ENV]).resolve()
    assert storage.ROOT.resolve() not in (root, *root.parents)


def test_missing_test_state_root_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(storage.STATE_ROOT_ENV)

    with pytest.raises(storage.StateRootSafetyError, match=storage.STATE_ROOT_ENV):
        storage.get_state_root()
    with pytest.raises(storage.StateRootSafetyError, match=storage.STATE_ROOT_ENV):
        storage.write_json("missing-root-must-not-write.json", {"blocked": True})


@pytest.mark.parametrize(
    "unsafe_root",
    [
        Path("/"),
        Path("/tmp"),
        storage.ROOT.parent,
        storage.ROOT,
        storage.PRODUCTION_DATA_ROOT,
        storage.PRODUCTION_DATA_ROOT / "simulation",
    ],
)
def test_isolated_root_rejects_every_repository_path(unsafe_root: Path) -> None:
    with pytest.raises(storage.StateRootSafetyError, match="dedicated directory|outside repository"):
        storage.validate_isolated_state_root(unsafe_root, purpose="test")


def test_isolated_root_rejects_existing_unmarked_nonempty_directory(tmp_path: Path) -> None:
    candidate = tmp_path / "unrelated"
    candidate.mkdir()
    (candidate / "unrelated.txt").write_text("do not overwrite", encoding="utf-8")

    with pytest.raises(storage.StateRootSafetyError, match="not marked as isolated"):
        storage.validate_isolated_state_root(candidate, purpose="test")


def test_previously_marked_isolated_root_can_be_reused(tmp_path: Path) -> None:
    candidate = tmp_path / "reusable"
    with storage.state_root_context(candidate, purpose="test"):
        storage.write_json("fixture.json", {"ok": True})

    assert storage.validate_isolated_state_root(candidate, purpose="test") == candidate.resolve()


def test_storage_write_primitive_refuses_production_data() -> None:
    target = storage.PRODUCTION_DATA_ROOT / "pytest-write-must-never-exist.json"

    with pytest.raises(storage.StateRootSafetyError, match="production data root"):
        storage._atomic_write_unlocked(target, {"blocked": True})


def test_python_audit_guard_refuses_direct_production_write() -> None:
    target = storage.PRODUCTION_DATA_ROOT / "pytest-direct-write-must-never-exist.json"

    with pytest.raises(storage.StateRootSafetyError, match="pytest refused"):
        target.write_text("blocked", encoding="utf-8")


@pytest.mark.parametrize("runtime_dir", ["logs", "reports"])
def test_python_audit_guard_refuses_other_runtime_artifact_writes(runtime_dir: str) -> None:
    target = storage.ROOT / runtime_dir / "pytest-write-must-never-exist.txt"

    with pytest.raises(storage.StateRootSafetyError, match="production-state"):
        target.write_text("blocked", encoding="utf-8")


def test_python_audit_guard_refuses_production_env_read() -> None:
    with pytest.raises(storage.StateRootSafetyError, match=r"production \.env"):
        (storage.ROOT / ".env").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "unsafe_name",
    ["../escape.json", "/tmp/escape.json", "nested/../../escape.json"],
)
def test_storage_rejects_absolute_and_traversal_state_names(unsafe_name: str) -> None:
    with pytest.raises(storage.StateRootSafetyError, match="traversal-free"):
        storage.write_json(unsafe_name, {"blocked": True})


def test_child_python_guard_refuses_hardcoded_production_write() -> None:
    target = storage.PRODUCTION_DATA_ROOT / "pytest-child-write-must-never-exist.json"
    code = (
        "from pathlib import Path; "
        f"Path({str(target)!r}).write_text('blocked', encoding='utf-8')"
    )

    result = subprocess.run(
        ["env", "PYTHONPATH=.", sys.executable, "-c", code],
        cwd=storage.ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert not target.exists()
    assert "pytest refused" in result.stderr


def test_child_python_inherits_current_context_root(tmp_path: Path) -> None:
    state_root = tmp_path / "child-context-state"
    code = "from app.storage import get_state_root; print(get_state_root())"

    with storage.state_root_context(state_root, purpose="test"):
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=storage.ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    assert result.returncode == 0
    assert result.stdout.strip() == str(state_root.resolve())


def test_state_root_context_supports_nested_same_root(tmp_path: Path) -> None:
    simulation_root = tmp_path / "simulation-state"
    original = storage.get_state_root()

    with storage.state_root_context(simulation_root, purpose="simulation") as outer:
        assert storage.get_state_root() == outer
        with storage.state_root_context(simulation_root, purpose="simulation") as inner:
            assert inner == outer
            storage.write_json("simulation.json", {"simulation": True})
        assert storage.get_state_root() == outer

    assert storage.get_state_root() == original
    assert (simulation_root / "simulation.json").exists()


def test_paperclip_default_store_uses_isolated_state_root(
    production_data_hash,
) -> None:
    before = production_data_hash()

    path = write_gate_check({"status": "TEST_ONLY"})

    assert storage.get_state_root() in path.parents
    assert storage.PRODUCTION_DATA_ROOT not in (path, *path.parents)
    assert production_data_hash() == before


def test_storage_query_cannot_change_production_data(production_data_hash) -> None:
    before = production_data_hash()

    result = storage.read_json("positions.json", [])

    assert isinstance(result, list)
    assert production_data_hash() == before


def test_read_only_query_creates_no_state_files(tmp_path: Path) -> None:
    query_root = tmp_path / "query-state"
    with storage.state_root_context(query_root, purpose="query test"):
        before = sorted(path.relative_to(query_root) for path in query_root.rglob("*"))
        with storage.read_only_state_context():
            assert storage.read_json("missing-query.json", {"missing": True}) == {
                "missing": True
            }
        after = sorted(path.relative_to(query_root) for path in query_root.rglob("*"))

    assert after == before


def test_read_only_context_refuses_storage_writes(tmp_path: Path) -> None:
    with storage.state_root_context(tmp_path / "read-only-state", purpose="query test"):
        with storage.read_only_state_context():
            with pytest.raises(storage.StateRootSafetyError, match="read-only"):
                storage.write_json("must-not-write.json", {"blocked": True})


def test_paperclip_explicit_project_root_remains_compatible(tmp_path: Path) -> None:
    path = write_gate_check({"status": "TEST_ONLY"}, project_root=tmp_path)

    assert path == tmp_path / "data" / "paperclip_entry_gate" / "latest_entry_gate_check.json"


def test_paperclip_dashboard_reads_current_context_root(tmp_path: Path, monkeypatch) -> None:
    from app import paperclip_dashboard

    monkeypatch.setattr(paperclip_dashboard, "DATA_DIR", None)
    first = tmp_path / "dashboard-first"
    second = tmp_path / "dashboard-second"
    with storage.state_root_context(first, purpose="dashboard test"):
        storage.write_json("dashboard-probe.json", {"root": "first"})
        assert paperclip_dashboard._read_json("dashboard-probe.json", {}) == {
            "root": "first"
        }
    with storage.state_root_context(second, purpose="dashboard test"):
        storage.write_json("dashboard-probe.json", {"root": "second"})
        assert paperclip_dashboard._read_json("dashboard-probe.json", {}) == {
            "root": "second"
        }


def _diagnostic_cfg() -> SimpleNamespace:
    return SimpleNamespace(
        dhan_access_token="",
        dhan_client_id="",
        data_warmup_core_symbols=["RELIANCE"],
        data_warmup_max_symbols_startup=1,
        symbols=["RELIANCE"],
        candle_interval="5minute",
    )


def _ready_diagnostic_cfg() -> SimpleNamespace:
    return SimpleNamespace(
        dhan_access_token="fake.access.token",
        dhan_client_id="fake-client",
        data_warmup_core_symbols=["RELIANCE"],
        data_warmup_max_symbols_startup=1,
        symbols=["RELIANCE"],
        candle_interval="5minute",
    )


def test_dhan_ltp_dry_run_uses_read_only_state_and_never_calls_provider(monkeypatch) -> None:
    import scripts.dhan_ltp_once as cli

    monkeypatch.setattr(sys, "argv", ["dhan_ltp_once.py"])
    monkeypatch.setattr(cli, "load_config", _ready_diagnostic_cfg)
    monkeypatch.setattr(cli, "data_status", lambda cfg, *, persist_snapshot=True, mutate_provider_state=True: {})
    monkeypatch.setattr(
        cli,
        "dhan_ltp_forced_refresh_diagnostic",
        lambda *args, **kwargs: {
            "dry_run": kwargs["dry_run"],
            "state_read_only": storage.state_is_read_only(),
        },
    )

    assert cli.main() == 0


def test_dhan_ltp_dry_run_real_status_path_performs_zero_writes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import app.dhan_market_data as dhan
    import scripts.dhan_ltp_once as cli

    state_root = tmp_path / "dhan-dry-run-state"
    with storage.state_root_context(state_root, purpose="dhan dry-run regression"):
        storage.write_json(
            "dhan_market_snapshot.json",
            {
                "symbols_requested": ["RELIANCE"],
                "provider_status": "NO_DATA",
                "reason": "NO_USABLE_DATA",
            },
        )
        before = (state_root / "dhan_market_snapshot.json").read_text(encoding="utf-8")

        monkeypatch.setattr(sys, "argv", ["dhan_ltp_once.py", "--dry-run"])
        monkeypatch.setattr(cli, "load_config", _diagnostic_cfg)
        monkeypatch.setattr(
            cli,
            "dhan_ltp_forced_refresh_diagnostic",
            lambda *args, **kwargs: {
                "dry_run": kwargs["dry_run"],
                "state_read_only": storage.state_is_read_only(),
            },
        )
        monkeypatch.setattr(
            dhan,
            "calendar_status",
            lambda _segment="NSE_EQ": {
                "calendar_status": "MARKET_OPEN",
                "market_session_status": "MARKET_OPEN",
                "market_open": True,
            },
        )

        assert cli.main() == 0
        after = (state_root / "dhan_market_snapshot.json").read_text(encoding="utf-8")

    assert after == before


def test_dhan_ltp_dry_run_does_not_use_snapshot_writing_data_status(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import app.dhan_market_data as dhan
    import scripts.dhan_ltp_once as cli

    state_root = tmp_path / "dhan-dry-run-no-snapshot"
    with storage.state_root_context(state_root, purpose="dhan dry-run no snapshot"):
        monkeypatch.setattr(sys, "argv", ["dhan_ltp_once.py", "--dry-run"])
        monkeypatch.setattr(cli, "load_config", _diagnostic_cfg)
        monkeypatch.setattr(
            cli,
            "dhan_ltp_forced_refresh_diagnostic",
            lambda *args, **kwargs: {
                "dry_run": kwargs["dry_run"],
                "state_read_only": storage.state_is_read_only(),
            },
        )
        monkeypatch.setattr(
            dhan,
            "calendar_status",
            lambda _segment="NSE_EQ": {
                "calendar_status": "MARKET_OPEN",
                "market_session_status": "MARKET_OPEN",
                "market_open": True,
            },
        )

        assert cli.main() == 0

    assert not (state_root / "dhan_market_snapshot.json").exists()


def test_dhan_ltp_dry_run_does_not_clear_stale_auth_cooldown(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import app.dhan_market_data as dhan
    import scripts.dhan_ltp_once as cli

    state_root = tmp_path / "dhan-dry-run-auth-cooldown"
    with storage.state_root_context(state_root, purpose="dhan dry-run auth cooldown"):
        storage.write_json(
            "dhan_market_snapshot.json",
            {
                "symbols_requested": ["RELIANCE"],
                "provider_status": "DHAN_TOKEN_UNAUTHORIZED",
                "reason": "AUTH_FAILED",
            },
        )
        storage.write_json(
            "dhan_provider_state.json",
            {
                "cooldown_until": "2999-01-01T00:00:00+00:00",
                "provider_status": "DHAN_TOKEN_UNAUTHORIZED",
                "provider_block_reason": "DHAN_TOKEN_UNAUTHORIZED",
                "provider_error_summary": "AUTH_FAILED",
                "last_auth_failure_reason": "DHAN_TOKEN_UNAUTHORIZED",
                "last_auth_failure_token_fingerprint_hash": dhan.token_fingerprint_hash("old.token.value"),
            },
        )
        before = (state_root / "dhan_provider_state.json").read_text(encoding="utf-8")

        cfg = SimpleNamespace(
            dhan_access_token="fresh.token.value",
            dhan_client_id="client-id",
            data_warmup_core_symbols=["RELIANCE"],
            data_warmup_max_symbols_startup=1,
            symbols=["RELIANCE"],
            candle_interval="5minute",
        )

        monkeypatch.setattr(sys, "argv", ["dhan_ltp_once.py", "--dry-run"])
        monkeypatch.setattr(cli, "load_config", lambda: cfg)
        monkeypatch.setattr(
            cli,
            "dhan_ltp_forced_refresh_diagnostic",
            lambda *args, **kwargs: {
                "dry_run": kwargs["dry_run"],
                "state_read_only": storage.state_is_read_only(),
            },
        )

        assert cli.main() == 0
        after = (state_root / "dhan_provider_state.json").read_text(encoding="utf-8")

    assert after == before


def test_dhan_ltp_dry_run_calls_data_status_in_read_only_mode(monkeypatch) -> None:
    import scripts.dhan_ltp_once as cli

    calls: list[tuple[bool, bool]] = []

    def fake_data_status(_cfg, *, persist_snapshot=True, mutate_provider_state=True):
        calls.append((persist_snapshot, mutate_provider_state))
        return {"provider_status": "NO_DATA", "reason": "NO_USABLE_DATA"}

    readiness_calls: list[bool] = []

    monkeypatch.setattr(sys, "argv", ["dhan_ltp_once.py", "--dry-run"])
    monkeypatch.setattr(cli, "load_config", _ready_diagnostic_cfg)
    monkeypatch.setattr(cli, "data_status", fake_data_status)
    monkeypatch.setattr(
        cli,
        "provider_readiness_state",
        lambda _cfg, *, mutate_provider_state=True: (
            readiness_calls.append(mutate_provider_state) or {"provider_readiness_state": "PROVIDER_NOT_READY"}
        ),
    )
    monkeypatch.setattr(
        cli,
        "dhan_ltp_forced_refresh_diagnostic",
        lambda *args, **kwargs: {
            "dry_run": kwargs["dry_run"],
            "state_read_only": storage.state_is_read_only(),
        },
    )

    assert cli.main() == 0
    assert calls == [(False, False)]
    assert readiness_calls == [False]


def test_dhan_data_dry_run_uses_read_only_state_and_never_calls_provider(monkeypatch) -> None:
    import scripts.dhan_data_once as cli

    observed = {}

    class FakeProvider:
        def __init__(self, cfg):
            pass

        def warmup_market_data(self, *args, **kwargs):
            observed.update(kwargs)
            observed["state_read_only"] = storage.state_is_read_only()
            return {"status": "DRY_RUN"}

    monkeypatch.setattr(sys, "argv", ["dhan_data_once.py"])
    monkeypatch.setattr(cli, "load_config", _ready_diagnostic_cfg)
    status_calls = []

    def fake_status(_cfg, *, persist_snapshot=True, mutate_provider_state=True):
        status_calls.append((persist_snapshot, mutate_provider_state))
        return {}

    monkeypatch.setattr(cli, "data_status", fake_status)
    monkeypatch.setattr(cli, "DataProvider", FakeProvider)

    assert cli.main() == 0
    assert observed["dry_run"] is True
    assert observed["state_read_only"] is True
    assert status_calls == [(False, False)]


def test_dhan_ltp_execute_returns_semantic_failure_for_empty_provider_data(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.dhan_ltp_once as cli

    monkeypatch.setattr(sys, "argv", ["dhan_ltp_once.py", "--execute", "--force"])
    monkeypatch.setattr(cli, "load_config", _ready_diagnostic_cfg)
    monkeypatch.setattr(
        cli,
        "data_status",
        lambda _cfg, **_kwargs: {
            "provider_status": "NO_DATA",
            "provider_block_reason": "DHAN_RETURNED_EMPTY_DATA",
        },
    )
    monkeypatch.setattr(
        cli,
        "provider_readiness_state",
        lambda _cfg, **_kwargs: {
            "provider_readiness_state": "PROVIDER_NOT_READY",
            "provider_error_summary": "DHAN_RETURNED_EMPTY_DATA",
        },
    )
    monkeypatch.setattr(
        cli,
        "dhan_ltp_forced_refresh_diagnostic",
        lambda *args, **kwargs: {
            "http_status_code": 200,
            "returned_symbol_security_count": 0,
            "parser_result_count": 0,
            "provider_error_message": "No LTP prices returned from Dhan",
        },
    )

    assert cli.main() == 2
    out = capsys.readouterr().out
    assert '"diagnostic_status": "BLOCKED_PROVIDER_DATA"' in out


def test_dhan_ltp_execute_returns_zero_only_for_nonempty_normalized_live_probe(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.dhan_ltp_once as cli

    monkeypatch.setattr(sys, "argv", ["dhan_ltp_once.py", "--execute", "--force"])
    monkeypatch.setattr(cli, "load_config", _ready_diagnostic_cfg)
    monkeypatch.setattr(cli, "data_status", lambda _cfg, **_kwargs: {"provider_status": "NO_DATA"})
    monkeypatch.setattr(
        cli,
        "provider_readiness_state",
        lambda _cfg, **_kwargs: {"provider_readiness_state": "PROVIDER_NOT_READY"},
    )
    diagnostic_calls = []

    def fake_diagnostic(*args, **kwargs):
        diagnostic_calls.append(kwargs)
        return {
            "http_status_code": 200,
            "returned_symbol_security_count": 1,
            "parser_result_count": 1,
            "event_ready_symbol_count": 1,
            "event_evidence_status": "DHAN_EVENT_TIME_READY",
            "provider_error_message": None,
        }

    monkeypatch.setattr(cli, "dhan_ltp_forced_refresh_diagnostic", fake_diagnostic)

    assert cli.main() == 0
    out = capsys.readouterr().out
    assert '"diagnostic_status": "CORE_LTP_READY"' in out
    assert '"diagnostic_scope": "CORE_SAMPLE"' in out
    assert '"final30_ltp_ready": false' in out
    assert '"live_probe_success": true' in out
    assert diagnostic_calls == [{"force": True, "dry_run": False, "persist_cache": True}]


def test_dhan_ltp_execute_fresh_probe_overrides_historical_empty_cache_reason(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.dhan_ltp_once as cli

    monkeypatch.setattr(sys, "argv", ["dhan_ltp_once.py", "--execute", "--force"])
    monkeypatch.setattr(cli, "load_config", _ready_diagnostic_cfg)
    monkeypatch.setattr(
        cli,
        "data_status",
        lambda _cfg, **_kwargs: {
            "provider_status": "NO_DATA",
            "provider_block_reason": "DHAN_RETURNED_EMPTY_DATA",
        },
    )
    monkeypatch.setattr(
        cli,
        "provider_readiness_state",
        lambda _cfg, **_kwargs: {
            "provider_readiness_state": "PROVIDER_NOT_READY",
            "provider_error_summary": "DHAN_RETURNED_EMPTY_DATA",
        },
    )
    monkeypatch.setattr(
        cli,
        "dhan_ltp_forced_refresh_diagnostic",
        lambda *args, **kwargs: {
            "http_status_code": 200,
            "returned_symbol_security_count": 1,
            "parser_result_count": 1,
            "event_ready_symbol_count": 1,
            "event_evidence_status": "DHAN_EVENT_TIME_READY",
            "provider_error_message": None,
            "cache_persisted": True,
        },
    )

    assert cli.main() == 0
    out = capsys.readouterr().out
    assert '"diagnostic_status": "CORE_LTP_READY"' in out
    assert '"diagnostic_scope": "CORE_SAMPLE"' in out
    assert '"final30_ltp_ready": false' in out
    assert '"live_probe_success": true' in out


@pytest.mark.parametrize(
    ("provider_error", "provider_status", "expected"),
    [
        ("DHAN_HTTP_401", "DHAN_TOKEN_UNAUTHORIZED", "BLOCKED_AUTH"),
        ("DHAN_RATE_LIMITED_805", "RATE_LIMITED", "BLOCKED_RATE_LIMIT_OR_COOLDOWN"),
        ("PROVIDER_COOLDOWN_ACTIVE", "OK", "BLOCKED_RATE_LIMIT_OR_COOLDOWN"),
        ("DHAN_RETURNED_EMPTY_DATA", "ENTITLEMENT_EMPTY", "BLOCKED_ENTITLEMENT_OR_EMPTY_DATA"),
        ("No LTP prices returned from Dhan", "NO_DATA", "BLOCKED_PROVIDER_DATA"),
        ("CACHE_STALE_PREVIOUS_CORE_DATA_READY", "STALE_CACHE", "BLOCKED_STALE_CACHE"),
    ],
)
def test_dhan_ltp_execute_classifies_semantic_provider_failures(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    provider_error: str,
    provider_status: str,
    expected: str,
) -> None:
    import json
    import scripts.dhan_ltp_once as cli

    monkeypatch.setattr(sys, "argv", ["dhan_ltp_once.py", "--execute", "--force"])
    monkeypatch.setattr(cli, "load_config", _ready_diagnostic_cfg)
    monkeypatch.setattr(
        cli,
        "data_status",
        lambda _cfg, **_kwargs: {"provider_status": provider_status, "provider_block_reason": provider_error},
    )
    monkeypatch.setattr(
        cli,
        "provider_readiness_state",
        lambda _cfg, **_kwargs: {"provider_readiness_state": "PROVIDER_NOT_READY"},
    )
    monkeypatch.setattr(
        cli,
        "dhan_ltp_forced_refresh_diagnostic",
        lambda *args, **kwargs: {
            "http_status_code": 401 if "401" in provider_error else 200,
            "returned_symbol_security_count": 0,
            "parser_result_count": 0,
            "provider_error_message": provider_error,
        },
    )

    assert cli.main() == 2
    assert json.loads(capsys.readouterr().out)["diagnostic_status"] == expected


def test_dhan_data_execute_returns_semantic_failure_until_core_data_ready(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import scripts.dhan_data_once as cli

    class EmptyProvider:
        def __init__(self, _cfg):
            pass

        def warmup_market_data(self, *args, **kwargs):
            return {
                "status": "NO_DATA",
                "reason": "NO_USABLE_DATA",
                "usable_for_strategy": False,
                "ltp_count": 0,
                "candle_count": 0,
            }

    monkeypatch.setattr(sys, "argv", ["dhan_data_once.py", "--execute", "--force"])
    monkeypatch.setattr(cli, "load_config", _diagnostic_cfg)
    monkeypatch.setattr(cli, "data_status", lambda _cfg, **_kwargs: {"cooldown_active": False})
    monkeypatch.setattr(cli, "DataProvider", EmptyProvider)

    assert cli.main() == 2
    assert '"status": "NO_DATA"' in capsys.readouterr().out


def test_dhan_data_execute_returns_zero_for_exact_core_data_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import scripts.dhan_data_once as cli

    class ReadyProvider:
        def __init__(self, _cfg):
            pass

        def warmup_market_data(self, *args, **kwargs):
            return {
                "status": "CORE_DATA_READY",
                "reason": "CORE_DATA_READY",
                "usable_for_strategy": True,
                "ltp_count": 1,
                "candle_count": 1,
            }

    monkeypatch.setattr(sys, "argv", ["dhan_data_once.py", "--execute", "--force"])
    monkeypatch.setattr(cli, "load_config", _diagnostic_cfg)
    monkeypatch.setattr(cli, "data_status", lambda _cfg, **_kwargs: {"cooldown_active": False})
    monkeypatch.setattr(cli, "DataProvider", ReadyProvider)

    assert cli.main() == 0


def test_dhan_ltp_diagnostic_has_no_credential_fragment_output_option() -> None:
    import inspect
    import scripts.dhan_ltp_once as cli

    source = inspect.getsource(cli)

    assert "--show-last4" not in source
    assert "token_last4" not in source
    assert "client_id_last4" not in source


def test_dhan_candle_dry_run_uses_read_only_state_and_never_calls_provider(monkeypatch) -> None:
    import scripts.dhan_candles_once as cli

    observed = {}

    def fake_candles(*args, **kwargs):
        observed.update(kwargs)
        observed["state_read_only"] = storage.state_is_read_only()
        return {}

    monkeypatch.setattr(sys, "argv", ["dhan_candles_once.py"])
    monkeypatch.setattr(cli, "load_config", _diagnostic_cfg)
    monkeypatch.setattr(cli, "data_status", lambda cfg: {})
    monkeypatch.setattr(cli, "get_dhan_intraday_candles", fake_candles)

    assert cli.main() == 0
    assert observed["dry_run"] is True
    assert observed["state_read_only"] is True


def test_fixture_cli_requires_external_root_outside_pytest(monkeypatch) -> None:
    from app.fixture_state import fixture_cli_state_context

    monkeypatch.delenv(storage.TEST_MODE_ENV)

    with pytest.raises(SystemExit) as exc:
        with fixture_cli_state_context(
            ["--fixture"],
            purpose="fixture release gate test",
        ):
            raise AssertionError("fixture body must not run")

    assert exc.value.code == 2


def test_repository_guard_stays_active_if_test_mode_env_is_removed(
    monkeypatch,
) -> None:
    repository = Path(__file__).resolve().parents[1]
    protected = (
        repository / "data" / ".pytest-guard-probe",
        repository / "logs" / ".pytest-guard-probe",
        repository / "reports" / ".pytest-guard-probe",
    )
    monkeypatch.delenv(storage.TEST_MODE_ENV)

    for path in protected:
        with pytest.raises(storage.StateRootSafetyError):
            path.write_text("must not be written", encoding="utf-8")
        assert not path.exists()

    with pytest.raises(storage.StateRootSafetyError):
        (repository / ".env").read_text(encoding="utf-8")


def test_auto_healer_intelligence_reports_use_isolated_state_root() -> None:
    from app.auto_healer_intelligence.constants import REPORTS_ROOT

    assert REPORTS_ROOT == (
        storage.get_state_root() / "reports" / "auto_healer_intelligence"
    )


def test_inherently_synthetic_cli_accepts_explicit_root_without_fixture_flag(
    monkeypatch,
    tmp_path: Path,
) -> None:
    from app.fixture_state import fixture_cli_state_context

    monkeypatch.delenv(storage.TEST_MODE_ENV)
    root = tmp_path / "explicit-fixture-state"

    with fixture_cli_state_context(
        ["--state-root", str(root)],
        purpose="fixture release gate test",
        fixture_required=True,
    ) as active:
        storage.write_json("fixture-proof.json", {"fixture": True})

    assert active == root.resolve()
    assert (root / "fixture-proof.json").is_file()
