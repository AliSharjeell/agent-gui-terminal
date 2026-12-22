"""Windows host window driver. One stdio worker owns one bot's newly opened windows."""
import base64
import ctypes as c
from ctypes import wintypes as w
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import winreg

from PIL import Image

u = c.windll.user32
k = c.windll.kernel32
u.SetProcessDpiAwarenessContext(c.c_void_p(-4))
k.OpenProcess.restype = w.HANDLE
k.CloseHandle.argtypes = [w.HANDLE]
k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]
class ThreadInfo(c.Structure):
    _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD), ("hwndActive", w.HWND),
                ("hwndFocus", w.HWND), ("rest", w.HWND * 4), ("rect", w.RECT)]


windows = {}
pointers = {}
selected = None
tag = "BUABot-" + os.urandom(16).hex()


def process(hwnd):
    pid = w.DWORD()
    u.GetWindowThreadProcessId(hwnd, c.byref(pid))
    handle = k.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        path = c.create_unicode_buffer(32768)
        size = w.DWORD(len(path))
        if k.QueryFullProcessImageNameW(handle, 0, path, c.byref(size)):
            return os.path.normcase(path.value)
        return ""
    finally:
        k.CloseHandle(handle)


def visible():
    handles = set()

    @c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def collect(hwnd, _):
        if u.IsWindowVisible(hwnd) and not u.GetWindow(hwnd, 4):
            handles.add(hwnd)
        return True

    u.EnumWindows(collect, 0)
    return handles


