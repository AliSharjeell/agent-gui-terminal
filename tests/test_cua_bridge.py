"""Unit tests for trycua/cua bridge helpers and semantic_v2 browser formatting."""

from __future__ import annotations

from agent_gui_terminal.cua_bridge import (
    extract_cua_structured,
    extract_cua_text,
    format_browser_semantic_v2,
)


def test_format_browser_semantic_v2_filters_noise_and_formats_refs():
    structured = {
        "page": {"title": "GitHub", "url": "https://github.com"},
        "refs": [
            {"ref": "p1:0", "role": "generic", "name": None, "actions": ["click"], "visibility": "in_viewport"},
            {"ref": "p1:1", "role": "textbox", "name": "Search GitHub", "value": "", "actions": ["click", "type"], "visibility": "in_viewport"},
            {"ref": "p1:2", "role": "button", "name": "Sign in", "actions": ["click"], "visibility": "offscreen"},
        ],
        "content_refs": [
            {"ref": "p1:10", "role": "rootwebarea", "name": "GitHub"},
            {"ref": "p1:11", "role": "heading", "name": "Build and ship software"},
        ],
    }
    summary = format_browser_semantic_v2(structured)
    assert "page: GitHub | https://github.com" in summary
    assert "[p1:0]" not in summary
    assert '[p1:1] textbox "Search GitHub" [click,type]' in summary
    assert '[p1:2] button "Sign in" [click] (offscreen)' in summary
    assert "- (heading) Build and ship software" in summary


def test_extract_cua_helpers():
    resp = {
        "result": {
            "content": [{"type": "text", "text": "Clicked element [15]"}],
            "structuredContent": {"status": "ok", "target_id": "bt-123"},
        }
    }
    assert extract_cua_text(resp) == "Clicked element [15]"
    assert extract_cua_structured(resp) == {"status": "ok", "target_id": "bt-123"}
