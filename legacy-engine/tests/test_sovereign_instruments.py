"""Production-shaped master/index faults without network access."""
import json

import pytest

from app import instruments


def master_fixture(monkeypatch, tmp_path, rows):
    master = tmp_path / 'master.csv'
    master.write_text('SEM_EXM_EXCH_ID,SEM_SEGMENT,SEM_SMST_SECURITY_ID,SEM_TRADING_SYMBOL,SEM_INSTRUMENT_NAME\n' + rows)
    monkeypatch.setattr(instruments, 'MASTER_PATH', master)
    return master


def test_ambiguous_equity_mapping_is_not_selected_by_row_order(monkeypatch, tmp_path):
    master_fixture(monkeypatch, tmp_path, 'NSE,E,100,INFY-EQ,EQUITY\nNSE,E,200,INFY-EQ,EQUITY\n')
    result = instruments.find_security_ids(['INFY'])
    assert result['mapping'] == {}
    assert result['debug']['INFY']['ambiguous'] is True


def test_non_equity_master_row_cannot_supply_equity_mapping(monkeypatch, tmp_path):
    master_fixture(monkeypatch, tmp_path, 'NSE,E,100,INFY-EQ,FUTSTK\n')
    assert instruments.find_security_ids(['INFY'])['mapping'] == {}


def test_legacy_index_without_schema_rebuilt_idempotently(monkeypatch, tmp_path):
    master = master_fixture(monkeypatch, tmp_path, 'NSE,E,100,INFY-EQ,EQUITY\nNSE,E,200,INFY-EQ,EQUITY\n')
    index = master.with_suffix('.csv.index.json')
    index.write_text(json.dumps({'source_mtime_ns': master.stat().st_mtime_ns, 'symbols': {'INFY': {'security_id':'100'}}}))
    assert instruments.find_security_ids(['INFY'])['mapping'] == {}
    first = index.read_bytes()
    assert instruments.find_security_ids(['INFY'])['mapping'] == {}
    assert index.read_bytes() == first


def test_missing_master_fails_without_network_or_empty_success(monkeypatch, tmp_path):
    monkeypatch.setattr(instruments, 'MASTER_PATH', tmp_path / 'missing.csv')
    monkeypatch.setattr(instruments.requests, 'get', lambda *a, **kw: pytest.fail('network attempted'))
    with pytest.raises(FileNotFoundError, match='Master missing'):
        instruments.find_security_ids(['INFY'])
