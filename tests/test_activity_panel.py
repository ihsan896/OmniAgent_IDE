"""Offline tests for ui.activity_panel streaming delta filtering & categories."""

from ui.activity_panel import ActivityPanel, should_record_activity


def test_should_record_activity_filters_streaming_deltas():
    for kind in ("token_delta", "stream_delta", "stream_chunk", "text_delta", "thinking_delta", "reasoning_delta"):
        assert should_record_activity(kind, "chunk") is False
    assert should_record_activity("tool_call", "Running read_file") is True
    assert should_record_activity("checkpoint", "Captured app.py") is True
    assert should_record_activity("approval", "Approved write_file") is True
    assert should_record_activity("settings", "Theme changed") is True
    assert should_record_activity("system", "   ") is False


def test_activity_panel_records_filters_and_clears(qapp):
    panel = ActivityPanel()
    assert panel.record_event("text_delta", "tok1") is False
    assert panel.record_event("token_delta", "tok2") is False
    assert panel.record_event("tool_call", "read_file") is True
    assert panel.record_event("checkpoint", "Captured x.py") is True
    assert panel.record_event("approval", "Approved patch_file") is True
    assert panel.record_event("models", "Switched model") is True

    events = panel.get_events()
    assert len(events) == 4
    assert panel.list_widget.count() == 4

    # Filter to checkpoints only
    idx = panel.filter_combo.findData("checkpoints")
    panel.filter_combo.setCurrentIndex(idx)
    assert panel.list_widget.count() == 1
    assert "Captured x.py" in panel.list_widget.item(0).text()

    panel.clear()
    assert panel.get_events() == []
    assert panel.list_widget.count() == 0
