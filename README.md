<h1 align="center">agent-gui-terminal (<code>agui</code>)</h1>

<p align="center">
Spawn isolated Linux mini-OS desktops from your terminal driven by AI agents to perform tasks — built for <strong>Windows (WSL2)</strong>, <strong>native Linux</strong>, and <strong>macOS</strong>.<br/>
Watch 6+ agents drive Chrome and desktop apps live, control them inside your terminal, tile windows Hyprland-style, and share logged-in sessions with zero mouse stealing.
</p>

<p align="center">
  <img src="assets/agent-grid-demo.gif" width="100%" alt="6 concurrent mini-OS GUIs driven live by agents in minimal dark zinc grid" />
  <br/>
  <sub>Live 3×2 multi-agent grid: 6 isolated mini-GUIs running Chrome, Mousepad, Galculator, Files, Terminal, and a human-in-the-loop GitHub login with smooth low-CPU cursor glide &amp; click-ripple overlays</sub>
</p>

<p align="center">
  <img src="assets/four-agents-hd.png" width="100%" alt="HD 2x2 screenshot of 4 agui mini-OS desktops performing distinct tasks concurrently" />
  <br/>
  <sub>HD 2×2 showcase: <code>web-research</code> (Chrome on Hacker News), <code>app-dev-qa</code> (live local web app + <code>pytest -v</code> side-by-side via <code>agui exec</code>), <code>desktop-cua</code> (Hyprland-tiled Files, Notes &amp; Calculator with macOS squircle dock), and <code>github-auth</code> (human-in-the-loop 2FA handoff)</sub>
</p>

> **Driver-only by design:** No LLM runs inside any GUI. External agents (Antigravity, Codex, Claude Code, Cursor, or custom CUA loops) drive the desktops via `agui` CLI, REST API, `agui-mcp`, Chrome CDP, or `trycua` `cua-driver`.

---

## What Can You Use This For?

Think of `agui` as **tiny invisible computers inside your computer (or a $0 cloud server)** that AI agents can see, click, and type on — while you watch every cursor move live like a Mission Control wall.

- **A $0/month Always-On Cloud AI Computer (`T3 Code` + Oracle Free 1 GB VM + `agui`):** Oracle's Always Free 1 GB AMD VM is easy to claim, costs nothing, and has no monitor — just a black terminal. Add a 2 GB swapfile, install `agui`, and link it to **T3 Code**. On `<= 2.2 GB` VMs, `agui` automatically switches to **Low-RAM Lite Mode** (`1024×640×16`, `nice`/`ionice` priority, WebKitGTK `badwolf`/`surf` or single-renderer `chrome-lite`, plus live OOM guardrails) so it never starves `t3 serve` or `cloudflared`.
- **Self-Host Your Own $0 Cloud Browser Fleet (Skip $100/mo Browser APIs):** Put `agui` on a free 24 GB Oracle ARM VM or a $5 VPS over Tailscale and run **20+ isolated, watchable, CDP-ready cloud browsers** instead of paying per-minute for hosted browser sandboxes.
- **A 6-Agent "Mission Control" Wall — Zero Mouse Stealing:** Don't sit frozen watching one AI hijack your mouse. Spin up 6 mini-desktops side-by-side in the dark zinc grid while you keep gaming or coding: one agent compares flights across 5 sites, one tests your web app, one updates Notion, and another organizes files — every agent locked to its own screen so they never collide.
- **"Log In Once, Tap 2FA in 3 Seconds, Walk Away":** Sign into your accounts once in `master` and every new agent starts logged in. Hit a passkey, bank OTP, or *"click all the traffic lights"* CAPTCHA? The agent pauses, sends you a live link, you solve it in 3 seconds, click **hand back**, and it finishes the task.
- **Use Chrome Right Inside Your Terminal Split Pane (`agui attach`):** Put your coding agent on the left pane of Windows Terminal and the live mini-GUI **inside the right pane** (real pixels via Sixel + mouse clicks). Click around a browser over SSH without ever leaving your terminal.
- **Give Any API-less Website a Brain:** School portals, airline check-ins, shipping labels, government forms, and clunky admin dashboards don't have APIs and block bare scrapers. Because `agui` runs real Chrome on a real desktop with smooth cursor glide, agents just use them like a human.
- **Parallel Multi-User QA Testing:** Tell Antigravity, Codex, or Claude Code: *"Spawn 4 mini-desktops, open my app as 4 different users, test checkout at the same time, and screenshot anything broken."* Each GUI exposes both **Chrome CDP** and **`trycua` accessibility trees** so agents see pixels and UI elements together.
- **Disposable Burner Desktops for Messy Work:** Keep AI agents completely away from your personal browser, bookmarks, and host files. Let an agent open 40 tabs or inspect unfamiliar pages inside an isolated mini-OS, then wipe it cleanly in one command (`agui stop <name>`).

