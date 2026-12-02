"""HoneyCome 窗口操控核心库。

只用 Win32 + Pillow：找窗口、取客户区、截屏、鼠标/键盘注入。
所有对外坐标都是「客户区坐标」(client px)，与截屏像素一一对应。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import time
from dataclasses import dataclass

from PIL import Image

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

# ---------------------------------------------------------------- DPI

def set_dpi_aware() -> str:
    """让本进程按物理像素工作，避免系统缩放把注入坐标二次缩放（点击偏移头号成因）。"""
    try:
        # PER_MONITOR_AWARE_V2 = -4
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return "per-monitor-v2"
    except Exception:
        pass
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        return "per-monitor"
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
        return "system"
    except Exception:
        return "none"


# ---------------------------------------------------------------- window

@dataclass
class WinRect:
    x: int
    y: int
    w: int
    h: int


def find_window(title: str = "HoneyCome", pid: int | None = None) -> int:
    """按窗口标题精确匹配（不是包含），或按进程 id 匹配。"""
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        if pid is not None:
            wpid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
            if wpid.value == pid:
                found.append(hwnd)
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        if buf.value.strip() == title:
            found.append(hwnd)
        return True

    user32.EnumWindows(cb, 0)
    if not found:
        raise RuntimeError(f"找不到窗口: {title}")
    return found[0]


def window_rect(hwnd: int) -> WinRect:
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return WinRect(r.left, r.top, r.right - r.left, r.bottom - r.top)


def client_screen_rect(hwnd: int) -> WinRect:
    r = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    pt = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return WinRect(pt.x, pt.y, r.right, r.bottom)


def is_foreground(hwnd: int) -> bool:
    return user32.GetForegroundWindow() == hwnd


def activate(hwnd: int) -> bool:
    """把游戏窗口置前。用 AttachThreadInput 绕过前台锁。"""
    if is_foreground(hwnd):
        return True
    fg = user32.GetForegroundWindow()
    tid_cur = ctypes.windll.kernel32.GetCurrentThreadId()
    tid_fg = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = False
    if tid_fg and tid_fg != tid_cur:
        attached = bool(user32.AttachThreadInput(tid_cur, tid_fg, True))
    try:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(tid_cur, tid_fg, False)
    for _ in range(40):
        if is_foreground(hwnd):
            return True
        time.sleep(0.05)
    return is_foreground(hwnd)


# ---------------------------------------------------------------- capture

class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]


SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
PW_CLIENTONLY = 1
PW_RENDERFULLCONTENT = 2


def _bitmap_from_dc(screen_dc, x, y, w, h) -> Image.Image:
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)
    bmp = gdi32.CreateCompatibleBitmap(screen_dc, w, h)
    gdi32.SelectObject(mem_dc, bmp)
    ok = gdi32.BitBlt(mem_dc, 0, 0, w, h, screen_dc, x, y, SRCCOPY | CAPTUREBLT)
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = w
    bi.bmiHeader.biHeight = -h
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bi.bmiHeader.biCompression = 0
    buf = ctypes.create_string_buffer(w * h * 4)
    if ok:
        gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem_dc)
    if not ok:
        raise RuntimeError("BitBlt 失败")
    return Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")


def capture(hwnd: int) -> tuple[Image.Image, WinRect]:
    """截客户区。先 PrintWindow(不吃遮挡)，不行退回屏幕 BitBlt。"""
    cr = client_screen_rect(hwnd)
    w, h = cr.w, cr.h
    if w <= 0 or h <= 0:
        raise RuntimeError(f"客户区尺寸异常: {w}x{h}")

    hdc_win = user32.GetWindowDC(hwnd)
    hdc_screen = user32.GetDC(0)
    mem_dc = gdi32.CreateCompatibleDC(hdc_screen)
    bmp = gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
    gdi32.SelectObject(mem_dc, bmp)
    ok = user32.PrintWindow(hwnd, mem_dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT)

    img = None
    if ok:
        bi = BITMAPINFO()
        bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.bmiHeader.biWidth = w
        bi.bmiHeader.biHeight = -h
        bi.bmiHeader.biPlanes = 1
        bi.bmiHeader.biBitCount = 32
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bi), 0)
        img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem_dc)
    user32.ReleaseDC(hwnd, hdc_win)
    user32.ReleaseDC(0, hdc_screen)

    if img is None or img.getextrema() == ((0, 0), (0, 0), (0, 0)):
        img = _bitmap_from_dc(user32.GetDC(0), cr.x, cr.y, w, h)
    return img, cr


# ---------------------------------------------------------------- input

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wt.ULONG)),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wt.ULONG)),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTunion(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTunion)]


def _send(*inputs: INPUT) -> None:
    n = len(inputs)
    arr = (INPUT * n)(*inputs)
    sent = user32.SendInput(n, arr, ctypes.sizeof(INPUT))
    if sent != n:
        raise RuntimeError(f"SendInput 只发出 {sent}/{n}: {ctypes.get_last_error()}")


def _mouse(dx: int, dy: int, data: int, flags: int) -> INPUT:
    return INPUT(type=INPUT_MOUSE, u=_INPUTunion(mi=MOUSEINPUT(dx, dy, data, flags, 0, None)))


def _vx() -> int:
    return user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN


def _vy() -> int:
    return user32.GetSystemMetrics(77)


def _vw() -> int:
    return user32.GetSystemMetrics(78)


def _vh() -> int:
    return user32.GetSystemMetrics(79)


def _to_abs(x: int, y: int) -> tuple[int, int]:
    vx, vy, vw, vh = _vx(), _vy(), _vw(), _vh()
    ax = int(round((x - vx) * 65535 / max(1, vw - 1)))
    ay = int(round((y - vy) * 65535 / max(1, vh - 1)))
    return ax, ay


def cursor_pos() -> tuple[int, int]:
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def move_to(screen_x: int, screen_y: int) -> None:
    ax, ay = _to_abs(screen_x, screen_y)
    _send(_mouse(ax, ay, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK))


def hover_client(hwnd: int, cx: float, cy: float, settle: float = 0.12) -> tuple[int, int]:
    cr = client_screen_rect(hwnd)
    sx, sy = cr.x + int(round(cx)), cr.y + int(round(cy))
    move_to(sx, sy)
    if settle:
        time.sleep(settle)
    return sx, sy


def click_client(hwnd: int, cx: float, cy: float, button: str = "left",
                 settle: float = 0.15, hold: float = 0.03) -> tuple[int, int]:
    sx, sy = hover_client(hwnd, cx, cy, settle=settle)
    if button == "left":
        down, up = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
    elif button == "right":
        down, up = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
    else:
        down, up = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
    _send(_mouse(0, 0, 0, down))
    time.sleep(hold)
    _send(_mouse(0, 0, 0, up))
    return sx, sy


def drag_client(hwnd: int, x1: float, y1: float, x2: float, y2: float,
                steps: int = 12, hold: float = 0.05) -> None:
    """按住左键从 (x1,y1) 拖到 (x2,y2)，全程发 MOVE 事件（Unity 只认事件流）。"""
    hover_client(hwnd, x1, y1, settle=0.1)
    _send(_mouse(0, 0, 0, MOUSEEVENTF_LEFTDOWN))
    time.sleep(hold)
    for i in range(1, steps + 1):
        t = i / steps
        sx, sy = hover_client(hwnd, x1 + (x2 - x1) * t, y1 + (y2 - y1) * t, settle=0)
        time.sleep(0.02)
    time.sleep(hold)
    _send(_mouse(0, 0, 0, MOUSEEVENTF_LEFTUP))


def wheel(delta: int) -> None:
    """delta>0 上滚。"""
    _send(_mouse(0, 0, ctypes.c_uint32(delta).value, MOUSEEVENTF_WHEEL))


def wheel_at_client(hwnd: int, cx: float, cy: float, clicks: int, settle: float = 0.1) -> None:
    hover_client(hwnd, cx, cy, settle=settle)
    for _ in range(abs(clicks)):
        wheel(120 if clicks > 0 else -120)
        time.sleep(0.06)


VK = {
    "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20,
    "back": 0x08, "delete": 0x2E, "left": 0x25, "up": 0x26,
    "right": 0x27, "down": 0x28, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22,
}


def key(name: str, presses: int = 1) -> None:
    vk = VK[name.lower()]
    for _ in range(presses):
        _send(INPUT(type=INPUT_KEYBOARD, u=_INPUTunion(ki=KEYBDINPUT(vk, 0, 0, 0, None))))
        _send(INPUT(type=INPUT_KEYBOARD, u=_INPUTunion(ki=KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, None))))
        time.sleep(0.03)


VK_CTRL = 0x11
VK_SHIFT = 0x10
VK_ALT = 0x12


def key_combo(*names: str) -> None:
    """按组合键，如 key_combo('ctrl','a')。修饰键自动按住/释放。"""
    mods = {"ctrl": VK_CTRL, "shift": VK_SHIFT, "alt": VK_ALT}
    held = []
    try:
        for n in names:
            if n.lower() in mods:
                _send(INPUT(type=INPUT_KEYBOARD, u=_INPUTunion(ki=KEYBDINPUT(mods[n.lower()], 0, 0, 0, None))))
                held.append(mods[n.lower()])
        last = names[-1]
        if last.lower() not in mods:
            vk = VK.get(last.lower()) or ord(last.upper()[0])
            _send(INPUT(type=INPUT_KEYBOARD, u=_INPUTunion(ki=KEYBDINPUT(vk, 0, 0, 0, None))))
            _send(INPUT(type=INPUT_KEYBOARD, u=_INPUTunion(ki=KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, None))))
        time.sleep(0.05)
    finally:
        for m in reversed(held):
            _send(INPUT(type=INPUT_KEYBOARD, u=_INPUTunion(ki=KEYBDINPUT(m, 0, KEYEVENTF_KEYUP, 0, None))))


def type_text(text: str) -> None:
    """逐字符 Unicode 注入（输入法无关，可用于角色名/卡名）。"""
    for ch in text:
        code = ord(ch)
        _send(INPUT(type=INPUT_KEYBOARD, u=_INPUTunion(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, None))))
        _send(INPUT(type=INPUT_KEYBOARD, u=_INPUTunion(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, None))))
        time.sleep(0.01)


# ---------------------------------------------------------------- 图像工具

def diff_bbox(a: Image.Image, b: Image.Image, thresh: int = 12) -> tuple[int, int, int, int] | None:
    """返回两图差异包围盒 (l,t,r,b)，无差异返回 None。"""
    import numpy as np

    aa = np.asarray(a, dtype=np.int16)
    bb = np.asarray(b, dtype=np.int16)
    if aa.shape != bb.shape:
        return (0, 0, min(aa.shape[1], bb.shape[1]), min(aa.shape[0], bb.shape[0]))
    d = np.abs(aa - bb).max(axis=2)
    ys, xs = (d > thresh).nonzero()
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def diff_ratio(a: Image.Image, b: Image.Image, thresh: int = 12) -> float:
    import numpy as np

    aa = np.asarray(a, dtype=np.int16)
    bb = np.asarray(b, dtype=np.int16)
    if aa.shape != bb.shape:
        return 1.0
    d = np.abs(aa - bb).max(axis=2)
    return float((d > thresh).mean())
