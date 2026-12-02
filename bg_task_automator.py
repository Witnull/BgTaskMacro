"""
Background Task Automator (Window-Bound Macro Recorder & Smart Auto-Clicker)
Inspired by MerlinClicker (https://github.com/chienthan2vn/MerlinClicker)
and TinyTask.

Automates mouse clicks and keystrokes bound to a specific Windows application
window (HWND) using Win32 PostMessageW so your real mouse cursor stays free
for other work. Includes a compact floating HUD overlay, drag-and-drop action
ordering, and pure OpenCV visual Smart Click detection (no LLM required).

Requirements:
    - Windows 10 / 11
    - Python 3.10+
    - PyQt6, pillow, mss, numpy, opencv-python (in requirements.txt)
"""

import base64
import copy
import ctypes
from ctypes import wintypes
import io
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent

# =============================================================================
# Easy Configuration Constants
# =============================================================================
SMART_CLICK_DEFAULT_DELAY_MS = 300   # default delay after a Smart Click (ms)
NORMAL_CLICK_DEFAULT_DELAY_MS = 300  # default delay in Quick-Add for normal clicks (ms)
DEFAULT_REPEAT = 0                   # 0 = infinite loop (sequential mode)
DEFAULT_SPEED = "1.0x"               # playback speed multiplier
MATCH_THRESHOLD = 0.80               # OpenCV Smart Click strictness (0.50 - 0.98)
REPEAT_NORMAL_AFTER_SMART = True     # loop normal clicks until next Smart Click
RESOLVE_CHILD_CONTROLS = True        # auto-resolve child HWND for clicks
SHOW_HUD_ON_START = True             # show floating HUD on startup
MAX_AUTOSAVES = 3                    # max auto-saved runs kept in autosaves/

# Smart Click OpenCV region & timing tuning
REGION_PAD_X = 170                   # half-width of watched region around click (px)
REGION_PAD_Y = 110                   # half-height of watched region around click (px)
TEMPLATE_HALF_W = 56                 # half-width of button reference crop (px)
TEMPLATE_HALF_H = 36                 # half-height of button reference crop (px)
SMART_MIN_COOLDOWN_SEC = 0.8         # minimum cooldown before same Smart Click re-fires
SMART_WATCH_POLL_SEC = 0.20          # watch-mode scan interval when idle (sec)
SMART_NORMAL_SCAN_SEC = 0.15         # scan interval for next Smart Click during normal loop (sec)

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    import mss
except ImportError:
    mss = None

try:
    import numpy as np
    import cv2