def browser(app):
    if app == "default":
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice") as key:
            prog = winreg.QueryValueEx(key, "ProgId")[0]
        command = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, prog + r"\shell\open\command")
        path = Path(command.split('"')[1] if command.startswith('"') else command.split(" ")[0])
    elif app in ("chrome", "zen", "msedge", "firefox"):
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                path = Path(winreg.QueryValue(root, "Software\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + app + ".exe").strip('"'))
                break
            except OSError:
                pass
        else:
            path = Path(os.environ["ProgramFiles"]) / "Zen Browser" / "zen.exe"
            if app != "zen":
                raise ValueError("Browser not registered. Try default.")
    else:
        raise ValueError("Use default, chrome, zen, firefox, msedge or files")
    name = path.name.lower()
    if not path.is_absolute() or name not in ("chrome.exe", "zen.exe", "msedge.exe", "firefox.exe", "brave.exe"):
        raise ValueError("Unsupported browser. Choose a supported app explicitly.")
    return path, "-new-window" if name in ("zen.exe", "firefox.exe") else "--new-window"


def launch(app, url):
    global selected
    if app == "files":
        path = Path(os.environ["WINDIR"]) / "explorer.exe"
        args = ["/n,", str(Path.home())]
    else:
        path, flag = browser(app)
        if url and not url.lower().startswith(("https://", "http://")):
            raise ValueError("Only HTTP(S) startup URLs are allowed")
        args = [flag, url or "about:blank"]
    before = visible()
    subprocess.Popen([str(path), *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True)
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        for hwnd in visible() - before:
            if process(hwnd) != os.path.normcase(str(path)):
                continue
            cls = c.create_unicode_buffer(256)
            u.GetClassNameW(hwnd, cls, len(cls))
            if cls.value not in ("CabinetWClass", "Chrome_WidgetWin_1", "MozillaWindowClass"):
                continue
            if u.GetPropW(hwnd, "AguiOwner") or not u.SetPropW(hwnd, "AguiOwner", os.getpid()) or not u.SetPropW(hwnd, tag, 1):
                raise RuntimeError("Cannot tag new window")
            selected = len(windows) + 1
            windows[selected] = (hwnd, app)
            return
        time.sleep(.05)
    raise RuntimeError("No new supported window appeared. Existing windows left alone.")


def tracked(hwnd):
    return u.IsWindow(hwnd) and u.GetPropW(hwnd, tag) == 1


def capture(hwnd, width, height, max_height):
    # PrintWindow with PW_RENDERFULLCONTENT includes GPU-composited browser frames.
    g = c.windll.gdi32
    for fn in (u.GetWindowDC, g.CreateCompatibleDC, g.CreateCompatibleBitmap,
               g.SelectObject, g.CreateDIBSection):
        fn.restype = w.HANDLE
    scale = min(1, 1280 / width, max_height / height)
    dst_w, dst_h = max(1, round(width * scale)), max(1, round(height * scale))
    screen = w.HANDLE(u.GetWindowDC(hwnd))
    src = w.HANDLE(g.CreateCompatibleDC(screen))
    dst = w.HANDLE(g.CreateCompatibleDC(screen))
    bitmap = w.HANDLE(g.CreateCompatibleBitmap(screen, width, height))
    header = (c.c_int32 * 10)(40, dst_w, -dst_h, (32 << 16) | 1)
    bits = c.c_void_p()
    small = w.HANDLE(g.CreateDIBSection(screen, header, 0, c.byref(bits), None, 0))
    old_src = w.HANDLE(g.SelectObject(src, bitmap))
    old_dst = w.HANDLE(g.SelectObject(dst, small))
    try:
        if not bits or not bitmap or not tracked(hwnd) or not u.PrintWindow(hwnd, src, 2):
            raise RuntimeError("Window capture unavailable")
        g.SetStretchBltMode(dst, 4)
        g.SetBrushOrgEx(dst, 0, 0, None)
        if not g.StretchBlt(dst, 0, 0, dst_w, dst_h, src, 0, 0, width, height, 0x00CC0020):
            raise RuntimeError("Window resize failed")
        g.GdiFlush()
        return Image.frombytes("RGB", (dst_w, dst_h), c.string_at(bits, dst_w*dst_h*4), "raw", "BGRX")
    finally:
        g.SelectObject(src, old_src)
        g.SelectObject(dst, old_dst)
        g.DeleteObject(bitmap)
        g.DeleteObject(small)
        g.DeleteDC(src)
        g.DeleteDC(dst)
        u.ReleaseDC(hwnd, screen)


def act(cmd):
    global selected
    op = cmd["op"]
    if op == "open":
        launch(cmd.get("app", "default"), cmd.get("url", ""))
    if op == "switch":
        target = int(cmd["id"])
        if target not in windows or not tracked(windows[target][0]):
            raise ValueError("Window unavailable")
        selected = target
        u.SetForegroundWindow(windows[target][0])
    if op in ("open", "switch", "list"):
        return {"selected": selected, "windows": {i: app for i, (h, app) in windows.items() if tracked(h)}}
    hwnd = windows[selected][0]
    if not tracked(hwnd) or u.IsIconic(hwnd):
        raise ValueError("Window closed or minimized. Restore it or open a new window.")
    rect = w.RECT()
    if not u.GetWindowRect(hwnd, c.byref(rect)):
        raise ValueError("Window unavailable")
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0 or width * height > 40_000_000:
        raise ValueError("Resize the window before capture")
    if op == "shot":
        image = capture(hwnd, width, height, 720 if cmd.get("height") == 720 else 480)
        out = io.BytesIO()
        image.save(out, "JPEG", quality=65)
        return {"frame": "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode(),
                "width": image.width, "height": image.height, "pointer": pointers.get(hwnd)}
    if op not in ("click", "scroll", "type", "key"):
        raise ValueError("Use list, open, switch, click, scroll, type or key")
    if u.GetForegroundWindow() != hwnd:
        u.SetForegroundWindow(hwnd)
    if u.GetForegroundWindow() != hwnd:
        raise ValueError("Focus the bot window first")
    if op in ("click", "scroll"):
        # Normalized coordinates remain valid for both preview sizes.
        x, y = float(cmd["x"]), float(cmd["y"])
        if not (0 <= x < 1 and 0 <= y < 1):
            raise ValueError("Use fractions of window width and height")
        pt = w.POINT()
        u.GetCursorPos(c.byref(pt))
        end = w.POINT(rect.left + int(width*x), rect.top + int(height*y))
        for i in range(1, 9):
            t = i/8
            s = t*t*(3-2*t)
            if u.GetForegroundWindow() != hwnd or not tracked(hwnd):
                raise ValueError("Focus changed")
            u.SetCursorPos(round(pt.x+(end.x-pt.x)*s), round(pt.y+(end.y-pt.y)*s))
            time.sleep(.008)
        actual = w.POINT()
        u.GetCursorPos(c.byref(actual))
        if (actual.x, actual.y) != (end.x, end.y) or u.GetAncestor(u.WindowFromPoint(actual), 2) != hwnd or u.GetForegroundWindow() != hwnd:
            raise ValueError("Pointer moved or target covered")
        pointers[hwnd] = {"x": x, "y": y}
        if op == "click":
            u.mouse_event(6, 0, 0, 0, 0)
        else:
            u.mouse_event(0x800, 0, 0, 120*max(-10, min(10, int(cmd["delta"]))), 0)
    else:
        info = ThreadInfo()
        info.cbSize = c.sizeof(info)
        if not u.GetGUIThreadInfo(0, c.byref(info)) or u.GetAncestor(info.hwndFocus, 2) != hwnd:
            raise ValueError("No focused control in this window")
        if op == "type":
            for unit in memoryview(cmd["text"].encode("utf-16-le")).cast("H"):
                if not tracked(hwnd) or u.GetForegroundWindow() != hwnd or not u.PostMessageW(info.hwndFocus, 0x102, unit, 1):
                    raise ValueError("Text interrupted. Check before continuing.")
        else:
            key = {"enter":13, "tab":9, "escape":27, "backspace":8, "down":40, "up":38, "left":37, "right":39}[cmd["key"].lower()]
            u.PostMessageW(info.hwndFocus, 0x100, key, 1)
            u.PostMessageW(info.hwndFocus, 0x101, key, 0xC0000001)
    return {"dispatched": op, "window": selected}


if __name__ == "__main__":
    try:
        for line in sys.stdin:
            try:
                print(json.dumps({"value": act(json.loads(line))}), flush=True)
            except Exception as exc:
                print(json.dumps({"error": str(exc)}), flush=True)
    finally:
        for handle, _ in windows.values():
            if tracked(handle):
                u.RemovePropW(handle, tag)
                u.RemovePropW(handle, "AguiOwner")
