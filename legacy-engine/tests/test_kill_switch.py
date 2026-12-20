from __future__ import annotations

import json

from app import storage
from app import kill_switch


def _tmp_data(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()


def test_status_defaults_safe_when_missing(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    (tmp_path / "kill_switch.json").unlink()

    assert kill_switch.status() == {"halted": False, "reason": ""}


def test_is_halted_reflects_default_non_halted_state(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    (tmp_path / "kill_switch.json").unlink()

    assert kill_switch.is_halted() is False


def test_halt_writes_halted_state_to_temp_data_only(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)

    kill_switch.halt(reason="unit-test halt")

    assert json.loads((tmp_path / "kill_switch.json").read_text()) == {
        "halted": True,
        "reason": "unit-test halt",
    }
    assert kill_switch.is_halted() is True
    assert (tmp_path / "audit_log.json").exists()


def test_resume_clears_halted_state_to_temp_data_only(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    kill_switch.halt(reason="unit-test halt")

    kill_switch.resume()

    assert json.loads((tmp_path / "kill_switch.json").read_text()) == {
        "halted": False,
        "reason": "",
    }
    assert kill_switch.is_halted() is False


def test_corrupt_json_recovers_to_safe_default(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    (tmp_path / "kill_switch.json").write_text("{bad json")

    assert kill_switch.status() == {"halted": False, "reason": ""}
    assert kill_switch.is_halted() is False


def test_unexpected_json_shape_is_safe_non_halted(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    (tmp_path / "kill_switch.json").write_text(json.dumps(["halted"]))

    assert kill_switch.status() == {"halted": False, "reason": ""}
    assert kill_switch.is_halted() is False


def test_kill_switch_uses_only_temp_data_and_no_dotenv(monkeypatch, tmp_path):
    _tmp_data(monkeypatch, tmp_path)
    dotenv_calls = []

    def forbidden_dotenv(*args, **kwargs):
        dotenv_calls.append((args, kwargs))
        raise AssertionError("kill switch must not load .env")

    monkeypatch.setattr("dotenv.load_dotenv", forbidden_dotenv)

    kill_switch.halt("isolated")
    kill_switch.resume()

    assert storage.DATA == tmp_path
    assert dotenv_calls == []
    assert (tmp_path / "kill_switch.json").exists()
