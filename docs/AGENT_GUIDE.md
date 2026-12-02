# Agent Operating Guide (`agui docs`)

This guide is embedded directly inside the CLI (`agui docs` / `agui skill`) so any external computer-use or coding agent can orient itself without getting stuck.

## Quick Lifecycle

| Step | Command |
| :--- | :--- |
| Check active GUIs | `agui ls --json` or `agui ls --active --json` |
| Spawn isolated GUI | `agui spawn --agent codex-1 --from-master --json` |
| Open URL in Chrome | `agui open <name> --url https://example.com --agent codex-1` |
| Open test desktop app | `agui open <name> --app files --agent codex-1` (`terminal`, `mousepad`, `galculator`) |
| Run app / tests in VM | `agui exec <name> "npm run dev" --cwd /path/to/app --bg --agent codex-1` |
| Tail VM app logs | `agui logs <name>` |
| Hyprland tile / fullscreen | `agui window <name> tile -a codex-1` / `agui window <name> fullscreen -a codex-1` |
| Inspect browser DOM (`semantic_v2`) | `agui browser-state <name>` (`--query "search"`) |
| Grounded browser click / type / nav | `agui browser-click <name> p1:14` / `agui browser-type <name> p1:14 "hi" --enter` / `agui browser-nav <name> https://...` |
| Grounded native element click / fill | `agui click <name> --el s00000001:14` / `agui set-value <name> s00000001:11 "text"` |
| Zoom region / OCR parse / verify | `agui zoom <name> 100 100 500 400 -o zoom.jpg` / `agui parse <name>` / `agui verify <name> '[...]'` |
| Capture screenshot | `agui shot <name> -o frame.png` |
| Inspect windows + `trycua` | `agui state <name>` |
| Call `trycua` driver tool | `agui cua <name> get_desktop_state --agent codex-1` |
| Smooth click / type / key | `agui click <name> 640 400 --agent codex-1` / `agui type <name> "hi" --enter --agent codex-1` |
| Ask user to log in | `agui need-human <name> --agent codex-1 --reason "Please sign into Gmail"` |
| Sync new login to master | `agui sync-back <name>` |
| Update from GitHub | `agui update` (`--setup` to also refresh OS deps) |
| Release or destroy GUI | `agui release <name> --agent codex-1` / `agui stop <name> --agent codex-1` |

## Realtime Visual Observe -> Act -> Verify Loop

- **Act one visual step at a time**: Avoid chaining `agui open` + `agui type` + `agui click` blindly in one shell command. Let each action execute so the user watches live cursor glide, typing cadence, and window focus in real time.
- **Read instant live UI feedback**: `agui open`, `agui click`, `agui type`, `agui key`, and `agui state` automatically return the active `window:` geometry and `--- screen ui ---` AT-SPI accessibility tree (buttons, inputs, labels, and live computed values such as a calculator result).
- **Inspect screenshots when needed**: Run `agui shot <name> -o frame.png` and inspect the image whenever visual layout or web content isn't captured in `--- screen ui ---`.
- **Always report observed results**: Read the live UI output (or screenshot) and report the actual visible result back to the user instead of assuming the action succeeded.

## Exclusive Leasing & Error Codes

- **HTTP 409 / Exit Code 2 (`lease_conflict`)**: Another agent holds an active lease on this GUI. Do **not** retry or force-release it. Spawn your own GUI via `agui spawn --agent <your-id> --from-master`.
- **HTTP 423 / Exit Code 2 (`needs_human`)**: The GUI is paused waiting for the human user to complete login / 2FA / CAPTCHA. Wait until `agui ls --json` shows `status: "busy"` again (after the user clicks **hand back** or runs `agui resume <name>`).

## Connecting via MCP (`agui-mcp`)

Register `agui-mcp` (or `agui mcp`) as a `stdio` MCP server in Antigravity, Codex, Claude Code, or Cursor:

```json
{
  "mcpServers": {
    "agent-gui-terminal": {
      "command": "agui",
      "args": ["mcp"]
    }
  }
}
```

Available MCP tools: `gui_get_skill`, `gui_resources`, `gui_list`, `gui_spawn`, `gui_claim`, `gui_release`, `gui_stop`, `gui_screenshot`, `gui_state`, `gui_click`, `gui_move`, `gui_type`, `gui_key`, `gui_scroll`, `gui_open`, `gui_exec`, `gui_logs`, `gui_window`, `gui_need_human`, `gui_cua_tool`.
