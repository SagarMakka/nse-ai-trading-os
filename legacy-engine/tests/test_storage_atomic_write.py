from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor


def test_write_json_uses_tmp_file_and_preserves_format(monkeypatch, tmp_path):
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)

    storage.write_json("sample.json", {"a": 1})

    assert json.loads((tmp_path / "sample.json").read_text()) == {"a": 1}
    assert (tmp_path / "sample.json").read_text().startswith("{\n  ")
    assert list(tmp_path.glob(".sample.json.*.tmp")) == []


def test_concurrent_append_does_not_lose_entries(monkeypatch, tmp_path):
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda value: storage.append_json("events.json", value), range(100)))

    assert sorted(storage.read_json("events.json", [])) == list(range(100))


def test_append_preserves_json_array(monkeypatch, tmp_path):
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.write_json("large_audit.json", [{"seq": 1}])

    storage.append_json("large_audit.json", {"seq": 2})

    assert storage.read_json("large_audit.json", []) == [{"seq": 1}, {"seq": 2}]
    assert list(tmp_path.glob(".large_audit.json.*.tmp")) == []


def test_corrupt_large_bracketed_array_append_quarantines(monkeypatch, tmp_path):
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    corrupt = "[" + (" " * 1024) + "{bad}" + "]"
    (tmp_path / "large_audit.json").write_text(corrupt)

    storage.append_json("large_audit.json", {"seq": 1})

    assert storage.read_json("large_audit.json", []) == [{"seq": 1}]
    assert len(list(tmp_path.glob("large_audit.json.corrupt.*"))) == 1


def test_corrupt_noncritical_append_quarantines(monkeypatch, tmp_path):
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    (tmp_path / "events.json").write_text("not json")
    storage.append_json("events.json", {"ok": True})

    assert storage.read_json("events.json", []) == [{"ok": True}]
    assert len(list(tmp_path.glob("events.json.corrupt.*"))) == 1


def test_corrupt_critical_append_fails_closed(monkeypatch, tmp_path):
    from app import storage

    monkeypatch.setattr(storage, "DATA", tmp_path)
    storage.ensure()
    (tmp_path / "orders.json").write_text("")

    try:
        storage.append_json("orders.json", {"unsafe": True})
    except ValueError as exc:
        assert "critical state is corrupt" in str(exc)
    else:
        raise AssertionError("critical corrupt append must fail closed")
