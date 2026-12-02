---
name: agent-gui-terminal
description: Drive isolated virtual desktop mini-GUIs (Xvfb + Openbox + noVNC + Chrome + trycua cua-driver) from Windows Terminal, Linux, or macOS with strict exclusive agent leasing, shared logged-in sessions, and human-in-the-loop login handoff.
---

# agent-gui-terminal Skill

Use `agui` (or the `agui-mcp` stdio MCP server) whenever you need a visual browser or Linux desktop GUI to complete computer-use or browser-use tasks without stealing the user's real mouse/keyboard.

> **Important:** No LLM runs inside these GUIs. You are the external driver (Antigravity, Codex, Claude Code, Cursor, etc.).

## 1. Strict Multi-Agent Locking Rules (NEVER violate)

- **Always pass `--agent <your-unique-id>`** (e.g. `codex-1`, `agy-browser`, `claude-qa`) or export `AGUI_AGENT_ID=<your-unique-id>`.
- **Check active GUIs first**:
  ```bash
  agui ls --json
  agui ls --active --json
  ```
- **Never share a GUI between two agents**:
  - If a GUI has `status: "busy"` and `lease.agent_id != <your-id>`, **do not touch it**. The daemon returns HTTP `409 Conflict` on any attempt.
  - Instead, spawn your own isolated mini-GUI (it automatically inherits logged-in sessions from `master`):
    ```bash
    agui spawn --agent <your-id> --from-master --json
    ```
- **Release or stop when finished**:
  ```bash
  agui release <name> --agent <your-id>
  # or destroy it completely:
  agui stop <name> --agent <your-id>
  ```

## 1b. Host RAM & CPU Awareness (CRITICAL on 1–2 GB Cloud VMs)

`agui` tracks live host RAM, swap, CPU load, and per-GUI RSS usage automatically so you never OOM or swap-thrash a constrained server (such as an Oracle Free Tier 1 GB VM):

```bash
agui stats --json    # Check mem_available_mb, swap_used_mb, load_1m, profile (low_ram|balanced|standard), pressure, advice
agui ls --json       # Also includes `resources` + per-GUI `rss_mb`
```

- **Auto-Lite Mode (`profile: "low_ram"`, `<= 2.2 GB` RAM)**:
  - `agui spawn` automatically drops to `1024x640x16` (no GLX/AT-SPI/dock), runs with `nice -n 10` + `ionice -c 3` so it never starves `t3 serve` or SSH, and chooses a lightweight browser (`webkit` via `badwolf`/`surf`/`epiphany` at ~70–120 MB RAM, or `chrome-lite` single-renderer at ~150 MB RAM instead of ~450 MB full Chrome).
  - You can also force it manually on any machine:
    ```bash
    agui spawn --agent <your-id> --lite --engine webkit --url https://example.com
    agui spawn --agent <your-id> --lite --engine chrome-lite --url https://example.com
    agui spawn --agent <your-id> --lite --no-browser   # Pure desktop/app testing (~35 MB RAM)
    ```