---

## Install & Drive With Your AI Agent

No manual setup commands to hunt down — just paste this prompt into **Antigravity (`agy`)**, **Codex**, **Claude Code**, or **Cursor**. Your agent will automatically detect whether you're on **Windows (WSL2)**, **macOS**, or **Linux**, install `agui` + its built-in skill, and start driving mini-GUIs for you:

```text
Install and use `agent-gui-terminal` (`agui`) to control isolated virtual desktop mini-GUIs:

1. Check if `agui` is already installed (`agui health`). If not, detect my operating system and install it automatically:
   - Windows (PowerShell + WSL2 Ubuntu): run `irm https://raw.githubusercontent.com/AliSharjeell/agent-gui-terminal/main/install.ps1 | iex` (or clone `https://github.com/AliSharjeell/agent-gui-terminal` and run `.\install.ps1`). If `agui` is not yet in the current shell PATH, invoke `$HOME\.agent-gui-terminal\win-venv\Scripts\agui.exe` directly or refresh PATH.
   - macOS (with Docker / OrbStack / Colima): run `curl -fsSL https://raw.githubusercontent.com/AliSharjeell/agent-gui-terminal/main/install.sh | bash` (ensuring `~/.local/bin` is on PATH).
   - Native Linux (Ubuntu/Debian/Fedora/Arch): run `curl -fsSL https://raw.githubusercontent.com/AliSharjeell/agent-gui-terminal/main/install.sh | bash` (ensuring `~/.local/bin` is on PATH).
