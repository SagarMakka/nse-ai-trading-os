from app.final30_guard import validate_final30_contract


def _snapshot(**overrides):
    symbols = [f"S{i}" for i in range(30)]
    base = {"date": "2026-06-18", "final_30_lock_status": "LOCKED", "final_30_symbols": symbols, "runtime_scan_symbols_count": 30, "security_id_mapping": {s: str(i + 1) for i, s in enumerate(symbols)}}
    base.update(overrides)
    return base


def test_exact_locked_current_date_passes():
    assert validate_final30_contract(_snapshot(), trading_date="2026-06-18")["ok"]


def test_invalid_contracts_fail():
    assert not validate_final30_contract(_snapshot(final_30_symbols=[f"S{i}" for i in range(29)]), trading_date="2026-06-18")["ok"]
    assert "FINAL30_DUPLICATE_SYMBOLS" in validate_final30_contract(_snapshot(final_30_symbols=["S0"] * 30), trading_date="2026-06-18")["blockers"]
    assert "FINAL30_WRONG_DATE" in validate_final30_contract(_snapshot(), trading_date="2026-06-19")["blockers"]
    assert "RUNTIME_CANDIDATES_EXCEED_FINAL30" in validate_final30_contract(_snapshot(runtime_scan_symbols_count=31), trading_date="2026-06-18")["blockers"]


def test_missing_provider_mapping_fails_provider_gate():
    out = validate_final30_contract(_snapshot(security_id_mapping={}), trading_date="2026-06-18", require_provider_mapping=True)
    assert "FINAL30_SECURITY_ID_MAPPING_INCOMPLETE" in out["blockers"]
