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

## 3. Trycua-Powered 3-Tier Grounded CUA Loop (IMPORTANT)

`agui` maintains a **persistent `trycua/cua` (`cua-driver`) worker** per live mini-GUI so AT-SPI `element_token`s and `semantic_v2` browser refs stay live across turns. Prefer grounded refs over raw pixel coordinates whenever available:

1. **Tier 1 — Web Pages in Chrome (`semantic_v2` DOM refs — ZERO coordinate guessing)**:
   ```bash
   agui browser-state <name>                                  # Inspect page + typed refs (p1:0, p1:14, ...)
   agui browser-state <name> --query "search"                 # Filter refs semantically
   agui browser-click <name> p1:14 --agent <your-id>          # Click exact DOM ref
   agui browser-type <name> p1:14 "hello" --enter -a <id>     # Type into input ref & submit
   agui browser-nav <name> "https://github.com" -a <id>       # Navigate bound tab & return fresh refs
   ```
2. **Tier 2 — Native Linux Desktop Apps (AT-SPI `element_token`s — ZERO coordinate guessing)**:
   - `agui open`, `agui click`, `agui set-value`, `agui type`, `agui key`, and `agui state` return the focused `window:` geometry and live `--- screen ui ---` AT-SPI tree with numbered `<snapshot_id>:<row>` handles (e.g. `s00000001:14` = `toggle button "="`).
   ```bash
   agui open <name> --app calculator --agent <your-id>
   agui click <name> --el s00000001:15 --agent <your-id>      # Click by AT-SPI element_token
   agui set-value <name> s00000001:11 "2+5*10" -a <your-id>   # Atomically set input value
   agui type <name> "2+5*10/100+35" --enter -a <your-id>      # Smooth natural typing
   agui verify <name> '[{"element":{"exists":true,"selector":{"label_contains":"37.5"}}}]'
   ```
3. **Tier 3 — Visual / Canvas / Custom Surfaces (Screenshots, Zoom, OCR Parse, Coordinates)**:
   ```bash
   agui shot <name> -o frame.png                              # Full 1280x800 PNG screenshot
   agui zoom <name> 200 100 600 400 -o detail.jpg             # Padded high-clarity region crop
   agui parse <name>                                          # OCR text + icon regions via trycua
   agui click <name> 640 400 --agent <your-id>                # Coordinate click when not in AT-SPI
   agui scroll <name> -5 --x 640 --y 400 --agent <your-id>
   agui drag <name> 200 200 600 400 --agent <your-id>
   ```
4. **One visual step at a time & always report observed results**:
   - Avoid chaining blind `open` + `type` + `click` into one shell line; execute step by step so the user watches live cursor glide and typing in real time.
   - Always read the returned `--- screen ui ---`, `--- browser ui ---`, or `frame.png` and report the real observed result back to the user.
5. **Direct `trycua` `cua-driver` tools & CDP**:
   ```bash
   agui state <name>
   agui cua-doctor <name>
   agui cua <name> get_desktop_state --agent <your-id>
   agui steps <name> '[{"tool":"click","arguments":{"element_token":"s00000001:15"}}]'
   ```
   - Every Chrome mini-GUI also exposes `cdp_url` (`http://127.0.0.1:<cdp_port>`) in `agui ls --json`.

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
