"""Stdio Model Context Protocol (MCP) server for agent-gui-terminal.

Exposes driver-only multi-GUI orchestration, exclusive agent leasing, smooth CUA
primitives, trycua cua-driver forwarding, and human-in-the-loop handoff to any
external MCP agent (Antigravity, Codex, Claude Code, Cursor, etc.).
"""

from __future__ import annotations

import base64
import json
import sys
from typing import Any

import httpx

from . import __version__
from .config import DAEMON_URL
from .docs_content import get_skill_markdown

TOOLS: list[dict[str, Any]] = [
    {
        "name": "gui_get_skill",
        "description": "Read the agent-gui-terminal operating manual and locking rules before driving GUIs.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "gui_resources",
        "description": "Inspect live host RAM, swap, CPU load, per-GUI RSS usage, and safe browser/concurrency recommendations before spawning mini-GUIs.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "gui_list",
        "description": "List all mini-GUIs (with per-GUI RAM usage, exclusive owner, status, CDP & noVNC URLs) plus host resource headroom.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "active_only": {"type": "boolean", "default": False},
                "needs_human": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "gui_spawn",
        "description": "Create a new isolated mini-GUI exclusively leased to your agent_id. Auto-adapts to low-RAM hosts (lite mode + webkit/chrome-lite) and enforces OOM guardrails.",
        "inputSchema": {
            "type": "object",
            "required": ["agent_id"],
            "properties": {
                "agent_id": {"type": "string", "description": "Your unique agent identifier."},
                "name": {"type": "string", "description": "Optional GUI name."},
                "from_master": {"type": "boolean", "default": True},
                "browser": {
                    "type": "string",
                    "enum": ["auto", "chrome", "chrome-lite", "webkit", "netsurf", "none"],
                    "default": "auto",
                    "description": "Browser engine ('auto' picks webkit/chrome-lite on <=2.2 GB RAM hosts).",
                },
                "lite": {"type": "boolean", "description": "Low-RAM 1024x640x16 desktop mode with nice/ionice (auto-enabled on low-RAM hosts)."},
                "force_low_ram": {"type": "boolean", "default": False},
                "url": {"type": "string", "description": "Optional initial URL to open."},
                "app": {"type": "string", "description": "Optional Linux desktop app to launch (galculator, mousepad, xterm, xcalc)."},
                "width": {"type": "integer", "default": 1280},
                "height": {"type": "integer", "default": 800},
            },
        },
    },
    {
        "name": "gui_claim",
        "description": "Acquire an exclusive lease on a free mini-GUI. Fails if another agent owns it.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "agent_id"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_release",
        "description": "Release your exclusive lease on a mini-GUI when finished.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "agent_id"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_stop",
        "description": "Stop and remove a mini-GUI you own.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "agent_id"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_screenshot",
        "description": "Capture a live PNG screenshot of a mini-GUI.",
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {"name": {"type": "string"}},
        },
    },
    {
        "name": "gui_state",
        "description": "Inspect open windows, cursor location, and available trycua cua-driver tools for a mini-GUI.",
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {"name": {"type": "string"}},
        },
    },
    {
        "name": "gui_click",
        "description": "Click an AT-SPI element by element_token (preferred, e.g. s00000001:14) or smoothly click at (x, y) inside a mini-GUI.",
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
                "element_token": {"type": "string", "description": "Preferred AT-SPI token <snapshot_id>:<row> from gui_state or previous action."},
                "pid": {"type": "integer"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "middle", "right"], "default": "left"},
                "clicks": {"type": "integer", "default": 1},
            },
        },
    },
    {
        "name": "gui_set_value",
        "description": "Atomically set the text value of an AT-SPI input element by element_token via trycua.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "element_token", "value"],
            "properties": {
                "name": {"type": "string"},
                "element_token": {"type": "string"},
                "value": {"type": "string"},
                "pid": {"type": "integer"},
                "agent_id": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_run_steps",
        "description": "Execute a multi-step atomic trycua run_steps sequence in one round-trip.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "steps"],
            "properties": {
                "name": {"type": "string"},
                "steps": {"type": "array", "items": {"type": "object"}},
                "observe": {"type": "object"},
                "agent_id": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_verify",
        "description": "Deterministically verify UI predicates against the focused window via trycua verify_state.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "expect"],
            "properties": {
                "name": {"type": "string"},
                "expect": {"type": "array", "items": {"type": "object"}},
                "pid": {"type": "integer"},
                "window_id": {"type": "integer"},
            },
        },
    },
    {
        "name": "gui_zoom",
        "description": "Capture a padded high-clarity JPEG crop of region (x1,y1)-(x2,y2) for detailed visual inspection.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "x1", "y1", "x2", "y2"],
            "properties": {
                "name": {"type": "string"},
                "x1": {"type": "number"},
                "y1": {"type": "number"},
                "x2": {"type": "number"},
                "y2": {"type": "number"},
                "pid": {"type": "integer"},
                "window_id": {"type": "integer"},
            },
        },
    },
    {
        "name": "gui_parse_screen",
        "description": "Parse the desktop screenshot into OCR text and icon regions via trycua parse_visual_regions.",
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {"name": {"type": "string"}},
        },
    },
    {
        "name": "gui_browser_state",
        "description": "Inspect the mini-GUI's Chrome tab via trycua semantic_v2 and return typed interactive DOM refs (p1:0, p1:14, ...).",
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {"type": "string"},
                "query": {"type": "string"},
                "max_refs": {"type": "integer", "default": 60},
            },
        },
    },
    {
        "name": "gui_browser_click",
        "description": "Click a browser ref. Default trusted. Only request dom_event for a verified target and check the resulting page.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "ref"],
            "properties": {
                "name": {"type": "string"},
                "ref": {"type": "string"},
                "input_route": {"type": "string", "enum": ["trusted", "dom_event"], "default": "trusted"},
                "agent_id": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_browser_type",
        "description": "Type into a semantic_v2 browser ref (e.g. search box p1:14) inside the mini-GUI's Chrome tab.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "ref", "text"],
            "properties": {
                "name": {"type": "string"},
                "ref": {"type": "string"},
                "text": {"type": "string"},
                "replace": {"type": "boolean", "default": False},
                "enter": {"type": "boolean", "default": False},
                "agent_id": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_browser_navigate",
        "description": "Navigate the mini-GUI's bound Chrome tab to a URL and return fresh semantic_v2 refs.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "url"],
            "properties": {
                "name": {"type": "string"},
                "url": {"type": "string"},
                "agent_id": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_move",
        "description": "Smoothly move the cursor to (x, y) inside a mini-GUI you own.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "agent_id", "x", "y"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
            },
        },
    },
    {
        "name": "gui_type",
        "description": "Type text into the focused element of a mini-GUI you own.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "agent_id", "text"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
                "text": {"type": "string"},
                "enter": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "gui_key",
        "description": "Send an X11 key or shortcut (e.g. Return, ctrl+l, Escape) to a mini-GUI you own.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "agent_id", "keys"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
                "keys": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_scroll",
        "description": "Scroll inside a mini-GUI you own (negative delta_y scrolls down).",
        "inputSchema": {
            "type": "object",
            "required": ["name", "agent_id", "delta_y"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
                "delta_y": {"type": "integer"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
            },
        },
    },
    {
        "name": "gui_open",
        "description": "Open a URL in Chrome or launch a basic desktop app (files, terminal, mousepad, galculator) or custom command in a mini-GUI.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "agent_id"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
                "url": {"type": "string"},
                "app": {"type": "string"},
                "command": {"type": "string"},
                "cwd": {"type": "string", "description": "Optional working directory (Windows paths auto-translate to /mnt/<drive> on WSL2)."},
            },
        },
    },
    {
        "name": "gui_exec",
        "description": "Run a shell command, launch a desktop/web app, or run tests inside a mini-GUI's isolated X11 + D-Bus environment. Supports synchronous stdout/stderr/exit_code or background=true for dev servers & GUI apps.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "agent_id", "command"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
                "command": {"type": "string", "description": "Shell command to run inside the mini-GUI (e.g. 'npm run dev', 'python3 app.py', 'pytest -q')."},
                "cwd": {"type": "string", "description": "Optional working directory (Windows paths auto-translate to /mnt/<drive> on WSL2)."},
                "background": {"type": "boolean", "default": False, "description": "Run detached in background and return PID + log path (for GUI apps and dev servers)."},
                "timeout": {"type": "number", "default": 60, "description": "Timeout in seconds for synchronous commands (1-600)."},
                "env": {"type": "object", "default": {}, "description": "Optional extra environment variables."},
            },
        },
    },
    {
        "name": "gui_logs",
        "description": "Inspect stdout/stderr log tail of background apps, dev servers, or desktop processes running inside a mini-GUI.",
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {"type": "string"},
                "proc": {"type": "string", "description": "Optional process/log name filter (defaults to most recently updated log)."},
                "lines": {"type": "integer", "default": 80},
            },
        },
    },
    {
        "name": "gui_need_human",
        "description": "Pause automation and ask the human user to log into an app/browser, complete 2FA, or solve a CAPTCHA. Returns the live viewer URL to show the user.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "agent_id", "reason"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
                "reason": {"type": "string"},
                "app_or_url": {"type": "string"},
            },
        },
    },
    {
        "name": "gui_cua_tool",
        "description": "Invoke any native trycua cua-driver MCP tool (e.g. get_desktop_state, get_window_state) scoped to a mini-GUI's X11 DISPLAY.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "agent_id", "tool"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
                "tool": {"type": "string"},
                "arguments": {"type": "object", "default": {}},
            },
        },
    },
    {
        "name": "gui_window",
        "description": "Hyprland-style window tiling and fullscreen control: tile (auto master-stack/grid with gaps), fullscreen, unfullscreen, maximize, left, right, focus, close.",
        "inputSchema": {
            "type": "object",
            "required": ["name", "agent_id", "action"],
            "properties": {
                "name": {"type": "string"},
                "agent_id": {"type": "string"},
                "action": {
                    "type": "string",
                    "enum": ["tile", "fullscreen", "unfullscreen", "maximize", "left", "right", "focus", "close"],
                },
                "title": {"type": "string"},
                "window_id": {"type": "string"},
                "gap": {"type": "integer", "default": 10},
            },
        },
    },
]


