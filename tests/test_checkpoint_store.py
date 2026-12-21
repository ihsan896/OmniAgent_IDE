"""Offline tests for core.checkpoint_store."""

from core.checkpoint_store import MAX_CHECKPOINT_FILE_BYTES, CheckpointStore


def test_capture_before_preserves_first_snapshot_and_blocks_unsafe(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    ckpts = tmp_path / "checkpoints"
    store = CheckpointStore(checkpoints_dir=ckpts)

    f = ws / "app.py"
    f.write_text("original = 1\n", encoding="utf-8")

    r1 = store.capture_before("task-1", f, ws)
    assert r1["captured"] is True and r1["existed"] is True

    f.write_text("modified = 2\n", encoding="utf-8")
    r2 = store.capture_before("task-1", f, ws)
    assert r2["captured"] is False and r2.get("already_captured") is True
    store.record_after("task-1", f, ws)

    diff = store.unified_diff("task-1")
    assert "-original = 1" in diff and "+modified = 2" in diff

    # Sensitive & symlink & oversized guards
    env_f = ws / ".env"
    env_f.write_text("SECRET=1", encoding="utf-8")
    assert store.capture_before("task-1", env_f, ws)["captured"] is False

    outside = tmp_path / "ext.py"
    outside.write_text("x = 1", encoding="utf-8")
    sym = ws / "sym.py"
    sym.symlink_to(outside)
    assert store.capture_before("task-1", sym, ws)["captured"] is False

    big = ws / "big.txt"
    big.write_bytes(b"z" * (MAX_CHECKPOINT_FILE_BYTES + 1))
    assert store.capture_before("task-1", big, ws)["captured"] is False


def test_preview_restore_conflict_detection_and_restore(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    store = CheckpointStore(checkpoints_dir=tmp_path / "ckpts")

    existing = ws / "mod.txt"
    existing.write_text("before\n", encoding="utf-8")
    created = ws / "new.txt"

    store.capture_before("task-2", existing, ws)
    store.capture_before("task-2", created, ws)

    existing.write_text("agent_edit\n", encoding="utf-8")
    created.write_text("created_by_agent\n", encoding="utf-8")
    store.record_after("task-2", existing, ws)
    store.record_after("task-2", created, ws)

    # Conflict-free preview & restore
    p_clean = store.preview_restore("task-2")
    assert p_clean["has_conflicts"] is False

    # External edit creates conflict
    existing.write_text("external_edit\n", encoding="utf-8")
    p_conflict = store.preview_restore("task-2")
    assert p_conflict["has_conflicts"] is True
    assert "mod.txt" in p_conflict["conflict_files"]

    blocked = store.restore("task-2", force=False)
    assert blocked["success"] is False and blocked["conflict"] is True
    assert existing.read_text(encoding="utf-8") == "external_edit\n"

    forced = store.restore("task-2", force=True)
    assert forced["success"] is True
    assert existing.read_text(encoding="utf-8") == "before\n"
    assert not created.exists()
    assert "new.txt" in forced["deleted"]
