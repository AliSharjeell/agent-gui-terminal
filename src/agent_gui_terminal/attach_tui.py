"""Interactive in-terminal live mini-GUI viewer & controller (`agui attach <name>`).

Renders the live mini-GUI directly inside Windows Terminal, macOS Terminal/iTerm2,
or Linux terminals using either:
  - Truecolor Unicode half-blocks (universal, zero extra dependencies)
  - Sixel pixel graphics (--sixel, supported on Windows Terminal 1.22+, WezTerm, iTerm2)

Forwards SGR terminal mouse clicks/scrolls and keyboard input directly to the GUI.
Press Ctrl+] at any time to detach cleanly.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import time
from io import BytesIO
from typing import Any

import httpx
from PIL import Image

SGR_MOUSE_RE = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])")


def render_halfblock(img: Image.Image, cols: int, rows: int) -> str:
    """Render an RGB image into ANSI 24-bit truecolor half-block characters."""
    pixel_w = max(4, cols)
    pixel_h = max(4, rows * 2)
    resized = img.convert("RGB").resize((pixel_w, pixel_h), Image.Resampling.BILINEAR)
    px = resized.load()
    lines: list[str] = []
    for y in range(0, pixel_h - 1, 2):
        row_parts: list[str] = []
        last_fg = None
        last_bg = None
        for x in range(pixel_w):
            r1, g1, b1 = px[x, y]
            r2, g2, b2 = px[x, y + 1]
            fg = (r1, g1, b1)
            bg = (r2, g2, b2)
            if fg != last_fg:
                row_parts.append(f"\x1b[38;2;{r1};{g1};{b1}m")
                last_fg = fg
            if bg != last_bg:
                row_parts.append(f"\x1b[48;2;{r2};{g2};{b2}m")
                last_bg = bg
            row_parts.append("▀")
        row_parts.append("\x1b[0m")
        lines.append("".join(row_parts))
    return "\n".join(lines)


def render_sixel(img: Image.Image, target_w: int, target_h: int) -> str:
    """Encode an image as a compact 64-color Sixel sequence (Windows Terminal 1.22+ / iTerm2)."""
    pal_img = img.convert("RGB").resize((target_w, target_h), Image.Resampling.BILINEAR)
    quant = pal_img.quantize(colors=64, method=Image.Quantize.FASTOCTREE)
    palette = quant.getpalette() or []
    pixels = quant.load()

    out = ["\x1bPq"]
    # Define 64 color registers (RGB scaled 0..100)
    for idx in range(64):
        r = int(palette[idx * 3] * 100 / 255)
        g = int(palette[idx * 3 + 1] * 100 / 255)
        b = int(palette[idx * 3 + 2] * 100 / 255)
        out.append(f"#{idx};2;{r};{g};{b}")

    for band_y in range(0, target_h, 6):
        band_h = min(6, target_h - band_y)
        used_colors: set[int] = set()
        for y in range(band_y, band_y + band_h):
            for x in range(target_w):
                used_colors.add(pixels[x, y])

        first = True
        for color in used_colors:
            if not first:
                out.append("$")
            first = False
            out.append(f"#{color}")
            run_char = ""
            run_len = 0
            for x in range(target_w):
                bits = 0
                for dy in range(band_h):
                    if pixels[x, band_y + dy] == color:
                        bits |= 1 << dy
                ch = chr(63 + bits)
                if ch == run_char:
                    run_len += 1
                else:
                    if run_len > 3:
                        out.append(f"!{run_len}{run_char}")
                    elif run_len > 0:
                        out.append(run_char * run_len)
                    run_char = ch
                    run_len = 1
            if run_len > 3:
                out.append(f"!{run_len}{run_char}")
            elif run_len > 0:
                out.append(run_char * run_len)
        out.append("-")

    out.append("\x1b\\")
    return "".join(out)


def _enable_win_vt_mode() -> tuple[Any, int, int] | None:
    if os.name != "nt":
        return None
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        stdin_h = kernel32.GetStdHandle(-10)
        stdout_h = kernel32.GetStdHandle(-11)
        in_mode = ctypes.c_uint32()
        out_mode = ctypes.c_uint32()
        kernel32.GetConsoleMode(stdin_h, ctypes.byref(in_mode))
        kernel32.GetConsoleMode(stdout_h, ctypes.byref(out_mode))
        # Enable VT input + output, disable line input & echo
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        ENABLE_VIRTUAL_TERMINAL_INPUT = 0x0200
        ENABLE_PROCESSED_INPUT = 0x0001
        new_out = out_mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING
        new_in = ENABLE_VIRTUAL_TERMINAL_INPUT | ENABLE_PROCESSED_INPUT
        kernel32.SetConsoleMode(stdout_h, new_out)
        kernel32.SetConsoleMode(stdin_h, new_in)
        return (kernel32, in_mode.value, out_mode.value)
    except Exception:
        return None


def _restore_win_vt_mode(saved: tuple[Any, int, int] | None) -> None:
    if not saved:
        return
    try:
        kernel32, in_mode, out_mode = saved
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-10), in_mode)
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), out_mode)
    except Exception:
        pass


def _read_nonblocking_chars(timeout: float = 0.04) -> str:
    if os.name == "nt":
        import msvcrt

        end = time.time() + timeout
        buf: list[str] = []
        while time.time() < end:
            if msvcrt.kbhit():
                ch = msvcrt.getwch()
                buf.append(ch)
                # Drain any remaining characters of an escape sequence
                while msvcrt.kbhit():
                    buf.append(msvcrt.getwch())
                break
            time.sleep(0.01)
        return "".join(buf)
    else:
        import select

        r, _, _ = select.select([sys.stdin], [], [], timeout)
        if not r:
            return ""
        return os.read(sys.stdin.fileno(), 256).decode("utf-8", errors="ignore")


def attach_terminal(
    daemon_url: str,
    name: str,
    *,
    agent_id: str | None = None,
    fps: float = 5.0,
    sixel: bool = False,
) -> None:
    """Attach interactively to a mini-GUI right inside the terminal."""
    client = httpx.Client(base_url=daemon_url, timeout=5.0)
    info = client.get(f"/api/guis/{name}")
    info.raise_for_status()
    gui = info.json()["gui"]
    gui_w = int(gui["width"])
    gui_h = int(gui["height"])

    win_saved = _enable_win_vt_mode()
    posix_saved = None
    if os.name != "nt":
        import termios
        import tty

        fd = sys.stdin.fileno()
        posix_saved = termios.tcgetattr(fd)
        tty.setraw(fd)

    # Alternate screen, hide cursor, enable SGR mouse tracking
    sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[?1000h\x1b[?1006h")
    sys.stdout.flush()

    frame_interval = 1.0 / max(1.0, min(15.0, fps))
    last_frame_at = 0.0
    last_action_msg = "connected"

    try:
        while True:
            term_size = shutil.get_terminal_size((100, 32))
            view_cols = max(20, term_size.columns)
            view_rows = max(8, term_size.lines - 2)

            now = time.time()
            if now - last_frame_at >= frame_interval:
                try:
                    resp = client.get(
                        f"/api/guis/{name}/screenshot",
                        params={"fmt": "jpg", "max_width": 640, "quality": 65},
                    )
                    if resp.status_code == 200:
                        img = Image.open(BytesIO(resp.content))
                        header = (
                            f"\x1b[1;1H\x1b[48;2;9;9;11m\x1b[38;2;161;161;170m"
                            f" agui attach: {name} ({gui['display']})  "
                            f"mode={'sixel' if sixel else 'ansi'}  "
                            f"ctrl+] detach  |  {last_action_msg}"
                            f"\x1b[K\x1b[0m"
                        )
                        if sixel:
                            body = f"\x1b[2;1H{render_sixel(img, min(640, view_cols * 8), min(400, view_rows * 16))}"
                        else:
                            body = f"\x1b[2;1H{render_halfblock(img, view_cols, view_rows)}"
                        sys.stdout.write(header + body)
                        sys.stdout.flush()
                except Exception as exc:
                    last_action_msg = f"frame err: {exc}"
                last_frame_at = now

            data = _read_nonblocking_chars(0.03)
            if not data:
                continue

            # Ctrl+] (ASCII 29) detaches cleanly
            if "\x1d" in data:
                break

            # Parse SGR mouse events first
            mouse_matches = list(SGR_MOUSE_RE.finditer(data))
            if mouse_matches:
                for m in mouse_matches:
                    code, col_s, row_s, state = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
                    if state != "M":
                        continue  # act on press only
                    # Map terminal cell (1-indexed, row 2..view_rows+1) -> GUI pixel coordinates
                    rel_x = max(0.0, min(1.0, (col_s - 1) / max(1, view_cols - 1)))
                    rel_y = max(0.0, min(1.0, (row_s - 2) / max(1, view_rows - 1)))
                    gx = int(rel_x * gui_w)
                    gy = int(rel_y * gui_h)

                    if code == 64:  # wheel up
                        client.post(f"/api/guis/{name}/scroll", json={"x": gx, "y": gy, "delta_y": 3, "agent_id": agent_id})
                        last_action_msg = f"scroll up ({gx},{gy})"
                    elif code == 65:  # wheel down
                        client.post(f"/api/guis/{name}/scroll", json={"x": gx, "y": gy, "delta_y": -3, "agent_id": agent_id})
                        last_action_msg = f"scroll down ({gx},{gy})"
                    elif code in (0, 1, 2):
                        btn = {0: "left", 1: "middle", 2: "right"}[code]
                        client.post(
                            f"/api/guis/{name}/click",
                            json={"x": gx, "y": gy, "button": btn, "agent_id": agent_id, "smooth": True},
                        )
                        last_action_msg = f"{btn} click ({gx},{gy})"
                continue

            # Special keys
            special_map = {
                "\r": "Return",
                "\n": "Return",
                "\x7f": "BackSpace",
                "\x08": "BackSpace",
                "\t": "Tab",
                "\x1b": "Escape",
                "\x1b[A": "Up",
                "\x1b[B": "Down",
                "\x1b[C": "Right",
                "\x1b[D": "Left",
            }
            if data in special_map:
                key_name = special_map[data]
                client.post(f"/api/guis/{name}/key", json={"keys": key_name, "agent_id": agent_id})
                last_action_msg = f"key {key_name}"
            elif all(32 <= ord(c) <= 126 for c in data):
                client.post(f"/api/guis/{name}/type", json={"text": data, "agent_id": agent_id})
                last_action_msg = f"type '{data}'"
    finally:
        # Disable mouse tracking, show cursor, leave alternate screen
        sys.stdout.write("\x1b[?1006l\x1b[?1000l\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()
        if posix_saved is not None:
            import termios

            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, posix_saved)
        _restore_win_vt_mode(win_saved)
        client.close()
