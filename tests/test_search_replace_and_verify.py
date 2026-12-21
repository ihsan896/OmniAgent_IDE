"""Offline tests for grep_files, glob_files, search_replace_file, AutoVerify & TerminalPanel."""

from unittest.mock import patch

import tools
from core.auto_verify import discover_verifiers, run_auto_verify
from ui.terminal_panel import TerminalPanel


def test_glob_and_grep_respect_ignore_and_secrets(tmp_path):
    tools.set_workspace_dir(tmp_path)
    (tmp_path / ".agentignore").write_text("ignored.py\n", encoding="utf-8")
    (tmp_path / ".env").write_text("NEEDLE=secret\n", encoding="utf-8")
    (tmp_path / "ignored.py").write_text("NEEDLE=ignored\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("def start():\n    return 'NEEDLE_FOUND'\n", encoding="utf-8")

    glob_res = tools.glob_files("**/*.py")
    assert glob_res["success"] is True
    assert glob_res["files"] == ["main.py"]

    grep_res = tools.grep_files("NEEDLE")
    assert grep_res["success"] is True
    assert grep_res["count"] == 1
    assert grep_res["matches"][0]["file"] == "main.py"


def test_search_replace_file_multi_hunk_and_transactional_failure(tmp_path):
    tools.set_workspace_dir(tmp_path)
    f = tmp_path / "code.py"
    original = "a = 1\nb = 2\nc = 3\n"
    f.write_text(original, encoding="utf-8")

    # Failing second block MUST leave file untouched (transactional)
    bad_blocks = (
        "<<<<<<< SEARCH\na = 1\n=======\na = 10\n>>>>>>> REPLACE\n"
        "<<<<<<< SEARCH\nNON_EXISTENT\n=======\nz = 9\n>>>>>>> REPLACE\n"
    )
    res_fail = tools.search_replace_file("code.py", bad_blocks)
    assert res_fail["success"] is False
    assert f.read_text(encoding="utf-8") == original

    # Valid multi-hunk Aider string
    good_blocks = (
        "<<<<<<< SEARCH\na = 1\n=======\na = 10\n>>>>>>> REPLACE\n"
        "<<<<<<< SEARCH\nc = 3\n=======\nc = 30\n>>>>>>> REPLACE\n"
    )
    res_ok = tools.search_replace_file("code.py", good_blocks)
    assert res_ok["success"] is True and res_ok["applied_blocks"] == 2
    assert f.read_text(encoding="utf-8") == "a = 10\nb = 2\nc = 30\n"

    # Ambiguous match rejected
    f.write_text("dup\ndup\n", encoding="utf-8")
    res_ambig = tools.search_replace_file("code.py", [{"search": "dup", "replace": "one"}])
    assert res_ambig["success"] is False
    assert f.read_text(encoding="utf-8") == "dup\ndup\n"


def test_auto_verify_discovery_and_feedback(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    with patch("shutil.which", side_effect=lambda cmd: f"/usr/bin/{cmd}" if cmd in ("ruff", "pytest") else None):
        runners = discover_verifiers(tmp_path)
    names = [r["name"] for r in runners]
    assert "ruff" in names and "pytest" in names

    fake_fail = {"success": False, "returncode": 1, "stdout": "1 failed", "stderr": "AssertionError"}
    with patch("core.auto_verify.run_popen_interruptible", return_value=fake_fail):
        res = run_auto_verify(tmp_path, runners=[{"name": "pytest", "argv": ["pytest", "-q"]}])
    assert res["success"] is False and res["failed"] == ["pytest"]
    assert "AssertionError" in res["feedback"]


def test_terminal_panel_offscreen_smoke(qapp):
    panel = TerminalPanel()
    panel.append_command_result({"command": "echo ok", "cwd": "/tmp", "returncode": 0, "stdout": "ok\n", "stderr": ""})
    assert "echo ok" in panel.output_view.toPlainText()
    panel.set_read_only_blocked(True)
    assert panel.cmd_input.isEnabled() is False
    assert panel.btn_run.isEnabled() is False
    panel.shutdown()
