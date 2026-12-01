"""Generate crisp macOS-style squircle dock icons (supersampled 256->64 PNGs) using Pillow."""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw

OUT_DIR = Path(__file__).resolve().parents[1] / "src" / "agent_gui_terminal" / "assets" / "icons"
SIZE = 256
FINAL = 64


def _squircle_mask(size: int = SIZE, radius: int = 58) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle((8, 8, size - 8, size - 8), radius=radius, fill=255)
    return mask


def _gradient_bg(top_rgb: tuple[int, int, int], bot_rgb: tuple[int, int, int]) -> Image.Image:
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    px = img.load()
    for y in range(SIZE):
        t = y / float(SIZE - 1)
        r = int(top_rgb[0] + (bot_rgb[0] - top_rgb[0]) * t)
        g = int(top_rgb[1] + (bot_rgb[1] - top_rgb[1]) * t)
        b = int(top_rgb[2] + (bot_rgb[2] - top_rgb[2]) * t)
        for x in range(SIZE):
            px[x, y] = (r, g, b, 255)
    mask = _squircle_mask()
    out = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    # Subtle inner glass bevel border
    d = ImageDraw.Draw(out)
    d.rounded_rectangle((10, 10, SIZE - 10, SIZE - 10), radius=56, outline=(255, 255, 255, 42), width=3)
    return out


def _save(img: Image.Image, name: str) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    small = img.resize((FINAL, FINAL), Image.Resampling.LANCZOS)
    small.save(OUT_DIR / f"{name}.png", format="PNG", optimize=True)


def make_browser() -> None:
    # macOS Safari-inspired blue glass compass squircle
    img = _gradient_bg((56, 189, 248), (29, 78, 216))
    d = ImageDraw.Draw(img)
    cx, cy, rad = 128, 128, 84
    # Outer white ring
    d.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), outline=(255, 255, 255, 230), width=8)
    # Compass tick marks
    for deg in range(0, 360, 30):
        ang = math.radians(deg)
        r_in = rad - (18 if deg % 90 == 0 else 11)
        x1, y1 = cx + math.cos(ang) * r_in, cy + math.sin(ang) * r_in
        x2, y2 = cx + math.cos(ang) * (rad - 4), cy + math.sin(ang) * (rad - 4)
        d.line((x1, y1, x2, y2), fill=(255, 255, 255, 195), width=4 if deg % 90 == 0 else 2)
    # Angled red/white compass needle
    d.polygon([(128, 128), (112, 112), (186, 70), (144, 144)], fill=(239, 68, 68, 255))
    d.polygon([(128, 128), (144, 144), (70, 186), (112, 112)], fill=(248, 250, 252, 255))
    d.ellipse((cx - 10, cy - 10, cx + 10, cy + 10), fill=(226, 232, 240, 255))
    _save(img, "browser")


def make_files() -> None:
    # macOS Finder-inspired split two-tone blue squircle with minimal smile
    base = _gradient_bg((56, 189, 248), (37, 99, 235))
    right = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    dr = ImageDraw.Draw(right)
    dr.polygon([(134, 0), (SIZE, 0), (SIZE, SIZE), (118, SIZE), (148, 146), (110, 146)], fill=(224, 242, 254, 255))
    mask = _squircle_mask()
    clipped_right = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    clipped_right.paste(right, (0, 0), mask)
    base = Image.alpha_composite(base, clipped_right)

    d = ImageDraw.Draw(base)
    # Subtle dividing nose ridge shadow
    d.line([(134, 10), (110, 146), (148, 146), (118, SIZE - 10)], fill=(30, 64, 175, 55), width=4)
    # Eyes
    d.rounded_rectangle((70, 78, 88, 114), radius=9, fill=(24, 24, 27, 230))
    d.rounded_rectangle((168, 78, 186, 114), radius=9, fill=(24, 24, 27, 230))
    # Subtle smile arc
    d.arc((64, 108, 192, 198), start=22, end=158, fill=(24, 24, 27, 230), width=12)
    # Bevel border
    d.rounded_rectangle((10, 10, SIZE - 10, SIZE - 10), radius=56, outline=(255, 255, 255, 85), width=4)
    _save(base, "files")


