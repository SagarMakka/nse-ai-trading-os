from datetime import datetime, timedelta, timezone

from app import storage
from app.position_manager import IST, force_close_open_paper_positions


def _setup(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    opened_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    storage.write_json("positions.json", [{"order_id": "P1", "symbol": "ABC", "direction": "BUY", "entry_price": 100, "quantity": 2, "status": "OPEN", "mode": "PAPER", "opened_at": opened_at.isoformat()}])
    storage.write_json("orders.json", [{"order_id": "P1", "symbol": "ABC", "status": "FILLED"}])
    return opened_at.astimezone(IST).date().isoformat()


def test_missing_price_does_not_close_or_create_pnl(monkeypatch, tmp_path):
    target_date = _setup(monkeypatch, tmp_path)
    out = force_close_open_paper_positions(target_date=target_date, prices={})
    assert not out["ok"] and out["status"] == "REQUIRES_REVIEW"
    position = storage.read_json("positions.json", [])[0]
    assert position["status"] == "OPEN" and "pnl" not in position


def test_fresh_typed_quote_closes(monkeypatch, tmp_path):
    target_date = _setup(monkeypatch, tmp_path)
    received = datetime.now(timezone.utc)
    event = received - timedelta(seconds=1)
    result = force_close_open_paper_positions(
        target_date=target_date,
        prices={"ABC": 101},
        exit_quotes={
                "ABC": {
                    "symbol": "ABC",
                    "price": 101,
                    "evidence_type": "LTP",
                    "disagreement_status": "CONSENSUS_OK",
                    "source": "OFFLINE_FIXTURE",
                "event_timestamp": event.isoformat(),
                "received_timestamp": received.isoformat(),
                "event_timestamp_source": "OFFLINE_FIXTURE_EVENT_TIME",
                "event_timestamp_ambiguous": False,
                "evidence_id": "eod-price-safety-fixture",
                "freshness": True,
                "use_allowed_for_normal_exit": True,
            }
        },
    )

    assert result["ok"] is True


def test_missing_opened_at_refuses_date_scoped_eod_close(monkeypatch, tmp_path):
    target_date = _setup(monkeypatch, tmp_path)
    positions = storage.read_json("positions.json", [])
    positions[0].pop("opened_at")
    storage.write_json("positions.json", positions)
    received = datetime.now(timezone.utc)
    event = received - timedelta(seconds=1)

    result = force_close_open_paper_positions(
        target_date=target_date,
        exit_quotes={
            "ABC": {
                "symbol": "ABC",
                "price": 101,
                "evidence_type": "LTP",
                "disagreement_status": "CONSENSUS_OK",
                "source": "OFFLINE_FIXTURE",
                "event_timestamp": event.isoformat(),
                "received_timestamp": received.isoformat(),
                "event_timestamp_source": "OFFLINE_FIXTURE_EVENT_TIME",
                "event_timestamp_ambiguous": False,
                "evidence_id": "eod-missing-opened-at-fixture",
                "freshness": True,
                "use_allowed_for_normal_exit": True,
            }
        },
    )

    assert result["ok"] is False
    assert result["reason"] == "POSITION_OPENED_AT_REQUIRED_FOR_EOD_DATE"
    assert result["invalid_opened_at_symbols"] == ["ABC"]
    assert storage.read_json("positions.json", [])[0]["status"] == "OPEN"
