"""Scripted window robot for the Nitto 1320 Legends client.

Replaces the computer_use cursor for repeatable game tests:
  - finds the game window by process name
  - clicks / hovers by sending window messages (no cursor movement, works in the
    background) with a foreground SendInput fallback (`fg`)
  - captures screenshots with PrintWindow or a screen grab

Coordinates are pixels relative to the game's outer window (the same frame as
screenshots saved here and by computer_use: title bar included).

Examples:
  python nitto1320/tools/gamebot.py info
  python nitto1320/tools/gamebot.py shot work/captures/now.png
  python nitto1320/tools/gamebot.py click 31 72
  python nitto1320/tools/gamebot.py click 31 72 --fg
  python nitto1320/tools/gamebot.py run work/scripts/move_home.txt
"""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import shlex
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# --- ctypes signatures -----------------------------------------------------

LRESULT = ctypes.c_ssize_t
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
user32.ScreenToClient.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.SendMessageW.restype = LRESULT
user32.WindowFromPoint.argtypes = [wt.POINT]
user32.WindowFromPoint.restype = wt.HWND
user32.GetForegroundWindow.restype = wt.HWND
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.BringWindowToTop.argtypes = [wt.HWND]
user32.SetActiveWindow.argtypes = [wt.HWND]
user32.SetActiveWindow.restype = wt.HWND
user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
kernel32.GetCurrentThreadId.restype = wt.DWORD
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.IsIconic.argtypes = [wt.HWND]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.GetWindowDC.argtypes = [wt.HWND]
user32.GetWindowDC.restype = wt.HDC
user32.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]

kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.CloseHandle.argtypes = [wt.HANDLE]

gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
gdi32.SelectObject.restype = wt.HGDIOBJ
gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wt.HDC]
gdi32.GetDIBits.argtypes = [wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT]

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

SW_RESTORE = 9

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
MK_LBUTTON = 0x0001
PW_RENDERFULLCONTENT = 2

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
        ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]

VK = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "shift": 0x10,
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "insert": 0x2D, "delete": 0x2E,
}
for _i in range(1, 13):
    VK[f"f{_i}"] = 0x6F + _i


# --- window discovery ------------------------------------------------------

def _exe_name(pid: int) -> str:
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return Path(buf.value).name
        return ""
    finally:
        kernel32.CloseHandle(h)


def _title(hwnd: int) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _pid(hwnd: int) -> int:
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _rect(hwnd: int) -> wt.RECT:
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r


