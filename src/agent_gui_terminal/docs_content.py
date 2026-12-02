"""Embedded agent docs & skill content so `agui docs` and `agui skill` always work offline."""

from __future__ import annotations

from pathlib import Path

SKILL_FALLBACK = r"""---
name: agent-gui-terminal
description: Drive isolated virtual desktop mini-GUIs (Xvfb + Openbox + noVNC + trycua cua-driver + Chrome) with strict exclusive agent leasing, shared logged-in sessions, and human-in-the-loop login handoff.
---

# agent-gui-terminal — Agent Operating Skill

You are an external agent (Antigravity, Codex, Claude Code, Cursor, etc.) driving lightweight isolated Linux mini-GUIs via `agui` CLI or `agui-mcp`. No LLM runs inside the GUIs; you are the driver.

## Golden Rules (Follow Strictly)

1. **Always identify yourself** with a unique `--agent <your-id>` (e.g. `codex-1`, `agy-research`, `claude-main`) or set `AGUI_AGENT_ID`.
2. **Inspect first, never hijack another agent's GUI**:
   - Run `agui ls --json` (or `agui ls --active --json`) first.
   - If a GUI has `status: "busy"` and a different `lease.agent_id`, **DO NOT** click/type/claim it. No two agents may ever share a GUI.
   - Spawn your own isolated GUI instead:
     ```bash
     agui spawn --agent <your-id> --from-master
     ```
3. **Never loop endlessly on Login / 2FA / CAPTCHA**:
   - If an app or site asks for credentials, 2FA, passkey, or CAPTCHA, immediately call:
     ```bash
     agui need-human <gui-name> --agent <your-id> --reason "Please log into GitHub in the browser"
     ```
   - Relay the returned `message_for_user` (with the live `novnc_url` and `agui attach <name>` command) to the user and **stop/wait** until the user completes it and clicks **hand back** (or runs `agui resume <name>`).
4. **Shared logged-in sessions**:
   - All workers spawned with `--from-master` automatically inherit logged-in Chrome sessions from `master`.
   - If the human just logged into a new site inside your worker, you can sync those cookies back to `master` with `agui sync-back <gui-name>`.
5. **Realtime Visual Observe -> Act -> Verify Loop (use both visual & structural CUA tools)**:
   - Act **one visual step at a time** (do not chain blind `open` + `type` + `click` in one command).
   - `agui open`, `agui click`, `agui type`, `agui key`, and `agui state` automatically print the focused `window:` geometry and live `--- screen ui ---` AT-SPI accessibility tree so you can read displayed text/values immediately (e.g. Calculator results).
   - `agui open` waits for the launched app window to map and gain focus before returning.
   - `agui shot <gui-name> -o screen.png` — capture a PNG screenshot (`1280x800` default) whenever visual layout inspection is needed.
   - `agui cua <gui-name> <tool-name> --args '{...}'` — invoke any native `trycua` `cua-driver` MCP tool directly on that GUI's `DISPLAY`.
   - Always verify the updated screen state and report the actual observed result back to the user.
   - Browser-use / Playwright agents can also attach directly to the GUI's `cdp_url` (`http://127.0.0.1:<cdp_port>`).
6. **Run & test apps inside the VM**:
   - `agui exec <gui-name> "npm run dev" --cwd /path/to/app --bg --agent <your-id>` — run dev servers or desktop GUI apps inside the VM's `DISPLAY` (Windows paths like `C:\proj` auto-translate on WSL2).
   - `agui exec <gui-name> "pytest -q" --cwd /path/to/app --agent <your-id>` — run commands/tests synchronously and capture stdout/stderr/exit_code.
   - `agui logs <gui-name>` — tail stdout/stderr logs of background apps.
   - Built-in apps: `agui open <gui-name> --app files|terminal|mousepad|galculator` or `--url http://127.0.0.1:5173`.
7. **Resource awareness on 1–2 GB VMs**:
   - Check `agui stats --json` or `resources` inside `agui ls --json` before spawning.
   - On `low_ram` hosts (`<= 2.2 GB` RAM), `agui` auto-enables `--lite` (`1024x640x16`, `nice`/`ionice`) and uses lightweight `webkit` (`badwolf`/`surf`, ~80 MB) or `chrome-lite` (~150 MB).
   - Never open a second headless browser (like T3 `preview_open`) on the same 1 GB VM to view `http://127.0.0.1:7800` — use `agui shot` or share the link for the user's own browser.
   - On HTTP `507 resource_pressure`, stop idle GUIs (`agui stop <name>`) instead of retrying.
8. **Self-update from GitHub**:
   - Whenever the user asks to update `agent-gui-terminal` / `agui`, run `agui update --json` (pulls latest GitHub commit, refreshes packages & skills, and restarts the daemon cleanly).
9. **Always clean up when done**:
   - Release your lease (`agui release <gui-name> --agent <your-id>`) or destroy the GUI (`agui stop <gui-name> --agent <your-id>`).
"""


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def get_skill_markdown() -> str:
    skill_path = _repo_root() / "skills" / "agent-gui-terminal" / "SKILL.md"
    if skill_path.exists():
        return skill_path.read_text(encoding="utf-8")
    return SKILL_FALLBACK


def get_docs_markdown() -> str:
    guide_path = _repo_root() / "docs" / "AGENT_GUIDE.md"
    if guide_path.exists():
        return guide_path.read_text(encoding="utf-8")
    return SKILL_FALLBACK
