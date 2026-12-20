"""Falsify readiness with legacy/malformed/current-session evidence."""
from datetime import datetime, timezone
from types import SimpleNamespace
from pathlib import Path
import json

import pytest

from app import exchange_calendar
from app.paper_architecture.phase6_provider_readiness import validate_live_readiness_evidence
from tests.test_paper_architecture import (
    DIGEST, TARGET_DATE, _bound_reconciliation_payload,
    _daily_readiness_domain_payload, _patch_daily_readiness_preconditions,
)


@pytest.mark.parametrize('calendar', [None, {}, {'NSE_FNO': {'2026-10-02': 'Holiday'}},
                                    {'NSE_EQ': []}, {'NSE_EQ': {}},
                                    {'NSE_EQ': {'2025-10-02': 'Holiday'}},
                                    {'NSE_EQ': {'not-a-date': 'Holiday'}}])
def test_calendar_missing_invalid_or_old_coverage_cannot_open(monkeypatch, calendar):
    monkeypatch.setattr(exchange_calendar, '_holidays', lambda: calendar)
    result = exchange_calendar.calendar_status('NSE_EQ', datetime(2026, 9, 29, 6, tzinfo=timezone.utc))
    assert result['calendar_status'] == 'UNKNOWN_CALENDAR'
    assert result['market_open'] is False


def test_shipped_calendar_next_session_and_october_holiday(monkeypatch):
    path = Path(__file__).resolve().parents[1] / 'data' / 'exchange_holidays.json'
    calendar = json.loads(path.read_text())
    monkeypatch.setattr(exchange_calendar, '_holidays', lambda: calendar)
    next_session = exchange_calendar.calendar_status('NSE_EQ', datetime(2026, 9, 29, 6, tzinfo=timezone.utc))
    holiday = exchange_calendar.calendar_status('NSE_EQ', datetime(2026, 10, 2, 6, tzinfo=timezone.utc))
    assert next_session['market_open'] is True
    assert holiday['calendar_status'] == 'EXCHANGE_HOLIDAY'


@pytest.mark.parametrize('eligible', [None, False, 'false', 1, {}])
def test_start_readiness_requires_explicit_strategy_eligibility(eligible):
    now = datetime(2026, 9, 29, 6, tzinfo=timezone.utc)
    payload = {'status':'READY', 'target_session_date':'2026-09-29', 'runtime_source_digest':DIGEST,
               'permit_consumed':False, 'runtime_started':False, 'provider_readiness':{'ready':True},
               'market_data_plane_readiness':{'ready':True}, 'reconciliation_ready':True,
               'created_at_utc':now.isoformat(), 'strategy_data_eligible':eligible}
    result = validate_live_readiness_evidence(payload, target_date='2026-09-29', expected_digest=DIGEST, now=now)
    assert result['ok'] is False
    assert 'LIVE_READINESS_STRATEGY_DATA_NOT_ELIGIBLE' in result['blockers']


def test_daily_readiness_cannot_say_ready_without_completed_strategy_bars(monkeypatch, tmp_path):
    import scripts.paper_architecture_cli as cli
    from app.strategy_candle_data import strategy_candle_progress
    _patch_daily_readiness_preconditions(monkeypatch, cli, tmp_path / 'campaign')
    monkeypatch.setattr('app.strategy_candle_data.strategy_candle_progress', strategy_candle_progress)
    _bound_reconciliation_payload(monkeypatch, cli)
    monkeypatch.setattr(cli, '_read_daily_readiness_domain_evidence', lambda _: _daily_readiness_domain_payload())
    out = cli.daily_readiness(SimpleNamespace(date=TARGET_DATE, execute=True))
    assert out['strategy_data_eligible'] is False
    assert out['status'] == 'BLOCKED'
    assert out['primary_blocker'] == 'STRATEGY_DATA_NOT_ELIGIBLE'


def test_final_start_rechecks_strategy_bar_loss(monkeypatch):
    import app.strategy_candle_data as candles
    import scripts.paper_architecture_cli as cli
    monkeypatch.setattr(cli, '_read_daily_readiness_domain_evidence', lambda _: _daily_readiness_domain_payload())
    monkeypatch.setattr(candles, 'strategy_candle_progress', lambda *a, **k: {'strategy_data_eligible':False})
    result = cli._current_domain_readiness_gate(TARGET_DATE)
    assert result['ok'] is False
    assert 'STRATEGY_DATA_NOT_ELIGIBLE' in result['blockers']


def test_evidence_open_cannot_block_on_fifo_before_file_type_check(monkeypatch, tmp_path):
    import os
    from app.paper_architecture import common
    path = tmp_path / 'evidence.json'
    os.mkfifo(path)
    real_open = os.open
    def checked_open(path, flags, *args, **kwargs):
        assert flags & os.O_NONBLOCK, 'FIFO open blocks before fstat unless nonblocking'
        return real_open(path, flags, *args, **kwargs)
    monkeypatch.setattr(common.os, 'open', checked_open)
    with pytest.raises(common.ArchitectureError, match='unsafe evidence file'):
        common.read_json(path, root=tmp_path)


def test_domain_readiness_rejects_fifo_and_symlink_without_blocking(monkeypatch, tmp_path):
    import os
    from app import storage
    monkeypatch.setattr(storage, 'DATA', tmp_path)
    os.mkfifo(tmp_path / 'fifo.json')
    (tmp_path / 'valid.json').write_text('{"ready":true}')
    (tmp_path / 'link.json').symlink_to(tmp_path / 'valid.json')
    with storage.read_only_state_context():
        assert storage.read_json('fifo.json', {'unavailable': True}) == {'unavailable': True}
        assert storage.read_json('link.json', {'unavailable': True}) == {'unavailable': True}
