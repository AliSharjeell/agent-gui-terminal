"""Unit tests for the stdio MCP server (JSON-RPC 2.0, tool schema, and skill retrieval)."""

from __future__ import annotations

import httpx

from agent_gui_terminal.mcp_server import TOOLS, _handle_tool_call


def test_mcp_tool_catalog_covers_core_cua_and_locking_tools():
    names = {t["name"] for t in TOOLS}
    expected = {
        "gui_get_skill",
        "gui_resources",
        "gui_list",
        "gui_spawn",
        "gui_claim",
        "gui_release",
        "gui_stop",
        "gui_screenshot",
        "gui_state",
        "gui_click",
        "gui_move",
        "gui_type",
        "gui_key",
        "gui_scroll",
        "gui_open",
        "gui_exec",
        "gui_logs",
        "gui_window",
        "gui_need_human",
        "gui_cua_tool",
    }
    assert expected.issubset(names)


def test_mcp_gui_get_skill_works_offline():
    client = httpx.Client(base_url="http://127.0.0.1:7800")
    try:
        res = _handle_tool_call(client, "gui_get_skill", {})
        text = res["content"][0]["text"]
        assert "agent-gui-terminal" in text
        assert "need-human" in text
        assert "agui exec" in text
        assert "agui update" in text
    finally:
        client.close()
