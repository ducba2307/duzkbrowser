"""Windows Window Synchronizer for DuzkBrowser.

Inspired by GPM Login's Synchronizer: enumerates DuzkBrowser top-level windows,
tiles them across the desktop work area, and broadcasts mouse clicks, mouse wheel
scrolls, and keyboard input from a Master window to Slave windows via Win32 APIs.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import ctypes
from ctypes import wintypes
import logging
import math
import os
import random
import threading
import time
from typing import Any, Callable, Iterable, Sequence

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Win32 Constants
# ---------------------------------------------------------------------------
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_MBUTTON = 0x0010

VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
VK_MBUTTON = 0x04
VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_F9 = 0x78

WH_MOUSE_LL = 14
PM_REMOVE = 0x0001

SW_RESTORE = 9
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SPI_GETWORKAREA = 0x0030
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# Bind Win32 libraries lazily/safely so module imports cleanly even in mocked envs.
user32: Any = getattr(getattr(ctypes, "windll", None), "user32", None)
kernel32: Any = getattr(getattr(ctypes, "windll", None), "kernel32", None)


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


@dataclass
class WindowInfo:
    """Metadata for a discovered DuzkBrowser top-level window."""

    hwnd: int
    pid: int
    title: str
    rect: tuple[int, int, int, int]  # (left, top, right, bottom)

    @property
    def width(self) -> int:
        return max(0, self.rect[2] - self.rect[0])

    @property
    def height(self) -> int:
        return max(0, self.rect[3] - self.rect[1])


# ---------------------------------------------------------------------------
# Coordinate & Bit-Packing Helpers
# ---------------------------------------------------------------------------
def make_lparam(x: int, y: int) -> int:
    """Pack signed 16-bit (x, y) coordinates into a Win32 LPARAM."""
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def make_wheel_wparam(delta: int, key_state: int = 0) -> int:
    """Pack wheel delta (high word) and key state (low word) into WPARAM."""
    return ((int(delta) & 0xFFFF) << 16) | (int(key_state) & 0xFFFF)


def make_key_lparam(scan_code: int = 0, is_up: bool = False) -> int:
    """Build a minimal Win32 LPARAM for WM_KEYDOWN / WM_KEYUP / WM_CHAR."""
    lparam = 1 | ((int(scan_code) & 0xFF) << 16)
    if is_up:
        lparam |= (1 << 30) | (1 << 31)
    return lparam


def normalize_point(x: int, y: int, width: int, height: int) -> tuple[float, float]:
    """Normalize client (x, y) into [0.0, 1.0] relative coordinates."""
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid client dimensions: width={width}, height={height}")
    nx = max(0.0, min(1.0, float(x) / float(width)))
    ny = max(0.0, min(1.0, float(y) / float(height)))
    return nx, ny


def denormalize_point(nx: float, ny: float, width: int, height: int) -> tuple[int, int]:
    """Map normalized [0.0, 1.0] coordinates back into client pixel (x, y)."""
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid target dimensions: width={width}, height={height}")
    nx_clamped = max(0.0, min(1.0, float(nx)))
    ny_clamped = max(0.0, min(1.0, float(ny)))
    px = min(width - 1, max(0, int(round(nx_clamped * width))))
    py = min(height - 1, max(0, int(round(ny_clamped * height))))
    return px, py


# ---------------------------------------------------------------------------
# Win32 Query Helpers
# ---------------------------------------------------------------------------
def _get_process_image_path(pid: int) -> str:
    """Return full executable path for *pid*, or empty string on failure."""
    if not kernel32 or pid <= 0:
        return ""
    handle = None
    try:
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ""
        buf_len = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
            return buf.value
        return ""
    except Exception:
        return ""
    finally:
        if handle:
            try:
                kernel32.CloseHandle(handle)
            except Exception:
                pass


_DEFAULT_CACHE_MARKERS: tuple[str, ...] = (
    "DuzkBrowser/engines",
    "DuzkBrowserData/cache",
    "CloakBrowserData/cache",
)


# ---------------------------------------------------------------------------
# Zero-Dependency CDP WebSocket Client & Dispatcher
# ---------------------------------------------------------------------------
import base64
import hashlib
import json
import os
import socket
import struct
import urllib.parse
import urllib.request

_CDP_KEY_MAP: dict[int, tuple[str, str, str]] = {
    0x08: ("Backspace", "Backspace", ""),
    0x09: ("Tab", "Tab", ""),
    0x0D: ("Enter", "Enter", "\r"),
    0x1B: ("Escape", "Escape", ""),
    0x20: (" ", "Space", ""),
    0x21: ("PageUp", "PageUp", ""),
    0x22: ("PageDown", "PageDown", ""),
    0x23: ("End", "End", ""),
    0x24: ("Home", "Home", ""),
    0x25: ("ArrowLeft", "ArrowLeft", ""),
    0x26: ("ArrowUp", "ArrowUp", ""),
    0x27: ("ArrowRight", "ArrowRight", ""),
    0x28: ("ArrowDown", "ArrowDown", ""),
    0x2D: ("Insert", "Insert", ""),
    0x2E: ("Delete", "Delete", ""),
}

_MODIFIER_VKS: frozenset[int] = frozenset({0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5})


def _vk_to_cdp_descriptor(vk: int) -> tuple[str, str, str, bool]:
    """Map Windows VK code to ``(key, code, text, is_special_or_nav)``."""
    if vk in _CDP_KEY_MAP:
        key, code, text = _CDP_KEY_MAP[vk]
        return key, code, text, (vk != 0x20)
    if 0x30 <= vk <= 0x39:
        ch = chr(vk)
        return ch, f"Digit{ch}", "", False
    if 0x41 <= vk <= 0x5A:
        ch = chr(vk).lower()
        return ch, f"Key{chr(vk)}", "", False
    if 0x70 <= vk <= 0x7B:
        fn = f"F{vk - 0x6F}"
        return fn, fn, "", True
    return "Unidentified", "", "", False


class _CdpWsConn:
    """Minimal RFC 6455 loopback WebSocket client for Chrome DevTools Protocol."""

    def __init__(self, ws_url: str, timeout: float = 1.5) -> None:
        parsed = urllib.parse.urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = int(parsed.port or 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        self.ws_url = ws_url
        self._timeout = timeout
        self._next_id = 1
        self._sock = socket.create_connection((host, port), timeout=timeout)
        self._sock.settimeout(timeout)
        try:
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            req = (
                f"GET {path} HTTP/1.1\r\n"
                f"Host: {host}:{port}\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n"
                "\r\n"
            )
            self._sock.sendall(req.encode("ascii"))
            buf = bytearray()
            while b"\r\n\r\n" not in buf:
                chunk = self._sock.recv(4096)
                if not chunk:
                    raise ConnectionError("WebSocket handshake closed cleanly")
                buf.extend(chunk)
                if len(buf) > 32_768:
                    raise ConnectionError("Oversized WebSocket handshake response")
            header_end = buf.index(b"\r\n\r\n")
            status_line = bytes(buf[:header_end]).split(b"\r\n", 1)[0]
            if b" 101 " not in status_line:
                raise ConnectionError(f"WebSocket upgrade failed: {status_line!r}")
            self._extra = bytes(buf[header_end + 4 :])
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        try:
            self._sock.close()
        except Exception:
            pass

    def _recv_exact(self, n: int) -> bytes:
        chunks = []
        remaining = n
        if self._extra:
            take = min(remaining, len(self._extra))
            chunks.append(self._extra[:take])
            self._extra = self._extra[take:]
            remaining -= take
        while remaining > 0:
            chunk = self._sock.recv(remaining)
            if not chunk:
                raise ConnectionError("WebSocket connection closed")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> str:
        fragments: list[bytes] = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask_key = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(length) if length else b""
            if masked:
                payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                raise ConnectionError("WebSocket closed by Chromium")
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            fragments.append(payload)
            if fin:
                return b"".join(fragments).decode("utf-8", errors="replace")

    def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 1.5) -> dict[str, Any]:
        msg_id = self._next_id
        self._next_id += 1
        self._sock.settimeout(timeout)
        body = json.dumps({"id": msg_id, "method": method, "params": params or {}}, ensure_ascii=False).encode("utf-8")
        self._send_frame(0x1, body)
        deadline = time.monotonic() + max(0.2, timeout)
        while time.monotonic() < deadline:
            raw = self._recv_message()
            data = json.loads(raw)
            if data.get("id") != msg_id:
                continue
            if "error" in data and data["error"]:
                err = data["error"]
                raise RuntimeError(str(err.get("message") or err))
            res = data.get("result")
            return res if isinstance(res, dict) else {}
        raise TimeoutError(f"CDP command {method} timed out")


class _CdpSessionPool:
    """Thread-safe pool managing persistent loopback CDP connections per debug_port."""

    def __init__(self) -> None:
        self._pool_lock = threading.Lock()
        self._port_locks: dict[int, threading.Lock] = {}
        self._conns: dict[int, _CdpWsConn] = {}
        self._vp_cache: dict[int, tuple[float, dict[str, float]]] = {}
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _lock_for(self, port: int) -> threading.Lock:
        with self._pool_lock:
            lock = self._port_locks.get(port)
            if lock is None:
                lock = threading.Lock()
                self._port_locks[port] = lock
            return lock

    def invalidate(self, port: int) -> None:
        with self._pool_lock:
            conn = self._conns.pop(port, None)
            self._vp_cache.pop(port, None)
        if conn is not None:
            conn.close()

    def close_all(self) -> None:
        with self._pool_lock:
            conns = list(self._conns.values())
            self._conns.clear()
            self._vp_cache.clear()
        for conn in conns:
            conn.close()

    def _resolve_active_page_ws(self, port: int) -> str | None:
        url = f"http://127.0.0.1:{int(port)}/json/list"
        try:
            with self._opener.open(url, timeout=0.6) as resp:
                targets = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None
        if not isinstance(targets, list):
            return None
        candidates: list[dict[str, Any]] = []
        for item in targets:
            if not isinstance(item, dict) or item.get("type") != "page":
                continue
            target_url = str(item.get("url") or "").lower()
            ws = str(item.get("webSocketDebuggerUrl") or "").strip()
            if not ws or target_url.startswith(("devtools://", "chrome-extension://", "chrome-search://")):
                continue
            candidates.append(item)
        if not candidates:
            return None
        chosen = candidates[0]
        ws = str(chosen["webSocketDebuggerUrl"])
        parsed = urllib.parse.urlparse(ws)
        return f"ws://127.0.0.1:{int(port)}{parsed.path or ''}"

    def call(self, port: int, method: str, params: dict[str, Any] | None = None, timeout: float = 1.5) -> dict[str, Any] | None:
        port_int = int(port)
        lock = self._lock_for(port_int)
        with lock:
            for attempt in range(2):
                conn = self._conns.get(port_int)
                if conn is None:
                    ws_url = self._resolve_active_page_ws(port_int)
                    if not ws_url:
                        return None
                    try:
                        conn = _CdpWsConn(ws_url, timeout=timeout)
                        self._conns[port_int] = conn
                    except Exception:
                        conn = None
                        if attempt == 0:
                            continue
                        return None
                try:
                    return conn.call(method, params, timeout=timeout)
                except Exception:
                    stale = self._conns.pop(port_int, None)
                    self._vp_cache.pop(port_int, None)
                    if stale is not None:
                        stale.close()
                    if attempt == 1:
                        return None
        return None

    def get_viewport_metrics(self, port: int, ttl_s: float = 0.45) -> dict[str, float] | None:
        now = time.monotonic()
        cached = self._vp_cache.get(int(port))
        if cached and (now - cached[0]) < ttl_s:
            return cached[1]
        res = self.call(
            port,
            "Runtime.evaluate",
            {
                "expression": "({iw:window.innerWidth||0,ih:window.innerHeight||0,ow:window.outerWidth||0,oh:window.outerHeight||0,dpr:window.devicePixelRatio||1})",
                "returnByValue": True,
            },
            timeout=1.0,
        )
        if not res:
            return None
        val = (res.get("result") or {}).get("value")
        if not isinstance(val, dict):
            return None
        metrics = {
            "iw": float(val.get("iw") or 0.0),
            "ih": float(val.get("ih") or 0.0),
            "ow": float(val.get("ow") or 0.0),
            "oh": float(val.get("oh") or 0.0),
            "dpr": float(val.get("dpr") or 1.0),
        }
        if metrics["iw"] <= 0 or metrics["ih"] <= 0:
            return None
        self._vp_cache[int(port)] = (now, metrics)
        return metrics

    def master_client_to_norm(
        self,
        port: int | None,
        client_x: int,
        client_y: int,
        master_cw: int,
        master_ch: int,
    ) -> tuple[float, float] | None:
        """Convert Master Win32 client coords to normalized web-viewport ``(nx, ny)``."""
        if master_cw <= 0 or master_ch <= 0:
            return None
        if port:
            metrics = self.get_viewport_metrics(port)
            if metrics and metrics["iw"] > 0 and metrics["ih"] > 0:
                scale = float(master_cw) / float(metrics["iw"])
                vp_h = float(metrics["ih"]) * scale
                top_ui = max(0.0, float(master_ch) - vp_h)
                if top_ui <= float(master_ch) * 0.55 and vp_h > 40.0:
                    if top_ui >= 45.0 and float(client_y) < (top_ui - 6.0):
                        # Click is inside Master Chrome tabs / address bar / bookmarks, outside web viewport.
                        return None
                    nx = max(0.0, min(1.0, float(client_x) / float(master_cw)))
                    ny = max(0.0, min(1.0, (float(client_y) - top_ui) / vp_h))
                    return nx, ny
        return normalize_point(client_x, client_y, master_cw, master_ch)

    def send_mouse(
        self,
        port: int,
        nx: float,
        ny: float,
        msg: int,
        coord_offset_px: int = 0,
    ) -> bool:
        metrics = self.get_viewport_metrics(port)
        vw = metrics["iw"] if metrics else 1280.0
        vh = metrics["ih"] if metrics else 720.0
        px = max(0.0, min(vw - 1.0, float(nx) * vw))
        py = max(0.0, min(vh - 1.0, float(ny) * vh))
        if coord_offset_px > 0:
            px = max(0.0, min(vw - 1.0, px + random.randint(-coord_offset_px, coord_offset_px)))
            py = max(0.0, min(vh - 1.0, py + random.randint(-coord_offset_px, coord_offset_px)))

        if msg in (WM_LBUTTONDOWN, WM_LBUTTONUP):
            btn, buttons = "left", (1 if msg == WM_LBUTTONDOWN else 0)
            ev_type = "mousePressed" if msg == WM_LBUTTONDOWN else "mouseReleased"
            click_count = 1
        elif msg in (WM_RBUTTONDOWN, WM_RBUTTONUP):
            btn, buttons = "right", (2 if msg == WM_RBUTTONDOWN else 0)
            ev_type = "mousePressed" if msg == WM_RBUTTONDOWN else "mouseReleased"
            click_count = 1
        elif msg in (WM_MBUTTONDOWN, WM_MBUTTONUP):
            btn, buttons = "middle", (4 if msg == WM_MBUTTONDOWN else 0)
            ev_type = "mousePressed" if msg == WM_MBUTTONDOWN else "mouseReleased"
            click_count = 1
        else:
            btn, buttons, ev_type, click_count = "none", 0, "mouseMoved", 0

        if ev_type == "mousePressed":
            self.call(
                port,
                "Input.dispatchMouseEvent",
                {"type": "mouseMoved", "x": round(px, 2), "y": round(py, 2), "button": "none"},
                timeout=1.0,
            )
        res = self.call(
            port,
            "Input.dispatchMouseEvent",
            {
                "type": ev_type,
                "x": round(px, 2),
                "y": round(py, 2),
                "button": btn,
                "buttons": buttons,
                "clickCount": click_count,
            },
            timeout=1.0,
        )
        return res is not None

    def send_wheel(self, port: int, nx: float, ny: float, delta: int) -> bool:
        metrics = self.get_viewport_metrics(port)
        vw = metrics["iw"] if metrics else 1280.0
        vh = metrics["ih"] if metrics else 720.0
        px = max(0.0, min(vw - 1.0, float(nx) * vw))
        py = max(0.0, min(vh - 1.0, float(ny) * vh))
        res = self.call(
            port,
            "Input.dispatchMouseEvent",
            {
                "type": "mouseWheel",
                "x": round(px, 2),
                "y": round(py, 2),
                "deltaX": 0,
                "deltaY": float(-int(delta)),
            },
            timeout=1.0,
        )
        return res is not None

    def send_key(self, port: int, vk: int, is_down: bool, modifiers: int = 0) -> bool:
        if vk in _MODIFIER_VKS:
            return True
        key_name, code, text, is_special = _vk_to_cdp_descriptor(vk)
        has_cmd_mod = bool(modifiers & 3)  # Alt=1 or Ctrl=2
        if is_down:
            ev_type = "keyDown" if (is_special or has_cmd_mod) else "rawKeyDown"
        else:
            ev_type = "keyUp"
        params: dict[str, Any] = {
            "type": ev_type,
            "modifiers": int(modifiers),
            "windowsVirtualKeyCode": int(vk),
            "nativeVirtualKeyCode": int(vk),
            "key": key_name,
        }
        if code:
            params["code"] = code
        if is_down and is_special and text and not has_cmd_mod:
            params["text"] = text
            params["unmodifiedText"] = text
        return self.call(port, "Input.dispatchKeyEvent", params, timeout=1.0) is not None

    def send_char(self, port: int, ch: str) -> bool:
        if not ch or ord(ch[0]) < 32 or ch[0] == "\x7f":
            return True
        return self.call(port, "Input.insertText", {"text": ch[0]}, timeout=1.0) is not None

    def send_text(self, port: int, text: str) -> bool:
        if not text:
            return False
        lines = text.splitlines()
        if "\n" not in text:
            return self.call(port, "Input.insertText", {"text": text}, timeout=1.5) is not None
        ok = False
        for i, line in enumerate(lines):
            if line:
                if self.call(port, "Input.insertText", {"text": line}, timeout=1.5) is not None:
                    ok = True
            if i < len(lines) - 1:
                self.send_key(port, VK_RETURN, True, 0)
                self.send_key(port, VK_RETURN, False, 0)
                ok = True
        return ok

    def navigate(self, port: int, url: str) -> bool:
        res = self.call(port, "Page.navigate", {"url": url}, timeout=3.0)
        if res is not None:
            self._vp_cache.pop(int(port), None)
            return True
        return False


def _is_cloakbrowser_exe(exe_path: str, path_marker: str | None = None) -> bool:
    """Check whether *exe_path* points to chrome.exe inside DuzkBrowser/CloakBrowser cache."""
    if not exe_path:
        return False
    norm_exe = os.path.normcase(os.path.normpath(exe_path))
    if not norm_exe.endswith(os.path.normcase("chrome.exe")):
        return False
    markers = (path_marker,) if path_marker else _DEFAULT_CACHE_MARKERS
    return any(os.path.normcase(os.path.normpath(m)) in norm_exe for m in markers)


def _get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    if not user32:
        return None
    rect = wintypes.RECT()
    try:
        if not user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
            return None
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        return None


def _get_client_size(hwnd: int) -> tuple[int, int] | None:
    if not user32:
        return None
    rect = wintypes.RECT()
    try:
        if not user32.GetClientRect(int(hwnd), ctypes.byref(rect)):
            return None
        width = int(rect.right) - int(rect.left)
        height = int(rect.bottom) - int(rect.top)
        if width <= 0 or height <= 0:
            return None
        return (width, height)
    except Exception:
        return None


def _get_window_title(hwnd: int) -> str:
    if not user32:
        return ""
    try:
        length = int(user32.GetWindowTextLengthW(int(hwnd)))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(int(hwnd), buf, length + 1)
        return buf.value
    except Exception:
        return ""


def enumerate_cloakbrowser_windows(
    pids: Iterable[int] | None = None,
    hwnds: Iterable[int] | None = None,
    path_marker: str | None = None,
) -> list[WindowInfo]:
    """Enumerate visible top-level DuzkBrowser / CloakBrowser windows."""
    if not user32:
        return []

    pid_filter = {int(p) for p in pids} if pids is not None else None
    hwnd_filter = {int(h) for h in hwnds} if hwnds is not None else None
    results: list[WindowInfo] = []
    pid_cache: dict[int, bool] = {}

    enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        hwnd_int = int(hwnd)
        try:
            if not user32.IsWindowVisible(hwnd_int):
                return True

            if hwnd_filter is not None and hwnd_int not in hwnd_filter:
                return True

            pid_val = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd_int, ctypes.byref(pid_val))
            pid_int = int(pid_val.value)

            if pid_filter is not None and pid_int not in pid_filter:
                return True

            if hwnd_filter is None and pid_filter is None:
                matched = pid_cache.get(pid_int)
                if matched is None:
                    matched = _is_cloakbrowser_exe(_get_process_image_path(pid_int), path_marker)
                    pid_cache[pid_int] = matched
                if not matched:
                    return True

            title = _get_window_title(hwnd_int)
            if not title and hwnd_filter is None and pid_filter is None:
                return True

            rect = _get_window_rect(hwnd_int)
            if rect is None or (rect[2] - rect[0]) <= 0 or (rect[3] - rect[1]) <= 0:
                return True

            results.append(WindowInfo(hwnd=hwnd_int, pid=pid_int, title=title, rect=rect))
        except Exception:
            pass
        return True

    cb = enum_proc_type(_callback)
    user32.EnumWindows(cb, 0)
    return results


# ---------------------------------------------------------------------------
# Window Tiling Helper
# ---------------------------------------------------------------------------
def _get_work_area() -> tuple[int, int, int, int]:
    """Return desktop work area (left, top, right, bottom)."""
    if user32:
        rect = wintypes.RECT()
        try:
            if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
                w = int(rect.right) - int(rect.left)
                h = int(rect.bottom) - int(rect.top)
                if w > 0 and h > 0:
                    return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
        except Exception:
            pass
    return (0, 0, 1920, 1080)


def tile_windows(
    hwnds: Sequence[int],
    max_windows: int = 20,
    work_area: tuple[int, int, int, int] | None = None,
) -> list[tuple[int, int, int, int, int]]:
    """Arrange up to *max_windows* valid windows in a grid across the work area.

    Returns a list of ``(hwnd, x, y, width, height)`` placements performed.
    """
    if not user32 or max_windows <= 0:
        return []

    valid_hwnds: list[int] = []
    seen: set[int] = set()
    for raw_hwnd in hwnds:
        hwnd = int(raw_hwnd)
        if hwnd <= 0 or hwnd in seen:
            continue
        try:
            if user32.IsWindow(hwnd):
                seen.add(hwnd)
                valid_hwnds.append(hwnd)
        except Exception:
            continue
        if len(valid_hwnds) >= max_windows:
            break

    if not valid_hwnds:
        return []

    left, top, right, bottom = work_area if work_area is not None else _get_work_area()
    area_w = max(1, right - left)
    area_h = max(1, bottom - top)

    count = len(valid_hwnds)
    cols = math.ceil(math.sqrt(count))
    rows = math.ceil(count / cols)
    cell_w = max(100, area_w // cols)
    cell_h = max(100, area_h // rows)

    placements: list[tuple[int, int, int, int, int]] = []
    for idx, hwnd in enumerate(valid_hwnds):
        row = idx // cols
        col = idx % cols
        x = left + col * cell_w
        y = top + row * cell_h
        try:
            if getattr(user32, "IsIconic", None) and user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetWindowPos(hwnd, 0, x, y, cell_w, cell_h, SWP_NOZORDER | SWP_NOACTIVATE)
            placements.append((hwnd, x, y, cell_w, cell_h))
        except Exception:
            continue

    return placements


# ---------------------------------------------------------------------------
# WindowSynchronizer
# ---------------------------------------------------------------------------
class WindowSynchronizer:
    """Broadcasts mouse and keyboard actions from one Master window to Slave windows."""

    def __init__(self, poll_interval: float = 0.01) -> None:
        self._lock = threading.RLock()
        self._master_hwnd: int | None = None
        self._slave_hwnds: list[int] = []
        self._poll_interval = max(0.002, float(poll_interval))

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._wheel_queue: deque[tuple[int, int, int]] = deque(maxlen=256)
        self._paused = False
        self._prev_f9_down = False
        self.on_pause_changed: Callable[[bool], None] | None = None

        self._jitter_enabled = False
        self._jitter_min_delay_ms = 20
        self._jitter_max_delay_ms = 120
        self._jitter_coord_offset_px = 2

        # Track previous key/button states for edge detection in polling loop
        self._prev_mouse_down: dict[int, bool] = {
            VK_LBUTTON: False,
            VK_RBUTTON: False,
            VK_MBUTTON: False,
        }
        self._prev_keys_down: dict[int, bool] = {}
        self._debug_ports: dict[int, int] = {}
        self._debug_port_resolver = None
        self._cdp_pool = _CdpSessionPool()

    # -- State management ---------------------------------------------------

    def set_debug_ports(
        self,
        mapping: dict[int, int] | None = None,
        resolver=None,
    ) -> None:
        """Register explicit ``hwnd -> debug_port`` map and/or dynamic resolver callback."""
        with self._lock:
            self._debug_ports = {
                int(k): int(v)
                for k, v in (mapping or {}).items()
                if int(k) > 0 and int(v) > 0
            }
            if resolver is not None or mapping is None:
                self._debug_port_resolver = resolver

    def get_debug_port(self, hwnd: int) -> int | None:
        """Return live CDP debug_port associated with *hwnd*, or None."""
        h = int(hwnd)
        with self._lock:
            port = self._debug_ports.get(h)
            resolver = self._debug_port_resolver
        if port:
            return port
        if callable(resolver):
            try:
                resolved = resolver(h)
                if resolved and int(resolved) > 0:
                    with self._lock:
                        self._debug_ports[h] = int(resolved)
                    return int(resolved)
            except Exception:
                return None
        return None

    def set_master(self, hwnd: int | None) -> None:
        """Set the Master window handle (or None to clear)."""
        with self._lock:
            self._master_hwnd = int(hwnd) if hwnd is not None else None
            if self._master_hwnd is not None:
                self._slave_hwnds = [h for h in self._slave_hwnds if h != self._master_hwnd]

    def get_master(self) -> int | None:
        with self._lock:
            return self._master_hwnd

    def set_slaves(self, hwnds: Iterable[int]) -> None:
        """Set the Slave window handles, deduplicating and excluding Master."""
        with self._lock:
            master = self._master_hwnd
            deduped: list[int] = []
            seen: set[int] = set()
            for raw in hwnds:
                h = int(raw)
                if h <= 0 or h == master or h in seen:
                    continue
                seen.add(h)
                deduped.append(h)
            self._slave_hwnds = deduped

    def get_slaves(self) -> list[int]:
        with self._lock:
            return list(self._slave_hwnds)

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive() and not self._stop_event.is_set()

    def pause(self) -> None:
        with self._lock:
            changed = not self._paused
            self._paused = True
        if changed and self.on_pause_changed is not None:
            try:
                self.on_pause_changed(True)
            except Exception:
                pass

    def resume(self) -> None:
        with self._lock:
            changed = self._paused
            self._paused = False
        if changed and self.on_pause_changed is not None:
            try:
                self.on_pause_changed(False)
            except Exception:
                pass

    def toggle_pause(self) -> bool:
        with self._lock:
            self._paused = not self._paused
            paused = self._paused
        if self.on_pause_changed is not None:
            try:
                self.on_pause_changed(paused)
            except Exception:
                pass
        return paused

    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def set_jitter(
        self,
        enabled: bool = True,
        min_delay_ms: int = 20,
        max_delay_ms: int = 120,
        coord_offset_px: int = 2,
    ) -> None:
        with self._lock:
            self._jitter_enabled = bool(enabled)
            lo = max(0, int(min_delay_ms))
            hi = max(lo, int(max_delay_ms))
            self._jitter_min_delay_ms = lo
            self._jitter_max_delay_ms = hi
            self._jitter_coord_offset_px = max(0, int(coord_offset_px))

    def get_jitter(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": self._jitter_enabled,
                "min_delay_ms": self._jitter_min_delay_ms,
                "max_delay_ms": self._jitter_max_delay_ms,
                "coord_offset_px": self._jitter_coord_offset_px,
            }

    def _apply_jitter_coords(self, x: int, y: int, width: int, height: int) -> tuple[int, int]:
        with self._lock:
            enabled = self._jitter_enabled
            offset = self._jitter_coord_offset_px
        if not enabled or offset <= 0:
            return x, y
        jx = min(max(0, width - 1), max(0, x + random.randint(-offset, offset)))
        jy = min(max(0, height - 1), max(0, y + random.randint(-offset, offset)))
        return jx, jy

    def _sleep_jitter(self) -> None:
        with self._lock:
            enabled = self._jitter_enabled
            lo = self._jitter_min_delay_ms
            hi = self._jitter_max_delay_ms
        if not enabled or hi <= 0:
            return
        delay = random.uniform(lo, hi) / 1000.0
        if delay > 0:
            time.sleep(delay)

    def start(self) -> None:
        """Start the background synchronization loop."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._wheel_queue.clear()
            self._paused = False
            self._prev_f9_down = False
            self._prev_mouse_down = {VK_LBUTTON: False, VK_RBUTTON: False, VK_MBUTTON: False}
            self._prev_keys_down.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="DuzkBrowserSynchronizer",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """Stop the background synchronization loop."""
        with self._lock:
            self._stop_event.set()
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._cdp_pool.close_all()

    # -- Safe Win32 dispatch helpers ----------------------------------------

    def _valid_slaves(self) -> list[int]:
        """Return currently valid slave hwnds without crashing on closed windows."""
        if not user32:
            return []
        with self._lock:
            candidates = list(self._slave_hwnds)
            master = self._master_hwnd
        valid: list[int] = []
        for hwnd in candidates:
            if hwnd == master:
                continue
            try:
                if user32.IsWindow(hwnd):
                    valid.append(hwnd)
            except Exception:
                continue
        return valid

    def _master_is_valid(self) -> int | None:
        if not user32:
            return None
        with self._lock:
            master = self._master_hwnd
        if master is None or master <= 0:
            return None
        try:
            if user32.IsWindow(master):
                return master
        except Exception:
            return None
        return None

    def _safe_post(self, hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
        if not user32:
            return False
        try:
            if not user32.IsWindow(hwnd):
                return False
            target_hwnd = int(hwnd)
            if hasattr(user32, "FindWindowExW"):
                try:
                    child = user32.FindWindowExW(target_hwnd, 0, "Chrome_RenderWidgetHostHWND", None)
                    if child and int(child) > 0:
                        target_hwnd = int(child)
                except Exception:
                    pass
            return bool(user32.PostMessageW(target_hwnd, int(msg), int(wparam), int(lparam)))
        except Exception:
            return False

    def _current_cdp_modifiers(self) -> int:
        mods = 0
        if not user32:
            return mods
        try:
            if (int(user32.GetAsyncKeyState(0x12)) & 0x8000):
                mods |= 1
            if (int(user32.GetAsyncKeyState(VK_CONTROL)) & 0x8000):
                mods |= 2
            if (int(user32.GetAsyncKeyState(0x10)) & 0x8000):
                mods |= 4
        except Exception:
            pass
        return mods

    # -- Public broadcast API -----------------------------------------------

    def broadcast_mouse_event(
        self,
        client_x: int,
        client_y: int,
        msg: int,
        wparam: int = 0,
    ) -> int:
        """Broadcast a mouse button/move message from Master client coords to Slaves.

        Routes to CDP ``Input.dispatchMouseEvent`` for Slaves with an active
        ``debug_port`` (works reliably in unfocused Chromium pages) and falls
        back to Win32 ``PostMessageW`` otherwise.
        """
        master = self._master_is_valid()
        if master is None:
            return 0
        master_size = _get_client_size(master)
        if master_size is None:
            return 0
        nx, ny = normalize_point(client_x, client_y, master_size[0], master_size[1])
        master_port = self.get_debug_port(master)
        cdp_norm = self._cdp_pool.master_client_to_norm(
            master_port, client_x, client_y, master_size[0], master_size[1]
        )

        with self._lock:
            jitter_on = self._jitter_enabled
            coord_px = self._jitter_coord_offset_px if jitter_on else 0

        sent = 0
        for slave in self._valid_slaves():
            slave_port = self.get_debug_port(slave)
            if slave_port:
                if cdp_norm is None:
                    continue
                self._sleep_jitter()
                if self._cdp_pool.send_mouse(slave_port, cdp_norm[0], cdp_norm[1], msg, coord_offset_px=coord_px):
                    sent += 1
                    continue
            slave_size = _get_client_size(slave)
            if slave_size is None:
                continue
            sx, sy = denormalize_point(nx, ny, slave_size[0], slave_size[1])
            sx, sy = self._apply_jitter_coords(sx, sy, slave_size[0], slave_size[1])
            self._sleep_jitter()
            if self._safe_post(slave, msg, wparam, make_lparam(sx, sy)):
                sent += 1
        return sent

    def broadcast_click(self, client_x: int, client_y: int, button: str = "left") -> int:
        """Broadcast a full mouse click (down + up) from Master client coords to Slaves."""
        btn = button.lower()
        if btn == "right":
            down_msg, up_msg, mk = WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON
        elif btn == "middle":
            down_msg, up_msg, mk = WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON
        else:
            down_msg, up_msg, mk = WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON

        down_sent = self.broadcast_mouse_event(client_x, client_y, down_msg, mk)
        up_sent = self.broadcast_mouse_event(client_x, client_y, up_msg, 0)
        return min(down_sent, up_sent) if (down_sent and up_sent) else max(down_sent, up_sent)

    def broadcast_mouse_wheel(self, client_x: int, client_y: int, delta: int) -> int:
        """Broadcast mouse wheel scroll from Master client coords to all valid Slaves."""
        master = self._master_is_valid()
        if master is None:
            return 0
        master_size = _get_client_size(master)
        if master_size is None:
            return 0
        nx, ny = normalize_point(client_x, client_y, master_size[0], master_size[1])
        cdp_norm = self._cdp_pool.master_client_to_norm(
            self.get_debug_port(master), client_x, client_y, master_size[0], master_size[1]
        )

        wparam = make_wheel_wparam(delta, 0)
        sent = 0
        for slave in self._valid_slaves():
            slave_port = self.get_debug_port(slave)
            if slave_port:
                if cdp_norm is None:
                    continue
                if self._cdp_pool.send_wheel(slave_port, cdp_norm[0], cdp_norm[1], delta):
                    sent += 1
                    continue
            slave_size = _get_client_size(slave)
            if slave_size is None:
                continue
            sx, sy = denormalize_point(nx, ny, slave_size[0], slave_size[1])
            pt = wintypes.POINT(sx, sy)
            try:
                user32.ClientToScreen(slave, ctypes.byref(pt))
                lparam = make_lparam(pt.x, pt.y)
            except Exception:
                lparam = make_lparam(sx, sy)
            if self._safe_post(slave, WM_MOUSEWHEEL, wparam, lparam):
                sent += 1
        return sent

    def broadcast_key(self, vk: int, is_down: bool = True, scan_code: int = 0) -> int:
        """Broadcast key press/release for virtual key *vk* to all valid Slaves."""
        if self._master_is_valid() is None:
            return 0
        msg = WM_KEYDOWN if is_down else WM_KEYUP
        lparam = make_key_lparam(scan_code=scan_code, is_up=not is_down)
        modifiers = self._current_cdp_modifiers()
        sent = 0
        for slave in self._valid_slaves():
            self._sleep_jitter()
            slave_port = self.get_debug_port(slave)
            if slave_port and self._cdp_pool.send_key(slave_port, int(vk), is_down, modifiers=modifiers):
                sent += 1
                continue
            if self._safe_post(slave, msg, int(vk), lparam):
                sent += 1
        return sent

    def broadcast_char(self, ch: str) -> int:
        """Broadcast printable Unicode character *ch* to all valid Slaves."""
        if not ch or self._master_is_valid() is None:
            return 0
        code = ord(ch[0])
        lparam = make_key_lparam(scan_code=0, is_up=False)
        sent = 0
        for slave in self._valid_slaves():
            self._sleep_jitter()
            slave_port = self.get_debug_port(slave)
            if slave_port and self._cdp_pool.send_char(slave_port, ch[0]):
                sent += 1
                continue
            if self._safe_post(slave, WM_CHAR, code, lparam):
                sent += 1
        return sent

    def broadcast_text(self, text: str, per_slave_lines: bool = False) -> int:
        """Broadcast text (shared or one line per slave) via CDP insertText / WM_CHAR."""
        if not text:
            return 0
        slaves = self._valid_slaves()
        if not slaves:
            return 0
        lines = [ln for ln in text.splitlines() if ln != ""] if per_slave_lines else []
        if per_slave_lines and not lines:
            return 0

        lparam = make_key_lparam(scan_code=0, is_up=False)
        sent = 0
        for idx, slave in enumerate(slaves):
            payload = lines[idx % len(lines)] if per_slave_lines else text
            self._sleep_jitter()
            slave_port = self.get_debug_port(slave)
            if slave_port and self._cdp_pool.send_text(slave_port, payload):
                sent += 1
                continue
            ok = False
            for ch in payload:
                if self._safe_post(slave, WM_CHAR, ord(ch), lparam):
                    ok = True
            if ok:
                sent += 1
        return sent

    def broadcast_url_hotkey(self, url: str) -> int:
        """Navigate all valid Slaves to *url* (CDP Page.navigate or Win32 Ctrl+L fallback)."""
        clean_url = (url or "").strip()
        if not clean_url:
            return 0
        slaves = self._valid_slaves()
        if not slaves:
            return 0
        down_lp = make_key_lparam(is_up=False)
        up_lp = make_key_lparam(is_up=True)
        sent = 0
        for slave in slaves:
            self._sleep_jitter()
            slave_port = self.get_debug_port(slave)
            if slave_port and self._cdp_pool.navigate(slave_port, clean_url):
                sent += 1
                continue
            self._safe_post(slave, WM_KEYDOWN, VK_CONTROL, down_lp)
            self._safe_post(slave, WM_KEYDOWN, ord("L"), down_lp)
            self._safe_post(slave, WM_KEYUP, ord("L"), up_lp)
            self._safe_post(slave, WM_KEYUP, VK_CONTROL, up_lp)
            ok = False
            for ch in clean_url:
                if self._safe_post(slave, WM_CHAR, ord(ch), down_lp):
                    ok = True
            self._safe_post(slave, WM_KEYDOWN, VK_RETURN, down_lp)
            self._safe_post(slave, WM_KEYUP, VK_RETURN, up_lp)
            if ok:
                sent += 1
        return sent

    # -- Background polling + optional WH_MOUSE_LL wheel hook ---------------

    def _cursor_in_master(self, master: int) -> tuple[int, int] | None:
        """Return Master client (x, y) if cursor is currently inside Master's client area."""
        if not user32:
            return None
        pt = wintypes.POINT()
        try:
            if not user32.GetCursorPos(ctypes.byref(pt)):
                return None
            if not user32.ScreenToClient(master, ctypes.byref(pt)):
                return None
            size = _get_client_size(master)
            if size is None:
                return None
            if 0 <= pt.x < size[0] and 0 <= pt.y < size[1]:
                return (int(pt.x), int(pt.y))
        except Exception:
            return None
        return None

    def _is_master_foreground(self, master: int) -> bool:
        if not user32:
            return False
        try:
            fg = int(user32.GetForegroundWindow())
            return fg == master
        except Exception:
            return False

    def _poll_mouse(self, master: int) -> None:
        """Poll mouse button transitions while cursor is inside Master."""
        client_pt = self._cursor_in_master(master)
        if client_pt is None:
            return
        cx, cy = client_pt
        button_map = (
            (VK_LBUTTON, WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON),
            (VK_RBUTTON, WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON),
            (VK_MBUTTON, WM_MBUTTONDOWN, WM_MBUTTONUP, MK_MBUTTON),
        )
        for vk, down_msg, up_msg, mk in button_map:
            try:
                is_down = bool(user32.GetAsyncKeyState(vk) & 0x8000)
            except Exception:
                continue
            was_down = self._prev_mouse_down.get(vk, False)
            if is_down and not was_down:
                self.broadcast_mouse_event(cx, cy, down_msg, mk)
            elif not is_down and was_down:
                self.broadcast_mouse_event(cx, cy, up_msg, 0)
            self._prev_mouse_down[vk] = is_down

    def _poll_keyboard(self, master: int) -> None:
        """Poll keyboard key transitions while Master is foreground."""
        if not self._is_master_foreground(master):
            return
        for vk in range(0x08, 0xFF):
            if vk in (VK_LBUTTON, VK_RBUTTON, VK_MBUTTON, VK_F9):
                continue
            try:
                is_down = bool(user32.GetAsyncKeyState(vk) & 0x8000)
            except Exception:
                continue
            was_down = self._prev_keys_down.get(vk, False)
            if is_down and not was_down:
                scan = 0
                try:
                    scan = int(user32.MapVirtualKeyW(vk, 0))
                except Exception:
                    pass
                self.broadcast_key(vk, is_down=True, scan_code=scan)
                self._emit_char_if_printable(vk, scan)
            elif not is_down and was_down:
                scan = 0
                try:
                    scan = int(user32.MapVirtualKeyW(vk, 0))
                except Exception:
                    pass
                self.broadcast_key(vk, is_down=False, scan_code=scan)
            self._prev_keys_down[vk] = is_down

    def _emit_char_if_printable(self, vk: int, scan: int) -> None:
        """Translate virtual key (including multi-char IME/dead-key output) via ToUnicode."""
        if not user32 or not hasattr(user32, "ToUnicode"):
            return
        try:
            kb_state = (ctypes.c_ubyte * 256)()
            if hasattr(user32, "GetKeyboardState"):
                user32.GetKeyboardState(kb_state)
            # Background worker threads lack Master's input queue state; merge async modifier keys.
            if hasattr(user32, "GetAsyncKeyState"):
                for mod_vk in (0x10, 0xA0, 0xA1, 0x11, 0x12):
                    st = user32.GetAsyncKeyState(mod_vk)
                    if isinstance(st, int) and (st & 0x8000):
                        kb_state[mod_vk] = 0x80
            if hasattr(user32, "GetKeyState"):
                caps = user32.GetKeyState(0x14)
                if isinstance(caps, int) and (caps & 0x0001):
                    kb_state[0x14] = 0x01
            # Do not generate printable chars when Ctrl or Alt shortcut is held.
            if (kb_state[0x11] & 0x80) or (kb_state[0x12] & 0x80):
                return
            buf = ctypes.create_unicode_buffer(8)
            rc = user32.ToUnicode(vk, scan, kb_state, buf, len(buf), 0)
            if rc > 0 and buf.value:
                for ch in str(buf.value[:rc]):
                    self.broadcast_char(ch)
        except Exception:
            pass

    def _drain_wheel_events(self, master: int) -> None:
        while self._wheel_queue:
            screen_x, screen_y, delta = self._wheel_queue.popleft()
            pt = wintypes.POINT(screen_x, screen_y)
            try:
                if not user32.ScreenToClient(master, ctypes.byref(pt)):
                    continue
                size = _get_client_size(master)
                if size is None:
                    continue
                if 0 <= pt.x < size[0] and 0 <= pt.y < size[1]:
                    self.broadcast_mouse_wheel(pt.x, pt.y, delta)
            except Exception:
                continue

    def _run_loop(self) -> None:
        hook_handle = 0
        hook_proc = None

        if user32 and hasattr(user32, "SetWindowsHookExW"):
            try:
                hook_type = ctypes.WINFUNCTYPE(
                    ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM
                )

                def _low_level_mouse(n_code: int, wparam: int, lparam: int) -> int:
                    if n_code >= 0 and int(wparam) == WM_MOUSEWHEEL and lparam:
                        try:
                            info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                            delta = ctypes.c_short((info.mouseData >> 16) & 0xFFFF).value
                            if delta:
                                self._wheel_queue.append((int(info.pt.x), int(info.pt.y), int(delta)))
                        except Exception:
                            pass
                    return int(user32.CallNextHookEx(hook_handle, n_code, wparam, lparam))

                hook_proc = hook_type(_low_level_mouse)
                hmod = kernel32.GetModuleHandleW(None) if kernel32 else 0
                hook_handle = user32.SetWindowsHookExW(WH_MOUSE_LL, hook_proc, hmod, 0)
            except Exception:
                hook_handle = 0

        msg = wintypes.MSG()
        try:
            while not self._stop_event.is_set():
                if hook_handle and user32 and hasattr(user32, "PeekMessageW"):
                    try:
                        while user32.PeekMessageW(ctypes.byref(msg), 0, 0, 0, PM_REMOVE):
                            user32.TranslateMessage(ctypes.byref(msg))
                            user32.DispatchMessageW(ctypes.byref(msg))
                    except Exception:
                        pass

                if user32:
                    try:
                        f9_down = bool(user32.GetAsyncKeyState(VK_F9) & 0x8000)
                        if f9_down and not self._prev_f9_down:
                            self.toggle_pause()
                        self._prev_f9_down = f9_down
                    except Exception:
                        pass

                master = self._master_is_valid()
                if master is not None:
                    if self.is_paused():
                        self._wheel_queue.clear()
                    else:
                        self._drain_wheel_events(master)
                        self._poll_mouse(master)
                        self._poll_keyboard(master)

                time.sleep(self._poll_interval)
        finally:
            if hook_handle and user32 and hasattr(user32, "UnhookWindowsHookEx"):
                try:
                    user32.UnhookWindowsHookEx(hook_handle)
                except Exception:
                    pass
            # Keep reference alive until hook is unhooked
            _ = hook_proc
