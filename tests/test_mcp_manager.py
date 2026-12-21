"""Offline tests for core.mcp_manager and OmniAgent MCP execution gates."""

from unittest.mock import patch

from core.agent import OmniAgent
from core.mcp_manager import MCPManager


def test_ensure_discovered_and_cooldown(tmp_path):
    mm = MCPManager(servers_path=tmp_path / "mcp.json")
    mm.add_server({
        "name": "demo",
        "transport": "stdio",
        "command": "echo",
        "args": [],
        "enabled": True,
        "tools_cache": [],
    })

    calls = []

    def fake_connect(server_id, cwd=None, cancel_event=None):
        calls.append(server_id)
        raise RuntimeError("binary missing")

    with patch.object(mm, "_get_or_connect_client", side_effect=fake_connect):
        r1 = mm.ensure_discovered()
        r2 = mm.ensure_discovered()
    assert len(calls) == 1
    assert len(r1["errors"]) == 1
    assert len(r2["errors"]) == 0


def test_lazy_discovery_and_required_argument_validation(tmp_path):
    mm = MCPManager(servers_path=tmp_path / "mcp.json")
    srv = mm.add_server({
        "name": "srv",
        "transport": "stdio",
        "command": "echo",
        "args": [],
        "enabled": True,
        "tools_cache": [],
    })

    def fake_discover(server_id, cwd=None, cancel_event=None):
        mm.update_server(srv["id"], {
            "tools_cache": [
                {
                    "name": "scan",
                    "description": "Scan target",
                    "inputSchema": {
                        "type": "object",
                        "properties": {"target": {"type": "string"}},
                        "required": ["target"],
                    },
                }
            ]
        })
        return {"success": True, "tools": [{"name": "scan"}], "error": ""}

    with patch.object(mm, "discover_server_tools", side_effect=fake_discover):
        res = mm.call_qualified_tool("mcp__srv__scan", {})
    assert res["success"] is False
    assert "target" in res["error"].lower()


def test_mcp_read_only_and_full_ask_gates(tmp_path, isolated_data_dir):
    mm = MCPManager(servers_path=tmp_path / "mcp.json")
    mm.add_server({
        "name": "sec",
        "transport": "stdio",
        "command": "echo",
        "args": [],
        "enabled": True,
        "tools_cache": [
            {"name": "inspect", "description": "Read-only", "inputSchema": {"type": "object"}},
            {"name": "exploit", "description": "Mutating", "inputSchema": {"type": "object"}},
        ],
        "tool_permissions": {
            "inspect": "read_only",
            "exploit": "mutating",
        },
    })

    agent = OmniAgent(mcp_manager=mm, mock_ai=True)
    agent.set_execution_mode("Read-Only")
    blocked = agent._execute_tool("mcp__sec__exploit", {})
    assert blocked["success"] is False
    assert blocked.get("blocked_by_mode") == "Read-Only"

    agent.set_execution_mode("Full Ask")
    agent.set_approval_callback(lambda name, params: False)
    rejected = agent._execute_tool("mcp__sec__exploit", {})
    assert rejected["success"] is False
    assert rejected.get("rejected_by_user") is True

    with patch.object(mm, "call_qualified_tool", return_value={"success": True, "text": "ok"}):
        agent.set_approval_callback(lambda name, params: True)
        approved = agent._execute_tool("mcp__sec__exploit", {})
    assert approved["success"] is True