def list_windows() -> list[dict]:
    found: list[dict] = []

    def cb(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        title = _title(hwnd)
        if not title:
            return True
        pid = _pid(hwnd)
        r = _rect(hwnd)
        found.append({
            "hwnd": int(hwnd), "pid": pid, "title": title, "class_name": _class(hwnd),
            "exe": _exe_name(pid), "rect": (r.left, r.top, r.right, r.bottom),
        })
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return found


def find_window(pid: int | None = None, exe: str = "NittoLegendsBeta.exe") -> int:
    wanted = exe.lower()
    wins = list_windows()
    if pid:
        for w in wins:
            if w["pid"] == pid:
                return w["hwnd"]
    for w in wins:
        if w["exe"].lower() == wanted:
            return w["hwnd"]
    for w in wins:
        if "nitto legends" in w["title"].lower():
            return w["hwnd"]
    raise SystemExit(f"game window not found (pid={pid}, exe={exe}); visible: " +
                     ", ".join(f"{w['title']}!{w['pid']}" for w in wins[:12]))


class GameWindow:
    def __init__(self, hwnd: int):
        self.hwnd = hwnd
        self.pid = _pid(hwnd)
        self.title = _title(hwnd)

    # geometry ---------------------------------------------------------
    def rect(self) -> wt.RECT:
        return _rect(self.hwnd)

    def client_origin(self) -> tuple[int, int]:
        pt = wt.POINT(0, 0)
        user32.ClientToScreen(self.hwnd, ctypes.byref(pt))
        return int(pt.x), int(pt.y)

    def offsets(self) -> tuple[int, int]:
        """Window-relative pixel (as in screenshots) -> client pixel offset."""
        r = self.rect()
        cx, cy = self.client_origin()
        return cx - r.left, cy - r.top

    def to_client(self, wx: int, wy: int) -> tuple[int, int]:
        ox, oy = self.offsets()
        return int(wx - ox), int(wy - oy)

    def to_screen(self, wx: int, wy: int) -> tuple[int, int]:
        cx, cy = self.to_client(wx, wy)
        ox, oy = self.client_origin()
        return ox + cx, oy + cy

    def from_client(self, cx: int, cy: int) -> tuple[int, int]:
        """Client pixel (game's own 800x600 coordinates) -> window-relative pixel."""
        ox, oy = self.offsets()
        return int(cx + ox), int(cy + oy)

    def info(self) -> dict:
        r = self.rect()
        crect = wt.RECT()
        user32.GetClientRect(self.hwnd, ctypes.byref(crect))
        return {
            "hwnd": self.hwnd, "pid": self.pid, "title": self.title,
            "rect": (r.left, r.top, r.right, r.bottom),
            "size": (r.right - r.left, r.bottom - r.top),
            "client_size": (crect.right, crect.bottom),
            "client_offset": self.offsets(),
            "foreground": user32.GetForegroundWindow() == self.hwnd,
        }

    # input ------------------------------------------------------------
    def _focus_fg(self) -> None:
        if user32.IsIconic(self.hwnd):
            user32.ShowWindow(self.hwnd, SW_RESTORE)
            time.sleep(0.3)
        cur_tid = kernel32.GetCurrentThreadId()
        fg = user32.GetForegroundWindow()
        tids = {cur_tid, user32.GetWindowThreadProcessId(self.hwnd, None)}
        if fg:
            tids.add(user32.GetWindowThreadProcessId(fg, None))
        attached = []
        for tid in tids:
            if tid and tid != cur_tid and user32.AttachThreadInput(cur_tid, tid, True):
                attached.append(tid)
        try:
            user32.BringWindowToTop(self.hwnd)
            user32.SetForegroundWindow(self.hwnd)
            user32.SetActiveWindow(self.hwnd)
        finally:
            for tid in attached:
                user32.AttachThreadInput(cur_tid, tid, False)
        time.sleep(0.15)
        # Activating the window can drop focus from a Flash text field on the
        # first synthetic click; that is why clicks are delivered after this.

    def move(self, wx: int, wy: int, fg: bool = False) -> None:
        cx, cy = self.to_client(wx, wy)
        if fg:
            self._focus_fg()
            sx, sy = self.to_screen(wx, wy)
            user32.SetCursorPos(sx, sy)
            return
        # Post to the deepest window under the point (usually the game window).
        sx, sy = self.to_screen(wx, wy)
        target = user32.WindowFromPoint(wt.POINT(sx, sy)) or self.hwnd
        pt = wt.POINT(sx, sy)
        user32.ScreenToClient(target, ctypes.byref(pt))
        lp = _lparam(pt.x, pt.y)
        user32.PostMessageW(target, WM_MOUSEMOVE, 0, lp)

    def _fg_mouse(self, sx: int, sy: int, down_only: bool = False) -> None:
        user32.SetCursorPos(sx, sy)
        time.sleep(0.05)
        inp = INPUT()
        inp.type = INPUT_MOUSE
        inp.u.mi = MOUSEINPUT(sx, sy, 0, MOUSEEVENTF_LEFTDOWN, 0, 0)
        # SendInput with absolute coordinates would need normalisation; the
        # cursor is already positioned, so send relative (dx=dy=0) button events.
        inp.u.mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, 0)
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        if not down_only:
            time.sleep(0.05)
            up = INPUT()
            up.type = INPUT_MOUSE
            up.u.mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, 0)
            user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))

    def click(self, wx: int, wy: int, double: bool = False, fg: bool = False,
              hold: float = 0.06, gap: float = 0.12) -> None:
        cx, cy = self.to_client(wx, wy)
        sx, sy = self.to_screen(wx, wy)
        if fg:
            self._focus_fg()
            for i in range(2 if double else 1):
                self._fg_mouse(sx, sy)
                if i == 0:
                    time.sleep(gap)
            return
        target = user32.WindowFromPoint(wt.POINT(sx, sy)) or self.hwnd
        pt = wt.POINT(sx, sy)
        user32.ScreenToClient(target, ctypes.byref(pt))
        lp = _lparam(pt.x, pt.y)

        def press():
            user32.PostMessageW(target, WM_MOUSEMOVE, 0, lp)
            time.sleep(0.03)
            user32.PostMessageW(target, WM_LBUTTONDOWN, MK_LBUTTON, lp)
            time.sleep(hold)
            user32.PostMessageW(target, WM_LBUTTONUP, 0, lp)

        # A click also sets the cursor position for apps that poll the mouse.
        press()
        if double:
            time.sleep(gap)
            user32.PostMessageW(target, WM_LBUTTONDBLCLK, MK_LBUTTON, lp)
            time.sleep(hold)
            user32.PostMessageW(target, WM_LBUTTONUP, 0, lp)

    def key(self, name: str, fg: bool = False) -> None:
        vk = _vk(name)
        if fg:
            self._focus_fg()
            _send_vk(vk, True)
            time.sleep(0.03)
            _send_vk(vk, False)
            return
        user32.PostMessageW(self.hwnd, WM_KEYDOWN, vk, 0)
        time.sleep(0.03)
        user32.PostMessageW(self.hwnd, WM_KEYUP, vk, 0)

    def type_text(self, text: str, fg: bool = True, clear: bool = False) -> None:
        self._focus_fg()
        if clear:
            # Ctrl+A then Backspace, for retrying a field that may hold text.
            _send_vk(VK["ctrl"], True)
            _send_vk(ord("A"), True)
            _send_vk(ord("A"), False)
            _send_vk(VK["ctrl"], False)
            time.sleep(0.05)
            _send_vk(VK["backspace"], True)
            _send_vk(VK["backspace"], False)
            time.sleep(0.05)
        for ch in text:
            if ch in "\r\n":
                _send_vk(VK["enter"], True)
                time.sleep(0.02)
                _send_vk(VK["enter"], False)
            else:
                _send_unicode(ch)
            time.sleep(0.03)

    # client-coordinate helpers (cx, cy are the game's own 800x600 pixels) -----
    def click_client(self, cx: int, cy: int, double: bool = False) -> None:
        wx, wy = self.from_client(cx, cy)
        self.click(wx, wy, double=double, fg=True)

    def mouse_down_client(self, cx: int, cy: int) -> None:
        self._focus_fg()
        wx, wy = self.from_client(cx, cy)
        sx, sy = self.to_screen(wx, wy)
        self._fg_mouse(sx, sy, down_only=True)

    def mouse_up(self) -> None:
        inp = INPUT()
        inp.type = INPUT_MOUSE
        inp.u.mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, 0)
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def key_down(self, name: str) -> None:
        self._focus_fg()
        _send_vk(_vk(name), True)
        time.sleep(0.03)

    def key_up(self, name: str) -> None:
        _send_vk(_vk(name), False)

    def wheel(self, wx: int, wy: int, delta: int = -120, fg: bool = False) -> None:
        if fg:
            self._focus_fg()
            sx, sy = self.to_screen(wx, wy)
            user32.SetCursorPos(sx, sy)
            user32.mouse_event(0x0800, 0, 0, delta, 0)
            return
        cx, cy = self.to_client(wx, wy)
        lp = _lparam(cx, cy)
        wparam = ((delta & 0xFFFF) << 16)
        user32.PostMessageW(self.hwnd, 0x020A, wparam, lp)

    # capture ----------------------------------------------------------
    def shot(self, path: str | Path | None = None, mode: str = "auto", client_only: bool = False):
        from PIL import Image, ImageGrab

        r = self.rect()
        w, h = r.right - r.left, r.bottom - r.top
        out = Path(path) if path else (ROOT / "work" / "captures" / "bot_shot.png")
        if not out.is_absolute():
            out = (ROOT / out).resolve() if (ROOT / out).exists() or str(out).startswith(("work", ".")) else Path(out).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
        img = None
        err = None
        if mode in ("auto", "print"):
            try:
                img = self._printwindow()
            except Exception as exc:  # pragma: no cover - fallback below
                err = exc
                img = None
        if img is None or (mode == "auto" and _looks_blank(img)):
            try:
                g = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom), all_screens=True)
                img = g.convert("RGB")
            except Exception as exc:  # pragma: no cover
                if img is None:
                    raise SystemExit(f"screenshot failed: print={err!r} grab={exc!r}")
        if client_only:
            ox, oy = self.offsets()
            crect = wt.RECT()
            user32.GetClientRect(self.hwnd, ctypes.byref(crect))
            img = img.crop((ox, oy, ox + crect.right, oy + crect.bottom))
        img.save(out)
        return out, img.size

    def _printwindow(self):
        from PIL import Image

        r = self.rect()
        w, h = r.right - r.left, r.bottom - r.top
        hdc = user32.GetWindowDC(self.hwnd)
        mdc = gdi32.CreateCompatibleDC(hdc)
        bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
        old = gdi32.SelectObject(mdc, bmp)
        try:
            ok = user32.PrintWindow(self.hwnd, mdc, PW_RENDERFULLCONTENT)
            bi = BITMAPINFO()
            bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bi.bmiHeader.biWidth = w
            bi.bmiHeader.biHeight = -h
            bi.bmiHeader.biPlanes = 1
            bi.bmiHeader.biBitCount = 32
            bi.bmiHeader.biCompression = 0
            buf = ctypes.create_string_buffer(w * h * 4)
            got = gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
            if not ok and got == 0:
                raise OSError("PrintWindow/GetDIBits failed")
            return Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
        finally:
            gdi32.SelectObject(mdc, old)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mdc)
            user32.ReleaseDC(self.hwnd, hdc)