def make_terminal() -> None:
    # macOS Terminal dark obsidian squircle with silver bezel and crisp >_
    img = _gradient_bg((39, 39, 42), (16, 16, 20))
    d = ImageDraw.Draw(img)
    # Metallic bezel rim
    d.rounded_rectangle((12, 12, SIZE - 12, SIZE - 12), radius=54, outline=(161, 161, 170, 180), width=8)
    # Crisp ">" chevron
    d.line([(62, 86), (112, 124), (62, 162)], fill=(244, 244, 245, 255), width=18, joint="curve")
    # Crisp "_" underscore
    d.rounded_rectangle((126, 152, 194, 170), radius=8, fill=(52, 211, 153, 255))
    _save(img, "terminal")


def make_notes() -> None:
    # macOS Notes crisp paper sheet with warm golden-amber header
    img = _gradient_bg((252, 252, 253), (235, 235, 240))
    header = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    dh = ImageDraw.Draw(header)
    dh.rectangle((0, 0, SIZE, 78), fill=(245, 158, 11, 255))
    dh.rectangle((0, 0, SIZE, 42), fill=(251, 191, 36, 255))
    clipped_header = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    clipped_header.paste(header, (0, 0), _squircle_mask())
    img = Image.alpha_composite(img, clipped_header)

    d = ImageDraw.Draw(img)
    # Dotted divider under amber bar
    d.line([(10, 78), (SIZE - 10, 78)], fill=(217, 119, 6, 180), width=4)
    # Subtle paper rules
    for y in (122, 162, 202):
        d.line([(36, y), (SIZE - 36, y)], fill=(203, 213, 225, 255), width=5)
    # Accent text lines
    d.rounded_rectangle((42, 98, 172, 112), radius=6, fill=(63, 63, 70, 220))
    d.rounded_rectangle((42, 138, 206, 152), radius=6, fill=(113, 113, 122, 190))
    d.rounded_rectangle((42, 178, 148, 192), radius=6, fill=(113, 113, 122, 170))
    d.rounded_rectangle((10, 10, SIZE - 10, SIZE - 10), radius=56, outline=(255, 255, 255, 110), width=4)
    _save(img, "notes")


def make_calculator() -> None:
    # macOS Calculator dark graphite squircle with signature orange operator column
    img = _gradient_bg((52, 52, 58), (24, 24, 28))
    d = ImageDraw.Draw(img)
    # Top display bar
    d.rounded_rectangle((36, 36, 220, 82), radius=14, fill=(18, 18, 22, 255), outline=(82, 82, 91, 140), width=2)
    # Subtle "0" indicator pill in display
    d.rounded_rectangle((178, 48, 204, 70), radius=8, outline=(244, 244, 245, 220), width=5)
    # 3x3 button grid (left 2 cols dark zinc, right col macOS orange)
    cols = [38, 104, 170]
    rows = [100, 156]
    for r_idx, y in enumerate(rows):
        for c_idx, x in enumerate(cols):
            is_orange = c_idx == 2
            fill = (249, 115, 22, 255) if is_orange else (82, 82, 91, 255)
            d.rounded_rectangle((x, y, x + 48, y + 44), radius=14, fill=fill)
            # Crisp +, -, = symbols
            cx, cy = x + 24, y + 22
            if c_idx == 2 and r_idx == 0:
                d.line([(cx - 10, cy), (cx + 10, cy)], fill=(255, 255, 255, 255), width=5)
                d.line([(cx, cy - 10), (cx, cy + 10)], fill=(255, 255, 255, 255), width=5)
            elif c_idx == 2 and r_idx == 1:
                d.line([(cx - 10, cy - 5), (cx + 10, cy - 5)], fill=(255, 255, 255, 255), width=5)
                d.line([(cx - 10, cy + 5), (cx + 10, cy + 5)], fill=(255, 255, 255, 255), width=5)
            else:
                d.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill=(228, 228, 231, 220))
    d.rounded_rectangle((10, 10, SIZE - 10, SIZE - 10), radius=56, outline=(255, 255, 255, 45), width=3)
    _save(img, "calculator")


def main() -> None:
    make_browser()
    make_files()
    make_terminal()
    make_notes()
    make_calculator()
    print(f"Generated 5 macOS-style squircle icons in {OUT_DIR}")


if __name__ == "__main__":
    main()
