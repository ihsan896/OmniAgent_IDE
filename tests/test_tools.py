"""Offline tests for tools/__init__.py (patch_file, read_file, browser_fetch, execute_terminal)."""

import threading
import time
from unittest.mock import MagicMock, patch

import tools


def test_patch_file_rejects_empty_ambiguous_and_non_utf8(tmp_path):
    tools.set_workspace_dir(tmp_path)
    target = tmp_path / "sample.txt"
    target.write_text("alpha\nbeta\nalpha\n", encoding="utf-8")

    res_empty = tools.patch_file("sample.txt", "", "x")
    assert res_empty["success"] is False

    res_ambig = tools.patch_file("sample.txt", "alpha", "gamma")
    assert res_ambig["success"] is False

    res_ok = tools.patch_file("sample.txt", "beta", "BETA")
    assert res_ok["success"] is True
    assert target.read_text(encoding="utf-8") == "alpha\nBETA\nalpha\n"

    bad_utf8 = tmp_path / "bad.bin"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x80abc")
    res_bad = tools.patch_file("bad.bin", "abc", "xyz")
    assert res_bad["success"] is False


def test_read_file_line_pagination(tmp_path):
    tools.set_workspace_dir(tmp_path)
    target = tmp_path / "lines.txt"
    target.write_text("\n".join(f"line-{i}" for i in range(1, 21)), encoding="utf-8")

    res = tools.read_file("lines.txt", start_line=5, end_line=8)
    assert res["success"] is True
    assert "line-5" in res["content"]
    assert "line-8" in res["content"]
    assert "line-4" not in res["content"]
    assert "line-9" not in res["content"]


def test_browser_fetch_handles_empty_title():
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.text = "<html><head><title></title></head><body><p>Hello body</p></body></html>"
    fake_resp.raise_for_status = lambda: None

    with patch("requests.get", return_value=fake_resp):
        res = tools.browser_fetch("https://example.com")
    assert res["success"] is True
    assert "Hello body" in res.get("content", "")


def test_execute_terminal_cancel_event_kills_process(tmp_path):
    tools.set_workspace_dir(tmp_path)
    cancel_ev = threading.Event()

    def _trigger_cancel():
        time.sleep(0.2)
        cancel_ev.set()

    t = threading.Thread(target=_trigger_cancel, daemon=True)
    t.start()
    t0 = time.monotonic()
    res = tools.execute_terminal("sleep 10", timeout=10, shell=True, cancel_event=cancel_ev)
    elapsed = time.monotonic() - t0
    t.join(timeout=1.0)

    assert res["success"] is False
    assert res.get("cancelled") is True
    assert elapsed < 1.5