- **Never run two browsers on a 1 GB VM**:
  - Do **not** open a separate headless preview browser (e.g. T3 Code's `preview_open`) on the **same** 1 GB host just to view `http://127.0.0.1:7800`. Instead, inspect the desktop via `agui shot <name> -o frame.png` or give the user the direct URL / SSH tunnel to open on their own laptop/phone.
- **Respect HTTP `507` (`resource_pressure`)**:
  - If `agui spawn` refuses with `resource_pressure`, stop idle GUIs (`agui stop <name>`) or switch to `--lite --engine webkit` / `--no-browser` instead of retrying blindly.

## 2. Human-in-the-Loop Login / 2FA / CAPTCHA Handoff

Never loop blindly on login screens, 2FA prompts, OAuth consent, passkeys, or CAPTCHAs:

```bash
agui need-human <name> --agent <your-id> --reason "Please log into GitHub in Chrome" --json
```

1. Copy the returned `message_for_user` (which gives the user the exact live noVNC link, dark-zinc grid URL `http://127.0.0.1:7800`, and `agui attach <name>` command).
2. Stop acting on that GUI and ask the user to complete the login and click **hand back** (or run `agui resume <name>`).
3. Once resumed, optionally persist those fresh cookies into `master` for future workers:
   ```bash
   agui sync-back <name>
   ```

## 3. Realtime Visual Observe -> Act -> Verify Loop (IMPORTANT)

Operate each mini-GUI interactively like a real user watching the screen in real time — never fire-and-forget blind chained GUI commands:

1. **One visual step at a time**: Avoid chaining `agui open ...; agui type ...; agui click ...` blindly in one shell command. Execute one meaningful step at a time so the user watches the cursor glide, windows focus, and text type live on screen.
2. **Read the instant visual feedback after EVERY action**:
   - `agui open`, `agui click`, `agui type`, `agui key`, and `agui state` automatically return the focused `window:` geometry and the live `--- screen ui ---` AT-SPI accessibility tree (buttons, inputs, labels, and live computed values such as a calculator display).
   - `agui open` waits until the newly launched window maps, focuses it, and moves the cursor smoothly to it.
3. **Inspect screenshots visually whenever needed**:
   ```bash
   agui shot <name> -o frame.png
   ```
   Open `frame.png` with your image/file reader whenever visual layout, canvas graphics, or web content is not fully captured in `--- screen ui ---`.
4. **Inspect windows, cursor, and `trycua` `cua-driver` tools**:
   ```bash
   agui state <name>
   agui cua-doctor <name>
   agui cua <name> get_desktop_state --agent <your-id>
   ```
5. **Act deterministically** (1280x800 default viewport, smooth Bezier cursor glide & natural typing cadence):
   ```bash
   agui open <name> --url https://github.com --agent <your-id>
   agui open <name> --app calculator --agent <your-id>
   agui click <name> 640 400 --agent <your-id>
   agui type <name> "2+5*10" --enter --agent <your-id>
   agui key <name> ctrl+l --agent <your-id>
   agui scroll <name> -5 --x 640 --y 400 --agent <your-id>
   agui drag <name> 200 200 600 400 --agent <your-id>
   ```
6. **Always verify and report the actual observed result**: Never tell the user you cannot see what happened — read the updated value from `--- screen ui ---` or `frame.png` (for example, `52` after entering `2+5*10` in Calculator) and report it directly.
7. **Playwright / browser-use hybrid**:
   - Every mini-GUI running Chrome exposes `cdp_url` (`http://127.0.0.1:<cdp_port>`) in `agui ls --json`, so browser-use agents can attach via CDP while humans still watch live in the dark-zinc dashboard!

## 4. Hyprland-Style Window Tiling & Fullscreen Control

When working across multiple apps inside one GUI, use zero-overlap Hyprland-style master-stack tiling (or toggle true `1280x800` fullscreen when a dense web app needs the full screen):

```bash
agui window <name> tile --agent <your-id>          # Auto master-stack / grid with 10px gaps
agui window <name> fullscreen --agent <your-id>    # Full-bleed 1280x800 fullscreen
agui window <name> unfullscreen --agent <your-id>  # Return to framed OS desktop
agui window <name> left --title "Chrome" --agent <your-id>
agui window <name> right --title "Terminal" --agent <your-id>
agui window <name> focus --title "Mousepad" --agent <your-id>
```

## 5. Running & Testing Apps Inside a Mini-GUI (`agui exec` / `agui logs`)

Agents can build, run, and visually test **any** web app or Linux desktop app (Electron, Python Tkinter/PyQt/GTK, Vite/Next.js dev servers, Tauri, SDL, etc.) directly inside a mini-GUI's isolated `DISPLAY` + `D-Bus` environment:

```bash
# Run a synchronous command or test suite inside the mini-GUI (returns stdout/stderr/exit_code):
agui exec <name> "pytest -q" --cwd /path/to/repo --agent <your-id>

# On Windows (WSL2), Windows paths like C:\AppsNew\my-app auto-translate to /mnt/c/AppsNew/my-app!
agui exec <name> "npm run dev -- --port 5173" --cwd "C:\AppsNew\my-app" --bg --agent <your-id>

# Launch a GUI desktop app in the background so it appears on the virtual screen:
agui exec <name> "python3 app.py" --cwd "C:\AppsNew\my-desktop-app" --bg --agent <your-id>

# Open your running dev server in Chrome inside the same mini-GUI and inspect visually:
agui open <name> --url http://127.0.0.1:5173 --agent <your-id>
agui shot <name> -o app-check.png

# Tail stdout/stderr logs of any background app or dev server:
agui logs <name>
agui logs <name> --proc exec_npm --lines 100
```

> **Tip:** All background processes started via `agui exec --bg` are tracked by the mini-GUI and automatically cleaned up when `agui stop <name>` runs.

## 6. Basic Built-In Desktop Apps

```bash
agui open <name> --app files --agent <your-id>       # Dark file manager (pcmanfm)
agui open <name> --app terminal --agent <your-id>    # Dark terminal (xfce4-terminal)
agui open <name> --app mousepad --agent <your-id>    # Dark notes/text editor
agui open <name> --app galculator --agent <your-id>  # Dark calculator
```

## 7. Updating `agent-gui-terminal` to the Latest GitHub Commit

Whenever the user asks you to update `agent-gui-terminal` (or `agui`), run:

```bash
agui update --json
```

This automatically pulls the latest commit from `origin/main` via fast-forward, refreshes both host and WSL2 Python packages, re-syncs `SKILL.md` into all detected agent skill directories, and restarts `agui-daemon` cleanly while keeping active mini-GUIs running.
- If OS/system dependencies also changed, run `agui update --setup`.
- Report the old commit, new commit, and commit list back to the user.

## 8. Self-Help Inside CLI

If you forget any flag or rule at runtime:
```bash
agui skill
agui docs
agui --help
```
