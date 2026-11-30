<h1 align="center">agent-gui-terminal (<code>agui</code>)</h1>

<p align="center">
Spawn isolated Linux mini-OS desktops from your terminal driven by AI agents to perform tasks — built for <strong>Windows (WSL2)</strong>, <strong>native Linux</strong>, and <strong>macOS</strong>.<br/>
Watch 6+ agents drive Chrome and desktop apps live in a minimal dark zinc grid, control them inside your terminal, tile windows Hyprland-style, and share logged-in sessions with zero mouse stealing.
</p>

<p align="center">
  <img src="assets/agent-grid-demo.gif" width="100%" alt="6 concurrent mini-OS GUIs driven live by agents in minimal dark zinc grid" />
  <br/>
  <sub>Live 3×2 multi-agent grid: 6 isolated mini-GUIs running Chrome, Mousepad, Galculator, Files, Terminal, and a human-in-the-loop GitHub login with smooth low-CPU cursor glide &amp; click-ripple overlays</sub>
</p>

> **Driver-only by design:** No LLM runs inside any GUI. External agents (Antigravity, Codex, Claude Code, Cursor, or custom CUA loops) drive the desktops via `agui` CLI, REST API, `agui-mcp`, Chrome CDP, or `trycua` `cua-driver`.

---

## What Can You Use This For?

Think of `agui` as **tiny invisible computers inside your computer (or a $0 cloud server)** that AI agents can see, click, and type on — while you watch every cursor move live like a Mission Control wall.

- **A $0/month Always-On Cloud AI Computer (`T3 Code` + Oracle Free 1 GB VM + `agui`):** Oracle's Always Free 1 GB AMD VM is easy to claim, costs nothing, and has no monitor — just a black terminal. Add a 2 GB swapfile, install `agui`, and link it to **T3 Code**. Now your AI agents have a 24/7 cloud computer with real Chrome and apps even while your laptop is shut.
- **Self-Host Your Own $0 Cloud Browser Fleet (Skip $100/mo Browser APIs):** Put `agui` on a free 24 GB Oracle ARM VM or a $5 VPS over Tailscale and run **20+ isolated, watchable, CDP-ready cloud browsers** instead of paying per-minute for hosted browser sandboxes.
- **A 6-Agent "Mission Control" Wall — Zero Mouse Stealing:** Don't sit frozen watching one AI hijack your mouse. Spin up 6 mini-desktops side-by-side in the dark zinc grid while you keep gaming or coding: one agent compares flights across 5 sites, one tests your web app, one updates Notion, and another organizes files — every agent locked to its own screen so they never collide.
- **"Log In Once, Tap 2FA in 3 Seconds, Walk Away":** Sign into your accounts once in `master` and every new agent starts logged in. Hit a passkey, bank OTP, or *"click all the traffic lights"* CAPTCHA? The agent pauses, sends you a live link, you solve it in 3 seconds, click **hand back**, and it finishes the task.
- **Use Chrome Right Inside Your Terminal Split Pane (`agui attach`):** Put your coding agent on the left pane of Windows Terminal and the live mini-GUI **inside the right pane** (real pixels via Sixel + mouse clicks). Click around a browser over SSH without ever leaving your terminal.
- **Give Any API-less Website a Brain:** School portals, airline check-ins, shipping labels, government forms, and clunky admin dashboards don't have APIs and block bare scrapers. Because `agui` runs real Chrome on a real desktop with smooth cursor glide, agents just use them like a human.
- **Parallel Multi-User QA Testing:** Tell Antigravity, Codex, or Claude Code: *"Spawn 4 mini-desktops, open my app as 4 different users, test checkout at the same time, and screenshot anything broken."* Each GUI exposes both **Chrome CDP** and **`trycua` accessibility trees** so agents see pixels and UI elements together.
- **Disposable Burner Desktops for Messy Work:** Keep AI agents completely away from your personal browser, bookmarks, and host files. Let an agent open 40 tabs or inspect unfamiliar pages inside an isolated mini-OS, then wipe it cleanly in one command (`agui stop <name>`).

---

## Single-Line Installation

### Windows (PowerShell / Windows Terminal + WSL2 Ubuntu)
```powershell
irm https://raw.githubusercontent.com/AliSharjeell/agent-gui-terminal/main/install.ps1 | iex
```

### Native Linux & macOS (Terminal)
```bash
curl -fsSL https://raw.githubusercontent.com/AliSharjeell/agent-gui-terminal/main/install.sh | bash
```

