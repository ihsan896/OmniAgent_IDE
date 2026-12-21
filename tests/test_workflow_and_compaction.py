"""Offline tests for Execution Mode Permission Matrix (Turbo/Full Ask/Read-Only) & Smart Context Compaction."""

from core.agent import OmniAgent
from core.checkpoint_store import CheckpointStore
from core.mcp_manager import MCPManager


def test_execution_mode_permission_matrix_and_unified_build(isolated_data_dir, tmp_path):
    mm = MCPManager(servers_path=tmp_path / "mcp.json")
    mm.add_server({
        "name": "sec",
        "transport": "stdio",
        "command": "echo",
        "args": [],
        "enabled": True,
        "tools_cache": [
            {"name": "inspect", "description": "RO tool", "inputSchema": {"type": "object"}},
            {"name": "mutate", "description": "Mutating tool", "inputSchema": {"type": "object"}},
        ],
        "tool_permissions": {"inspect": "read_only", "mutate": "mutating"},
    })

    agent = OmniAgent(mcp_manager=mm, mock_ai=True)
    agent.checkpoint_store = CheckpointStore(isolated_data_dir / "checkpoints")
    agent.set_workspace(tmp_path)

    # Dead workflow_mode APIs fully removed in Faz 9B
    assert not hasattr(agent, "workflow_mode")
    assert not hasattr(agent, "set_workflow_mode")

    # Legacy chat JSON containing old workflow_mode field loads cleanly without errors
    legacy_chat = agent.chats_dir / "legacy_wf.json"
    legacy_chat.write_text(
        '{"chat_id": "legacy_wf", "title": "Legacy", "execution_mode": "Turbo", "workflow_mode": "Plan", "history": []}',
        encoding="utf-8",
    )
    agent.load_chat("legacy_wf")
    assert agent.execution_mode == "Turbo"
    assert not hasattr(agent, "workflow_mode")

    # Read-Only: mutating built-in and MCP tools stripped & blocked
    agent.set_execution_mode("Read-Only")
    ro_names = {s["name"] for s in agent.get_active_tool_specs()}
    assert "write_file" not in ro_names
    assert "search_replace_file" not in ro_names
    assert "execute_terminal" not in ro_names
    assert "mcp__sec__mutate" not in ro_names
    assert "read_file" in ro_names and "grep_files" in ro_names and "mcp__sec__inspect" in ro_names
    blocked = agent._execute_tool("write_file", {"file_path": "a.txt", "content": "x"})
    assert blocked["success"] is False and blocked.get("blocked_by_mode") == "Read-Only"
    blocked_mcp = agent._execute_tool("mcp__sec__mutate", {})
    assert blocked_mcp["success"] is False and blocked_mcp.get("blocked_by_mode") == "Read-Only"

    # Turbo: full built-in + MCP tool surface enabled
    agent.set_execution_mode("Turbo")
    turbo_names = {s["name"] for s in agent.get_active_tool_specs()}
    assert "write_file" in turbo_names and "search_replace_file" in turbo_names and "mcp__sec__mutate" in turbo_names
    sys_prompt = agent._build_system_prompt()
    assert "PLAN MODE" not in sys_prompt and "CORE MODE" not in sys_prompt


def test_cline_style_smart_context_compaction(isolated_data_dir):
    agent = OmniAgent(mock_ai=True)
    agent.checkpoint_store = CheckpointStore(isolated_data_dir / "checkpoints")
    agent.active_num_ctx = 4096

    big_tool_out = "Tool result:\n" + ("X" * 2500) + "\nEND_MARKER"
    agent.conversation_history = [
        {"role": "user", "content": "Refactor auth module"},
        {"role": "user", "content": big_tool_out},
        {"role": "assistant", "content": '{"tool": "patch_file", "parameters": {"file_path": "auth.py"}}'},
        {"role": "user", "content": "Keep going"},
        {"role": "assistant", "content": "Done step 1"},
        {"role": "user", "content": "Recent msg 1"},
        {"role": "assistant", "content": "Recent msg 2"},
        {"role": "user", "content": "Recent msg 3"},
        {"role": "assistant", "content": "Recent msg 4"},
    ]
    agent._manage_context()
    # Oversized older tool result must be compacted in-place
    assert "[compacted" in agent.conversation_history[1]["content"]
    assert "END_MARKER" in agent.conversation_history[1]["content"]

    # Now push past 24 messages to trigger Stage 2 summarization
    for i in range(20):
        agent.conversation_history.append({"role": "user", "content": f"Step {i}"})
    agent._manage_context()
    assert len(agent.conversation_history) == 7  # 1 summary + 6 recent preserved
    assert "[MEMORY SWEEPER" in agent.conversation_history[0]["content"]
