# agent-gui-terminal (`agui`)

Lightweight, driver-only **multi-GUI virtual desktop orchestrator** for computer-use & browser-use agents — unified for **Windows Terminal (WSL2)**, **native Linux**, and **macOS**.

Spawn multiple isolated `1280×800` X11 mini-desktops (`Xvfb + Openbox + x11vnc + noVNC + Chrome + basic Linux apps + trycua cua-driver`) with **zero mouse stealing**, **strict exclusive agent leasing** (no two agents can ever collide on one GUI), **shared logged-in Chrome sessions**, **human-in-the-loop login handoff**, **in-terminal live control (`agui attach`)**, and an ultra-minimal **dark zinc real-time web grid**.

> **Driver-only by design:** No LLM runs inside any GUI. External agents (Antigravity, Codex, Claude Code, Cursor, or custom CUA loops) drive the GUIs via `agui` CLI, REST API, `agui-mcp`, Chrome CDP, or `trycua` `cua-driver`.

---

## Screenshots

### Minimal Dark Zinc Multi-GUI Live Dashboard (`http://127.0.0.1:7800`)
*3 concurrent isolated mini-GUIs: Chrome (`:101`, leased by `codex-1`), Mousepad + Galculator (`:102`, leased by `agy-2`), and GitHub login paused with `needs_human` handoff (`:103`, leased by `claude-3`), with low-CPU GPU-composited cursor glide & click-ripple overlays.*

![Minimal dark zinc live web dashboard](assets/dashboard-dark-zinc.png)

### Isolated Mini-GUIs (`1280×800`, CUA + Browser-Use Tuned)

| Browser-Use Mini-GUI (`:101`, Chrome + CDP + AT-SPI) | Desktop Apps Mini-GUI (`:102`, Mousepad + Galculator) |
| :---: | :---: |
| ![Chrome mini-GUI](assets/mini-gui-browser.png) | ![Desktop apps mini-GUI](assets/mini-gui-apps.png) |

---

## Single-Line Installation

### Windows (PowerShell / Windows Terminal + WSL2 Ubuntu)

```powershell
irm https://raw.githubusercontent.com/AliSharjeell/agent-gui-terminal/main/install.ps1 | iex
```

*(Private repo with GitHub CLI authenticated)*:
```powershell
gh api repos/AliSharjeell/agent-gui-terminal/contents/install.ps1 -H "Accept: application/vnd.github.raw" | iex
```

### Native Linux & macOS (bash / zsh)

```bash
curl -fsSL https://raw.githubusercontent.com/AliSharjeell/agent-gui-terminal/main/install.sh | bash
```

*(Private repo with GitHub CLI authenticated)*:
```bash
gh api repos/AliSharjeell/agent-gui-terminal/contents/install.sh -H "Accept: application/vnd.github.raw" | bash
```

| Platform | Runtime Backend |
| :--- | :--- |
| **Windows 10/11** | Native Windows Terminal `agui` CLI + auto-managed WSL2 Ubuntu Xvfb/Openbox/noVNC/`cua-driver` daemon |
| **Native Linux** | Direct host `Xvfb` + `Openbox` + `x11vnc` + `noVNC` + Chrome + `trycua` `cua-driver` (Debian/Ubuntu, Fedora, Arch) |
| **macOS** | Native macOS `agui` CLI + lightweight multi-arch Ubuntu container (`docker/Dockerfile`, works with OrbStack / Colima / Docker) + native `cua-driver` |

---

## Agent Prompt to Install & Drive

Paste this directly into **Antigravity (agy)**, **Codex**, **Claude Code**, or **Cursor**:

```text
Install and use `agent-gui-terminal` (`agui`) to control isolated virtual desktop mini-GUIs:

1. If `agui` is not installed yet, clone `https://github.com/AliSharjeell/agent-gui-terminal` and run the platform installer (`install.ps1` on Windows or `install.sh` on Linux/macOS).
2. Read the built-in agent skill first by running: `agui skill`
3. Always pass a unique `--agent <your-agent-id>` on every command.
4. Run `agui ls --json` before acting. Never touch a GUI owned by another agent — if occupied, spawn your own isolated GUI with `agui spawn --agent <your-agent-id> --from-master --json`.
5. Use `agui shot`, `agui state`, `agui cua <name> <tool>` (trycua cua-driver), `agui click`, `agui type`, `agui open`, or attach Playwright/browser-use to the GUI's `cdp_url`.
6. If any app or website requires login, 2FA, passkey, or CAPTCHA, immediately run `agui need-human <name> --agent <your-agent-id> --reason "Please log into <app>"` and return the live viewer link to the user so they can sign in and hand it back.
7. When done, run `agui release <name> --agent <your-agent-id>` or `agui stop <name> --agent <your-agent-id>`.
```

---

## Key Features

- **Strict Exclusive Multi-Agent Leasing**: Every GUI tracks `status` (`free` | `busy` | `needs_human`), `lease.agent_id`, and `last_action`. Attempts by a second agent return HTTP `409 Conflict` with instructions to spawn a fresh GUI — no two agents can ever share one GUI.
- **Real-Time Active Monitoring**:
  - `agui ls --active` lists only GUIs actively driven by agents or waiting on human input.
  - `agui view` opens the minimal dark zinc dashboard (`http://127.0.0.1:7800`) with `all` / `active` / `human` filters, live noVNC or low-CPU `mode: snap` tiles, and lightweight CSS cursor glide + click-ripple overlays.