Once installed, just type **`agui`** in any terminal for the interactive **Easy Mode Control Center** (↑/↓ arrows + single-key actions — no flags to memorize!).

| Platform | Runtime Backend |
| :--- | :--- |
| **Windows 10/11** | Native Windows Terminal `agui` CLI + auto-managed WSL2 Ubuntu `Xvfb`/Openbox/noVNC/`cua-driver` daemon |
| **Native Linux** | Direct host `Xvfb` + `AguiDark` Openbox + macOS bar & Papirus dock (`tint2`) + `noVNC` + Chrome + `trycua` `cua-driver` |
| **macOS** | Native macOS `agui` CLI + lightweight multi-arch Ubuntu runtime container (`docker/Dockerfile`, OrbStack / Colima / Docker) + native `cua-driver` |

---

## Agent Prompt to Install & Drive

Paste this directly into **Antigravity (agy)**, **Codex**, **Claude Code**, or **Cursor**:

```text
Install and use `agent-gui-terminal` (`agui`) to control isolated virtual desktop mini-GUIs:

1. If `agui` is not installed yet, clone `https://github.com/AliSharjeell/agent-gui-terminal` and run the platform installer (`install.ps1` on Windows or `install.sh` on Linux/macOS).
2. Read the built-in agent skill first by running: `agui skill`
3. Always pass a unique `--agent <your-agent-id>` on every command.
4. Run `agui ls --json` before acting. Never touch a GUI owned by another agent — if occupied, spawn your own isolated GUI with `agui spawn --agent <your-agent-id> --from-master --json`.
5. Use `agui shot`, `agui state`, `agui cua <name> <tool>` (trycua cua-driver), `agui window <name> tile|fullscreen`, `agui click`, `agui type`, `agui open`, or attach Playwright/browser-use to the GUI's `cdp_url`.
6. If any app or website requires login, 2FA, passkey, or CAPTCHA, immediately run `agui need-human <name> --agent <your-agent-id> --reason "Please log into <app>"` and return the live viewer link to the user so they can sign in and hand it back.
7. When done, run `agui release <name> --agent <your-agent-id>` or `agui stop <name> --agent <your-agent-id>`.
```

---

## Key Features

- **Easy Mode Terminal TUI (`agui`)**: Type bare `agui` in any terminal to browse live GUIs with arrow keys and press one key to `enter` attach, `v` open web grid, `n` spawn new, `m` open master login, `t` tile windows, `f` toggle fullscreen, `h` hand back to agent, `s` sync cookies, or `x` stop.
- **macOS-Style Lightweight Mini-OS**: Every mini-GUI runs `1280×800` `Xvfb` + mountain landscape wallpaper (`feh`) + `AguiDark` Openbox traffic-light titlebars + `26px` macOS-style top menu bar + centered floating `Papirus-Dark` app dock (Browser, Files, Terminal, Notes, Calculator) + `Adwaita-dark` GTK3 theme — ~25 MB RAM overhead, zero compositor bloat.
- **Hyprland-Style Tiling + Instant Fullscreen**: `agui window <name> tile` snaps open windows into zero-overlap master-stack / grid tiles with `10px` gaps so agents never fight overlapping windows; `agui window <name> fullscreen` expands any window to full-bleed `1280×800` when a web app needs the whole screen.
- **Strict Exclusive Multi-Agent Leasing**: Every GUI tracks `status` (`free` | `busy` | `needs_human`), `lease.agent_id`, and `last_action`. A second agent trying to touch an occupied GUI gets HTTP `409 Conflict` with instructions to spawn a fresh GUI — no two agents can ever share one GUI.
- **Minimal Dark Zinc Live Grid + Low-CPU Cursor Animations**: `http://127.0.0.1:7800` shows all active GUIs in pure `#09090b` dark zinc with `all` / `active` / `human` filters, live interactive `noVNC` or low-CPU `mode: snap`, and GPU-composited CSS cursor glide + click-ripple rings over SSE.
- **Direct In-Terminal Live Control**: `agui attach <name>` (with `--sixel` for Windows Terminal 1.22+ / iTerm2 / WezTerm + truecolor ANSI half-block fallback) streams the GUI right inside your terminal with SGR mouse clicks, scroll, and keyboard forwarding (`Ctrl+]` to detach).
- **Shared Logged-in Browser Sessions**: Log in once via `agui master` (`--password-store=basic`). Every `agui spawn --from-master` fast-clones cookies, Local Storage, and IndexedDB in <1s while stripping caches and `SingletonLock`, plus `agui sync-back <name>` pushes fresh logins back to `master`.
- **`trycua` `cua-driver` + Browser-Use Ready**: Isolated per-display D-Bus/AT-SPI exposes 60+ native `trycua` `cua-driver` tools (`agui state`, `agui cua-doctor`, `agui cua <name> <tool>`), plus every Chrome mini-GUI exposes its own `cdp_url` (`http://127.0.0.1:922N`).
- **Human-in-the-Loop Login Handoff**: `agui need-human <name> --reason "Please log into GitHub"` pauses agent mutations (`423 Locked`), surfaces an amber banner + **hand back** button in the dashboard, and gives the agent a ready-to-share message + live link.