def _handle_tool_call(client: httpx.Client, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    if tool_name == "gui_get_skill":
        return {"content": [{"type": "text", "text": get_skill_markdown()}]}

    if tool_name == "gui_screenshot":
        resp = client.get(f"/api/guis/{args['name']}/screenshot", params={"fmt": "png"})
        if resp.status_code != 200:
            return {"isError": True, "content": [{"type": "text", "text": resp.text}]}
        b64 = base64.b64encode(resp.content).decode("ascii")
        return {
            "content": [
                {"type": "image", "data": b64, "mimeType": "image/png"},
                {"type": "text", "text": f"Captured screenshot of '{args['name']}' ({len(resp.content)} bytes)."},
            ]
        }

    if tool_name == "gui_zoom":
        resp = client.post(
            f"/api/guis/{args['name']}/zoom",
            json={
                "x1": args["x1"],
                "y1": args["y1"],
                "x2": args["x2"],
                "y2": args["y2"],
                "pid": args.get("pid"),
                "window_id": args.get("window_id"),
            },
        )
        if resp.status_code != 200:
            return {"isError": True, "content": [{"type": "text", "text": resp.text}]}
        b64 = base64.b64encode(resp.content).decode("ascii")
        return {
            "content": [
                {"type": "image", "data": b64, "mimeType": "image/jpeg"},
                {"type": "text", "text": f"Captured zoomed crop of '{args['name']}' ({len(resp.content)} bytes)."},
            ]
        }

    method = "POST"
    path = ""
    payload: dict[str, Any] | None = None
    params: dict[str, Any] | None = None

    if tool_name == "gui_resources":
        method = "GET"
        path = "/api/resources"
    elif tool_name == "gui_list":
        method = "GET"
        path = "/api/guis"
        params = {
            "active_only": args.get("active_only", False),
            "needs_human": args.get("needs_human", False),
        }
    elif tool_name == "gui_spawn":
        path = "/api/guis"
        browser_eng = args.get("browser", "auto")
        payload = {
            "name": args.get("name"),
            "agent_id": args["agent_id"],
            "from_master": args.get("from_master", True),
            "launch_browser": (not bool(args.get("app"))) and browser_eng != "none",
            "browser": browser_eng,
            "lite": args.get("lite"),
            "force_low_ram": bool(args.get("force_low_ram", False)),
            "url": args.get("url"),
            "app": args.get("app"),
            "width": args.get("width", 1280),
            "height": args.get("height", 800),
        }
    elif tool_name == "gui_claim":
        path = f"/api/guis/{args['name']}/claim"
        payload = {"agent_id": args["agent_id"]}
    elif tool_name == "gui_release":
        path = f"/api/guis/{args['name']}/release"
        payload = {"agent_id": args["agent_id"]}
    elif tool_name == "gui_stop":
        method = "DELETE"
        path = f"/api/guis/{args['name']}"
        params = {"agent_id": args["agent_id"]}
    elif tool_name == "gui_state":
        method = "GET"
        path = f"/api/guis/{args['name']}/state"
    elif tool_name == "gui_click":
        path = f"/api/guis/{args['name']}/click"
        payload = {
            "x": args.get("x"),
            "y": args.get("y"),
            "element_token": args.get("element_token"),
            "pid": args.get("pid"),
            "button": args.get("button", "left"),
            "clicks": args.get("clicks", 1),
            "agent_id": args.get("agent_id"),
            "smooth": True,
        }
    elif tool_name == "gui_set_value":
        path = f"/api/guis/{args['name']}/set-value"
        payload = {
            "element_token": args["element_token"],
            "value": args["value"],
            "pid": args.get("pid"),
            "agent_id": args.get("agent_id"),
        }
    elif tool_name == "gui_run_steps":
        path = f"/api/guis/{args['name']}/steps"
        payload = {
            "steps": args["steps"],
            "observe": args.get("observe"),
            "agent_id": args.get("agent_id"),
        }
    elif tool_name == "gui_verify":
        path = f"/api/guis/{args['name']}/verify"
        payload = {
            "expect": args["expect"],
            "pid": args.get("pid"),
            "window_id": args.get("window_id"),
        }
    elif tool_name == "gui_parse_screen":
        method = "GET"
        path = f"/api/guis/{args['name']}/parse"
    elif tool_name == "gui_browser_state":
        method = "GET"
        path = f"/api/guis/{args['name']}/browser/state"
        params = {"query": args.get("query"), "max_refs": int(args.get("max_refs", 60))}
    elif tool_name == "gui_browser_click":
        path = f"/api/guis/{args['name']}/browser/click"
        payload = {"ref": args["ref"], "input_route": args.get("input_route", "trusted"), "agent_id": args.get("agent_id")}
    elif tool_name == "gui_browser_type":
        path = f"/api/guis/{args['name']}/browser/type"
        payload = {
            "ref": args["ref"],
            "text": args["text"],
            "replace": bool(args.get("replace", False)),
            "enter": bool(args.get("enter", False)),
            "agent_id": args.get("agent_id"),
        }
    elif tool_name == "gui_browser_navigate":
        path = f"/api/guis/{args['name']}/browser/navigate"
        payload = {"url": args["url"], "agent_id": args.get("agent_id")}
    elif tool_name == "gui_move":
        path = f"/api/guis/{args['name']}/move"
        payload = {"x": args["x"], "y": args["y"], "agent_id": args["agent_id"], "smooth": True}
    elif tool_name == "gui_type":
        path = f"/api/guis/{args['name']}/type"
        payload = {"text": args["text"], "enter": args.get("enter", False), "agent_id": args["agent_id"]}
    elif tool_name == "gui_key":
        path = f"/api/guis/{args['name']}/key"
        payload = {"keys": args["keys"], "agent_id": args["agent_id"]}
    elif tool_name == "gui_scroll":
        path = f"/api/guis/{args['name']}/scroll"
        payload = {
            "delta_y": args["delta_y"],
            "x": args.get("x"),
            "y": args.get("y"),
            "agent_id": args["agent_id"],
        }
    elif tool_name == "gui_open":
        path = f"/api/guis/{args['name']}/open"
        payload = {
            "url": args.get("url"),
            "app": args.get("app"),
            "command": args.get("command"),
            "cwd": args.get("cwd"),
            "agent_id": args["agent_id"],
        }
    elif tool_name == "gui_exec":
        path = f"/api/guis/{args['name']}/exec"
        payload = {
            "command": args["command"],
            "cwd": args.get("cwd"),
            "background": bool(args.get("background", False)),
            "timeout": float(args.get("timeout", 60.0)),
            "env": args.get("env") or {},
            "agent_id": args["agent_id"],
        }
    elif tool_name == "gui_logs":
        method = "GET"
        path = f"/api/guis/{args['name']}/logs"
        params = {
            "proc": args.get("proc"),
            "lines": int(args.get("lines", 80)),
        }
    elif tool_name == "gui_need_human":
        path = f"/api/guis/{args['name']}/need-human"
        payload = {
            "reason": args["reason"],
            "agent_id": args["agent_id"],
            "app_or_url": args.get("app_or_url"),
        }
    elif tool_name == "gui_cua_tool":
        path = f"/api/guis/{args['name']}/cua-tool"
        payload = {
            "tool": args["tool"],
            "arguments": args.get("arguments", {}),
            "agent_id": args["agent_id"],
        }
    elif tool_name == "gui_window":
        path = f"/api/guis/{args['name']}/window"
        payload = {
            "action": args["action"],
            "title": args.get("title"),
            "window_id": args.get("window_id"),
            "gap": args.get("gap", 10),
            "agent_id": args["agent_id"],
        }
    else:
        return {"isError": True, "content": [{"type": "text", "text": f"Unknown tool: {tool_name}"}]}

    req_timeout = 30.0
    if tool_name == "gui_exec" and payload and not payload.get("background"):
        req_timeout = max(30.0, float(payload.get("timeout", 60.0)) + 15.0)
    resp = client.request(method, path, json=payload, params=params, timeout=req_timeout)
    text = resp.text
    try:
        text = json.dumps(resp.json(), indent=2)
    except Exception:
        pass
    return {"isError": resp.status_code >= 400, "content": [{"type": "text", "text": text}]}


def run_mcp_stdio() -> None:
    """Serve JSON-RPC 2.0 MCP messages over stdin/stdout."""
    client = httpx.Client(base_url=DAEMON_URL, timeout=30.0)
    try:
        for raw_line in sys.stdin:
            line = raw_line.lstrip("\ufeff").strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                continue

            req_id = req.get("id")
            method = req.get("method", "")
            params = req.get("params") or {}

            if method == "notifications/initialized":
                continue

            if method == "initialize":
                result = {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "agent-gui-terminal", "version": __version__},
                }
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                result = _handle_tool_call(client, params.get("name", ""), params.get("arguments") or {})
            elif method == "ping":
                result = {}
            else:
                if req_id is not None:
                    err = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32601, "message": f"Method not found: {method}"},
                    }
                    sys.stdout.write(json.dumps(err) + "\n")
                    sys.stdout.flush()
                continue

            if req_id is not None:
                resp_obj = {"jsonrpc": "2.0", "id": req_id, "result": result}
                sys.stdout.write(json.dumps(resp_obj) + "\n")
                sys.stdout.flush()
    finally:
        client.close()


def main() -> None:
    run_mcp_stdio()


if __name__ == "__main__":
    main()
