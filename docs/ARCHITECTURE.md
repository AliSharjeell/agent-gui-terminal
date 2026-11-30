# Architecture

`agent-gui-terminal` separates **control** (external agents + terminal CLI + MCP + minimal dark zinc web viewer) from **execution** (isolated X11 virtual desktops). Zero LLMs run inside the GUIs.

```text
Windows Terminal / Linux / macOS
  ├── agui CLI / agui attach (ANSI half-block + Sixel + SGR mouse)
  ├── agui-mcp (stdio MCP for Antigravity, Codex, Claude Code, Cursor)
  └── Minimal Dark Zinc Web Grid (http://127.0.0.1:7800)
          │
          ▼ HTTP REST + SSE (/api/events)
┌──────────────────────────────────────────────────────────┐
│ agui-daemon (WSL2 Ubuntu | Native Linux | macOS Docker)  │
│   ├── StateStore (atomic JSON + fcntl exclusive leases)  │
│   ├── Master Profile Cloner (--password-store=basic)     │
│   └── Per-GUI Isolated X11 Desktops                      │
│       ├── :100 master  (noVNC :6080, CDP :9220)          │
│       ├── :101 worker  (noVNC :6081, CDP :9221)          │
│       └── :102 worker  (noVNC :6082, CDP :9222)          │
│           Each: Xvfb + dbus/AT-SPI + Openbox + x11vnc +  │
│                 websockify/noVNC + Chrome/Apps +         │
│                 trycua cua-driver + smooth xdotool/scrot │
└──────────────────────────────────────────────────────────┘
```

## Port Map

| Display | Role | VNC (localhost) | noVNC Web | Chrome CDP |
| :--- | :--- | :--- | :--- | :--- |
| `:100` | `master` (persistent logins) | `6000` | `6080` | `9220` |
| `:101` | Worker 1 | `6001` | `6081` | `9221` |
| `:102` | Worker 2 | `6002` | `6082` | `9222` |
| `...` | Worker N (`:100+N`) | `5900+100+N` | `6080+N` | `9220+N` |
| — | Daemon + Dark Zinc Dashboard | — | `7800` | — |