---

## Estimated RAM Usage

Each mini-GUI runs pure X11 without a GPU compositor, keeping desktop overhead tiny so you can run many agents side-by-side on a regular laptop:

| Component / Workload | Estimated RAM (RSS) | Notes |
| :--- | :--- | :--- |
| **`agui-daemon` (shared)** | ~35–50 MB | Single FastAPI + SSE orchestrator for all GUIs |
| **Bare Mini-OS Desktop** (`Xvfb` + `Openbox` + `tint2` bar/dock + `x11vnc` + `noVNC`) | ~45–65 MB / GUI | Wallpaper, macOS bar & Papirus dock, AT-SPI bus |
| **Mini-OS + Basic Apps** (`terminal`, `files`, `mousepad`, `galculator`) | ~90–140 MB / GUI | Great for non-browser CUA & CLI/file workflows |
| **Mini-OS + Google Chrome** (1–3 normal tabs) | ~260–420 MB / GUI | Varies with heavy SPAs (Figma, Docs, X, etc.) |
| **3 Concurrent Mini-GUIs** (2 Chrome + 1 Apps) | ~0.7–1.0 GB total | Runs effortlessly on an 8–16 GB laptop |
| **6 Concurrent Mini-GUIs** (3 Chrome + 3 Apps, as in demo GIF) | ~1.3–1.8 GB total | Switch web grid to `mode: snap` for near-zero viewer CPU |

> **Tip (Windows WSL2):** WSL2 caches Linux page cache aggressively; you can cap total WSL2 RAM in `%UserProfile%\.wslconfig` (e.g. `memory=4GB` or `6GB`) and stop finished GUIs with `agui stop <name>` to reclaim memory immediately.

---

## CLI Quick Reference

```bash
agui                                                # Launch Easy Mode interactive TUI
agui health                                         # Daemon & trycua cua-driver status
agui master                                         # Start/open persistent master login GUI (:100)
agui spawn --agent codex-1 --from-master            # Spawn isolated pre-logged-in GUI (:101+)
agui ls [--active] [--json]                         # List all or actively used mini-GUIs
agui view [--pop]                                   # Open minimal dark-zinc live web dashboard
agui attach <name> [--sixel]                        # Control live directly inside your terminal
agui window <name> tile -a codex-1                  # Hyprland-style master-stack tiling (10px gaps)
agui window <name> fullscreen -a codex-1            # Full-bleed 1280x800 fullscreen toggle
agui open <name> --url https://github.com -a codex-1
agui open <name> --app files -a codex-1             # Built-in apps: files, terminal, mousepad, galculator
agui shot <name> -o frame.png                       # Capture 1280x800 PNG screenshot
agui click <name> 640 400 -a codex-1                # Smooth cursor glide + click
agui type <name> "hello" --enter -a codex-1         # Type text
agui state <name>                                   # Windows, cursor & trycua cua-driver tools
agui cua <name> list_windows -a codex-1             # Call any native trycua cua-driver tool
agui need-human <name> -a codex-1 -r "Log into X"   # Request human login/2FA handoff
agui resume <name>                                  # Hand GUI back to agent
agui sync-back <name>                               # Sync fresh worker cookies back to master
agui release <name> -a codex-1                      # Release exclusive lease
agui stop <name> -a codex-1                         # Destroy mini-GUI
agui skill / agui docs                              # Built-in agent operating manual
```

---

## MCP Server Configuration (`agui-mcp`)

Register `agui mcp` as a `stdio` MCP server in Antigravity, Codex, Claude Code, or Cursor (17 tools including `gui_window`, `gui_cua_tool`, `gui_need_human`, `gui_get_skill`):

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
