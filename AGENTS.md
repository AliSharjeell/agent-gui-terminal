# AGENTS.md

Instructions for AI coding and computer-use agents (Antigravity, Codex, Claude Code, Cursor) working in or driving `agent-gui-terminal`.

## Operating Rules

1. **No LLM inside GUIs**: This repository provides pure virtual desktop drivers (`Xvfb`, `Openbox`, `x11vnc`, `noVNC`, `xdotool`, `scrot`, `trycua` `cua-driver`, CDP). External agents drive it via `agui` CLI or `agui-mcp`.
2. **Exclusive Leasing**: Always pass `--agent <your-unique-id>` (or `AGUI_AGENT_ID`). Run `agui ls --json` before acting. Never share a GUI with another agent — spawn a new one via `agui spawn --agent <your-id> --from-master`.
3. **Resource Awareness (Low-RAM VMs)**: Check `resources` in `agui ls --json` or `agui stats --json` before spawning. On `<= 2.2 GB` hosts (`profile: "low_ram"`), `agui` auto-enables `--lite` (`1024x640x16`, `nice`/`ionice`) and lightweight `webkit`/`chrome-lite` browsers. Never open a second browser (e.g. T3 `preview_open`) on the same 1 GB VM to preview `http://127.0.0.1:7800`; use `agui shot` or share the URL for the user's own browser. Stop finished GUIs promptly.
4. **Human Handoff**: On any login, 2FA, passkey, or CAPTCHA wall, run `agui need-human <name> --agent <your-id> --reason "..."` and present the returned live URL to the user instead of retrying blindly.
5. **Full Skill**: Run `agui skill` or read `skills/agent-gui-terminal/SKILL.md`.

## Development & Testing

```bash
pytest -q
```