2. Read the built-in agent operating skill first by running: `agui skill`
3. Always pass a unique `--agent <your-agent-id>` on every command.
4. Run `agui ls --json` before acting. Never touch a GUI owned by another agent — if occupied, spawn your own isolated GUI with `agui spawn --agent <your-agent-id> --from-master --json`, and immediately share the live viewer links (`http://127.0.0.1:7800`, direct noVNC URL, and `agui attach <name>`) with me.
5. Use `agui shot`, `agui state`, `agui cua <name> <tool>` (trycua cua-driver), `agui window <name> tile|fullscreen`, `agui exec <name> "<cmd>" [--cwd <dir>] [--bg]` + `agui logs <name>` (to run & test apps inside the VM), `agui click`, `agui type`, `agui open`, or attach Playwright/browser-use to the GUI's `cdp_url`.
6. If any app or website requires login, 2FA, passkey, or CAPTCHA, immediately run `agui need-human <name> --agent <your-agent-id> --reason "Please complete <step>"` and send me the live viewer link so I can handle it and hand control back.
7. When done, run `agui release <name> --agent <your-agent-id>` or `agui stop <name> --agent <your-agent-id>`.
8. Whenever I ask you to update `agent-gui-terminal` (or `agui`), run `agui update --json` to pull the latest GitHub commit, refresh packages & skills, and restart the daemon cleanly.
```

### Stay Up to Date With One Prompt

Because `agui update` is built right into the CLI and `SKILL.md`, you never have to re-run installers manually. Just tell your AI agent:

```text
Update agent-gui-terminal to the latest GitHub commit using `agui update` and tell me what changed.
```

Or run `agui update` directly in your terminal (`agui update --setup` if you also want to refresh system/WSL2 packages).

Once installed, you can also type bare **`agui`** in any terminal for the interactive **Easy Mode Control Center** (↑/↓ arrows + single-key actions — no flags to memorize).

| Platform | Runtime Backend (Auto-Configured by Installer) |
| :--- | :--- |
| **Windows 10/11** | Native Windows Terminal `agui` CLI + auto-managed persistent WSL2 Ubuntu `Xvfb`/Openbox/noVNC/`cua-driver` daemon |
| **Native Linux** | Direct host `Xvfb` + `AguiDark` Openbox + macOS bar & Papirus dock (`tint2`) + `noVNC` + Chrome + `trycua` `cua-driver` |
| **macOS** | Native macOS `agui` CLI + lightweight multi-arch Ubuntu runtime container (`docker/Dockerfile`, OrbStack / Colima / Docker) + native `cua-driver` |

---

## Bring Your Chrome Logins & Saved Passwords (Easy Guide via Agent)

Want every mini-GUI agent to already be logged into your sites (GitHub, Gmail, Reddit, Notion, X) or have your saved Chrome passwords ready — **without** risking your main personal browser?

Just paste this into your AI agent:

```text
Help me bring my Chrome logins and saved passwords into `agui`:
1. Start the persistent `master` desktop with `agui master --no-open --json` and give me the live browser link (http://127.0.0.1:6080 or http://127.0.0.1:7800).
2. Ask me which option I prefer:
   - Option A (Easiest — Chrome Sync): Open `master`, sign into my Google account in Chrome with Sync turned on (or log into just the specific sites I want agents to share).
   - Option B (Saved Passwords CSV without Google Sync): Open `chrome://password-manager/settings` inside `master` so I can import the CSV exported from my main Chrome, then remind me to delete the CSV file afterward.
   - Option C (Log in as I go): Skip pre-login — whenever an agent hits a login screen, it calls `agui need-human`, I sign in once, click `hand back`, and the agent runs `agui sync-back <gui-name>` so all future mini-GUIs inherit that session automatically.
3. Once I confirm I'm done, verify that a fresh worker spawned with `agui spawn --agent test --from-master` inherits the session cleanly, then stop the test worker.
```

### How It Works Under the Hood (3 Simple Options)

1. **Sign In Once in `master` (Fastest — 30 seconds):** Run `agui master` (or click `+ master` in `http://127.0.0.1:7800`). Sign into Google Chrome Sync (pulls your saved passwords, bookmarks, and extensions automatically) **or** just log into the specific accounts you want agents to share. Every new mini-GUI spawned with `--from-master` fast-clones your auth cookies, Local Storage, and IndexedDB in <1s with zero Chrome profile-lock conflicts.
2. **Import Saved Passwords CSV (No Google Sync Needed):** In your regular desktop Chrome, open `chrome://password-manager/settings` → **Export passwords** to a `.csv` file. Open `chrome://password-manager/settings` inside `agui master` → **Import passwords**, then delete the temporary `.csv`.
3. **Log In On Demand & Sync Back:** Let agents browse normally — when a site asks for login or 2FA, the agent pauses with `agui need-human`. You log in once in the live viewer, click **hand back**, and run `agui sync-back <name>` to copy those fresh cookies into `master` for every future agent.

> **Why not just copy your raw Windows/macOS Chrome folder?** Windows (DPAPI) and macOS (Keychain) encrypt Chrome cookies and passwords with OS-specific hardware keys, so raw copied files cannot decrypt inside Linux. Using `agui master` (which uses `--password-store=basic` inside your isolated Linux environment) keeps your sessions portable across all mini-GUIs while keeping your personal banking and daily browser completely separated from AI agents.

---

## Key Features

- **Easy Mode Terminal TUI (`agui`)**: Type bare `agui` in any terminal to browse live GUIs with arrow keys and press one key to `enter` attach, `v` open web grid, `n` spawn new, `m` open master login, `t` tile windows, `f` toggle fullscreen, `h` hand back to agent, `s` sync cookies, or `x` stop.
- **macOS-Style Lightweight Mini-OS**: Every mini-GUI runs `1280×800` `Xvfb` + mountain landscape wallpaper (`feh`) + `AguiDark` Openbox traffic-light titlebars (with `×`/`−`/`+` hover glyphs) + `26px` macOS-style top menu bar + centered floating glass dock with custom supersampled macOS squircle icons (Browser, Files, Terminal, Notes, Calculator) + `Adwaita-dark` GTK3 theme — ~25 MB RAM overhead, zero compositor bloat.
- **Resource-Aware Low-RAM Mode & Lightweight Browsers (`agui stats` / `--lite` / `--engine`)**: Reads live host RAM, swap, CPU load, and per-GUI RSS so agents always see headroom (`agui stats --json` / `gui_resources`). On `<= 2.2 GB` VMs, `agui` auto-switches to `--lite` (`1024×640×16`, no GLX/AT-SPI/dock, `nice -n 10` + `ionice -c 3`), chooses lightweight **WebKitGTK** (`badwolf`/`surf`/`epiphany`, ~70–120 MB RAM) or single-renderer **`chrome-lite`** (~150 MB RAM vs ~450 MB full Chrome), auto-switches the dashboard to low-CPU `mode: snap`, and enforces a `507 resource_pressure` guardrail before swap thrashing can crash the server.
- **Run & Test Any App Inside the VM (`agui exec` / `agui logs`)**: Agents can start dev servers (`npm run dev`, Vite, Next.js), launch Linux desktop GUI apps (Python Tkinter/PyQt/GTK, Electron, Tauri), or run test suites (`pytest`, Playwright) directly inside any mini-GUI's isolated `DISPLAY` + `D-Bus` environment — with automatic Windows→WSL2 `--cwd` path translation, stdout/stderr capture, log tailing, and automatic cleanup on `agui stop`.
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
| **Bare Mini-OS Desktop (Full)** (`1280×800×24`, wallpaper, macOS bar & squircle dock, AT-SPI) | ~45–65 MB / GUI | Default on hosts with `> 2.2 GB` RAM |
| **Lite Mini-OS Desktop (`--lite`)** (`1024×640×16`, no GLX/AT-SPI/dock, `nice`/`ionice`) | ~28–40 MB / GUI | Auto-enabled on `<= 2.2 GB` VMs (Oracle 1 GB Free Tier) |
| **Lite + WebKitGTK (`--engine webkit`: `badwolf`/`surf`)** | ~95–155 MB / GUI | ~3× lighter than full Chrome; ideal for 1 GB cloud VMs |
| **Lite + `chrome-lite` (`--engine chrome-lite`)** | ~175–230 MB / GUI | Single-renderer Chrome + 128 MB V8 cap (keeps CDP & shared logins) |
| **Mini-OS + Basic Apps** (`terminal`, `files`, `mousepad`, `galculator`) | ~90–140 MB / GUI | Great for non-browser CUA & CLI/file workflows |
| **Full Mini-OS + Google Chrome** (1–3 normal tabs) | ~260–420 MB / GUI | Default on laptops/workstations (`>= 4 GB` RAM) |
| **3 Concurrent Mini-GUIs** (2 Chrome + 1 Apps) | ~0.7–1.0 GB total | Runs effortlessly on an 8–16 GB laptop |
| **6 Concurrent Mini-GUIs** (3 Chrome + 3 Apps, as in demo GIF) | ~1.3–1.8 GB total | Switch web grid to `mode: snap` for near-zero viewer CPU |

> **Tip (Windows WSL2):** WSL2 caches Linux page cache aggressively; you can cap total WSL2 RAM in `%UserProfile%\.wslconfig` (e.g. `memory=4GB` or `6GB`) and stop finished GUIs with `agui stop <name>` to reclaim memory immediately.

---

## CLI Quick Reference

```bash
agui                                                # Launch Easy Mode interactive TUI
agui health                                         # Daemon, host RAM/CPU & trycua cua-driver status
agui stats [--json]                                 # Live host RAM, swap, load & per-GUI RSS usage
agui master                                         # Start/open persistent master login GUI (:100)
agui spawn --agent codex-1 --from-master            # Spawn isolated GUI (auto-lite on <=2.2 GB VMs)
agui spawn --agent oci-1 --lite --engine webkit     # Ultra-light 1 GB VM mode (WebKitGTK ~100 MB)
agui ls [--active] [--json]                         # List all or actively used mini-GUIs
agui view [--pop]                                   # Open minimal dark-zinc live web dashboard
agui attach <name> [--sixel]                        # Control live directly inside your terminal
agui window <name> tile -a codex-1                  # Hyprland-style master-stack tiling (10px gaps)
agui window <name> fullscreen -a codex-1            # Full-bleed 1280x800 fullscreen toggle
agui open <name> --url https://github.com -a codex-1
agui open <name> --app files -a codex-1             # Built-in apps: files, terminal, mousepad, galculator
agui exec <name> "npm run dev" --cwd C:\my-app --bg -a codex-1  # Run/test web or GUI apps inside VM
agui exec <name> "pytest -q" --cwd C:\my-app -a codex-1         # Run commands & capture stdout/stderr
agui logs <name> [--proc exec_npm]                  # Tail stdout/stderr of VM apps & servers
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
agui update [--setup]                               # Pull latest GitHub commit & refresh daemon/skills
agui skill / agui docs                              # Built-in agent operating manual
```

---

## MCP Server Configuration (`agui-mcp`)

Register `agui mcp` as a `stdio` MCP server in Antigravity, Codex, Claude Code, or Cursor (20 tools including `gui_resources`, `gui_exec`, `gui_logs`, `gui_window`, `gui_cua_tool`, `gui_need_human`, `gui_get_skill`):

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