- **Direct In-Terminal Live Control**: `agui attach <name>` (or `--sixel` for Windows Terminal 1.22+ / iTerm2 / WezTerm) streams the GUI right inside your terminal pane with mouse clicks, scroll, and keyboard forwarding (`Ctrl+]` to detach).
- **Shared Logged-in Browser Sessions**:
  - Run `agui master` once to log into your accounts in Chrome (`--password-store=basic`).
  - Every `agui spawn --from-master` fast-clones cookies, Local Storage, and IndexedDB in <1s while stripping caches and `SingletonLock`.
  - Push fresh logins back to `master` anytime via `agui sync-back <name>`.
- **`trycua` `cua-driver` + Browser-Use Ready**:
  - Each mini-GUI runs an isolated D-Bus + AT-SPI session so `trycua`'s Rust `cua-driver` exposes 60+ native desktop/accessibility tools (`agui state <name>`, `agui cua-doctor <name>`, `agui cua <name> <tool>`).
  - Chrome runs full-bleed at `1280×800` with `--force-renderer-accessibility` and a dedicated `cdp_url` (`http://127.0.0.1:922N`) per mini-GUI.
- **Human-in-the-Loop Login Handoff**: `agui need-human <name> --reason "Please log into GitHub"` pauses agent mutations (`423 Locked`), surfaces an amber banner in the dashboard, and returns a ready-to-share message + live link. Click **hand back** (or run `agui resume <name>`) to resume.
- **Built-in Agent Skills & Docs**: `agui skill`, `agui docs`, `skills/agent-gui-terminal/SKILL.md`, and `AGENTS.md` keep external agents from getting stuck.
- **Basic Linux Desktop Apps Included**: Test non-browser CUA workflows immediately with `galculator`, `mousepad`, `xterm`, `xcalc`, and `xclock`.

---

## CLI Quick Reference

```bash
agui health                                         # Daemon & trycua cua-driver status
agui master                                         # Start/open persistent master login GUI (:100)
agui spawn --agent codex-1 --from-master            # Spawn isolated pre-logged-in GUI (:101+)
agui ls                                             # List all mini-GUIs, leases, CDP & live URLs
agui ls --active                                    # List only actively used / needs-human GUIs
agui view                                           # Open minimal dark-zinc live web dashboard
agui view --pop                                     # Open dashboard in a borderless app window
agui attach <name> [--sixel]                        # Watch & click/type directly inside terminal
agui open <name> --url https://github.com -a codex-1
agui open <name> --app galculator -a codex-1        # Launch basic desktop app (mousepad, xterm, xcalc)
agui shot <name> -o frame.png                       # Capture 1280x800 PNG screenshot
agui click <name> 640 400 -a codex-1                # Smooth cursor glide + click
agui type <name> "hello" --enter -a codex-1         # Type text
agui state <name>                                   # Windows, cursor & trycua cua-driver tools
agui cua <name> list_windows -a codex-1             # Call any native trycua cua-driver tool
agui need-human <name> -a codex-1 -r "Log into X"   # Request human login/2FA handoff
agui resume <name>                                  # Hand GUI back to agent
agui sync-back <name>                               # Copy fresh worker cookies back to master
agui release <name> -a codex-1                      # Release exclusive lease
agui stop <name> -a codex-1                         # Destroy mini-GUI
agui skill / agui docs                              # Print embedded agent skill & docs
```

---

## MCP Server Configuration (`agui-mcp`)

Add to Antigravity, Codex, Claude Code, or Cursor MCP config:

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

---

## Development & Tests

```bash
pytest -v
```

See [docs/AGENT_GUIDE.md](docs/AGENT_GUIDE.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), and [skills/agent-gui-terminal/SKILL.md](skills/agent-gui-terminal/SKILL.md).

## License

[MIT](LICENSE)
