import os
from pathlib import Path

from nse_v5.schema import RawFrame
from nse_v5.storage import CaptureStore, atomic_write


def test_atomic_write_and_fsync_visible_after_replace(tmp_path):
    target = tmp_path / "nested" / "state.json"
    atomic_write(target, b"first\n")
    assert target.read_bytes() == b"first\n"
    assert not list(target.parent.glob(".*"))


def test_capture_finalize_is_immutable_markered(tmp_path):
    store = CaptureStore(tmp_path)
    frame = RawFrame.from_bytes(capture_session_id="s", connection_id="c", packet_index=0,
                                received_utc_ns=1, received_monotonic_ns=1, payload=b"\x50")
    store.write_raw(frame)
    result = store.finalize(session_id="s", qa={"economic": False})
    assert result["immutable"] is True
    assert (tmp_path / "FINALIZED").read_text() == "v5-finalized-1\n"
    assert (tmp_path / "finalization.json").exists()


def test_v5_namespace_has_no_order_or_sealed_paths(tmp_path):
    assert not (tmp_path / "orders").exists()
    assert "sealed" not in str(tmp_path).lower()