def _looks_blank(img) -> bool:
    """True for an all-black / single-colour PrintWindow result."""
    try:
        colors = img.resize((40, 30)).getcolors(maxcolors=40 * 30) or []
        return len(colors) < 3
    except Exception:
        return False


def _lparam(x: int, y: int) -> int:
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def _vk(name: str) -> int:
    low = name.lower()
    if low in VK:
        return VK[low]
    if len(name) == 1:
        return ord(name.upper())
    raise SystemExit(f"unknown key: {name}")


def _send_vk(vk: int, down: bool) -> None:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki = KEYBDINPUT(vk, 0, 0 if down else KEYEVENTF_KEYUP, 0, 0)
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _send_unicode(ch: str) -> None:
    for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.u.ki = KEYBDINPUT(0, ord(ch), flags, 0, 0)
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def open_window(args) -> GameWindow:
    return GameWindow(find_window(args.pid, args.exe))


# --- script runner ---------------------------------------------------------

def run_script(gw: GameWindow, lines: list[str], default_fg: bool = True) -> None:
    for lineno, raw in enumerate(lines, 1):
        line = raw.replace("\ufeff", "").strip()
        if not line or line.startswith("#"):
            continue
        parts = shlex.split(line, posix=True)
        cmd = parts[0].lower()
        flags = set(parts[1:])
        try:
            if cmd in ("click", "clickc"):
                nums = [p for p in parts[1:] if _is_number(p)]
                x, y = int(float(nums[0])), int(float(nums[1]))
                if cmd == "clickc":
                    x, y = gw.from_client(x, y)
                fg = ("fg" in flags) or ("bg" not in flags and default_fg)
                gw.click(x, y, double=("double" in flags or "2" in flags), fg=fg)
            elif cmd in ("move", "movec"):
                nums = [p for p in parts[1:] if _is_number(p)]
                x, y = int(float(nums[0])), int(float(nums[1]))
                if cmd == "movec":
                    x, y = gw.from_client(x, y)
                fg = ("fg" in flags) or ("bg" not in flags and default_fg)
                gw.move(x, y, fg=fg)
            elif cmd == "wait":
                ms = int(float(parts[1].replace("ms", "")))
                time.sleep(ms / 1000.0)
            elif cmd in ("shot", "shotc"):
                path = next((p for p in parts[1:] if p not in ("grab", "print", "auto", "client")), None)
                mode = "grab" if "grab" in flags else "print" if "print" in flags else "auto"
                out, size = gw.shot(path, mode, client_only=(cmd == "shotc" or "client" in flags))
                print(f"shot {out} {size[0]}x{size[1]}")
            elif cmd == "key":
                fg = ("fg" in flags) or ("bg" not in flags and default_fg)
                gw.key(parts[1], fg=fg)
            elif cmd == "type":
                text = line.split("type", 1)[1].strip()
                gw.type_text(text)
            elif cmd == "setfield":
                # setfield <client x> <client y> <text with spaces>: click a text field, select its
                # current contents (Ctrl+A, Backspace) and type the replacement.
                gw.click_client(int(float(parts[1])), int(float(parts[2])))
                time.sleep(0.2)
                gw.type_text(" ".join(parts[3:]), clear=True)
            elif cmd == "keydown":
                gw.key_down(parts[1])
            elif cmd == "keyup":
                gw.key_up(parts[1])
            elif cmd == "mousedown":
                gw.mouse_down_client(int(float(parts[1])), int(float(parts[2])))
            elif cmd == "mouseup":
                gw.mouse_up()
            elif cmd == "double":
                x, y = int(float(parts[1])), int(float(parts[2]))
                fg = ("fg" in flags) or ("bg" not in flags and default_fg)
                gw.click(x, y, double=True, fg=fg)
            elif cmd == "info":
                print(gw.info())
            else:
                raise SystemExit(f"line {lineno}: unknown command {cmd!r}")
        except SystemExit:
            raise
        except Exception as exc:  # pragma: no cover
            raise SystemExit(f"line {lineno} ({line!r}): {exc}") from exc