except ImportError:
    np = None
    cv2 = None

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    # Win32 Constants
    WM_MOUSEMOVE = 0x0200
    WM_LBUTTONDOWN = 0x0201
    WM_LBUTTONUP = 0x0202
    WM_LBUTTONDBLCLK = 0x0203
    WM_RBUTTONDOWN = 0x0204
    WM_RBUTTONUP = 0x0205
    WM_MBUTTONDOWN = 0x0207
    WM_MBUTTONUP = 0x0208
    WM_KEYDOWN = 0x0100
    WM_KEYUP = 0x0101
    WM_CHAR = 0x0102

    MK_LBUTTON = 0x0001
    MK_RBUTTON = 0x0002
    MK_MBUTTON = 0x0010

    CWP_SKIPINVISIBLE = 0x0001
    CWP_SKIPDISABLED = 0x0002

    PW_CLIENTONLY = 0x00000001
    PW_RENDERFULLCONTENT = 0x00000002
    DIB_RGB_COLORS = 0

    VK_LBUTTON = 0x01
    VK_RBUTTON = 0x02
    VK_MBUTTON = 0x04
    VK_F6 = 0x75
    VK_F8 = 0x77
    VK_F9 = 0x78
    VK_RETURN = 0x0D
    VK_SPACE = 0x20
    VK_TAB = 0x09
    VK_ESCAPE = 0x1B
    VK_BACK = 0x08

    VK_MAP = {
        "ENTER": VK_RETURN,
        "RETURN": VK_RETURN,
        "SPACE": VK_SPACE,
        "TAB": VK_TAB,
        "ESC": VK_ESCAPE,
        "ESCAPE": VK_ESCAPE,
        "BACKSPACE": VK_BACK,
        "UP": 0x26,
        "DOWN": 0x28,
        "LEFT": 0x25,
        "RIGHT": 0x27,
        "DELETE": 0x2E,
        "HOME": 0x24,
        "END": 0x23,
        "PGUP": 0x21,
        "PGDN": 0x22,
    }
    for i in range(1, 13):
        VK_MAP[f"F{i}"] = 0x6F + i
    for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789":
        VK_MAP[ch] = ord(ch)

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", ctypes.c_long),
            ("biHeight", ctypes.c_long),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", ctypes.c_long),
            ("biYPelsPerMeter", ctypes.c_long),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [
            ("bmiHeader", BITMAPINFOHEADER),
            ("bmiColors", wintypes.DWORD * 3),
        ]

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
    user32.ScreenToClient.restype = wintypes.BOOL
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
    user32.ClientToScreen.restype = wintypes.BOOL
    user32.ChildWindowFromPointEx.argtypes = [wintypes.HWND, POINT, wintypes.UINT]
    user32.ChildWindowFromPointEx.restype = wintypes.HWND
    user32.PostMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    user32.MapVirtualKeyW.restype = wintypes.UINT
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.WindowFromPoint.argtypes = [POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    user32.PrintWindow.restype = wintypes.BOOL

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.GetDIBits.argtypes = [
        wintypes.HDC,
        wintypes.HBITMAP,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.c_void_p,
        ctypes.POINTER(BITMAPINFO),
        wintypes.UINT,
    ]
    gdi32.GetDIBits.restype = ctypes.c_int


def make_lparam(x: int, y: int) -> int:
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


class Win32Backend:
    """Handles window discovery, coordinate conversion, capture, and background PostMessage."""

    @staticmethod
    def list_windows() -> list[tuple[int, str]]:
        if not IS_WINDOWS:
            return []
        windows: list[tuple[int, str]] = []

        def callback(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    title = buf.value.strip()
                    if title and title != "Program Manager":
                        windows.append((int(hwnd), title))
            return True

        proc = WNDENUMPROC(callback)
        user32.EnumWindows(proc, 0)
        windows.sort(key=lambda item: item[1].lower())
        return windows

    @staticmethod
    def is_valid_window(hwnd: int) -> bool:
        if not IS_WINDOWS or not hwnd:
            return False
        return bool(user32.IsWindow(hwnd))

    @staticmethod
    def get_cursor_client_pos(hwnd: int) -> tuple[int, int] | None:
        if not IS_WINDOWS or not hwnd:
            return None
        pt = POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return None
        if not user32.ScreenToClient(hwnd, ctypes.byref(pt)):
            return None
        return (pt.x, pt.y)

    @staticmethod
    def is_cursor_inside_window(hwnd: int) -> bool:
        if not IS_WINDOWS or not hwnd:
            return False
        pt = POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return False
        hit_hwnd = user32.WindowFromPoint(pt)
        if not hit_hwnd:
            return False
        root_hwnd = user32.GetAncestor(hit_hwnd, 2)  # GA_ROOT = 2
        return int(hit_hwnd) == int(hwnd) or int(root_hwnd) == int(hwnd)

    @staticmethod
    def capture_window_image(hwnd: int):
        """
        Captures the target window's client area as a PIL.Image (RGB) in the background
        using PrintWindow (PW_CLIENTONLY | PW_RENDERFULLCONTENT), with mss fallback.
        """
        if not IS_WINDOWS or not Image or not Win32Backend.is_valid_window(hwnd):
            return None

        rect = RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
            return None
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w <= 0 or h <= 0:
            return None

        hwnd_dc = user32.GetDC(hwnd)
        if not hwnd_dc:
            return None
        mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
        bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, w, h)
        old_bmp = gdi32.SelectObject(mem_dc, bmp)
        img = None

        try:
            ok = user32.PrintWindow(hwnd, mem_dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT)
            if ok:
                bmi = BITMAPINFO()
                bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
                bmi.bmiHeader.biWidth = w
                bmi.bmiHeader.biHeight = -h  # top-down DIB
                bmi.bmiHeader.biPlanes = 1
                bmi.bmiHeader.biBitCount = 32
                bmi.bmiHeader.biCompression = 0  # BI_RGB

                buf = ctypes.create_string_buffer(w * h * 4)
                lines = gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
                if lines > 0:
                    candidate = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
                    # Black-frame check on a tiny thumbnail (cheap)
                    thumb = candidate.resize((16, 16), Image.Resampling.NEAREST)
                    if thumb.getextrema() != ((0, 0), (0, 0), (0, 0)):
                        img = candidate
        finally:
            gdi32.SelectObject(mem_dc, old_bmp)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(hwnd, hwnd_dc)

        # Fallback to mss screen-region capture if PrintWindow yielded black
        if img is None and mss is not None:
            top_left = POINT(0, 0)
            user32.ClientToScreen(hwnd, ctypes.byref(top_left))
            with mss.mss() as sct:
                monitor = {"left": top_left.x, "top": top_left.y, "width": w, "height": h}
                shot = sct.grab(monitor)
                img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

        return img

    @staticmethod
    def resolve_target_hwnd(hwnd: int, x: int, y: int, resolve_child: bool) -> tuple[int, int, int]:
        if not resolve_child or not IS_WINDOWS:
            return hwnd, x, y

        current_hwnd = hwnd
        pt_screen = POINT(x, y)
        user32.ClientToScreen(hwnd, ctypes.byref(pt_screen))

        for _ in range(8):
            pt_client = POINT(pt_screen.x, pt_screen.y)
            user32.ScreenToClient(current_hwnd, ctypes.byref(pt_client))
            child = user32.ChildWindowFromPointEx(
                current_hwnd, pt_client, CWP_SKIPINVISIBLE | CWP_SKIPDISABLED
            )
            if not child or int(child) == int(current_hwnd):
                break
            current_hwnd = int(child)

        final_pt = POINT(pt_screen.x, pt_screen.y)
        user32.ScreenToClient(current_hwnd, ctypes.byref(final_pt))
        return current_hwnd, final_pt.x, final_pt.y

    @classmethod
    def send_click(
        cls,
        hwnd: int,
        x: int,
        y: int,
        button: str = "left",
        double: bool = False,
        resolve_child: bool = True,
    ) -> bool:
        if not IS_WINDOWS or not cls.is_valid_window(hwnd):
            return False

        target_hwnd, tx, ty = cls.resolve_target_hwnd(hwnd, x, y, resolve_child)
        lparam = make_lparam(tx, ty)

        user32.PostMessageW(target_hwnd, WM_MOUSEMOVE, 0, lparam)
        time.sleep(0.01)

        if button == "left":
            down_msg, up_msg, wparam = WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON
        elif button == "right":
            down_msg, up_msg, wparam = WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON
        elif button == "middle":
            down_msg, up_msg, wparam = WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON
        else:
            return False

        clicks = 2 if double else 1
        for i in range(clicks):
            if double and button == "left" and i == 1:
                user32.PostMessageW(target_hwnd, WM_LBUTTONDBLCLK, wparam, lparam)
            else:
                user32.PostMessageW(target_hwnd, down_msg, wparam, lparam)
            time.sleep(0.02)
            user32.PostMessageW(target_hwnd, up_msg, 0, lparam)
            if i < clicks - 1:
                time.sleep(0.04)
        return True

    @classmethod
    def send_key(cls, hwnd: int, key_name: str) -> bool:
        if not IS_WINDOWS or not cls.is_valid_window(hwnd):
            return False
        key_upper = key_name.strip().upper()
        vk = VK_MAP.get(key_upper)
        if vk is None:
            if len(key_name) == 1:
                vk = ord(key_name.upper())
            else:
                return False

        scan_code = user32.MapVirtualKeyW(vk, 0)
        lparam_down = 1 | (scan_code << 16)
        lparam_up = 1 | (scan_code << 16) | (1 << 30) | (1 << 31)

        user32.PostMessageW(hwnd, WM_KEYDOWN, vk, lparam_down)
        if len(key_name) == 1 and key_name.isprintable():
            user32.PostMessageW(hwnd, WM_CHAR, ord(key_name), lparam_down)
        time.sleep(0.02)
        user32.PostMessageW(hwnd, WM_KEYUP, vk, lparam_up)
        return True


def _jpeg_b64(img, quality: int = 85) -> str:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def make_smart_fields(img, x: int, y: int) -> dict:
    """Build region + reference-button crop around (x, y) from a window capture."""
    if img is None or Image is None:
        return {}
    w, h = img.size
    x = max(0, min(w - 1, x))
    y = max(0, min(h - 1, y))
    tpl = img.crop(
        (
            max(0, x - TEMPLATE_HALF_W),
            max(0, y - TEMPLATE_HALF_H),
            min(w, x + TEMPLATE_HALF_W),
            min(h, y + TEMPLATE_HALF_H),
        )
    )
    region = [
        max(0, x - REGION_PAD_X),
        max(0, y - REGION_PAD_Y),
        min(w, x + REGION_PAD_X),
        min(h, y + REGION_PAD_Y),
    ]
    return {"region": region, "template": _jpeg_b64(tpl)}


_TPL_CACHE: dict = {}


def _sobel_mag(gray: np.ndarray) -> np.ndarray:
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    return cv2.magnitude(gx, gy)


def _is_blank_crop(template_b64: str) -> bool:
    """Fast contrast check: flat/empty areas cannot be reliable visual triggers."""
    if np is None or Image is None:
        return False
    arr = np.asarray(Image.open(io.BytesIO(base64.b64decode(template_b64))).convert("L"))
    return float(np.std(arr)) < 10.0


def _is_dimmed_patch(hay: np.ndarray, x: int, y: int, w: int, h: int, ref_mean: float, ref_std: float) -> bool:
    """Reject buttons dimmed behind a dark modal/overlay (TM_CCOEFF_NORMED ignores brightness/contrast)."""
    patch = hay[y : y + h, x : x + w]
    if patch.size == 0:
        return True
    if float(np.std(patch)) < ref_std * 0.60:
        return True
    if ref_mean > 45.0 and float(np.mean(patch)) < ref_mean * 0.62:
        return True
    return False


def match_template(
    crop, origin: tuple, template_b64: str, threshold: float = MATCH_THRESHOLD
) -> dict:
    """
    Pure OpenCV visual matcher (no LLM): locates a recorded UI button inside a region crop.
    Combines full grayscale, inner-core grayscale + Sobel edge, RGB + Sobel edge,
    high-confidence stroke match, and a dim/overlay guard.
    """
    cached = _TPL_CACHE.get(template_b64)
    if cached is None:
        tpl_rgb = np.asarray(Image.open(io.BytesIO(base64.b64decode(template_b64))).convert("RGB"))
        tpl = cv2.cvtColor(tpl_rgb, cv2.COLOR_RGB2GRAY)
        th, tw = tpl.shape
        mx, my = max(2, int(tw * 0.175)), max(2, int(th * 0.175))
        core = tpl[my : th - my, mx : tw - mx] if th > 24 and tw > 24 else tpl
        core_rgb = tpl_rgb[my : th - my, mx : tw - mx] if th > 24 and tw > 24 else tpl_rgb
        core_grad = _sobel_mag(core)
        core_std = float(np.std(core))
        core_mean = float(np.mean(core))
        _TPL_CACHE[template_b64] = (tpl, core, core_rgb, core_grad, core_mean, core_std, mx, my)
    else:
        tpl, core, core_rgb, core_grad, core_mean, core_std, mx, my = cached

    if core_std < 10.0 or float(np.std(tpl)) < 10.0:
        return {"found": False, "x": 0, "y": 0, "score": 0.0, "reason": "blank template"}

    hay_rgb = np.asarray(crop.convert("RGB"))
    hay = cv2.cvtColor(hay_rgb, cv2.COLOR_RGB2GRAY)
    th, tw = tpl.shape
    ch, cw = core.shape
    if hay.shape[0] < th or hay.shape[1] < tw:
        return {"found": False, "x": 0, "y": 0, "score": 0.0, "reason": "region smaller than button"}

    # 1. Full grayscale match
    _m, score, _ml, loc = cv2.minMaxLoc(cv2.matchTemplate(hay, tpl, cv2.TM_CCOEFF_NORMED))
    best_score = float(score)
    if score >= threshold:
        if _is_dimmed_patch(hay, loc[0] + mx, loc[1] + my, cw, ch, core_mean, core_std):
            return {"found": False, "x": 0, "y": 0, "score": best_score, "reason": "dimmed/behind overlay"}
        return {
            "found": True,
            "x": int(origin[0] + loc[0] + tw / 2),
            "y": int(origin[1] + loc[1] + th / 2),
            "score": best_score,
            "reason": f"match {score:.2f}",
        }

    # 2. Inner-core grayscale + Sobel gradient
    _m, cscore, _ml, cloc = cv2.minMaxLoc(cv2.matchTemplate(hay, core, cv2.TM_CCOEFF_NORMED))
    best_score = max(best_score, float(cscore))
    hay_grad = _sobel_mag(hay)
    _m, cgscore, _ml, cgloc = cv2.minMaxLoc(
        cv2.matchTemplate(hay_grad, core_grad, cv2.TM_CCOEFF_NORMED)
    )
    best_score = max(best_score, float(cgscore))

    edge_thresh = max(0.55, threshold - 0.16)
    if cscore >= threshold and cgscore >= edge_thresh and abs(cloc[0] - cgloc[0]) <= 4 and abs(cloc[1] - cgloc[1]) <= 4:
        if _is_dimmed_patch(hay, cloc[0], cloc[1], cw, ch, core_mean, core_std):
            return {"found": False, "x": 0, "y": 0, "score": best_score, "reason": "dimmed/behind overlay"}
        return {
            "found": True,
            "x": int(origin[0] + cloc[0] + cw / 2),
            "y": int(origin[1] + cloc[1] + ch / 2),
            "score": float(min(cscore, cgscore)),
            "reason": f"core {cscore:.2f}/edge {cgscore:.2f}",
        }

    # 3. Color RGB + Sobel stroke match (handles icons & colored buttons on moving BG)
    _m, rgb_score, _ml, rgb_loc = cv2.minMaxLoc(
        cv2.matchTemplate(hay_rgb, core_rgb, cv2.TM_CCOEFF_NORMED)
    )
    best_score = max(best_score, float(rgb_score))
    rgb_thresh = max(0.68, threshold - 0.08)
    rgb_edge_thresh = max(0.50, threshold - 0.25)
    if rgb_score >= rgb_thresh and cgscore >= rgb_edge_thresh and abs(rgb_loc[0] - cgloc[0]) <= 5 and abs(rgb_loc[1] - cgloc[1]) <= 5:
        if _is_dimmed_patch(hay, rgb_loc[0], rgb_loc[1], cw, ch, core_mean, core_std):
            return {"found": False, "x": 0, "y": 0, "score": best_score, "reason": "dimmed/behind overlay"}
        return {
            "found": True,
            "x": int(origin[0] + rgb_loc[0] + cw / 2),
            "y": int(origin[1] + rgb_loc[1] + ch / 2),
            "score": float(rgb_score),
            "reason": f"color {rgb_score:.2f}/edge {cgscore:.2f}",
        }

    # 4. High-confidence borderless text/stroke match over changing game background
    stroke_thresh = max(0.72, threshold - 0.06)
    if cgscore >= stroke_thresh and cscore >= 0.55 and abs(cloc[0] - cgloc[0]) <= 4 and abs(cloc[1] - cgloc[1]) <= 4:
        if _is_dimmed_patch(hay, cgloc[0], cgloc[1], cw, ch, core_mean, core_std):
            return {"found": False, "x": 0, "y": 0, "score": float(cgscore), "reason": "dimmed/behind overlay"}
        return {
            "found": True,
            "x": int(origin[0] + cgloc[0] + cw / 2),
            "y": int(origin[1] + cgloc[1] + ch / 2),
            "score": float(cgscore),
            "reason": f"stroke {cgscore:.2f}",
        }

    return {"found": False, "x": 0, "y": 0, "score": best_score, "reason": f"no match ({best_score:.2f})"}


def locate_in_region(
    img,
    region: list,
    template_b64: str,
    threshold: float = MATCH_THRESHOLD,
) -> dict:
    """
    Pure OpenCV region-only button locator (zero LLM, millisecond latency).
    """
    if cv2 is None or np is None or Image is None:
        return {"found": False, "x": 0, "y": 0, "score": 0.0, "reason": "OpenCV/Pillow unavailable"}
    if img is None:
        return {"found": False, "x": 0, "y": 0, "score": 0.0, "reason": "Capture failed"}
    W, H = img.size
    l, t, r, b = (int(v) for v in region)
    l, t, r, b = max(0, l), max(0, t), min(W, r), min(H, b)
    if r - l < 8 or b - t < 8:
        return {"found": False, "x": 0, "y": 0, "score": 0.0, "reason": "Region outside window"}
    crop = img.crop((l, t, r, b))
    return match_template(crop, (l, t), template_b64, threshold=threshold)


class RunStore:
    """Simple CRUD over JSON macro files in a folder next to this script."""

    AUTO_DIR = ROOT_DIR / "autosaves"
    SAVED_DIR = ROOT_DIR / "saved_macros"
    MAX_AUTOSAVES = MAX_AUTOSAVES

    @classmethod
    def _dir(cls, official: bool) -> Path:
        d = cls.SAVED_DIR if official else cls.AUTO_DIR
        d.mkdir(parents=True, exist_ok=True)
        return d

    @classmethod
    def create(cls, payload: dict, official: bool = False, name: str = "") -> Path:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        safe = re.sub(r"[^\w\-]+", "_", name).strip("_")
        fname = f"{safe or 'run'}_{stamp}.json" if not official or not safe else f"{safe}.json"
        path = cls._dir(official) / fname
        payload = dict(payload, saved_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp, path)
        if not official:
            cls._prune()
        return path

    @classmethod
    def list(cls, official: bool) -> list[dict]:
        items = []
        for p in sorted(cls._dir(official).glob("*.json"), key=lambda q: q.stat().st_mtime, reverse=True):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                n = len(data.get("actions", []))
            except Exception:
                n = -1
            items.append({"path": p, "name": p.stem, "actions": n, "mtime": p.stat().st_mtime})
        return items

    @staticmethod
    def read(path: Path) -> dict:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    @staticmethod
    def rename(path: Path, new_name: str) -> Path:
        safe = re.sub(r"[^\w\-]+", "_", new_name).strip("_")
        if not safe:
            raise ValueError("Invalid name")
        target = path.with_name(safe + ".json")
        if target.exists() and target != path:
            raise FileExistsError(target.name)
        path.rename(target)
        return target

    @staticmethod
    def delete(path: Path):
        path.unlink(missing_ok=True)

    @classmethod
    def promote(cls, path: Path, name: str) -> Path:
        """Copy an autosave into the official saved_macros folder."""
        return cls.create(cls.read(path), official=True, name=name)

    @classmethod
    def _prune(cls):
        files = sorted(cls.AUTO_DIR.glob("*.json"), key=lambda q: q.stat().st_mtime, reverse=True)
        for old in files[cls.MAX_AUTOSAVES:]:
            old.unlink(missing_ok=True)


class RunsDialog(QDialog):
    """List autosaved runs + official macros; Load / Save Official / Rename / Delete."""

    def __init__(self, parent, on_load):
        super().__init__(parent)
        self.setWindowTitle("Saved Runs")
        self.resize(560, 420)
        self.on_load = on_load

        lay = QVBoxLayout(self)
        self.official_cb = QComboBox()
        self.official_cb.addItems(["Auto-saved runs (autosaves/)", "Official macros (saved_macros/)"])
        self.official_cb.currentIndexChanged.connect(self.refresh)
        lay.addWidget(self.official_cb)

        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _i: self.load_selected())
        lay.addWidget(self.list, stretch=1)

        row = QHBoxLayout()
        for text, fn in [
            ("Load", self.load_selected),
            ("Save as Official", self.promote_selected),
            ("Rename", self.rename_selected),
            ("Delete", self.delete_selected),
            ("Delete All Auto", self.delete_all_auto),
        ]:
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        lay.addLayout(row)
        self.refresh()

    def _official(self) -> bool:
        return self.official_cb.currentIndex() == 1

    def refresh(self):
        self.list.clear()
        for it in RunStore.list(self._official()):
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(it["mtime"]))
            label = f"{it['name']}   |   {it['actions']} actions   |   {when}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, str(it["path"]))
            self.list.addItem(item)

    def _selected_path(self):
        item = self.list.currentItem()
        return Path(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def load_selected(self):
        p = self._selected_path()
        if not p:
            return
        try:
            self.on_load(RunStore.read(p), p)
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, "Load Error", str(exc))

    def promote_selected(self):
        p = self._selected_path()
        if not p or self._official():
            return
        name, ok = QInputDialog.getText(self, "Save as Official", "Macro name:", text=p.stem)
        if ok and name.strip():
            try:
                RunStore.promote(p, name.strip())
                QMessageBox.information(self, "Saved", f"Saved to saved_macros/{name.strip()}.json")
            except Exception as exc:
                QMessageBox.critical(self, "Save Error", str(exc))

    def rename_selected(self):
        p = self._selected_path()
        if not p:
            return
        name, ok = QInputDialog.getText(self, "Rename", "New name:", text=p.stem)
        if ok and name.strip():
            try:
                RunStore.rename(p, name.strip())
            except Exception as exc:
                QMessageBox.critical(self, "Rename Error", str(exc))
            self.refresh()

    def delete_selected(self):
        p = self._selected_path()
        if not p:
            return
        if QMessageBox.question(self, "Delete", f"Delete '{p.stem}'?") == QMessageBox.StandardButton.Yes:
            RunStore.delete(p)
            self.refresh()

    def delete_all_auto(self):
        if QMessageBox.question(self, "Delete All", "Delete ALL auto-saved runs?") == QMessageBox.StandardButton.Yes:
            for it in RunStore.list(False):
                RunStore.delete(it["path"])
            self.refresh()


