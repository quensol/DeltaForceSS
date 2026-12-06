import ctypes
import time
from ctypes import wintypes

import numpy as np


user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_MOUSEWHEEL = 0x020A
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101

MK_LBUTTON = 0x0001
PW_CLIENTONLY = 0x00000001
PW_RENDERFULLCONTENT = 0x00000002

VK_MAP = {
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
}


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def enable_dpi_awareness() -> None:
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass


def _make_lparam(low: int, high: int) -> int:
    return ((int(high) & 0xFFFF) << 16) | (int(low) & 0xFFFF)


def _make_wparam(low: int, high: int) -> int:
    return ((int(high) & 0xFFFF) << 16) | (int(low) & 0xFFFF)


class CloudShellController:
    """通过 PrintWindow + PostMessage 后台操控 maaend-cloud.exe（WebView2 外壳）。"""

    def __init__(self, class_name: str = "MaaEnd.CloudShell", title_prefix: str = "DeltaForce CloudShell"):
        enable_dpi_awareness()
        self.class_name = class_name
        self.title_prefix = title_prefix
        self.hwnd: int = 0

    def find_window(self) -> int:
        matches: list[tuple[int, str]] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def enum_cb(hwnd, _lparam):
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            if cls.value == self.class_name:
                ttl = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, ttl, 256)
                matches.append((hwnd, ttl.value))
            return True

        user32.EnumWindows(enum_cb, 0)

        for hwnd, title in matches:
            if self.title_prefix and title.startswith(self.title_prefix):
                self.hwnd = hwnd
                return hwnd

        if matches:
            self.hwnd = matches[0][0]
            return self.hwnd

        self.hwnd = 0
        return 0

    def ensure_window(self) -> int:
        if not self.hwnd or not user32.IsWindow(self.hwnd):
            self.find_window()
        if not self.hwnd:
            raise RuntimeError(
                f"未找到套壳浏览器窗口 (class={self.class_name}, title={self.title_prefix})，"
                "请先运行 launch_start_cloud.bat 启动云游戏。"
            )
        if user32.IsIconic(self.hwnd):
            raise RuntimeError("套壳浏览器窗口处于最小化状态，PrintWindow 无法正常截图，请将其还原到后台（不要最小化）。")
        return self.hwnd

    def get_window_title(self) -> str:
        hwnd = self.ensure_window()
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, buf, 256)
        return buf.value

    def get_client_size(self) -> tuple[int, int]:
        hwnd = self.ensure_window()
        rect = wintypes.RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
            raise RuntimeError("GetClientRect 失败")
        return int(rect.right - rect.left), int(rect.bottom - rect.top)

    def grab_frame(self, region: tuple[int, int, int, int] | None = None) -> np.ndarray:
        """截取外壳客户区 BGR 图像；region=(x, y, w, h)。"""
        hwnd = self.ensure_window()
        w, h = self.get_client_size()
        if w <= 0 or h <= 0:
            raise RuntimeError(f"无效的客户区尺寸: {w}x{h}")

        hdc_win = user32.GetDC(hwnd)
        if not hdc_win:
            raise RuntimeError("GetDC 失败")

        hdc_mem = gdi32.CreateCompatibleDC(hdc_win)
        hbmp = gdi32.CreateCompatibleBitmap(hdc_win, w, h)
        old_obj = gdi32.SelectObject(hdc_mem, hbmp)

        try:
            ok = user32.PrintWindow(hwnd, hdc_mem, PW_CLIENTONLY | PW_RENDERFULLCONTENT)
            if not ok:
                ok = user32.PrintWindow(hwnd, hdc_mem, PW_RENDERFULLCONTENT)
            if not ok:
                raise RuntimeError("PrintWindow 截图失败")

            bmi = BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.biWidth = w
            bmi.biHeight = -h  # top-down DIB
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0  # BI_RGB

            buf = ctypes.create_string_buffer(w * h * 4)
            lines = gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
            if lines == 0:
                raise RuntimeError("GetDIBits 失败")

            # BGRA -> BGR
            bgr = np.frombuffer(buf, dtype=np.uint8).reshape((h, w, 4))[:, :, :3].copy()
        finally:
            gdi32.SelectObject(hdc_mem, old_obj)
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(hdc_mem)
            user32.ReleaseDC(hwnd, hdc_win)

        if region is not None:
            rx, ry, rw, rh = region
            return bgr[ry : ry + rh, rx : rx + rw].copy()
        return bgr

    def move(self, x: int, y: int) -> None:
        hwnd = self.ensure_window()
        user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, _make_lparam(x, y))

    def click(self, x: int, y: int, hold_sec: float = 0.06) -> None:
        hwnd = self.ensure_window()
        lp = _make_lparam(x, y)
        user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lp)
        time.sleep(0.04)
        user32.PostMessageW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lp)
        time.sleep(hold_sec)
        user32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lp)

    def scroll(self, x: int, y: int, delta: int = -120) -> None:
        hwnd = self.ensure_window()
        user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, _make_lparam(x, y))
        time.sleep(0.03)
        pt = wintypes.POINT(int(x), int(y))
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        wp = _make_wparam(0, delta)
        lp = _make_lparam(pt.x, pt.y)
        user32.PostMessageW(hwnd, WM_MOUSEWHEEL, wp, lp)

    def send_key(self, key_name: str, hold_sec: float = 0.06) -> None:
        hwnd = self.ensure_window()
        key_lower = key_name.lower()
        if key_lower in VK_MAP:
            vk = VK_MAP[key_lower]
        elif len(key_lower) == 1:
            vk = ord(key_lower.upper())
        else:
            raise ValueError(f"不支持的按键: {key_name}")

        scan = user32.MapVirtualKeyW(vk, 0) & 0xFF
        lparam_down = 1 | (scan << 16)
        lparam_up = 1 | (scan << 16) | (1 << 30) | (1 << 31)
        user32.PostMessageW(hwnd, WM_KEYDOWN, vk, lparam_down)
        time.sleep(hold_sec)
        user32.PostMessageW(hwnd, WM_KEYUP, vk, lparam_up)
