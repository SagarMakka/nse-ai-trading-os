from app.auto_healer_v2.io import read_state
from app.auto_healer_v2.state_repair import HealStateFileCorrupt


def test_corrupt_json_quarantined(context_factory, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{bad")
    ctx = context_factory(state_files={"bad": bad})
    assert HealStateFileCorrupt(5).execute(ctx).status == "SUCCESS"
    assert list((ctx.config.state_dir / "corrupted").glob("bad.json_*.json"))
    assert read_state(bad, {})["entries_blocked"] is True


def test_corrupted_dir_rotation(context_factory, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{bad")
    ctx = context_factory(state_files={"bad": bad})
    corrupt = ctx.config.state_dir / "corrupted"
    corrupt.mkdir(parents=True)
    for idx in range(4):
        (corrupt / f"old{idx}.json").write_bytes(b"x" * 400000)
    HealStateFileCorrupt(5).execute(ctx)
    assert sum(p.stat().st_size for p in corrupt.glob("*")) <= ctx.config.corrupted_dir_max_mb * 1024 * 1024