class WorkerSignals(QObject):
    """Thread-safe Qt signals for background worker threads."""

    status_changed = pyqtSignal(str)
    hud_changed = pyqtSignal(str, str)
    coords_updated = pyqtSignal(int, int)
    capture_finished = pyqtSignal()
    recorded_action = pyqtSignal()
    playback_finished = pyqtSignal(int)
    hotkey_triggered = pyqtSignal(str)


class SettingsDialog(QDialog):
    """Small, compact settings dialog."""

    def __init__(self, parent, settings: dict):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setFixedWidth(320)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        form = QFormLayout()
        form.setSpacing(6)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.repeat_spin = QSpinBox()
        self.repeat_spin.setRange(0, 999999)
        self.repeat_spin.setSpecialValueText("0 (loop)")
        self.repeat_spin.setValue(int(settings.get("repeat", 0)))
        form.addRow("Repeat:", self.repeat_spin)

        self.speed_combo = QComboBox()
        self.speed_combo.addItems(["0.5x", "1.0x", "1.5x", "2.0x", "4.0x"])
        self.speed_combo.setCurrentText(str(settings.get("speed", "1.0x")))
        form.addRow("Speed:", self.speed_combo)

        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setRange(0.50, 0.98)
        self.threshold_spin.setSingleStep(0.02)
        self.threshold_spin.setDecimals(2)
        self.threshold_spin.setValue(float(settings.get("match_threshold", MATCH_THRESHOLD)))
        self.threshold_spin.setToolTip("OpenCV visual match strictness for Smart Clicks (0.80 default).")
        form.addRow("Smart match:", self.threshold_spin)

        layout.addLayout(form)

        self.repeat_normal_cb = QCheckBox("Loop normal clicks until next Smart Click")
        self.repeat_normal_cb.setChecked(bool(settings.get("repeat_normal_after_smart", True)))
        self.repeat_normal_cb.setToolTip(
            "In Watch mode: after a Smart Click fires, repeat its following normal clicks "
            "infinitely until another Smart Click appears (Smart -> Normal... -> Smart -> repeat)."
        )
        layout.addWidget(self.repeat_normal_cb)

        self.resolve_child_cb = QCheckBox("Auto-resolve child controls")
        self.resolve_child_cb.setChecked(bool(settings.get("resolve_child", True)))
        layout.addWidget(self.resolve_child_cb)

        self.show_hud_cb = QCheckBox("Show floating HUD")
        self.show_hud_cb.setChecked(bool(settings.get("show_hud", True)))
        layout.addWidget(self.show_hud_cb)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.adjustSize()

    def values(self) -> dict:
        return {
            "repeat": self.repeat_spin.value(),
            "speed": self.speed_combo.currentText(),
            "match_threshold": round(self.threshold_spin.value(), 2),
            "repeat_normal_after_smart": self.repeat_normal_cb.isChecked(),
            "resolve_child": self.resolve_child_cb.isChecked(),
            "show_hud": self.show_hud_cb.isChecked(),
        }


