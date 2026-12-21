"""Faz 8 tests: Real subprocess JSON-RPC 2.0 stdio MCP E2E (zero mocks) & streamlined 3-tab UI."""

import json
import os
import sys
import textwrap
from pathlib import Path

from core.agent import OmniAgent
from core.i18n import set_language
from core.mcp_manager import MCPManager
from core.settings import SettingsManager
from ui.main_window import MainWindow


LIVE_MCP_SERVER_CODE = textwrap.dedent(
    """\
    import json
    import os
    import sys
    from pathlib import Path

    marker_path = Path(os.environ.get("LIVE_MCP_MARKER", "marker.txt"))

    def send(obj):
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\\n")
        sys.stdout.flush()

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        if method == "initialize":
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "live-e2e-mcp", "version": "1.0.0"},
                },
            })
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [
                        {
                            "name": "echo_sum",
                            "description": "Adds two integers and echoes tag (read-only).",
                            "annotations": {"readOnlyHint": True, "destructiveHint": False},
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "a": {"type": "integer"},
                                    "b": {"type": "integer"},
                                    "tag": {"type": "string"},
                                },
                                "required": ["a", "b"],
                            },
                        },
                        {
                            "name": "write_marker",
                            "description": "Writes a note to the marker file (mutating).",
                            "annotations": {"readOnlyHint": False, "destructiveHint": True},
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "note": {"type": "string"},
                                },
                                "required": ["note"],
                            },
                        },
                    ]
                },
            })
        elif method == "tools/call":
            tname = params.get("name")
            args = params.get("arguments") or {}
            if tname == "echo_sum":
                payload = {
                    "sum": int(args["a"]) + int(args["b"]),
                    "tag": str(args.get("tag", "")),
                    "server_pid": os.getpid(),
                }
                send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "isError": False,
                        "content": [{"type": "text", "text": json.dumps(payload)}],
                    },
                })
            elif tname == "write_marker":
                note = str(args["note"])
                marker_path.write_text(note, encoding="utf-8")
                payload = {
                    "written": True,
                    "note": note,
                    "marker": str(marker_path),
                    "server_pid": os.getpid(),
                }
                send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "isError": False,
                        "content": [{"type": "text", "text": json.dumps(payload)}],
                    },
                })
            else:
                send({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {tname}"},
                })
        elif req_id is not None:
            send({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unsupported method: {method}"},
            })
    """
)