def _is_number(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


# --- CLI -------------------------------------------------------------------

def _is_number(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


# --- CLI -------------------------------------------------------------------

def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Scripted window robot for the Nitto client")
    ap.add_argument("--pid", type=int, default=None, help="game process id (default: NittoLegendsBeta.exe)")
    ap.add_argument("--exe", default="NittoLegendsBeta.exe")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("info")
    sub.add_parser("windows")
    p_waitwin = sub.add_parser("waitwin")
    p_waitwin.add_argument("timeout_ms", type=int, nargs="?", default=20000)
    for name in ("shot", "shotc"):
        p_shot = sub.add_parser(name)
        p_shot.add_argument("path", nargs="?")
        p_shot.add_argument("--grab", action="store_true", help="screen grab instead of PrintWindow")
        p_shot.add_argument("--print", dest="use_print", action="store_true", help="PrintWindow only")

    for name in ("click", "clickc"):
        p_click = sub.add_parser(name)
        p_click.add_argument("x", type=int)
        p_click.add_argument("y", type=int)
        p_click.add_argument("--double", action="store_true")
        p_click.add_argument("--fg", dest="fg", action="store_true", default=None)
        p_click.add_argument("--bg", dest="fg", action="store_false")

    for name in ("move", "movec"):
        p_move = sub.add_parser(name)
        p_move.add_argument("x", type=int)
        p_move.add_argument("y", type=int)
        p_move.add_argument("--fg", dest="fg", action="store_true", default=None)
        p_move.add_argument("--bg", dest="fg", action="store_false")

    p_key = sub.add_parser("key")
    p_key.add_argument("name")
    p_key.add_argument("--fg", dest="fg", action="store_true", default=None)
    p_key.add_argument("--bg", dest="fg", action="store_false")

    p_type = sub.add_parser("type")
    p_type.add_argument("text")

    p_wait = sub.add_parser("wait")
    p_wait.add_argument("ms", type=int)

    p_wheel = sub.add_parser("wheel")
    p_wheel.add_argument("x", type=int)
    p_wheel.add_argument("y", type=int)
    p_wheel.add_argument("delta", type=int, nargs="?", default=-120)
    p_wheel.add_argument("--fg", dest="fg", action="store_true", default=None)
    p_wheel.add_argument("--bg", dest="fg", action="store_false")

    p_run = sub.add_parser("run")
    p_run.add_argument("script")
    p_run.add_argument("--fg", dest="fg", action="store_true", default=None)
    p_run.add_argument("--bg", dest="fg", action="store_false")

    args = ap.parse_args(argv)
    if args.cmd == "windows":
        for w in list_windows():
            print(w)
        return
    if args.cmd == "waitwin":
        deadline = time.time() + args.timeout_ms / 1000.0
        hwnd = 0
        while time.time() < deadline:
            try:
                hwnd = find_window(args.pid, args.exe)
                break
            except SystemExit:
                time.sleep(0.3)
        if not hwnd:
            raise SystemExit("game window did not appear")
        gw = GameWindow(hwnd)
        print(gw.info())
        return
    gw = open_window(args)
    if args.cmd == "info":
        print(gw.info())
    elif args.cmd in ("shot", "shotc"):
        mode = "grab" if getattr(args, "grab", False) else "print" if getattr(args, "use_print", False) else "auto"
        out, size = gw.shot(args.path, mode, client_only=(args.cmd == "shotc"))
        print(f"shot {out} {size[0]}x{size[1]}")
    elif args.cmd in ("click", "clickc"):
        fg = True if args.fg is None else args.fg
        x, y = (gw.from_client(args.x, args.y) if args.cmd == "clickc" else (args.x, args.y))
        gw.click(x, y, double=args.double, fg=fg)
    elif args.cmd in ("move", "movec"):
        fg = True if args.fg is None else args.fg
        x, y = (gw.from_client(args.x, args.y) if args.cmd == "movec" else (args.x, args.y))
        gw.move(x, y, fg=fg)
    elif args.cmd == "key":
        fg = True if args.fg is None else args.fg
        gw.key(args.name, fg=fg)
    elif args.cmd == "type":
        gw.type_text(args.text)
    elif args.cmd == "wait":
        time.sleep(args.ms / 1000.0)
    elif args.cmd == "wheel":
        fg = True if args.fg is None else args.fg
        gw.wheel(args.x, args.y, args.delta, fg=fg)
    elif args.cmd == "run":
        script = Path(args.script)
        if not script.is_absolute():
            script = (ROOT / script) if (ROOT / script).exists() else script.resolve()
        fg = True if args.fg is None else args.fg
        run_script(gw, script.read_text(encoding="utf-8").splitlines(), default_fg=fg)


if __name__ == "__main__":
    main()
