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


def test_menu_after_long_page_is_visible_with_original_refs_in_a_small_budget():
    refs = [{"ref": f"p4:{i}", "role": "button", "name": f"Action {i}"} for i in range(100)]
    refs += [
        {"ref": "p4:101", "role": "menuitem", "name": "Offscreen", "visibility": "offscreen"},
        {"ref": "p4:102", "role": "menuitem", "name": "Save"},
        {"ref": "p4:103", "role": "menuitem", "name": "Invite the profile owner to connect"},
        {"ref": "p4:104", "role": "statictext", "name": "Connect"},
    ]
    summary = format_browser_semantic_v2({"refs": refs}, max_refs=3)
    assert '[p4:103] menuitem "Invite the profile owner to connect"' in summary
    assert summary.index("p4:102") < summary.index("p4:0")
    assert "p4:101" not in summary
    assert "3/104" in summary and "--query" in summary


def test_extract_cua_helpers():
    resp = {
        "result": {
            "content": [{"type": "text", "text": "Clicked element [15]"}],
            "structuredContent": {"status": "ok", "target_id": "bt-123"},
        }
    }
    assert extract_cua_text(resp) == "Clicked element [15]"
    assert extract_cua_structured(resp) == {"status": "ok", "target_id": "bt-123"}