class ReorderableActionTable(QTableWidget):
    """QTableWidget with clean internal row drag-and-drop reordering."""

    rows_reordered = pyqtSignal(list, int)

    def __init__(self, rows: int, cols: int, parent=None):
        super().__init__(rows, cols, parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropOverwriteMode(False)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    def dropEvent(self, event):
        if event.source() is not self or event.isAccepted():
            super().dropEvent(event)
            return

        source_rows = sorted({idx.row() for idx in self.selectionModel().selectedRows()})
        if not source_rows:
            event.ignore()
            return

        pos = event.position().toPoint()
        drop_idx = self.indexAt(pos)
        if not drop_idx.isValid():
            target_row = self.rowCount()
        else:
            indicator = self.dropIndicatorPosition()
            if indicator == QAbstractItemView.DropIndicatorPosition.BelowItem:
                target_row = drop_idx.row() + 1
            elif indicator == QAbstractItemView.DropIndicatorPosition.OnViewport:
                target_row = self.rowCount()
            else:
                target_row = drop_idx.row()

        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self.rows_reordered.emit(source_rows, target_row)


class MiniHUD(QWidget):
    """Compact, draggable, always-on-top status HUD overlay."""

    STATE_COLORS = {
        "IDLE": "#94a3b8",
        "RUNNING": "#22c55e",
        "RECORDING": "#ef4444",
        "CAPTURING": "#f59e0b",
    }

    def __init__(self, on_toggle_play, on_toggle_rec, on_hide):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setWindowOpacity(0.92)
        self.setFixedSize(280, 102)
        self.setStyleSheet(
            """
            QWidget#hudRoot {
                background-color: #111827;
                border: 1px solid #334155;
                border-radius: 6px;
            }
            QFrame#hudHeader {
                background-color: #1e293b;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
            }
            QLabel {
                color: #e2e8f0;
                font-family: "Segoe UI";
            }
            """
        )
        self.setObjectName("hudRoot")

        self._drag_pos = None

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 6)
        root_layout.setSpacing(4)

        header = QFrame()
        header.setObjectName("hudHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(8, 3, 6, 3)

        self.dot_label = QLabel("●")
        self.dot_label.setStyleSheet("color: #94a3b8; font-weight: bold; font-size: 12px;")
        header_layout.addWidget(self.dot_label)

        self.state_label = QLabel("IDLE")
        self.state_label.setStyleSheet("color: #f8fafc; font-weight: bold; font-size: 11px;")
        header_layout.addWidget(self.state_label)
        header_layout.addStretch()

        hide_btn = QPushButton("✕")
        hide_btn.setFixedSize(20, 20)
        hide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        hide_btn.setStyleSheet(
            "QPushButton { background: transparent; color: #94a3b8; border: none; font-weight: bold; }"
            "QPushButton:hover { color: #ffffff; }"
        )
        hide_btn.clicked.connect(on_hide)
        header_layout.addWidget(hide_btn)

        root_layout.addWidget(header)

        self.target_label = QLabel("Target: None")
        self.target_label.setStyleSheet("color: #cbd5e1; font-size: 10px; padding: 0 8px;")
        root_layout.addWidget(self.target_label)

        self.progress_label = QLabel("Loop: - | Step: -")
        self.progress_label.setStyleSheet("color: #94a3b8; font-size: 10px; padding: 0 8px;")
        root_layout.addWidget(self.progress_label)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(8, 2, 8, 0)
        btn_row.setSpacing(6)

        self.play_btn = QPushButton("Play (F8)")
        self.play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_btn.setStyleSheet(
            "QPushButton { background-color: #2563eb; color: white; border: none; "
            "border-radius: 3px; padding: 3px 10px; font-size: 10px; font-weight: bold; }"
            "QPushButton:hover { background-color: #1d4ed8; }"
        )
        self.play_btn.clicked.connect(on_toggle_play)
        btn_row.addWidget(self.play_btn)

        self.rec_btn = QPushButton("Rec (F9)")
        self.rec_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rec_btn.setStyleSheet(
            "QPushButton { background-color: #334155; color: white; border: none; "
            "border-radius: 3px; padding: 3px 10px; font-size: 10px; font-weight: bold; }"
            "QPushButton:hover { background-color: #475569; }"
        )
        self.rec_btn.clicked.connect(on_toggle_rec)
        btn_row.addWidget(self.rec_btn)
        btn_row.addStretch()

        root_layout.addLayout(btn_row)

        screen = QApplication.primaryScreen()
        if screen:
            geom = screen.availableGeometry()
            self.move(max(20, geom.right() - self.width() - 24), geom.top() + 24)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        event.accept()

    def update_status(self, state: str, target_text: str, progress_text: str):
        color = self.STATE_COLORS.get(state, "#94a3b8")
        self.dot_label.setStyleSheet(f"color: {color}; font-weight: bold; font-size: 12px;")
        self.state_label.setText(state)

        short_target = target_text.split(" [HWND:")[0] if target_text else "None"
        if len(short_target) > 34:
            short_target = short_target[:31] + "..."
        self.target_label.setText(f"Target: {short_target}")
        self.progress_label.setText(progress_text)

        if state == "RUNNING":
            self.play_btn.setText("Stop (F8)")
            self.play_btn.setStyleSheet(
                "QPushButton { background-color: #dc2626; color: white; border: none; "
                "border-radius: 3px; padding: 3px 10px; font-size: 10px; font-weight: bold; }"
            )
        else:
            self.play_btn.setText("Play (F8)")
            self.play_btn.setStyleSheet(
                "QPushButton { background-color: #2563eb; color: white; border: none; "
                "border-radius: 3px; padding: 3px 10px; font-size: 10px; font-weight: bold; }"
            )

        if state == "RECORDING":
            self.rec_btn.setText("Stop Rec (F9)")
            self.rec_btn.setStyleSheet(
                "QPushButton { background-color: #dc2626; color: white; border: none; "
                "border-radius: 3px; padding: 3px 10px; font-size: 10px; font-weight: bold; }"
            )
        else:
            self.rec_btn.setText("Rec (F9)")
            self.rec_btn.setStyleSheet(
                "QPushButton { background-color: #334155; color: white; border: none; "
                "border-radius: 3px; padding: 3px 10px; font-size: 10px; font-weight: bold; }"
            )


class BackgroundTaskAutomatorWindow(QMainWindow):
    ACTION_TYPES = [
        "Left Click",
        "Right Click",
        "Double Click",
        "Middle Click",
        "Key Press",
        "Smart Click",
    ]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Background Task Automator")
        self.resize(740, 520)
        self.setMinimumSize(620, 420)

        self.windows_map: dict[str, int] = {}
        self.actions: list[dict] = []
        self.clipboard_actions: list[dict] = []
        self._updating_table = False

        # Compact settings state (edited via SettingsDialog)
        self.settings = {
            "repeat": DEFAULT_REPEAT,
            "speed": DEFAULT_SPEED,
            "match_threshold": MATCH_THRESHOLD,
            "repeat_normal_after_smart": REPEAT_NORMAL_AFTER_SMART,
            "resolve_child": RESOLVE_CHILD_CONTROLS,
            "show_hud": SHOW_HUD_ON_START,
        }

        self.is_playing = False
        self.is_recording = False
        self.is_capturing = False
        self._play_run_id = 0
        self.stop_event = threading.Event()
        self.record_stop_event = threading.Event()
        self.hotkey_stop_event = threading.Event()

        self.signals = WorkerSignals()
        self.signals.status_changed.connect(self._set_status)
        self.signals.hud_changed.connect(self._sync_hud)
        self.signals.coords_updated.connect(self._update_coords_ui)
        self.signals.capture_finished.connect(self._finish_capture)
        self.signals.recorded_action.connect(self._on_recorded_ui_update)
        self.signals.playback_finished.connect(self._on_playback_finished)
        self.signals.hotkey_triggered.connect(self._on_hotkey)

        self._build_ui()

        self.hud = MiniHUD(
            on_toggle_play=self.toggle_playback,
            on_toggle_rec=self.toggle_recording,
            on_hide=self._hide_hud_from_button,
        )
        if self.settings["show_hud"]:
            self.hud.show()

        self.refresh_windows()
        self._sync_hud("IDLE", "Ready")

        if IS_WINDOWS:
            self._start_hotkey_listener()
        else:
            self._set_status(
                "Preview mode (non-Windows OS): Win32 background execution requires Windows 10/11."
            )

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(10, 8, 10, 6)
        main_layout.setSpacing(6)

        # Row 1: Target window + Settings + Runs
        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        top_row.addWidget(QLabel("Window:"))
        self.window_combo = QComboBox()
        self.window_combo.currentIndexChanged.connect(
            lambda _idx: self._sync_hud("IDLE", f"Actions: {len(self.actions)}")
        )
        top_row.addWidget(self.window_combo, stretch=1)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh_windows)
        top_row.addWidget(refresh_btn)

        runs_btn = QPushButton("Runs…")
        runs_btn.setToolTip("Browse auto-saved runs and saved macros")
        runs_btn.clicked.connect(self.open_runs_dialog)
        top_row.addWidget(runs_btn)

        settings_btn = QPushButton("Settings")
        settings_btn.setToolTip("Repeat, speed, Smart match threshold, HUD, and loop options")
        settings_btn.clicked.connect(self.open_settings_dialog)
        top_row.addWidget(settings_btn)

        main_layout.addLayout(top_row)

        # Row 2: Primary macro controls
        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)

        self.record_btn = QPushButton("Record (F9)")
        self.record_btn.clicked.connect(self.toggle_recording)
        ctrl_row.addWidget(self.record_btn)

        self.play_btn = QPushButton("Play (F8)")
        self.play_btn.clicked.connect(self.toggle_playback)
        ctrl_row.addWidget(self.play_btn)

        ctrl_row.addSpacing(8)
        self.smart_rec_cb = QCheckBox("Record Smart")
        self.smart_rec_cb.setToolTip(
            "Capture a visual button crop on left click (pure OpenCV, no LLM). "
            "Blank areas auto-convert to normal Left Clicks."
        )
        self.smart_rec_cb.setChecked(True)
        ctrl_row.addWidget(self.smart_rec_cb)

        self.watch_cb = QCheckBox("Smart Watch")
        self.watch_cb.setToolTip(
            "Watch for Smart Clicks and run their following normal clicks until the next Smart Click appears."
        )
        self.watch_cb.setChecked(True)
        self.watch_cb.stateChanged.connect(lambda _s: self._refresh_table(self._selected_rows()))
        ctrl_row.addWidget(self.watch_cb)

        ctrl_row.addStretch()

        load_btn = QPushButton("Load")
        load_btn.setToolTip("Load JSON macro file")
        load_btn.clicked.connect(self.load_script)
        ctrl_row.addWidget(load_btn)

        save_btn = QPushButton("Save")
        save_btn.setToolTip("Save JSON macro file")
        save_btn.clicked.connect(self.save_script)
        ctrl_row.addWidget(save_btn)

        main_layout.addLayout(ctrl_row)

        # Row 3: Slim dynamic Quick-Add bar
        add_frame = QFrame()
        add_frame.setFrameShape(QFrame.Shape.StyledPanel)
        add_row = QHBoxLayout(add_frame)
        add_row.setContentsMargins(6, 4, 6, 4)
        add_row.setSpacing(6)

        self.action_type_combo = QComboBox()
        self.action_type_combo.addItems(self.ACTION_TYPES)
        self.action_type_combo.currentTextChanged.connect(self._update_add_row_fields)
        add_row.addWidget(self.action_type_combo)

        self.x_lbl = QLabel("X:")
        add_row.addWidget(self.x_lbl)
        self.x_edit = QLineEdit("100")
        self.x_edit.setFixedWidth(50)
        add_row.addWidget(self.x_edit)

        self.y_lbl = QLabel("Y:")
        add_row.addWidget(self.y_lbl)
        self.y_edit = QLineEdit("100")
        self.y_edit.setFixedWidth(50)
        add_row.addWidget(self.y_edit)

        self.capture_btn = QPushButton("Pick (F6)")
        self.capture_btn.clicked.connect(self.toggle_capture)
        add_row.addWidget(self.capture_btn)

        self.key_lbl = QLabel("Key:")
        add_row.addWidget(self.key_lbl)
        self.key_edit = QLineEdit("SPACE")
        self.key_edit.setFixedWidth(72)
        add_row.addWidget(self.key_edit)

        add_row.addWidget(QLabel("Delay:"))
        self.delay_edit = QLineEdit(str(NORMAL_CLICK_DEFAULT_DELAY_MS))
        self.delay_edit.setFixedWidth(54)
        self.delay_edit.setToolTip("Delay after action (ms)")
        add_row.addWidget(self.delay_edit)
        add_row.addWidget(QLabel("ms"))

        add_row.addStretch()

        add_btn = QPushButton("+ Add")
        add_btn.clicked.connect(self.add_action)
        add_row.addWidget(add_btn)

        main_layout.addWidget(add_frame)
        self._update_add_row_fields(self.action_type_combo.currentText())

        # Row 4: Full-width Drag-and-Drop Action Sequence Table
        self.table = ReorderableActionTable(0, 4)
        self.table.setHorizontalHeaderLabels(["#", "Type", "Target / Coords", "Delay (ms)"])
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_table_context_menu)
        self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        self.table.itemChanged.connect(self._on_table_item_changed)
        self.table.rows_reordered.connect(self._on_rows_reordered)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        main_layout.addWidget(self.table, stretch=1)

        QShortcut(
            QKeySequence.StandardKey.Copy, self.table, context=Qt.ShortcutContext.WidgetShortcut
        ).activated.connect(self.copy_selected)
        QShortcut(
            QKeySequence.StandardKey.Paste, self.table, context=Qt.ShortcutContext.WidgetShortcut
        ).activated.connect(self.paste_actions)
        QShortcut(
            QKeySequence("Ctrl+D"), self.table, context=Qt.ShortcutContext.WidgetShortcut
        ).activated.connect(self.duplicate_selected)
        QShortcut(
            QKeySequence.StandardKey.Delete, self.table, context=Qt.ShortcutContext.WidgetShortcut
        ).activated.connect(self.delete_selected)

        # Row 5: Compact table footer actions
        foot_row = QHBoxLayout()
        foot_row.setSpacing(6)

        to_smart_btn = QPushButton("To Smart")
        to_smart_btn.setToolTip("Convert selected click(s) to Smart Click using current window")
        to_smart_btn.clicked.connect(self.convert_to_smart)
        foot_row.addWidget(to_smart_btn)

        to_normal_btn = QPushButton("To Normal")
        to_normal_btn.setToolTip("Convert selected Smart Click(s) to normal Left Click")
        to_normal_btn.clicked.connect(self.convert_to_normal)
        foot_row.addWidget(to_normal_btn)

        dup_btn = QPushButton("Duplicate")
        dup_btn.clicked.connect(self.duplicate_selected)
        foot_row.addWidget(dup_btn)

        del_btn = QPushButton("Delete")
        del_btn.clicked.connect(self.delete_selected)
        foot_row.addWidget(del_btn)

        clear_btn = QPushButton("Clear")
        clear_btn.clicked.connect(self.clear_actions)
        foot_row.addWidget(clear_btn)

        foot_row.addStretch()
        hint_lbl = QLabel("Drag rows to reorder · Double-click to edit")
        hint_lbl.setStyleSheet("color: #64748b; font-size: 11px;")
        foot_row.addWidget(hint_lbl)

        main_layout.addLayout(foot_row)

        self.statusBar().showMessage(
            "Ready (No-LLM OpenCV Smart Mode). Press F9 to record or F8 to play."
        )

    def _update_add_row_fields(self, atype: str):
        is_key = atype == "Key Press"
        for w in (self.x_lbl, self.x_edit, self.y_lbl, self.y_edit, self.capture_btn):
            w.setVisible(not is_key)
        for w in (self.key_lbl, self.key_edit):
            w.setVisible(is_key)
        smart_def = str(SMART_CLICK_DEFAULT_DELAY_MS)
        norm_def = str(NORMAL_CLICK_DEFAULT_DELAY_MS)
        if atype == "Smart Click" and self.delay_edit.text().strip() == norm_def:
            self.delay_edit.setText(smart_def)
        elif atype != "Smart Click" and self.delay_edit.text().strip() == smart_def:
            self.delay_edit.setText(norm_def)

    def open_settings_dialog(self):
        dlg = SettingsDialog(self, self.settings)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.settings.update(dlg.values())
            if self.settings["show_hud"]:
                self.hud.show()
            else:
                self.hud.hide()
            self._refresh_table(self._selected_rows())
            self._set_status(
                f"Settings saved (speed {self.settings['speed']}, "
                f"match {self.settings['match_threshold']:.2f}, "
                f"normal loop {'on' if self.settings['repeat_normal_after_smart'] else 'off'})."
            )

    def _set_status(self, text: str):
        self.statusBar().showMessage(text)

    def _hide_hud_from_button(self):
        self.settings["show_hud"] = False
        self.hud.hide()

    def _sync_hud(self, state: str, progress_text: str):
        self.hud.update_status(state, self.window_combo.currentText(), progress_text)

    def get_selected_hwnd(self) -> int | None:
        return self.windows_map.get(self.window_combo.currentText())

    def refresh_windows(self):
        current = self.window_combo.currentText()
        windows = Win32Backend.list_windows()
        self.windows_map.clear()
        self.window_combo.blockSignals(True)
        self.window_combo.clear()
        for hwnd, title in windows:
            label = f"{title} [HWND: {hwnd}]"
            self.windows_map[label] = hwnd
            self.window_combo.addItem(label)
        if current in self.windows_map:
            self.window_combo.setCurrentText(current)
        self.window_combo.blockSignals(False)
        self._set_status(f"Found {len(windows)} open windows.")
        self._sync_hud("IDLE", f"Actions: {len(self.actions)}")

    def _refresh_table(self, select_rows: list[int] | None = None):
        self._updating_table = True
        try:
            self.table.setRowCount(len(self.actions))
            watch_on = self.watch_cb.isChecked() and any(
                a["type"] == "Smart Click" for a in self.actions
            )
            loop_normals = self.settings.get("repeat_normal_after_smart", True)
            seen_smart = False
            bold_font = QFont()
            bold_font.setBold(True)

            for row, act in enumerate(self.actions):
                atype = act["type"]
                is_smart = atype == "Smart Click"
                if is_smart:
                    seen_smart = True

                if atype == "Key Press":
                    target_str = f"Key: {act.get('key', 'SPACE')}"
                elif is_smart:
                    label = act.get("target_prompt", "").strip() or f"Button #{row + 1}"
                    target_str = f"'{label}' @ ({act['x']}, {act['y']})"
                elif atype == "LLM Click":
                    target_str = f"Legacy LLM: {act.get('target_prompt', '')}"
                else:
                    target_str = f"({act['x']}, {act['y']})"

                type_label = atype
                if watch_on and not is_smart:
                    suffix = " ↻" if loop_normals else ""
                    type_label = f"  ↳ {atype}{suffix}" if seen_smart else f"{atype}{suffix}"

                idx_item = QTableWidgetItem(str(row + 1))
                idx_item.setFlags(idx_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                idx_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                type_item = QTableWidgetItem(type_label)
                type_item.setFlags(type_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if is_smart:
                    type_item.setFont(bold_font)
                    type_item.setForeground(QColor("#16a34a"))

                target_item = QTableWidgetItem(target_str)
                target_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                delay_item = QTableWidgetItem(str(act.get("delay_ms", 100)))
                delay_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                self.table.setItem(row, 0, idx_item)
                self.table.setItem(row, 1, type_item)
                self.table.setItem(row, 2, target_item)
                self.table.setItem(row, 3, delay_item)

            if select_rows:
                self.table.clearSelection()
                for r in select_rows:
                    if 0 <= r < len(self.actions):
                        self.table.selectRow(r)
        finally:
            self._updating_table = False

    def _selected_rows(self) -> list[int]:
        return sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})

    def _on_rows_reordered(self, source_rows: list[int], target_row: int):
        if not source_rows:
            return
        moving = [self.actions[r] for r in source_rows]
        shift = sum(1 for r in source_rows if r < target_row)
        insert_at = max(0, target_row - shift)
        for r in reversed(source_rows):
            self.actions.pop(r)
        for offset, act in enumerate(moving):
            self.actions.insert(insert_at + offset, act)
        new_sel = list(range(insert_at, insert_at + len(moving)))
        self._refresh_table(new_sel)
        self._set_status(f"Reordered {len(moving)} action(s) to row #{insert_at + 1}.")

    # --- Inline Double-Click Editing ---
    def _on_cell_double_clicked(self, row: int, col: int):
        if row < 0 or row >= len(self.actions):
            return
        if col == 1:
            current_type = self.actions[row]["type"]
            curr_idx = self.ACTION_TYPES.index(current_type) if current_type in self.ACTION_TYPES else 0
            choice, ok = QInputDialog.getItem(
                self,
                "Edit Action Type",
                "Select action type:",
                self.ACTION_TYPES,
                curr_idx,
                False,
            )
            if ok and choice:
                act = self.actions[row]
                if choice == "Smart Click" and not (act.get("template") and act.get("region")):
                    hwnd = self.get_selected_hwnd()
                    fields = make_smart_fields(Win32Backend.capture_window_image(hwnd), act.get("x", 0), act.get("y", 0)) if hwnd else {}
                    if not fields:
                        QMessageBox.warning(self, "Capture Failed", "Select a valid target window to capture the button crop.")
                        return
                    act.update(fields)
                act["type"] = choice
                if choice == "Key Press" and not act.get("key"):
                    act["key"] = "SPACE"
                self._refresh_table([row])
                self._set_status(f"Updated row #{row + 1} type to {choice}.")

    def _on_table_item_changed(self, item: QTableWidgetItem):
        if self._updating_table:
            return
        row = item.row()
        col = item.column()
        if row < 0 or row >= len(self.actions):
            return

        act = self.actions[row]
        text = item.text().strip()

        if col == 2:
            if act["type"] == "Key Press":
                cleaned = re.sub(r"^Key:\s*", "", text, flags=re.IGNORECASE).strip()
                if cleaned:
                    act["key"] = cleaned.upper()
                    self._set_status(f"Updated row #{row + 1} key to {act['key']}.")
            elif act["type"] == "Smart Click":
                # Allow editing label (e.g. 'Confirm' or plain text) and/or coordinates
                m = re.match(r"^'?([^'@]+?)'?\s*(?:@\s*\((-?\d+)\s*,\s*(-?\d+)\))?$", text)
                if m:
                    new_label = m.group(1).strip()
                    if new_label:
                        act["target_prompt"] = new_label
                    if m.group(2) is not None and m.group(3) is not None:
                        act["x"] = int(m.group(2))
                        act["y"] = int(m.group(3))
                    self._set_status(f"Updated row #{row + 1} Smart Click '{act.get('target_prompt', '')}'.")
            else:
                nums = re.findall(r"-?\d+", text)
                if len(nums) >= 2:
                    act["x"] = int(nums[0])
                    act["y"] = int(nums[1])
                    self._set_status(
                        f"Updated row #{row + 1} coordinates to ({act['x']}, {act['y']})."
                    )
                else:
                    QMessageBox.warning(
                        self, "Invalid Coordinates", "Enter coordinates like: 150, 240"
                    )
            self._refresh_table([row])

        elif col == 3:
            try:
                delay_val = max(0, int(text))
                act["delay_ms"] = delay_val
                self._set_status(f"Updated row #{row + 1} delay to {delay_val} ms.")
            except ValueError:
                QMessageBox.warning(
                    self, "Invalid Delay", "Delay must be a non-negative integer (ms)."
                )
            self._refresh_table([row])

    # --- Copy / Paste / Duplicate / Context Menu ---
    def _show_table_context_menu(self, pos):
        menu = QMenu(self)
        has_sel = len(self._selected_rows()) > 0
        has_clip = bool(self._get_clipboard_actions())

        dup_act = menu.addAction("Duplicate\tCtrl+D")
        dup_act.setEnabled(has_sel)
        dup_act.triggered.connect(self.duplicate_selected)

        copy_act = menu.addAction("Copy\tCtrl+C")
        copy_act.setEnabled(has_sel)
        copy_act.triggered.connect(self.copy_selected)

        paste_act = menu.addAction("Paste\tCtrl+V")
        paste_act.setEnabled(has_clip)
        paste_act.triggered.connect(self.paste_actions)

        menu.addSeparator()

        smart_act = menu.addAction("Convert to Smart Click")
        smart_act.setEnabled(has_sel)
        smart_act.triggered.connect(self.convert_to_smart)

        normal_act = menu.addAction("Convert to Normal Click")
        normal_act.setEnabled(has_sel)
        normal_act.triggered.connect(self.convert_to_normal)

        menu.addSeparator()

        up_act = menu.addAction("Move Up")
        up_act.setEnabled(has_sel)
        up_act.triggered.connect(lambda: self.move_selected(-1))

        down_act = menu.addAction("Move Down")
        down_act.setEnabled(has_sel)
        down_act.triggered.connect(lambda: self.move_selected(1))

        del_act = menu.addAction("Delete\tDel")
        del_act.setEnabled(has_sel)
        del_act.triggered.connect(self.delete_selected)

        menu.exec(self.table.viewport().mapToGlobal(pos))

    def copy_selected(self):
        rows = self._selected_rows()
        if not rows:
            return
        self.clipboard_actions = [copy.deepcopy(self.actions[r]) for r in rows]
        QApplication.clipboard().setText(json.dumps(self.clipboard_actions, indent=2))
        self._set_status(f"Copied {len(self.clipboard_actions)} action(s).")

    def _get_clipboard_actions(self) -> list[dict]:
        clip_text = QApplication.clipboard().text().strip()
        if clip_text.startswith("["):
            try:
                parsed = json.loads(clip_text)
                if isinstance(parsed, list) and all(
                    isinstance(x, dict) and "type" in x and "delay_ms" in x for x in parsed
                ):
                    return [copy.deepcopy(x) for x in parsed]
            except Exception:
                pass
        return [copy.deepcopy(x) for x in self.clipboard_actions]

    def paste_actions(self):
        to_paste = self._get_clipboard_actions()
        if not to_paste:
            self._set_status("Clipboard is empty.")
            return
        rows = self._selected_rows()
        insert_idx = (rows[-1] + 1) if rows else len(self.actions)
        for offset, act in enumerate(to_paste):
            self.actions.insert(insert_idx + offset, act)
        new_rows = list(range(insert_idx, insert_idx + len(to_paste)))
        self._refresh_table(new_rows)
        self._set_status(f"Pasted {len(to_paste)} action(s) at row #{insert_idx + 1}.")
        if not self.is_playing and not self.is_recording:
            self._sync_hud("IDLE", f"Actions: {len(self.actions)}")

    def convert_to_smart(self):
        """Turn selected click rows into Smart Clicks using the current window appearance."""
        hwnd = self.get_selected_hwnd()
        rows = self._selected_rows()
        if not hwnd or not rows:
            return
        img = Win32Backend.capture_window_image(hwnd)
        n = 0
        for r in rows:
            act = self.actions[r]
            if act["type"] in ("Left Click", "Double Click", "Smart Click"):
                fields = make_smart_fields(img, act["x"], act["y"])
                if fields:
                    act["type"] = "Smart Click"
                    act.setdefault("target_prompt", f"Button #{r + 1}")
                    act["delay_ms"] = SMART_CLICK_DEFAULT_DELAY_MS
                    act.update(fields)
                    n += 1
        self._refresh_table(rows)
        self._set_status(f"Converted {n} row(s) to Smart Click (button must be visible now).")

    def convert_to_normal(self):
        """Turn selected Smart Click rows into normal Left Clicks."""
        rows = self._selected_rows()
        if not rows:
            return
        n = 0
        for r in rows:
            act = self.actions[r]
            if act["type"] == "Smart Click":
                act["type"] = "Left Click"
                act.pop("template", None)
                act.pop("region", None)
                act.pop("verify_text", None)
                act["target_prompt"] = ""
                n += 1
        self._refresh_table(rows)
        self._set_status(f"Converted {n} row(s) to normal Left Click.")

    def duplicate_selected(self):
        rows = self._selected_rows()
        if not rows:
            return
        clones = [copy.deepcopy(self.actions[r]) for r in rows]
        insert_idx = rows[-1] + 1
        for offset, act in enumerate(clones):
            self.actions.insert(insert_idx + offset, act)
        new_rows = list(range(insert_idx, insert_idx + len(clones)))
        self._refresh_table(new_rows)
        self._set_status(f"Duplicated {len(clones)} action(s).")
        if not self.is_playing and not self.is_recording:
            self._sync_hud("IDLE", f"Actions: {len(self.actions)}")

    def add_action(self):
        atype = self.action_type_combo.currentText()
        try:
            x = int(self.x_edit.text()) if atype != "Key Press" else 0
            y = int(self.y_edit.text()) if atype != "Key Press" else 0
            delay_ms = max(0, int(self.delay_edit.text()))
        except ValueError:
            QMessageBox.critical(self, "Invalid Input", "X, Y, and Delay must be integers.")
            return

        action = {
            "type": atype,
            "x": x,
            "y": y,
            "key": self.key_edit.text().strip().upper() if atype == "Key Press" else "",
            "target_prompt": "",
            "delay_ms": delay_ms,
        }
        if atype == "Smart Click":
            hwnd = self.get_selected_hwnd()
            fields = make_smart_fields(Win32Backend.capture_window_image(hwnd), x, y) if hwnd else {}
            if not fields:
                QMessageBox.warning(self, "Capture failed", "Select a valid window to capture the button.")
                return
            action.update(fields)
            action["target_prompt"] = f"Button #{len(self.actions) + 1}"
        self.actions.append(action)
        self._refresh_table([len(self.actions) - 1])
        if not self.is_playing and not self.is_recording:
            self._sync_hud("IDLE", f"Actions: {len(self.actions)}")

    def move_selected(self, direction: int):
        rows = self._selected_rows()
        if not rows:
            return
        row = rows[0]
        new_row = row + direction
        if 0 <= new_row < len(self.actions):
            self.actions[row], self.actions[new_row] = (
                self.actions[new_row],
                self.actions[row],
            )
            self._refresh_table([new_row])

    def delete_selected(self):
        rows = self._selected_rows()
        if not rows:
            return
        for r in reversed(rows):
            self.actions.pop(r)
        next_sel = min(rows[0], len(self.actions) - 1)
        self._refresh_table([next_sel] if next_sel >= 0 else None)
        if not self.is_playing and not self.is_recording:
            self._sync_hud("IDLE", f"Actions: {len(self.actions)}")

    def clear_actions(self):
        self.actions.clear()
        self._refresh_table()
        if not self.is_playing and not self.is_recording:
            self._sync_hud("IDLE", "Actions: 0")

    def _build_payload(self) -> dict:
        return {
            "version": "2.0",
            "window_title": self.window_combo.currentText(),
            "settings": dict(self.settings),
            "actions": self.actions,
        }

    def _actions_signature(self) -> str:
        return json.dumps(self.actions, sort_keys=True)

    def _apply_payload(self, payload: dict, source: str = ""):
        self.actions = copy.deepcopy(payload.get("actions", []))
        if isinstance(payload.get("settings"), dict):
            self.settings.update(payload["settings"])
        self._last_autosave_sig = self._actions_signature()
        self._refresh_table()
        self._set_status(f"Loaded {len(self.actions)} actions {source}")
        self._sync_hud("IDLE", f"Loaded {len(self.actions)} actions")

    def autosave(self, reason: str = ""):
        """Auto-save current actions to autosaves/ (max 3 kept; skips empty or unchanged/just-loaded)."""
        if not self.actions:
            return
        sig = self._actions_signature()
        if sig == getattr(self, "_last_autosave_sig", None):
            return
        try:
            path = RunStore.create(self._build_payload(), official=False)
            self._last_autosave_sig = sig
            self._set_status(f"Auto-saved {reason} -> autosaves/{path.name}")
        except Exception as exc:
            self._set_status(f"Auto-save failed: {exc}")

    def open_runs_dialog(self):
        dlg = RunsDialog(self, lambda payload, p: self._apply_payload(payload, f"from {p.name}"))
        dlg.exec()

    def save_script(self):
        if not self.actions:
            QMessageBox.information(self, "Empty Script", "No actions to save.")
            return
        RunStore._dir(True)
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Macro Script", str(RunStore.SAVED_DIR), "JSON Macro Files (*.json)"
        )
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self._build_payload(), f, indent=2)
        self._last_autosave_sig = self._actions_signature()
        self._set_status(f"Saved {len(self.actions)} actions to {path}")

    def load_script(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Load Macro Script", str(RunStore.SAVED_DIR), "JSON Macro Files (*.json)"
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                payload = json.load(f)
            self._apply_payload(payload, f"from {path}")
        except Exception as exc:
            QMessageBox.critical(self, "Load Error", f"Failed to load script: {exc}")

    # --- Coordinate Capture (F6) ---
    def toggle_capture(self):
        if not IS_WINDOWS:
            QMessageBox.information(self, "Windows Only", "Coordinate capture requires Windows.")
            return
        hwnd = self.get_selected_hwnd()
        if not hwnd or not Win32Backend.is_valid_window(hwnd):
            QMessageBox.warning(self, "No Window", "Please select a valid target window first.")
            return

        if self.is_capturing:
            self.is_capturing = False
            self.capture_btn.setText("Pick (F6)")
            self._set_status("Point capture stopped.")
            self._sync_hud("IDLE", f"Actions: {len(self.actions)}")
        else:
            self.is_capturing = True
            self.capture_btn.setText("Picking... (F6)")
            self._set_status("Move mouse over target window; left-click or press F6 to lock X, Y.")
            self._sync_hud("CAPTURING", "Hover target & click / F6")
            threading.Thread(target=self._capture_loop, args=(hwnd,), daemon=True).start()

    def _capture_loop(self, hwnd: int):
        was_down = bool(user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
        while self.is_capturing:
            pos = Win32Backend.get_cursor_client_pos(hwnd)
            if pos:
                self.signals.coords_updated.emit(pos[0], pos[1])
            is_down = bool(user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
            if is_down and not was_down and Win32Backend.is_cursor_inside_window(hwnd):
                self.is_capturing = False
                self.signals.capture_finished.emit()
                break
            was_down = is_down
            time.sleep(0.03)

    def _update_coords_ui(self, x: int, y: int):
        self.x_edit.setText(str(x))
        self.y_edit.setText(str(y))
        if self.is_capturing:
            self._sync_hud("CAPTURING", f"Cursor: ({x}, {y})")

    def _finish_capture(self):
        self.capture_btn.setText("Pick (F6)")
        self._set_status(f"Captured client coordinates: ({self.x_edit.text()}, {self.y_edit.text()})")
        self._sync_hud("IDLE", f"Picked ({self.x_edit.text()}, {self.y_edit.text()})")

    # --- TinyTask-Style Macro Recording (F9) ---
    def toggle_recording(self):
        if not IS_WINDOWS:
            QMessageBox.information(self, "Windows Only", "Macro recording requires Windows.")
            return
        if self.is_playing:
            return
        hwnd = self.get_selected_hwnd()
        if not hwnd or not Win32Backend.is_valid_window(hwnd):
            QMessageBox.warning(self, "No Window", "Please select a valid target window first.")
            return

        if self.is_recording:
            self.record_stop_event.set()
            self.is_recording = False
            self.record_btn.setText("Record (F9)")
            self._finalize_recorded_smart_clicks()
            self._refresh_table()
            self.autosave("after recording")
            _, rules = self.build_rules(self.actions)
            if rules:
                self._set_status(
                    f"Recording stopped: {len(self.actions)} actions ({len(rules)} Smart trigger(s)). Press F8 to play."
                )
            else:
                self._set_status(f"Recording stopped. {len(self.actions)} actions in sequence.")
            self._sync_hud("IDLE", f"Recorded {len(self.actions)} actions")
        else:
            self.record_stop_event.clear()
            self.is_recording = True
            self.record_btn.setText("Stop Rec (F9)")
            self._set_status("Recording clicks & keys inside target window... Press F9 to stop.")
            self._sync_hud("RECORDING", f"Recorded: {len(self.actions)} actions")
            threading.Thread(target=self._record_loop, args=(hwnd,), daemon=True).start()

    def _finalize_recorded_smart_clicks(self):
        """
        Instant non-LLM post-processing: convert blank/flat recorded crops into normal
        Left Clicks, and assign clean default labels to valid Smart Clicks.
        """
        btn_num = 0
        for act in self.actions:
            if act["type"] == "Smart Click" and act.get("template"):
                if _is_blank_crop(act["template"]):
                    act["type"] = "Left Click"
                    act.pop("template", None)
                    act.pop("region", None)
                    act.pop("verify_text", None)
                    act["target_prompt"] = ""
                else:
                    btn_num += 1
                    if not act.get("target_prompt"):
                        act["target_prompt"] = f"Button {btn_num}"

    def _record_loop(self, hwnd: int):
        last_event_time = time.monotonic()
        prev_l = bool(user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
        prev_r = bool(user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000)
        prev_m = bool(user32.GetAsyncKeyState(VK_MBUTTON) & 0x8000)
        prev_keys = {k: bool(user32.GetAsyncKeyState(vk) & 0x8000) for k, vk in VK_MAP.items()}

        while not self.record_stop_event.is_set():
            now = time.monotonic()
            inside = Win32Backend.is_cursor_inside_window(hwnd)

            for vk, btn_type, prev_state_name in [
                (VK_LBUTTON, "Left Click", "l"),
                (VK_RBUTTON, "Right Click", "r"),
                (VK_MBUTTON, "Middle Click", "m"),
            ]:
                curr = bool(user32.GetAsyncKeyState(vk) & 0x8000)
                prev = {"l": prev_l, "r": prev_r, "m": prev_m}[prev_state_name]
                if curr and not prev and inside:
                    pos = Win32Backend.get_cursor_client_pos(hwnd)
                    if pos:
                        delay_ms = int((now - last_event_time) * 1000)
                        last_event_time = now
                        action = {"type": btn_type, "x": pos[0], "y": pos[1], "key": "", "delay_ms": delay_ms}
                        if btn_type == "Left Click" and self.smart_rec_cb.isChecked():
                            fields = make_smart_fields(
                                Win32Backend.capture_window_image(hwnd), pos[0], pos[1]
                            )
                            if fields:
                                action["type"] = "Smart Click"
                                action["target_prompt"] = ""
                                action.update(fields)
                        self._append_recorded_action(action)
                if prev_state_name == "l":
                    prev_l = curr
                elif prev_state_name == "r":
                    prev_r = curr
                else:
                    prev_m = curr

            for key_name, vk in VK_MAP.items():
                if vk in (VK_F6, VK_F8, VK_F9):
                    continue
                curr = bool(user32.GetAsyncKeyState(vk) & 0x8000)
                if curr and not prev_keys[key_name] and inside:
                    delay_ms = int((now - last_event_time) * 1000)
                    last_event_time = now
                    self._append_recorded_action(
                        {"type": "Key Press", "x": 0, "y": 0, "key": key_name, "delay_ms": delay_ms}
                    )
                prev_keys[key_name] = curr

            time.sleep(0.015)

    def _append_recorded_action(self, action: dict):
        if self.actions:
            if self.actions[-1]["type"] == "Smart Click":
                self.actions[-1]["delay_ms"] = SMART_CLICK_DEFAULT_DELAY_MS
            else:
                self.actions[-1]["delay_ms"] = max(20, action["delay_ms"])
        action["delay_ms"] = (
            SMART_CLICK_DEFAULT_DELAY_MS if action["type"] == "Smart Click" else 100
        )
        self.actions.append(action)
        self.signals.recorded_action.emit()

    def _on_recorded_ui_update(self):
        self._refresh_table()
        self._sync_hud("RECORDING", f"Recorded: {len(self.actions)} actions")

    # --- Background Playback (F8) ---
    def toggle_playback(self):
        if not IS_WINDOWS:
            QMessageBox.information(self, "Windows Only", "Background playback requires Windows.")
            return
        if self.is_recording:
            return
        if self.is_playing:
            self.stop_event.set()
            self._play_run_id += 1
            self.is_playing = False
            self.play_btn.setText("Play (F8)")
            self._set_status("Playback stopped.")
            self._sync_hud("IDLE", f"Stopped | Actions: {len(self.actions)}")
            return

        hwnd = self.get_selected_hwnd()
        if not hwnd or not Win32Backend.is_valid_window(hwnd):
            QMessageBox.warning(self, "No Window", "Please select a valid target window first.")
            return
        if not self.actions:
            QMessageBox.information(self, "Empty Script", "Add or record at least one action first.")
            return

        repeat_count = max(0, int(self.settings.get("repeat", 0)))
        speed = float(str(self.settings.get("speed", "1.0x")).rstrip("x"))
        resolve_child = bool(self.settings.get("resolve_child", True))
        threshold = float(self.settings.get("match_threshold", MATCH_THRESHOLD))
        repeat_normal_after_smart = bool(self.settings.get("repeat_normal_after_smart", True))

        run_stop = threading.Event()
        self.stop_event = run_stop
        self.autosave("at run start")
        self._play_run_id += 1
        run_id = self._play_run_id
        self.is_playing = True
        self.play_btn.setText("Stop (F8)")
        self._sync_hud("RUNNING", f"Starting... | Actions: {len(self.actions)}")
        if self.watch_cb.isChecked() and any(a["type"] == "Smart Click" for a in self.actions):
            threading.Thread(
                target=self._watch_loop,
                args=(
                    hwnd,
                    copy.deepcopy(self.actions),
                    speed,
                    resolve_child,
                    threshold,
                    repeat_normal_after_smart,
                    run_id,
                    run_stop,
                ),
                daemon=True,
            ).start()
            return
        threading.Thread(
            target=self._playback_loop,
            args=(
                hwnd,
                copy.deepcopy(self.actions),
                repeat_count,
                speed,
                resolve_child,
                threshold,
                run_id,
                run_stop,
            ),
            daemon=True,
        ).start()

    def _playback_loop(
        self,
        hwnd: int,
        actions: list[dict],
        repeat_count: int,
        speed: float,
        resolve_child: bool,
        threshold: float,
        run_id: int,
        run_stop: threading.Event,
    ):
        iteration = 0
        total_actions = len(actions)
        while not run_stop.is_set():
            if repeat_count > 0 and iteration >= repeat_count:
                break
            iteration += 1
            loop_label = f"{iteration}/{repeat_count}" if repeat_count > 0 else f"{iteration}/∞"
            self.signals.status_changed.emit(
                f"Running in background (Loop {loop_label}) — your mouse is free!"
            )

            for idx, act in enumerate(actions, start=1):
                if run_stop.is_set():
                    break
                if not Win32Backend.is_valid_window(hwnd):
                    self.signals.status_changed.emit("Target window closed. Playback stopped.")
                    run_stop.set()
                    break

                self.signals.hud_changed.emit(
                    "RUNNING", f"Loop: {loop_label} | Step: {idx}/{total_actions}"
                )

                atype = act["type"]
                if atype in ("Left Click", "Right Click", "Double Click", "Middle Click", "Key Press"):
                    self._run_simple_action(hwnd, act, resolve_child)
                elif atype == "Smart Click":
                    if not act.get("template") or not act.get("region"):
                        self.signals.status_changed.emit("Smart Click missing region/template.")
                    else:
                        img = Win32Backend.capture_window_image(hwnd)
                        res = locate_in_region(img, act["region"], act["template"], threshold=threshold)
                        if res.get("found"):
                            Win32Backend.send_click(
                                hwnd, res["x"], res["y"], "left", False, resolve_child
                            )
                            self.signals.status_changed.emit(
                                f"Smart click at ({res['x']}, {res['y']}) — {res.get('reason', '')}"
                            )
                        else:
                            self.signals.status_changed.emit(
                                f"Smart click skipped step {idx} ({res.get('reason', 'not visible')})"
                            )

                delay_sec = max(0.005, (act.get("delay_ms", 100) / 1000.0) / speed)
                self._interruptible_sleep(delay_sec, run_stop)

        if run_id == self._play_run_id:
            self.is_playing = False
        self.signals.playback_finished.emit(run_id)

    # --- Smart + Normal Rule Builder & Watch Loop ---
    @staticmethod
    def build_rules(actions: list[dict]) -> tuple[list[dict], list[dict]]:
        """
        Group actions into:
        - leading_normals: normal actions placed before the first Smart Click
        - rules: list of {"trigger": smart_act, "then": [normal_acts_until_next_smart], "cooldown": float}
        """
        leading_normals: list[dict] = []
        rules: list[dict] = []
        for act in actions:
            if act["type"] == "Smart Click" and act.get("template") and act.get("region"):
                rules.append({"trigger": act, "then": [], "cooldown": 0.0})
            elif act["type"] in ("Left Click", "Right Click", "Double Click", "Middle Click", "Key Press"):
                if rules:
                    rules[-1]["then"].append(act)
                else:
                    leading_normals.append(act)
        for rule in rules:
            trig_ms = rule["trigger"].get("delay_ms", SMART_CLICK_DEFAULT_DELAY_MS)
            rule["cooldown"] = max(SMART_MIN_COOLDOWN_SEC, trig_ms / 1000.0)
        return leading_normals, rules

    @staticmethod
    def _find_matching_rule(
        img,
        rules: list[dict],
        last_fire: list[float],
        now: float,
        threshold: float,
        skip_idx: int | None = None,
        prefer_start: int = 0,
    ) -> tuple[int | None, dict | None, float]:
        """Scan rules starting from prefer_start; returns (rule_idx, match_res, best_score)."""
        n = len(rules)
        if n == 0 or img is None:
            return None, None, 0.0
        best_score = 0.0
        for offset in range(n):
            i = (prefer_start + offset) % n
            if skip_idx is not None and n > 1 and i == skip_idx:
                continue
            if now - last_fire[i] < rules[i]["cooldown"]:
                continue
            trig = rules[i]["trigger"]
            res = locate_in_region(img, trig["region"], trig["template"], threshold=threshold)
            best_score = max(best_score, float(res.get("score", 0.0)))
            if res.get("found"):
                return i, res, best_score
        return None, None, best_score

    def _watch_loop(
        self,
        hwnd: int,
        actions: list[dict],
        speed: float,
        resolve_child: bool,
        threshold: float,
        repeat_normal_after_smart: bool,
        run_id: int,
        run_stop: threading.Event,
    ):
        leading_normals, rules = self.build_rules(actions)
        if not rules:
            if run_id == self._play_run_id:
                self.is_playing = False
            self.signals.playback_finished.emit(run_id)
            return

        last_fire = [0.0] * len(rules)
        active_rule_idx: int | None = None
        active_normals: list[dict] = list(leading_normals)
        normal_step_idx = 0
        fired = 0
        last_diag = 0.0
        last_scan = 0.0

        self.signals.hud_changed.emit("RUNNING", f"Watching {len(rules)} Smart rule(s)")
        self.signals.status_changed.emit(
            f"Smart Watch: {len(rules)} Smart trigger(s) active — press F8 to stop."
        )

        def fire_rule(rule_i: int, match_res: dict):
            nonlocal active_rule_idx, active_normals, normal_step_idx, fired
            trig = rules[rule_i]["trigger"]
            Win32Backend.send_click(hwnd, match_res["x"], match_res["y"], "left", False, resolve_child)
            last_fire[rule_i] = time.monotonic()
            fired += 1
            label = trig.get("target_prompt") or f"Smart #{rule_i + 1}"
            self.signals.hud_changed.emit("RUNNING", f"{label} fired | total {fired}")
            self.signals.status_changed.emit(
                f"Smart #{rule_i + 1} '{label}' clicked ({match_res['x']}, {match_res['y']}) [{match_res.get('reason', '')}]"
            )
            self._interruptible_sleep(
                max(0.005, trig.get("delay_ms", 100) / 1000.0 / speed), run_stop
            )
            if run_stop.is_set():
                return
            follow_ups = rules[rule_i]["then"]
            if follow_ups:
                if repeat_normal_after_smart:
                    active_rule_idx = rule_i
                    active_normals = follow_ups
                    normal_step_idx = 0
                else:
                    for act in follow_ups:
                        if run_stop.is_set():
                            break
                        self._run_simple_action(hwnd, act, resolve_child)
                        self._interruptible_sleep(
                            max(0.005, act.get("delay_ms", 100) / 1000.0 / speed), run_stop
                        )
                    active_rule_idx = None
                    active_normals = list(leading_normals)
                    normal_step_idx = 0
            else:
                active_rule_idx = None
                active_normals = list(leading_normals)
                normal_step_idx = 0

        while not run_stop.is_set():
            if not Win32Backend.is_valid_window(hwnd):
                self.signals.status_changed.emit("Target window closed. Watch stopped.")
                break

            now = time.monotonic()

            if active_normals:
                # Repeating normal clicks until another Smart Click appears (reset!)
                prefer = ((active_rule_idx + 1) % len(rules)) if active_rule_idx is not None else 0
                best_score = 0.0
                if now - last_scan >= SMART_NORMAL_SCAN_SEC:
                    last_scan = now
                    img = Win32Backend.capture_window_image(hwnd)
                    hit_i, hit_res, best_score = self._find_matching_rule(
                        img, rules, last_fire, now, threshold,
                        skip_idx=active_rule_idx, prefer_start=prefer,
                    )
                    if hit_i is not None and not run_stop.is_set():
                        fire_rule(hit_i, hit_res)
                        continue

                act = active_normals[normal_step_idx]
                normal_step_idx = (normal_step_idx + 1) % len(active_normals)
                self._run_simple_action(hwnd, act, resolve_child)

                src_lbl = f"after Smart #{active_rule_idx + 1}" if active_rule_idx is not None else "before Smart #1"
                if now - last_diag >= 1.2 and not run_stop.is_set():
                    last_diag = now
                    self.signals.hud_changed.emit("RUNNING", f"Normal loop ({src_lbl}) | {fired}")
                    self.signals.status_changed.emit(
                        f"Looping normal clicks ({src_lbl}), waiting for next Smart Click — best: {best_score:.2f}"
                    )

                delay_sec = max(0.02, (act.get("delay_ms", 100) / 1000.0) / speed)
                if delay_sec <= 0.35:
                    self._interruptible_sleep(delay_sec, run_stop)
                else:
                    # Break long normal-click delays early if another Smart Click appears
                    end = time.monotonic() + delay_sec
                    while not run_stop.is_set() and time.monotonic() < end:
                        self._interruptible_sleep(min(0.20, max(0.0, end - time.monotonic())), run_stop)
                        if run_stop.is_set() or time.monotonic() >= end:
                            break
                        t_now = time.monotonic()
                        last_scan = t_now
                        img = Win32Backend.capture_window_image(hwnd)
                        hit_i, hit_res, _ = self._find_matching_rule(
                            img, rules, last_fire, t_now, threshold,
                            skip_idx=active_rule_idx, prefer_start=prefer,
                        )
                        if hit_i is not None and not run_stop.is_set():
                            fire_rule(hit_i, hit_res)
                            break
            else:
                img = Win32Backend.capture_window_image(hwnd)
                if img is not None:
                    hit_i, hit_res, best_score = self._find_matching_rule(
                        img, rules, last_fire, now, threshold, skip_idx=None, prefer_start=0
                    )
                    if hit_i is not None and not run_stop.is_set():
                        fire_rule(hit_i, hit_res)
                        continue
                    if now - last_diag >= 1.5 and not run_stop.is_set():
                        last_diag = now
                        self.signals.status_changed.emit(
                            f"Smart Watch ({len(rules)} rule(s), fired {fired}) — best match: {best_score:.2f} (F8 to stop)"
                        )
                elif now - last_diag >= 1.5 and not run_stop.is_set():
                    last_diag = now
                    self.signals.status_changed.emit("Smart Watch: window capture failed (minimized?).")
                self._interruptible_sleep(SMART_WATCH_POLL_SEC, run_stop)

        if run_id == self._play_run_id:
            self.is_playing = False
        self.signals.playback_finished.emit(run_id)

    def _run_simple_action(self, hwnd: int, act: dict, resolve_child: bool):
        t = act["type"]
        btn = {"Left Click": "left", "Right Click": "right", "Middle Click": "middle"}
        if t in btn:
            Win32Backend.send_click(hwnd, act["x"], act["y"], btn[t], False, resolve_child)
        elif t == "Double Click":
            Win32Backend.send_click(hwnd, act["x"], act["y"], "left", True, resolve_child)
        elif t == "Key Press":
            Win32Backend.send_key(hwnd, act["key"])

    def _interruptible_sleep(self, duration: float, stop_ev: threading.Event | None = None):
        ev = stop_ev or self.stop_event
        end = time.monotonic() + duration
        while not ev.is_set() and time.monotonic() < end:
            time.sleep(min(0.03, max(0.0, end - time.monotonic())))

    def _on_playback_finished(self, run_id: int):
        if run_id != self._play_run_id:
            return
        self.is_playing = False
        self.play_btn.setText("Play (F8)")
        if "closed" not in self.statusBar().currentMessage().lower():
            self._set_status("Playback complete.")
        self._sync_hud("IDLE", f"Done | Actions: {len(self.actions)}")

    # --- Global Hotkey Listener (F6 / F8 / F9) ---
    def _start_hotkey_listener(self):
        def loop():
            prev = {VK_F6: False, VK_F8: False, VK_F9: False}
            while not self.hotkey_stop_event.is_set():
                for vk, name in [(VK_F6, "F6"), (VK_F8, "F8"), (VK_F9, "F9")]:
                    curr = bool(user32.GetAsyncKeyState(vk) & 0x8000)
                    if curr and not prev[vk]:
                        self.signals.hotkey_triggered.emit(name)
                    prev[vk] = curr
                time.sleep(0.02)

        threading.Thread(target=loop, daemon=True).start()

    def _on_hotkey(self, name: str):
        if name == "F6":
            self.toggle_capture()
        elif name == "F8":
            self.toggle_playback()
        elif name == "F9":
            self.toggle_recording()

    def closeEvent(self, event):
        self.stop_event.set()
        self.record_stop_event.set()
        self.hotkey_stop_event.set()
        self.hud.close()
        event.accept()


def main():
    app = QApplication(sys.argv)
    window = BackgroundTaskAutomatorWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()