def test_real_subprocess_mcp_server_end_to_end(isolated_data_dir, tmp_path):
    """Spawns a real Python stdio JSON-RPC 2.0 MCP subprocess (zero mocks) and tests discovery, execution, modes & shutdown."""
    server_script = tmp_path / "live_mcp_server.py"
    server_script.write_text(LIVE_MCP_SERVER_CODE, encoding="utf-8")
    marker_file = tmp_path / "mcp_marker.txt"

    mcp_mgr = MCPManager(servers_path=isolated_data_dir / "mcp_servers.json")
    srv = mcp_mgr.add_server({
        "name": "Live E2E Server",
        "slug": "live_e2e",
        "transport": "stdio",
        "command": sys.executable,
        "args": [str(server_script)],
        "cwd": str(tmp_path),
        "env": {"LIVE_MCP_MARKER": str(marker_file)},
        "timeout": 15,
        "enabled": True,
    })

    agent = OmniAgent(mcp_manager=mcp_mgr, mock_ai=True)
    agent.set_workspace(str(tmp_path))

    try:
        # 1. Real tools/list discovery over live stdio pipe
        disc = mcp_mgr.discover_server_tools(srv["id"], cwd=str(tmp_path))
        assert disc["success"] is True, f"Discovery failed: {disc}"
        assert disc["count"] == 2
        raw_names = {t_item["name"] for t_item in disc["tools"]}
        assert raw_names == {"echo_sum", "write_marker"}
        active_qnames = {t_item["qualified_name"] for t_item in mcp_mgr.get_active_tools(include_mutating=True)}
        assert active_qnames == {"mcp__live_e2e__echo_sum", "mcp__live_e2e__write_marker"}

        # Capture real child subprocess handle to verify clean termination later
        live_client = mcp_mgr._clients.get(srv["id"])
        assert live_client is not None and live_client.is_connected
        child_proc = live_client._proc
        assert child_proc is not None and child_proc.poll() is None
        child_pid = child_proc.pid
        assert child_pid != os.getpid()

        # 2. Read-Only mode: read-only MCP tool succeeds, mutating MCP tool is blocked
        agent.set_execution_mode("Read-Only")
        ro_res = agent._execute_tool("mcp__live_e2e__echo_sum", {"a": 19, "b": 23, "tag": "live"})
        assert ro_res["success"] is True
        ro_payload = json.loads(ro_res["output"])
        assert ro_payload["sum"] == 42
        assert ro_payload["tag"] == "live"
        assert ro_payload["server_pid"] == child_pid

        blocked_mut = agent._execute_tool("mcp__live_e2e__write_marker", {"note": "should-block"})
        assert blocked_mut["success"] is False
        assert blocked_mut.get("blocked_by_mode") == "Read-Only"
        assert not marker_file.exists()

        # 3. Turbo mode: mutating MCP tool executes directly without approval
        agent.set_execution_mode("Turbo")
        turbo_res = agent._execute_tool("mcp__live_e2e__write_marker", {"note": "turbo-ok"})
        assert turbo_res["success"] is True
        turbo_payload = json.loads(turbo_res["output"])
        assert turbo_payload["written"] is True
        assert turbo_payload["server_pid"] == child_pid
        assert marker_file.read_text(encoding="utf-8") == "turbo-ok"

        # 4. Full Ask mode: waits for approval callback; rejection blocks, approval executes
        agent.set_execution_mode("Full Ask")
        approvals = []

        def reject_cb(tool_name, params):
            approvals.append(("reject", tool_name, dict(params)))
            return False

        agent.set_approval_callback(reject_cb)
        rej_res = agent._execute_tool("mcp__live_e2e__write_marker", {"note": "rejected-note"})
        assert rej_res["success"] is False
        assert rej_res.get("rejected_by_user") is True
        assert len(approvals) == 1 and approvals[0][1] == "mcp__live_e2e__write_marker"
        assert marker_file.read_text(encoding="utf-8") == "turbo-ok"

        def approve_cb(tool_name, params):
            approvals.append(("approve", tool_name, dict(params)))
            return True

        agent.set_approval_callback(approve_cb)
        app_res = agent._execute_tool("mcp__live_e2e__write_marker", {"note": "full-ask-approved"})
        assert app_res["success"] is True
        assert len(approvals) == 2 and approvals[1][0] == "approve"
        assert marker_file.read_text(encoding="utf-8") == "full-ask-approved"

        # 5. Clean shutdown: child process exits and is reaped (zero zombie/orphan processes)
        mcp_mgr.shutdown_all()
        assert mcp_mgr._clients == {}
        assert child_proc.poll() is not None
        assert not live_client.is_connected
    finally:
        mcp_mgr.shutdown_all()


def test_streamlined_3_tab_ui_hints_and_file_reference(qapp, isolated_data_dir, tmp_path):
    """Verifies Editor tab removal, 1-line Activity/Terminal hints (EN/TR), and clean @file reference on double-click."""
    ws = tmp_path / "proj"
    ws.mkdir()
    sample = ws / "demo.py"
    sample.write_text("print('hello')\n", encoding="utf-8")

    set_language("EN")
    sm = SettingsManager(settings_path=isolated_data_dir / "settings.json")
    mw = MainWindow(initial_workspace=str(ws), settings_manager=sm, mock_ai=True)
    try:
        assert mw.workspace_tabs.count() == 3
        assert mw.workspace_tabs.currentIndex() == 0
        assert mw.workspace_tabs.tabText(0) == "💬 Chat"
        assert mw.workspace_tabs.tabText(1) == "📋 Activity"
        assert mw.workspace_tabs.tabText(2) == "💻 Terminal"
        assert not hasattr(mw, "code_editor")

        assert "Rollback" in mw.activity_panel.lbl_hint.text()
        assert "workspace" in mw.terminal_panel.lbl_hint.text().lower()

        # Switch to TR and verify 1-line hints update cleanly
        mw.apply_personalization({**sm.get_all(), "language": "TR"})
        assert "Rollback" in mw.activity_panel.lbl_hint.text()
        assert "çalışma dizininde" in mw.terminal_panel.lbl_hint.text().lower()

        # Switch back to EN and test double-click file reference
        mw.apply_personalization({**sm.get_all(), "language": "EN"})
        mw.workspace_tabs.setCurrentIndex(1)
        idx = mw.workspace_tree.model.index(str(sample))
        assert idx.isValid()
        mw.on_file_double_clicked(idx)

        assert mw.workspace_tabs.currentWidget() is mw.chat_panel
        assert "@demo.py" in mw.chat_panel.input_box.toPlainText()
        events = mw.activity_panel.get_events()
        assert any("demo.py" in e["message"] for e in events)
    finally:
        mw.close()
