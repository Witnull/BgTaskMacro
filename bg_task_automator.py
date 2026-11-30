"""
Background Task Automator (TinyTask-style, Window-Bound, PyQt6 + llama.cpp VLM)
Inspired by MerlinClicker (https://github.com/chienthan2vn/MerlinClicker)
and TinyTask.

Automates mouse clicks and keystrokes bound to a specific Windows application
window (HWND) using Win32 PostMessageW so your real mouse cursor stays free
for other work. Includes a compact floating HUD overlay, fast table editing,
and a llama.cpp Vision LLM Locator ("LLM Click") to detect and click buttons
only when they appear.

Requirements:
    - Windows 10 / 11
    - Python 3.8+
    - PyQt6>=6.6.0, httpx>=0.27.0, pillow>=10.0.0, mss>=9.0.1 (in requirements.txt)
    - Optional local llama.cpp server (llama-server) with a Vision model
"""

import base64
import copy
import ctypes
from ctypes import wintypes
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent

try:
    import httpx
except ImportError:
    httpx = None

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
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QListWidget,
    QListWidgetItem,
    QComboBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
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


class GemmaServer:
    """
    Launches/reuses a local llama-server running Gemma 4 (E4B QAT) with its vision
    projector (mmproj) from ./model, tuned for low-latency single-user VLM calls.
    """

    def __init__(self):
        self.proc = None
        self.base_url = "http://127.0.0.1:8080"
        self.ready = threading.Event()
        self.error = ""

    @staticmethod
    def _find_files():
        model_dir = ROOT_DIR / "model"
        ggufs = list(model_dir.glob("*.gguf")) if model_dir.exists() else []
        mmproj = next((p for p in ggufs if "mmproj" in p.name.lower()), None)
        draft = next((p for p in ggufs if p.name.lower().startswith("mtp-")), None)
        mains = [p for p in ggufs if p is not mmproj and p is not draft]
        main = max(mains, key=lambda p: p.stat().st_size) if mains else None
        return main, mmproj, draft

    @staticmethod
    def _find_exe():
        for pat in ("exe/**/llama-server.exe", "**/llama-server.exe"):
            for p in ROOT_DIR.glob(pat):
                if "venv" not in p.parts:
                    return p
        return None

    def _healthy(self) -> bool:
        try:
            return httpx.get(self.base_url + "/health", timeout=1.0, trust_env=False).status_code == 200
        except Exception:
            return False

    def start(self):
        """Blocking; call from a background thread."""
        if httpx is None:
            self.error = "httpx missing"
            return
        if self._healthy():
            self.ready.set()
            return
        main, mmproj, draft = self._find_files()
        exe = self._find_exe()
        if not exe or not main:
            self.error = "llama-server.exe or Gemma model not found"
            return
        cmd = [
            str(exe), "-m", str(main),
            "-ngl", "99", "-c", "4096", "-np", "1",
            "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0",
            "--reasoning", "off", "--cache-reuse", "256",
            "-b", "1024", "-ub", "1024",
            "--image-max-tokens", "1120", "--image-min-tokens", "256",
            "--port", "8080", "--host", "127.0.0.1",
            "--threads", str(max(2, min(8, (os.cpu_count() or 4) // 2))),
        ]
        if mmproj:
            cmd += ["--mmproj", str(mmproj)]
        if draft:
            cmd += ["--spec-type", "draft-mtp", "--spec-draft-model", str(draft),
                    "--spec-draft-ngl", "99", "--spec-draft-n-max", "4"]
        flags = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0
        self.proc = subprocess.Popen(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags
        )
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                # Retry once without optional flags that older builds may reject
                if draft or "--image-max-tokens" in cmd:
                    self.error = "llama-server exited (try updating llama.cpp build)"
                else:
                    self.error = f"llama-server exited ({self.proc.returncode})"
                return
            if self._healthy():
                self.ready.set()
                return
            time.sleep(0.2)
        self.error = "llama-server start timeout"

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                self.proc.kill()


class LlamaCppVisionLocator:
    """
    Fast Gemma-4 vision locator via llama-server's OpenAI-compatible API.
    Speedups: pooled keep-alive HTTP client, small JPEG payload, short output,
    prompt-cache reuse, and a frame-hash cache that skips inference when the
    window hasn't changed since the last query.
    """

    MAX_DIM = 1024
    _client = None
    _client_lock = threading.Lock()
    _last = {}  # (target, url) -> (frame signature, result)
    _JSON_RE = re.compile(r"\{.*?\}", re.DOTALL)

    @classmethod
    def _get_client(cls):
        with cls._client_lock:
            if cls._client is None:
                cls._client = httpx.Client(
                    timeout=httpx.Timeout(20.0, connect=2.0),
                    trust_env=False,
                    limits=httpx.Limits(max_keepalive_connections=2),
                )
            return cls._client

    @staticmethod
    def _signature(img) -> bytes:
        return img.resize((32, 32), Image.Resampling.BILINEAR).convert("L").tobytes()

    @staticmethod
    def _same(a: bytes, b: bytes) -> bool:
        return sum(abs(x - y) for x, y in zip(a, b)) < 32 * 32 * 0.6

    @staticmethod
    def _fail(reason: str) -> dict:
        return {"found": False, "x": 0, "y": 0, "reason": reason}

    @classmethod
    def locate_element(
        cls,
        img,
        target_prompt: str,
        server_url: str = "http://127.0.0.1:8080/v1/chat/completions",
        model: str = "gemma-4",
        timeout_sec: float = 20.0,
    ) -> dict:
        if httpx is None or Image is None:
            return cls._fail("Missing httpx or Pillow. Run: pip install httpx pillow")
        if img is None:
            return cls._fail("Window capture failed.")

        orig_w, orig_h = img.size
        key = (target_prompt, server_url)
        sig = cls._signature(img)
        prev = cls._last.get(key)
        if prev and cls._same(prev[0], sig):
            res = dict(prev[1])
            res["reason"] = "(cached) " + res.get("reason", "")
            return res

        scale = 1.0
        send_img = img
        if max(orig_w, orig_h) > cls.MAX_DIM:
            scale = cls.MAX_DIM / float(max(orig_w, orig_h))
            send_img = img.resize(
                (int(orig_w * scale), int(orig_h * scale)), Image.Resampling.BILINEAR
            )
        send_w, send_h = send_img.size
        # Pad to a square canvas (top-left anchored) so normalized grounding is isotropic.
        side = max(send_w, send_h)
        if send_w != send_h:
            canvas = Image.new("RGB", (side, side), (128, 128, 128))
            canvas.paste(send_img, (0, 0))
            send_img = canvas
        span = side / scale  # square side expressed in original pixels
        buf = io.BytesIO()
        send_img.save(buf, format="JPEG", quality=80)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")

        # Gemma grounding is most accurate with normalized (0-1000) box_2d output.
        prompt = (
            f"Detect this UI element: {target_prompt}. "
            'Output JSON only: {"box_2d":[ymin,xmin,ymax,xmax]} normalized to 0-1000. '
            'If it is not clearly visible and clickable now, output {"box_2d":null}.'
        )
        payload = {
            "model": model,
            "temperature": 0.0,
            "max_tokens": 40,
            "cache_prompt": True,
            "stream": False,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }

        try:
            resp = cls._get_client().post(server_url.strip(), json=payload, timeout=timeout_sec)
            resp.raise_for_status()
            content = (resp.json()["choices"][0]["message"].get("content") or "").strip()
        except Exception as exc:
            return cls._fail(f"llama.cpp error: {exc}")

        m = re.search(r"\{.*\}", content, re.DOTALL)
        if not m:
            return cls._fail(f"Unparseable VLM response: {content[:80]}")
        try:
            txt = re.search(r"\{.*\}", content, re.DOTALL).group(0)
            parsed = json.loads(txt)
            box = parsed.get("box_2d")
            found = bool(box) and len(box) == 4
            rx = ry = 0
            if found:
                ymin, xmin, ymax, xmax = (float(v) for v in box)
                rx = int(round((xmin + xmax) / 2000.0 * span))
                ry = int(round((ymin + ymax) / 2000.0 * span))
        except (ValueError, TypeError, AttributeError):
            return cls._fail(f"Invalid JSON from VLM: {content[:80]}")

        res = {
            "found": found,
            "x": max(0, min(orig_w - 1, rx)),
            "y": max(0, min(orig_h - 1, ry)),
            "reason": "found" if found else "not visible",
        }
        cls._last[key] = (sig, res)
        return res


REGION_PAD_X = 170  # half-width of watched region around recorded click (client px)
REGION_PAD_Y = 110
TEMPLATE_HALF_W = 56  # half-size of the reference button crop
TEMPLATE_HALF_H = 36
ROI_SIDE = 448  # square side the region crop is normalized to before the VLM sees it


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
MATCH_THRESHOLD = 0.80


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
    crop, origin: tuple, template_b64: str, threshold: float = MATCH_THRESHOLD, verify_text: bool = True
) -> dict:
    """
    Locate a recorded game UI button inside a region crop.
    Rejects dimmed buttons behind screen overlays (contrast/brightness check) and
    supports both text buttons and borderless/full-icon buttons.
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

    if cscore >= 0.82 and cgscore >= 0.65 and abs(cloc[0] - cgloc[0]) <= 4 and abs(cloc[1] - cgloc[1]) <= 4:
        if _is_dimmed_patch(hay, cloc[0], cloc[1], cw, ch, core_mean, core_std):
            return {"found": False, "x": 0, "y": 0, "score": best_score, "reason": "dimmed/behind overlay"}
        return {
            "found": True,
            "x": int(origin[0] + cloc[0] + cw / 2),
            "y": int(origin[1] + cloc[1] + ch / 2),
            "score": float(min(cscore, cgscore)),
            "reason": f"core {cscore:.2f}/edge {cgscore:.2f}",
        }

    # 3. Full-icon (no text): color RGB + Sobel stroke match
    if not verify_text:
        _m, rgb_score, _ml, rgb_loc = cv2.minMaxLoc(
            cv2.matchTemplate(hay_rgb, core_rgb, cv2.TM_CCOEFF_NORMED)
        )
        best_score = max(best_score, float(rgb_score))
        if rgb_score >= 0.72 and cgscore >= 0.50 and abs(rgb_loc[0] - cgloc[0]) <= 6 and abs(rgb_loc[1] - cgloc[1]) <= 6:
            if _is_dimmed_patch(hay, rgb_loc[0], rgb_loc[1], cw, ch, core_mean, core_std):
                return {"found": False, "x": 0, "y": 0, "score": best_score, "reason": "dimmed/behind overlay"}
            return {
                "found": True,
                "x": int(origin[0] + rgb_loc[0] + cw / 2),
                "y": int(origin[1] + rgb_loc[1] + ch / 2),
                "score": float(rgb_score),
                "reason": f"icon {rgb_score:.2f}/edge {cgscore:.2f}",
            }

    # 4. Borderless text over changing game BG: Sobel stroke match (verified by Gemma)
    if verify_text and cgscore >= 0.56:
        if _is_dimmed_patch(hay, cgloc[0], cgloc[1], cw, ch, core_mean, core_std):
            return {"found": False, "x": 0, "y": 0, "score": float(cgscore), "reason": "dimmed/behind overlay"}
        return {
            "found": True,
            "x": int(origin[0] + cgloc[0] + cw / 2),
            "y": int(origin[1] + cgloc[1] + ch / 2),
            "score": float(cgscore),
            "reason": f"text/edge {cgscore:.2f}",
            "needs_verify": True,
        }

    return {"found": False, "x": 0, "y": 0, "score": best_score, "reason": f"no match ({best_score:.2f})"}


def classify_button_with_llm(template_b64: str, server_url: str, model: str) -> tuple[bool, bool, str]:
    """
    Ask Gemma whether a recorded click crop is a UI button/icon, whether it has
    readable text (vs icon-only), and a short label.
    """
    if _is_blank_crop(template_b64):
        return False, False, "blank"
    if httpx is None:
        return True, False, ""
    prompt = (
        "Is there a clickable UI button, icon, or clickable UI text (e.g. Skip, Next, Confirm) "
        "near the center of this image (NOT just empty background or game scenery)? "
        'Reply ONLY JSON: {"button":true/false,"has_text":true/false,"label":"<1-3 words>"}'
    )
    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": 36,
        "stream": False,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + template_b64}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }
    try:
        r = LlamaCppVisionLocator._get_client().post(server_url.strip(), json=payload, timeout=15)
        r.raise_for_status()
        content = (r.json()["choices"][0]["message"].get("content") or "").strip()
        parsed = json.loads(re.search(r"\{.*\}", content, re.DOTALL).group(0))
        is_btn = bool(parsed.get("button", True))
        has_text = bool(parsed.get("has_text", False))
        label = re.sub(r"[^\w \-\+\.]", "", str(parsed.get("label", ""))).strip()[:40]
        return is_btn, has_text, label
    except Exception:
        return True, False, ""


def verify_button_with_llm(crop_btn, hint: str, server_url: str, model: str) -> bool:
    """
    Fast text/active check on the matched button crop only (rejects 'CANCEL' when
    watching for 'SKIP', and rejects dimmed buttons behind dark overlays).
    """
    if not hint or hint.lower() in ("button", "blank") or httpx is None or not server_url:
        return True
    sig = LlamaCppVisionLocator._signature(crop_btn)
    key = ("verify", hint, server_url)
    prev = LlamaCppVisionLocator._last.get(key)
    if prev and LlamaCppVisionLocator._same(prev[0], sig):
        return bool(prev[1])

    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": 4,
        "stream": False,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + _jpeg_b64(crop_btn)}},
                    {
                        "type": "text",
                        "text": f'Is this button active (NOT dimmed behind an overlay) and does its text match "{hint}"? Reply YES or NO.',
                    },
                ],
            }
        ],
    }
    try:
        r = LlamaCppVisionLocator._get_client().post(server_url.strip(), json=payload, timeout=10)
        r.raise_for_status()
        ans = (r.json()["choices"][0]["message"].get("content") or "").strip().upper()
        ok = ans.startswith("YES")
    except Exception:
        ok = True
    LlamaCppVisionLocator._last[key] = (sig, ok)
    return ok


def locate_in_region(
    img,
    region: list,
    template_b64: str,
    hint: str,
    server_url: str,
    model: str,
    verify_text: bool = True,
) -> dict:
    """
    Region-only locate: crops the captured window to `region`, shows Gemma the small
    reference button + the small crop, and returns client-space click coords.
    Much fewer image tokens than a full-window query.
    """
    fail = LlamaCppVisionLocator._fail
    if httpx is None or Image is None or img is None:
        return fail("Capture or httpx/Pillow unavailable.")
    W, H = img.size
    l, t, r, b = (int(v) for v in region)
    l, t, r, b = max(0, l), max(0, t), min(W, r), min(H, b)
    if r - l < 8 or b - t < 8:
        return fail("Region outside window.")
    crop = img.crop((l, t, r, b))

    # Fast, exact path: template matching + LLM text verification when button has text.
    if cv2 is not None and np is not None:
        res = match_template(crop, (l, t), template_b64, verify_text=verify_text)
        if res.get("found") and res.get("needs_verify") and not hint:
            return {"found": False, "x": 0, "y": 0, "score": res.get("score", 0.0), "reason": "unverified edge match"}
        if res.get("found") and verify_text and hint:
            bx, by = res["x"], res["y"]
            btn_crop = img.crop((
                max(0, bx - TEMPLATE_HALF_W), max(0, by - TEMPLATE_HALF_H),
                min(W, bx + TEMPLATE_HALF_W), min(H, by + TEMPLATE_HALF_H),
            ))
            if not verify_button_with_llm(btn_crop, hint, server_url, model):
                return {"found": False, "x": 0, "y": 0, "score": res.get("score", 0.0), "reason": f"text != '{hint}'"}
        return res

    key = ("roi", template_b64[:64], tuple(region), server_url)
    sig = LlamaCppVisionLocator._signature(crop)
    prev = LlamaCppVisionLocator._last.get(key)
    if prev and LlamaCppVisionLocator._same(prev[0], sig):
        res = dict(prev[1])
        res["reason"] = "(cached) " + res.get("reason", "")
        return res

    cw, ch = crop.size
    scale = ROI_SIDE / float(max(cw, ch))
    send = crop.resize((max(1, int(cw * scale)), max(1, int(ch * scale))), Image.Resampling.BILINEAR)
    canvas = Image.new("RGB", (ROI_SIDE, ROI_SIDE), (128, 128, 128))
    canvas.paste(send, (0, 0))
    span = ROI_SIDE / scale  # square side in original crop pixels

    hint_txt = f' (label: "{hint}")' if hint else ""
    prompt = (
        f"Image 1 is a reference UI button{hint_txt}. Image 2 is a screen region. "
        "If that same button is clearly visible and clickable in Image 2, output JSON "
        '{"box_2d":[ymin,xmin,ymax,xmax]} normalized 0-1000 for Image 2. '
        'Otherwise output {"box_2d":null}.'
    )
    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": 40,
        "cache_prompt": True,
        "stream": False,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + template_b64}},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + _jpeg_b64(canvas)}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }
    try:
        resp = LlamaCppVisionLocator._get_client().post(server_url.strip(), json=payload)
        resp.raise_for_status()
        content = (resp.json()["choices"][0]["message"].get("content") or "").strip()
        parsed = json.loads(re.search(r"\{.*\}", content, re.DOTALL).group(0))
        box = parsed.get("box_2d")
    except Exception as exc:
        return fail(f"llama.cpp error: {exc}")

    if not box or len(box) != 4:
        res = {"found": False, "x": 0, "y": 0, "reason": "not visible"}
    else:
        ymin, xmin, ymax, xmax = (float(v) for v in box)
        cx = l + (xmin + xmax) / 2000.0 * span
        cy = t + (ymin + ymax) / 2000.0 * span
        res = {
            "found": True,
            "x": int(max(l, min(r - 1, round(cx)))),
            "y": int(max(t, min(b - 1, round(cy)))),
            "reason": "found in region",
        }
    LlamaCppVisionLocator._last[key] = (sig, res)
    return res


class RunStore:
    """Simple CRUD over JSON macro files in a folder next to this script."""

    AUTO_DIR = ROOT_DIR / "autosaves"
    SAVED_DIR = ROOT_DIR / "saved_macros"
    MAX_AUTOSAVES = 100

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
    llm_test_finished = pyqtSignal(dict)
    rules_learned = pyqtSignal(str)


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
        "LLM Click",
        "Smart Click",
    ]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Background Task Automator (Window-Bound + llama.cpp Locator)")
        self.resize(980, 720)
        self.setMinimumSize(860, 600)

        self.windows_map: dict[str, int] = {}
        self.actions: list[dict] = []
        self.clipboard_actions: list[dict] = []
        self._updating_table = False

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
        self.signals.llm_test_finished.connect(self._on_llm_test_finished)
        self.signals.rules_learned.connect(self._on_rules_learned)

        self._build_ui()

        self.hud = MiniHUD(
            on_toggle_play=self.toggle_playback,
            on_toggle_rec=self.toggle_recording,
            on_hide=self._hide_hud_from_button,
        )
        self.hud.show()

        self.refresh_windows()
        self._sync_hud("IDLE", "Ready")
        self.gemma = GemmaServer()
        threading.Thread(target=self._boot_gemma, daemon=True).start()

        if IS_WINDOWS:
            self._start_hotkey_listener()
        else:
            self._set_status(
                "Preview mode (non-Windows OS): Win32 background execution requires Windows 10/11."
            )

    def _boot_gemma(self):
        self.signals.status_changed.emit("Starting Gemma 4 vision server...")
        self.gemma.start()
        if self.gemma.ready.is_set():
            self.signals.status_changed.emit("Gemma 4 ready.")
        else:
            self.signals.status_changed.emit(f"Gemma 4 not ready: {self.gemma.error}")

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(10, 10, 10, 8)
        main_layout.setSpacing(8)

        # 1. Target Window
        win_group = QGroupBox("1. Target Window (Background Bound)")
        win_layout = QHBoxLayout(win_group)

        self.window_combo = QComboBox()
        self.window_combo.currentIndexChanged.connect(
            lambda _idx: self._sync_hud("IDLE", f"Actions: {len(self.actions)}")
        )
        win_layout.addWidget(self.window_combo, stretch=1)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh_windows)
        win_layout.addWidget(refresh_btn)

        self.resolve_child_cb = QCheckBox("Auto-resolve child controls")
        self.resolve_child_cb.setChecked(True)
        win_layout.addWidget(self.resolve_child_cb)

        main_layout.addWidget(win_group)

        # 2. Macro Controls
        rec_group = QGroupBox("2. TinyTask-Style Macro Controls")
        rec_layout = QHBoxLayout(rec_group)

        self.record_btn = QPushButton("Record (F9)")
        self.record_btn.clicked.connect(self.toggle_recording)
        rec_layout.addWidget(self.record_btn)

        self.play_btn = QPushButton("Play / Start (F8)")
        self.play_btn.clicked.connect(self.toggle_playback)
        rec_layout.addWidget(self.play_btn)

        rec_layout.addSpacing(10)
        rec_layout.addWidget(QLabel("Repeat (0 = loop):"))
        self.repeat_edit = QLineEdit("0")
        self.repeat_edit.setFixedWidth(55)
        rec_layout.addWidget(self.repeat_edit)

        rec_layout.addSpacing(8)
        rec_layout.addWidget(QLabel("Speed:"))
        self.speed_combo = QComboBox()
        self.speed_combo.addItems(["0.5x", "1.0x", "1.5x", "2.0x", "4.0x"])
        self.speed_combo.setCurrentText("1.0x")
        rec_layout.addWidget(self.speed_combo)

        rec_layout.addSpacing(8)
        self.smart_rec_cb = QCheckBox("Record clicks as Smart Click")
        self.smart_rec_cb.setToolTip(
            "Each recorded left click stores a small region + button crop. On playback the "
            "click only fires when Gemma sees that button in that region."
        )
        self.smart_rec_cb.setChecked(True)
        rec_layout.addWidget(self.smart_rec_cb)

        rec_layout.addSpacing(8)
        self.watch_cb = QCheckBox("Watch mode (rules run forever)")
        self.watch_cb.setToolTip(
            "Learned rules: whenever a recorded button appears in its region, click it and "
            "replay the steps that followed. Runs until you press F8."
        )
        self.watch_cb.setChecked(True)
        rec_layout.addWidget(self.watch_cb)

        rec_layout.addSpacing(8)
        self.show_hud_cb = QCheckBox("Show HUD")
        self.show_hud_cb.setChecked(True)
        self.show_hud_cb.stateChanged.connect(self._toggle_hud_visibility)
        rec_layout.addWidget(self.show_hud_cb)

        rec_layout.addStretch()

        runs_btn = QPushButton("Runs…")
        runs_btn.setToolTip("Browse auto-saved runs and official macros (load / save / rename / delete)")
        runs_btn.clicked.connect(self.open_runs_dialog)
        rec_layout.addWidget(runs_btn)

        load_btn = QPushButton("Load JSON")
        load_btn.clicked.connect(self.load_script)
        rec_layout.addWidget(load_btn)

        save_btn = QPushButton("Save JSON")
        save_btn.clicked.connect(self.save_script)
        rec_layout.addWidget(save_btn)

        main_layout.addWidget(rec_group)

        # 3. llama.cpp Vision Locator Settings
        llm_group = QGroupBox("3. llama.cpp Vision Locator (Smart Button Detection)")
        llm_layout = QHBoxLayout(llm_group)

        llm_layout.addWidget(QLabel("llama-server URL:"))
        self.llm_url_edit = QLineEdit("http://127.0.0.1:8080/v1/chat/completions")
        llm_layout.addWidget(self.llm_url_edit, stretch=1)

        llm_layout.addWidget(QLabel("Model:"))
        self.llm_model_edit = QLineEdit("gemma-4")
        self.llm_model_edit.setFixedWidth(120)
        llm_layout.addWidget(self.llm_model_edit)

        self.test_llm_btn = QPushButton("Test Locate")
        self.test_llm_btn.clicked.connect(self.test_llm_locate)
        llm_layout.addWidget(self.test_llm_btn)

        main_layout.addWidget(llm_group)

        # 4. Action Builder
        builder_group = QGroupBox("4. Add Action")
        builder_layout = QVBoxLayout(builder_group)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Type:"))
        self.action_type_combo = QComboBox()
        self.action_type_combo.addItems(self.ACTION_TYPES)
        row1.addWidget(self.action_type_combo)

        row1.addWidget(QLabel("X:"))
        self.x_edit = QLineEdit("100")
        self.x_edit.setFixedWidth(55)
        row1.addWidget(self.x_edit)

        row1.addWidget(QLabel("Y:"))
        self.y_edit = QLineEdit("100")
        self.y_edit.setFixedWidth(55)
        row1.addWidget(self.y_edit)

        self.capture_btn = QPushButton("Pick Point (F6)")
        self.capture_btn.clicked.connect(self.toggle_capture)
        row1.addWidget(self.capture_btn)

        row1.addWidget(QLabel("Key:"))
        self.key_edit = QLineEdit("SPACE")
        self.key_edit.setFixedWidth(75)
        row1.addWidget(self.key_edit)

        row1.addWidget(QLabel("Delay (ms):"))
        self.delay_edit = QLineEdit("500")
        self.delay_edit.setFixedWidth(65)
        row1.addWidget(self.delay_edit)

        row1.addStretch()
        builder_layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("LLM Target Button:"))
        self.llm_target_edit = QLineEdit("The green Confirm button")
        self.llm_target_edit.setPlaceholderText("Describe the button to find & click (used for LLM Click)")
        row2.addWidget(self.llm_target_edit, stretch=1)

        add_btn = QPushButton("Add Action")
        add_btn.clicked.connect(self.add_action)
        row2.addWidget(add_btn)
        builder_layout.addLayout(row2)

        main_layout.addWidget(builder_group)

        # 5. Action Sequence Table
        seq_group = QGroupBox("5. Action Sequence (Double-click cell to edit | Ctrl+C / Ctrl+V / Ctrl+D)")
        seq_layout = QHBoxLayout(seq_group)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["#", "Action Type", "Client (X, Y) / LLM Target", "Key", "Delay After (ms)"]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_table_context_menu)
        self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)
        self.table.itemChanged.connect(self._on_table_item_changed)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        seq_layout.addWidget(self.table, stretch=1)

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

        btn_col = QVBoxLayout()
        dup_btn = QPushButton("Duplicate (Ctrl+D)")
        dup_btn.clicked.connect(self.duplicate_selected)
        btn_col.addWidget(dup_btn)

        copy_btn = QPushButton("Copy (Ctrl+C)")
        copy_btn.clicked.connect(self.copy_selected)
        btn_col.addWidget(copy_btn)

        paste_btn = QPushButton("Paste (Ctrl+V)")
        paste_btn.clicked.connect(self.paste_actions)
        btn_col.addWidget(paste_btn)

        btn_col.addSpacing(8)

        up_btn = QPushButton("Move Up")
        up_btn.clicked.connect(lambda: self.move_selected(-1))
        btn_col.addWidget(up_btn)

        down_btn = QPushButton("Move Down")
        down_btn.clicked.connect(lambda: self.move_selected(1))
        btn_col.addWidget(down_btn)

        del_btn = QPushButton("Delete (Del)")
        del_btn.clicked.connect(self.delete_selected)
        btn_col.addWidget(del_btn)

        clear_btn = QPushButton("Clear All")
        clear_btn.clicked.connect(self.clear_actions)
        btn_col.addWidget(clear_btn)
        btn_col.addStretch()

        seq_layout.addLayout(btn_col)
        main_layout.addWidget(seq_group, stretch=1)

        # 6. Status Bar
        self.statusBar().showMessage(
            "Ready. Use 'LLM Click' with llama-server to detect & click buttons only when visible."
        )

    def _set_status(self, text: str):
        self.statusBar().showMessage(text)

    def _toggle_hud_visibility(self):
        if self.show_hud_cb.isChecked():
            self.hud.show()
        else:
            self.hud.hide()

    def _hide_hud_from_button(self):
        self.show_hud_cb.setChecked(False)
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
            for row, act in enumerate(self.actions):
                if act["type"] == "Key Press":
                    target_str = "-"
                elif act["type"] == "LLM Click":
                    target_str = f"LLM: {act.get('target_prompt', '')}"
                elif act["type"] == "Smart Click":
                    rg = act.get("region") or [0, 0, 0, 0]
                    target_str = (
                        f"Smart '{act.get('target_prompt', '') or 'button'}' @ ({act['x']}, {act['y']}) "
                        f"region {rg[2] - rg[0]}x{rg[3] - rg[1]}"
                    )
                else:
                    target_str = f"({act['x']}, {act['y']})"

                key_str = act.get("key", "-") if act["type"] == "Key Press" else "-"

                idx_item = QTableWidgetItem(str(row + 1))
                idx_item.setFlags(idx_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                idx_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                type_item = QTableWidgetItem(act["type"])
                type_item.setFlags(type_item.flags() & ~Qt.ItemFlag.ItemIsEditable)

                target_item = QTableWidgetItem(target_str)
                target_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                key_item = QTableWidgetItem(key_str)
                key_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                delay_item = QTableWidgetItem(str(act["delay_ms"]))
                delay_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

                self.table.setItem(row, 0, idx_item)
                self.table.setItem(row, 1, type_item)
                self.table.setItem(row, 2, target_item)
                self.table.setItem(row, 3, key_item)
                self.table.setItem(row, 4, delay_item)

            if select_rows:
                self.table.clearSelection()
                for r in select_rows:
                    if 0 <= r < len(self.actions):
                        self.table.selectRow(r)
        finally:
            self._updating_table = False

    def _selected_rows(self) -> list[int]:
        return sorted({idx.row() for idx in self.table.selectionModel().selectedRows()})

    # --- Test llama.cpp Locator ---
    def test_llm_locate(self):
        if not IS_WINDOWS:
            QMessageBox.information(self, "Windows Only", "Window capture requires Windows.")
            return
        hwnd = self.get_selected_hwnd()
        if not hwnd or not Win32Backend.is_valid_window(hwnd):
            QMessageBox.warning(self, "No Window", "Please select a valid target window first.")
            return
        target_prompt = self.llm_target_edit.text().strip()
        if not target_prompt:
            QMessageBox.warning(self, "No Target", "Enter an LLM Target Button description first.")
            return

        self.test_llm_btn.setEnabled(False)
        self._set_status("Capturing target window and querying llama.cpp...")
        server_url = self.llm_url_edit.text().strip()
        model = self.llm_model_edit.text().strip()

        def worker():
            img = Win32Backend.capture_window_image(hwnd)
            res = LlamaCppVisionLocator.locate_element(img, target_prompt, server_url, model)
            self.signals.llm_test_finished.emit(res)

        threading.Thread(target=worker, daemon=True).start()

    def _on_llm_test_finished(self, res: dict):
        self.test_llm_btn.setEnabled(True)
        if res.get("found"):
            x, y = res["x"], res["y"]
            self.x_edit.setText(str(x))
            self.y_edit.setText(str(y))
            msg = f"LLM found target at ({x}, {y}) — {res.get('reason', '')}"
            self._set_status(msg)
            QMessageBox.information(self, "LLM Locator Match", msg)
        else:
            msg = f"Not found: {res.get('reason', 'Unknown')}"
            self._set_status(msg)
            QMessageBox.warning(self, "LLM Locator", msg)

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
                self.actions[row]["type"] = choice
                if choice == "Key Press" and not self.actions[row].get("key"):
                    self.actions[row]["key"] = "SPACE"
                if choice == "LLM Click" and not self.actions[row].get("target_prompt"):
                    self.actions[row]["target_prompt"] = self.llm_target_edit.text().strip()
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
            if act["type"] == "LLM Click":
                cleaned = re.sub(r"^LLM:\s*", "", text, flags=re.IGNORECASE).strip()
                if cleaned:
                    act["target_prompt"] = cleaned
                    self._set_status(f"Updated row #{row + 1} LLM target to '{cleaned}'.")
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
            if text and text != "-":
                act["key"] = text.upper()
                self._set_status(f"Updated row #{row + 1} key to {act['key']}.")
            self._refresh_table([row])

        elif col == 4:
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

        smart_act = menu.addAction("Convert to Smart Click (region + button crop)")
        smart_act.setEnabled(has_sel)
        smart_act.triggered.connect(self.convert_to_smart)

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
                    act.setdefault("target_prompt", "")
                    act.update(fields)
                    n += 1
        self._refresh_table(rows)
        self._set_status(f"Converted {n} row(s) to Smart Click (button must be visible now).")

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
            x = int(self.x_edit.text())
            y = int(self.y_edit.text())
            delay_ms = max(0, int(self.delay_edit.text()))
        except ValueError:
            QMessageBox.critical(self, "Invalid Input", "X, Y, and Delay must be integers.")
            return

        target_prompt = self.llm_target_edit.text().strip()
        if atype == "LLM Click" and not target_prompt:
            QMessageBox.warning(self, "Missing Target", "Enter an LLM Target Button description.")
            return

        action = {
            "type": atype,
            "x": x,
            "y": y,
            "key": self.key_edit.text().strip().upper(),
            "target_prompt": target_prompt if atype == "LLM Click" else "",
            "delay_ms": delay_ms,
        }
        if atype == "Smart Click":
            hwnd = self.get_selected_hwnd()
            fields = make_smart_fields(Win32Backend.capture_window_image(hwnd), x, y) if hwnd else {}
            if not fields:
                QMessageBox.warning(self, "Capture failed", "Select a valid window to capture the button.")
                return
            action.update(fields)
            action["target_prompt"] = target_prompt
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
            "version": "1.2",
            "window_title": self.window_combo.currentText(),
            "llm_url": self.llm_url_edit.text().strip(),
            "llm_model": self.llm_model_edit.text().strip(),
            "actions": self.actions,
        }

    def _apply_payload(self, payload: dict, source: str = ""):
        self.actions = payload.get("actions", [])
        if payload.get("llm_url"):
            self.llm_url_edit.setText(payload["llm_url"])
        if payload.get("llm_model"):
            self.llm_model_edit.setText(payload["llm_model"])
        self._last_autosave_sig = json.dumps(self.actions, sort_keys=True)
        self._refresh_table()
        self._set_status(f"Loaded {len(self.actions)} actions {source}")
        self._sync_hud("IDLE", f"Loaded {len(self.actions)} actions")

    def autosave(self, reason: str = ""):
        """Auto-save current actions to autosaves/ (skips empty / unchanged)."""
        if not self.actions:
            return
        sig = json.dumps(self.actions, sort_keys=True)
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
            self.capture_btn.setText("Pick Point (F6)")
            self._set_status("Point capture stopped.")
            self._sync_hud("IDLE", f"Actions: {len(self.actions)}")
        else:
            self.is_capturing = True
            self.capture_btn.setText("Capturing... (F6/Click)")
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
        self.capture_btn.setText("Pick Point (F6)")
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
            self._set_status(f"Recording stopped. {len(self.actions)} actions in sequence.")
            self._sync_hud("IDLE", f"Recorded {len(self.actions)} actions")
            if any(a["type"] == "Smart Click" for a in self.actions):
                threading.Thread(target=self._learn_rules_worker, daemon=True).start()
            else:
                self.autosave("after recording")
        else:
            self.record_stop_event.clear()
            self.is_recording = True
            self.record_btn.setText("Stop Rec (F9)")
            self._set_status("Recording clicks & keys inside target window... Press F9 to stop.")
            self._sync_hud("RECORDING", f"Recorded: {len(self.actions)} actions")
            threading.Thread(target=self._record_loop, args=(hwnd,), daemon=True).start()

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
            self.actions[-1]["delay_ms"] = max(20, action["delay_ms"])
        action["delay_ms"] = 100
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
            self.play_btn.setText("Play / Start (F8)")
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

        try:
            repeat_count = max(0, int(self.repeat_edit.text()))
        except ValueError:
            QMessageBox.critical(self, "Invalid Repeat", "Repeat count must be a non-negative integer.")
            return

        speed = float(self.speed_combo.currentText().rstrip("x"))
        resolve_child = self.resolve_child_cb.isChecked()
        llm_url = self.llm_url_edit.text().strip()
        llm_model = self.llm_model_edit.text().strip()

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
                args=(hwnd, list(self.actions), speed, resolve_child, llm_url, llm_model, run_id, run_stop),
                daemon=True,
            ).start()
            return
        threading.Thread(
            target=self._playback_loop,
            args=(hwnd, list(self.actions), repeat_count, speed, resolve_child, llm_url, llm_model, run_id, run_stop),
            daemon=True,
        ).start()

    def _playback_loop(
        self,
        hwnd: int,
        actions: list[dict],
        repeat_count: int,
        speed: float,
        resolve_child: bool,
        llm_url: str,
        llm_model: str,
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
                if atype == "Left Click":
                    Win32Backend.send_click(hwnd, act["x"], act["y"], "left", False, resolve_child)
                elif atype == "Right Click":
                    Win32Backend.send_click(hwnd, act["x"], act["y"], "right", False, resolve_child)
                elif atype == "Double Click":
                    Win32Backend.send_click(hwnd, act["x"], act["y"], "left", True, resolve_child)
                elif atype == "Middle Click":
                    Win32Backend.send_click(hwnd, act["x"], act["y"], "middle", False, resolve_child)
                elif atype == "Key Press":
                    Win32Backend.send_key(hwnd, act["key"])
                elif atype == "Smart Click":
                    if not act.get("template") or not act.get("region"):
                        self.signals.status_changed.emit("Smart Click missing region/template.")
                    else:
                        img = Win32Backend.capture_window_image(hwnd)
                        res = locate_in_region(
                            img, act["region"], act["template"],
                            act.get("target_prompt", "").strip(), llm_url, llm_model,
                            verify_text=bool(act.get("verify_text", True)),
                        )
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
                elif atype == "LLM Click":
                    target_prompt = act.get("target_prompt", "").strip()
                    img = Win32Backend.capture_window_image(hwnd)
                    res = LlamaCppVisionLocator.locate_element(
                        img, target_prompt, server_url=llm_url, model=llm_model
                    )
                    if res.get("found"):
                        Win32Backend.send_click(
                            hwnd, res["x"], res["y"], "left", False, resolve_child
                        )
                        self.signals.status_changed.emit(
                            f"LLM clicked '{target_prompt}' at ({res['x']}, {res['y']})"
                        )
                    else:
                        self.signals.status_changed.emit(
                            f"LLM skipped '{target_prompt}' ({res.get('reason', 'not visible')})"
                        )

                delay_sec = max(0.005, (act.get("delay_ms", 100) / 1000.0) / speed)
                self._interruptible_sleep(delay_sec, run_stop)

        if run_id == self._play_run_id:
            self.is_playing = False
        self.signals.playback_finished.emit(run_id)

    # --- Rule learning + indefinite watch mode ---
    @staticmethod
    def build_rules(actions: list[dict]) -> list[dict]:
        """
        Learn rules from a recording: each Smart Click is a trigger (button appears in its
        region); the actions recorded after it (until the next trigger) are its follow-ups.
        Cooldown ~ the time the user needed for that sequence, so it never spams.
        """
        rules: list[dict] = []
        for act in actions:
            if act["type"] == "Smart Click" and act.get("template") and act.get("region"):
                rules.append({"trigger": act, "then": [], "cooldown": 0.0})
            elif rules:
                rules[-1]["then"].append(act)
        for rule in rules:
            span_ms = rule["trigger"].get("delay_ms", 100) + sum(a.get("delay_ms", 100) for a in rule["then"])
            rule["cooldown"] = max(1.0, span_ms / 1000.0)
        return rules

    def _learn_rules_worker(self):
        """
        Let Gemma classify each recorded click: real buttons stay Smart Click triggers,
        while blank/scenery clicks become sequential Left Clicks after the previous button.
        """
        url, model = self.llm_url_edit.text().strip(), self.llm_model_edit.text().strip()
        gemma_ok = self.gemma.ready.is_set() or self.gemma.ready.wait(timeout=5)
        for act in self.actions:
            if act["type"] == "Smart Click" and act.get("template") and not act.get("target_prompt"):
                if gemma_ok:
                    is_btn, has_text, label = classify_button_with_llm(act["template"], url, model)
                else:
                    is_btn, has_text, label = not _is_blank_crop(act["template"]), False, ""
                if not is_btn:
                    act["type"] = "Left Click"
                    act.pop("template", None)
                    act.pop("region", None)
                    act.pop("verify_text", None)
                    act["target_prompt"] = ""
                else:
                    act["verify_text"] = has_text
                    if label:
                        act["target_prompt"] = label
        lines = []
        for i, rule in enumerate(self.build_rules(self.actions), 1):
            trig = rule["trigger"]
            follow = ", ".join(
                f"{a['type']}{' ' + a['key'] if a.get('key') else ''}" for a in rule["then"]
            )
            lines.append(
                f"Rule {i}: when '{trig.get('target_prompt') or 'button'}' appears "
                f"-> click" + (f", then {follow}" if follow else "") + f" (cooldown {rule['cooldown']:.1f}s)"
            )
        self.signals.rules_learned.emit("\n".join(lines))

    def _on_rules_learned(self, text: str):
        self._refresh_table()
        self.autosave("after recording")
        if text:
            self._set_status(f"Learned {text.count('Rule ')} rule(s). Press Play / Start (F8) to run.")
            self.statusBar().setToolTip(text)

    def _watch_loop(
        self,
        hwnd: int,
        actions: list[dict],
        speed: float,
        resolve_child: bool,
        llm_url: str,
        llm_model: str,
        run_id: int,
        run_stop: threading.Event,
    ):
        rules = self.build_rules(actions)
        last_fire = [0.0] * len(rules)
        fired = 0
        last_diag = 0.0
        self.signals.hud_changed.emit("RUNNING", f"Watching {len(rules)} rule(s)")
        self.signals.status_changed.emit(f"Watch mode: {len(rules)} rule(s) active — press F8 to stop.")
        while not run_stop.is_set():
            if not Win32Backend.is_valid_window(hwnd):
                self.signals.status_changed.emit("Target window closed. Watch stopped.")
                break
            img = Win32Backend.capture_window_image(hwnd)  # one capture shared by all rules
            now = time.monotonic()
            best_score = 0.0
            if img is not None:
                for i, rule in enumerate(rules):
                    if run_stop.is_set():
                        break
                    if now - last_fire[i] < rule["cooldown"]:
                        continue
                    trig = rule["trigger"]
                    res = locate_in_region(
                        img, trig["region"], trig["template"], trig.get("target_prompt", ""),
                        llm_url, llm_model, verify_text=bool(trig.get("verify_text", True)),
                    )
                    best_score = max(best_score, float(res.get("score", 0.0)))
                    if not res.get("found") or run_stop.is_set():
                        continue
                    Win32Backend.send_click(hwnd, res["x"], res["y"], "left", False, resolve_child)
                    last_fire[i] = time.monotonic()
                    fired += 1
                    self.signals.hud_changed.emit("RUNNING", f"Rule {i + 1} fired | total {fired}")
                    self.signals.status_changed.emit(
                        f"Rule {i + 1} clicked ({res['x']}, {res['y']}) [{res.get('reason', '')}]"
                    )
                    self._interruptible_sleep(max(0.005, trig.get("delay_ms", 100) / 1000.0 / speed), run_stop)
                    for act in rule["then"]:
                        if run_stop.is_set():
                            break
                        self._run_simple_action(hwnd, act, resolve_child)
                        self._interruptible_sleep(max(0.005, act.get("delay_ms", 100) / 1000.0 / speed), run_stop)
                if now - last_diag >= 1.5 and not run_stop.is_set():
                    last_diag = now
                    self.signals.status_changed.emit(
                        f"Watch mode ({len(rules)} rule(s), fired {fired}) — best match: {best_score:.2f} (F8 to stop)"
                    )
            elif now - last_diag >= 1.5 and not run_stop.is_set():
                last_diag = now
                self.signals.status_changed.emit("Watch mode: window capture failed (minimized?).")
            self._interruptible_sleep(0.25, run_stop)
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
        self.play_btn.setText("Play / Start (F8)")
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
        self.gemma.stop()
        event.accept()


def main():
    app = QApplication(sys.argv)
    window = BackgroundTaskAutomatorWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()