"""Unit tests for synchronizer.py."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import time
import unittest
from unittest.mock import MagicMock, patch

import synchronizer
from synchronizer import (
    MK_LBUTTON,
    SW_RESTORE,
    VK_LBUTTON,
    VK_RETURN,
    WM_CHAR,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
    WM_MOUSEWHEEL,
    WindowInfo,
    WindowSynchronizer,
    denormalize_point,
    enumerate_cloakbrowser_windows,
    make_key_lparam,
    make_lparam,
    make_wheel_wparam,
    normalize_point,
    tile_windows,
)


def _unpack_lparam(lparam: int) -> tuple[int, int]:
    x = ctypes.c_short(lparam & 0xFFFF).value
    y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
    return x, y


class FakeUser32:
    """Configurable mock for Win32 user32 calls."""

    def __init__(self) -> None:
        self.windows: dict[int, dict] = {}
        self.foreground_hwnd: int = 0
        self.cursor_pos: tuple[int, int] = (0, 0)
        self.async_keys: dict[int, int] = {}
        self.work_area: tuple[int, int, int, int] = (0, 0, 1600, 900)
        self.posted: list[tuple[int, int, int, int]] = []
        self.set_window_pos_calls: list[tuple[int, int, int, int, int, int, int]] = []
        self.show_window_calls: list[tuple[int, int]] = []
        self.fail_post_for: set[int] = set()

    def add_window(
        self,
        hwnd: int,
        pid: int = 1000,
        title: str = "CloakBrowser",
        rect: tuple[int, int, int, int] = (0, 0, 1000, 800),
        client_size: tuple[int, int] = (1000, 760),
        visible: bool = True,
        iconic: bool = False,
    ) -> None:
        self.windows[hwnd] = {
            "pid": pid,
            "title": title,
            "rect": rect,
            "client_size": client_size,
            "visible": visible,
            "iconic": iconic,
        }

    def IsWindow(self, hwnd: int) -> int:
        return 1 if hwnd in self.windows else 0

    def IsWindowVisible(self, hwnd: int) -> int:
        info = self.windows.get(hwnd)
        return 1 if (info and info["visible"]) else 0

    def IsIconic(self, hwnd: int) -> int:
        info = self.windows.get(hwnd)
        return 1 if (info and info["iconic"]) else 0

    def ShowWindow(self, hwnd: int, cmd: int) -> int:
        self.show_window_calls.append((hwnd, cmd))
        if hwnd in self.windows and cmd == SW_RESTORE:
            self.windows[hwnd]["iconic"] = False
        return 1

    def GetWindowThreadProcessId(self, hwnd: int, pid_ptr) -> int:
        info = self.windows.get(hwnd)
        pid_val = info["pid"] if info else 0
        ctypes.cast(pid_ptr, ctypes.POINTER(wintypes.DWORD)).contents.value = pid_val
        return 1

    def GetWindowTextLengthW(self, hwnd: int) -> int:
        info = self.windows.get(hwnd)
        return len(info["title"]) if info else 0

    def GetWindowTextW(self, hwnd: int, buf, max_count: int) -> int:
        info = self.windows.get(hwnd)
        title = info["title"] if info else ""
        buf.value = title[: max_count - 1]
        return len(buf.value)

    def GetWindowRect(self, hwnd: int, rect_ptr) -> int:
        info = self.windows.get(hwnd)
        if not info:
            return 0
        r = ctypes.cast(rect_ptr, ctypes.POINTER(wintypes.RECT)).contents
        r.left, r.top, r.right, r.bottom = info["rect"]
        return 1

    def GetClientRect(self, hwnd: int, rect_ptr) -> int:
        info = self.windows.get(hwnd)
        if not info:
            return 0
        w, h = info["client_size"]
        r = ctypes.cast(rect_ptr, ctypes.POINTER(wintypes.RECT)).contents
        r.left, r.top, r.right, r.bottom = 0, 0, w, h
        return 1

    def ClientToScreen(self, hwnd: int, pt_ptr) -> int:
        info = self.windows.get(hwnd)
        if not info:
            return 0
        pt = ctypes.cast(pt_ptr, ctypes.POINTER(wintypes.POINT)).contents
        left, top, _, _ = info["rect"]
        pt.x += left
        pt.y += top
        return 1

    def ScreenToClient(self, hwnd: int, pt_ptr) -> int:
        info = self.windows.get(hwnd)
        if not info:
            return 0
        pt = ctypes.cast(pt_ptr, ctypes.POINTER(wintypes.POINT)).contents
        left, top, _, _ = info["rect"]
        pt.x -= left
        pt.y -= top
        return 1

    def GetCursorPos(self, pt_ptr) -> int:
        pt = ctypes.cast(pt_ptr, ctypes.POINTER(wintypes.POINT)).contents
        pt.x, pt.y = self.cursor_pos
        return 1

    def GetForegroundWindow(self) -> int:
        return self.foreground_hwnd

    def GetAsyncKeyState(self, vk: int) -> int:
        return self.async_keys.get(vk, 0)

    def MapVirtualKeyW(self, vk: int, map_type: int) -> int:
        return 0x1C if vk == VK_RETURN else 0x1E

    def PostMessageW(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if hwnd in self.fail_post_for:
            raise OSError("Window closed mid-dispatch")
        if hwnd not in self.windows:
            return 0
        self.posted.append((hwnd, msg, wparam, lparam))
        return 1

    def EnumWindows(self, callback, lparam: int) -> int:
        for hwnd in list(self.windows.keys()):
            if not callback(hwnd, lparam):
                break
        return 1

    def SystemParametersInfoW(self, action: int, param: int, rect_ptr, winini: int) -> int:
        r = ctypes.cast(rect_ptr, ctypes.POINTER(wintypes.RECT)).contents
        r.left, r.top, r.right, r.bottom = self.work_area
        return 1

    def SetWindowPos(self, hwnd: int, insert_after: int, x: int, y: int, cx: int, cy: int, flags: int) -> int:
        if hwnd not in self.windows:
            return 0
        self.set_window_pos_calls.append((hwnd, insert_after, x, y, cx, cy, flags))
        self.windows[hwnd]["rect"] = (x, y, x + cx, y + cy)
        return 1


class TestCoordinateHelpers(unittest.TestCase):
    def test_normalize_and_denormalize_roundtrip(self) -> None:
        nx, ny = normalize_point(250, 150, 1000, 600)
        self.assertAlmostEqual(nx, 0.25)
        self.assertAlmostEqual(ny, 0.25)

        sx, sy = denormalize_point(nx, ny, 800, 400)
        self.assertEqual((sx, sy), (200, 100))

    def test_clamping_bounds(self) -> None:
        self.assertEqual(normalize_point(-50, 9999, 500, 500), (0.0, 1.0))
        self.assertEqual(denormalize_point(-0.5, 1.5, 500, 400), (0, 399))

    def test_invalid_dimensions_raise(self) -> None:
        with self.assertRaises(ValueError):
            normalize_point(10, 10, 0, 100)
        with self.assertRaises(ValueError):
            denormalize_point(0.5, 0.5, 100, -1)

    def test_bit_packing_helpers(self) -> None:
        lp = make_lparam(320, 240)
        self.assertEqual(_unpack_lparam(lp), (320, 240))

        wp = make_wheel_wparam(-120, MK_LBUTTON)
        delta = ctypes.c_short((wp >> 16) & 0xFFFF).value
        self.assertEqual(delta, -120)
        self.assertEqual(wp & 0xFFFF, MK_LBUTTON)

        kp_down = make_key_lparam(0x1E, is_up=False)
        kp_up = make_key_lparam(0x1E, is_up=True)
        self.assertEqual(kp_down & (1 << 31), 0)
        self.assertNotEqual(kp_up & (1 << 31), 0)


class TestEnumerateWindows(unittest.TestCase):
    def setUp(self) -> None:
        self.fake_u32 = FakeUser32()
        self.fake_u32.add_window(101, pid=11, title="Profile 1 - CloakBrowser", rect=(0, 0, 800, 600))
        self.fake_u32.add_window(102, pid=12, title="Profile 2 - CloakBrowser", rect=(800, 0, 1600, 600))
        self.fake_u32.add_window(103, pid=13, title="Hidden Profile", rect=(0, 0, 800, 600), visible=False)
        self.fake_u32.add_window(104, pid=14, title="Regular Chrome", rect=(0, 0, 800, 600))
        self.fake_u32.add_window(105, pid=15, title="Notepad", rect=(0, 0, 500, 500))

    def test_enumerate_filters_cloakbrowser_cache_chrome(self) -> None:
        pid_paths = {
            11: r"D:\VIBECODE\CloakBrowserData\cache\134.0.0\chrome.exe",
            12: r"d:\vibecode\CloakBrowserData\cache\134.0.0\chrome.exe",
            13: r"D:\VIBECODE\CloakBrowserData\cache\134.0.0\chrome.exe",
            14: r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            15: r"C:\Windows\System32\notepad.exe",
        }
        with patch.object(synchronizer, "user32", self.fake_u32), patch.object(
            synchronizer, "_get_process_image_path", side_effect=lambda p: pid_paths.get(p, "")
        ):
            wins = enumerate_cloakbrowser_windows()

        self.assertEqual([w.hwnd for w in wins], [101, 102])
        self.assertIsInstance(wins[0], WindowInfo)
        self.assertEqual(wins[0].pid, 11)
        self.assertEqual(wins[0].rect, (0, 0, 800, 600))

    def test_enumerate_by_pids_and_hwnds(self) -> None:
        with patch.object(synchronizer, "user32", self.fake_u32):
            by_pid = enumerate_cloakbrowser_windows(pids=[14])
            self.assertEqual([w.hwnd for w in by_pid], [104])

            by_hwnd = enumerate_cloakbrowser_windows(hwnds=[101, 103, 105])
            # 103 is invisible, so only 101 and 105 match
            self.assertEqual([w.hwnd for w in by_hwnd], [101, 105])


class TestWindowSynchronizer(unittest.TestCase):
    def setUp(self) -> None:
        self.fake_u32 = FakeUser32()
        # Master: 1000x500 client area at (100, 100)
        self.fake_u32.add_window(1, pid=10, title="Master", rect=(100, 100, 1100, 600), client_size=(1000, 500))
        # Slave 1: 800x600 client area at (0, 0)
        self.fake_u32.add_window(2, pid=20, title="Slave 1", rect=(0, 0, 800, 600), client_size=(800, 600))
        # Slave 2: 500x250 client area at (900, 50)
        self.fake_u32.add_window(3, pid=30, title="Slave 2", rect=(900, 50, 1400, 300), client_size=(500, 250))

    def test_master_and_slaves_state_management(self) -> None:
        sync = WindowSynchronizer()
        sync.set_master(1)
        sync.set_slaves([1, 2, 2, 3, -5, 0])
        self.assertEqual(sync.get_master(), 1)
        self.assertEqual(sync.get_slaves(), [2, 3])

        # Changing master to 2 removes 2 from slaves
        sync.set_master(2)
        self.assertEqual(sync.get_master(), 2)
        self.assertEqual(sync.get_slaves(), [3])

    def test_start_stop_lifecycle(self) -> None:
        sync = WindowSynchronizer(poll_interval=0.005)
        with patch.object(synchronizer, "user32", self.fake_u32):
            self.assertFalse(sync.is_running())
            sync.start()
            self.assertTrue(sync.is_running())
            sync.start()  # idempotent
            self.assertTrue(sync.is_running())
            sync.stop()
            self.assertFalse(sync.is_running())

    def test_broadcast_click_normalizes_coordinates(self) -> None:
        sync = WindowSynchronizer()
        sync.set_master(1)
        sync.set_slaves([2, 3])

        with patch.object(synchronizer, "user32", self.fake_u32):
            # (250, 250) on 1000x500 master -> (0.25, 0.5)
            # Slave 2 (800x600) -> (200, 300)
            # Slave 3 (500x250) -> (125, 125)
            count = sync.broadcast_click(250, 250)

        self.assertEqual(count, 2)
        self.assertEqual(len(self.fake_u32.posted), 4)
        self.assertEqual(self.fake_u32.posted[0][0:3], (2, WM_LBUTTONDOWN, MK_LBUTTON))
        self.assertEqual(_unpack_lparam(self.fake_u32.posted[0][3]), (200, 300))
        self.assertEqual(self.fake_u32.posted[1][0:3], (3, WM_LBUTTONDOWN, MK_LBUTTON))
        self.assertEqual(_unpack_lparam(self.fake_u32.posted[1][3]), (125, 125))
        self.assertEqual(self.fake_u32.posted[2][0:3], (2, WM_LBUTTONUP, 0))
        self.assertEqual(self.fake_u32.posted[3][0:3], (3, WM_LBUTTONUP, 0))

    def test_broadcast_wheel_and_keyboard(self) -> None:
        sync = WindowSynchronizer()
        sync.set_master(1)
        sync.set_slaves([2, 3])

        with patch.object(synchronizer, "user32", self.fake_u32):
            wheel_sent = sync.broadcast_mouse_wheel(500, 250, -120)
            down_sent = sync.broadcast_key(VK_RETURN, is_down=True)
            char_sent = sync.broadcast_char("A")
            up_sent = sync.broadcast_key(VK_RETURN, is_down=False)

        self.assertEqual((wheel_sent, down_sent, char_sent, up_sent), (2, 2, 2, 2))
        wheel_msgs = [m for m in self.fake_u32.posted if m[1] == WM_MOUSEWHEEL]
        self.assertEqual(len(wheel_msgs), 2)
        # Slave 3 is at (900, 50) with client (500, 250); (0.5, 0.5) -> client (250, 125) -> screen (1150, 175)
        self.assertEqual(_unpack_lparam(wheel_msgs[1][3]), (1150, 175))
        self.assertEqual(ctypes.c_short((wheel_msgs[1][2] >> 16) & 0xFFFF).value, -120)

        self.assertTrue(any(m[1] == WM_KEYDOWN and m[2] == VK_RETURN for m in self.fake_u32.posted))
        self.assertTrue(any(m[1] == WM_CHAR and m[2] == ord("A") for m in self.fake_u32.posted))
        self.assertTrue(any(m[1] == WM_KEYUP and m[2] == VK_RETURN for m in self.fake_u32.posted))

    def test_invalid_and_dying_hwnds_handled_safely(self) -> None:
        sync = WindowSynchronizer()
        sync.set_master(9999)  # non-existent master
        sync.set_slaves([2, 8888])

        with patch.object(synchronizer, "user32", self.fake_u32):
            self.assertEqual(sync.broadcast_click(10, 10), 0)
            self.assertEqual(sync.broadcast_key(VK_RETURN), 0)

        # Valid master, mix of valid (2), non-existent (8888), and throwing (3) slaves
        sync.set_master(1)
        sync.set_slaves([8888, 3, 2])
        self.fake_u32.fail_post_for.add(3)

        with patch.object(synchronizer, "user32", self.fake_u32):
            sent = sync.broadcast_click(100, 100)

        self.assertEqual(sent, 1)
        self.assertTrue(all(hwnd == 2 for hwnd, *_ in self.fake_u32.posted))

    def test_polling_loop_detects_click_when_cursor_in_master(self) -> None:
        sync = WindowSynchronizer(poll_interval=0.005)
        sync.set_master(1)
        sync.set_slaves([2])

        # Cursor inside master rect (100, 100) + (500, 250) = (600, 350)
        self.fake_u32.cursor_pos = (600, 350)
        self.fake_u32.foreground_hwnd = 1
        self.fake_u32.async_keys[VK_LBUTTON] = 0x8000

        with patch.object(synchronizer, "user32", self.fake_u32):
            sync._poll_mouse(1)
            self.fake_u32.async_keys[VK_LBUTTON] = 0
            sync._poll_mouse(1)

        msgs = [m[1] for m in self.fake_u32.posted]
        self.assertEqual(msgs, [WM_LBUTTONDOWN, WM_LBUTTONUP])


class TestTileWindows(unittest.TestCase):
    def test_tile_windows_grid_and_max_limit(self) -> None:
        fake_u32 = FakeUser32()
        for idx in range(1, 7):
            fake_u32.add_window(idx, iconic=(idx == 2))

        with patch.object(synchronizer, "user32", fake_u32):
            placements = tile_windows([1, 2, 3, 4, 999, 5, 6], max_windows=4)

        self.assertEqual(len(placements), 4)
        # 4 windows in 1600x900 -> 2x2 grid of 800x450
        self.assertEqual(placements[0], (1, 0, 0, 800, 450))
        self.assertEqual(placements[1], (2, 800, 0, 800, 450))
        self.assertEqual(placements[2], (3, 0, 450, 800, 450))
        self.assertEqual(placements[3], (4, 800, 450, 800, 450))
        self.assertIn((2, SW_RESTORE), fake_u32.show_window_calls)

    def test_tile_windows_empty_or_invalid(self) -> None:
        fake_u32 = FakeUser32()
        with patch.object(synchronizer, "user32", fake_u32):
            self.assertEqual(tile_windows([999, -1, 0]), [])


class TestSynchronizerV2(unittest.TestCase):
    def setUp(self) -> None:
        self.fake_u32 = FakeUser32()
        self.fake_u32.add_window(1, pid=10, title="Master", rect=(0, 0, 800, 600), client_size=(800, 600))
        self.fake_u32.add_window(2, pid=20, title="Slave 1", rect=(0, 0, 800, 600), client_size=(800, 600))
        self.fake_u32.add_window(3, pid=30, title="Slave 2", rect=(0, 0, 800, 600), client_size=(800, 600))

    def test_pause_resume_and_jitter(self) -> None:
        sync = WindowSynchronizer()
        events: list[bool] = []
        sync.on_pause_changed = lambda p: events.append(p)
        self.assertFalse(sync.is_paused())
        sync.pause()
        self.assertTrue(sync.is_paused())
        sync.resume()
        self.assertFalse(sync.is_paused())
        self.assertTrue(sync.toggle_pause())
        self.assertEqual(events, [True, False, True])

        sync.set_jitter(enabled=True, min_delay_ms=1, max_delay_ms=2, coord_offset_px=2)
        self.assertEqual(
            sync.get_jitter(),
            {"enabled": True, "min_delay_ms": 1, "max_delay_ms": 2, "coord_offset_px": 2},
        )
        sync.set_master(1)
        sync.set_slaves([2])
        with patch.object(synchronizer, "user32", self.fake_u32):
            sent = sync.broadcast_click(400, 300)
        self.assertEqual(sent, 1)
        px, py = _unpack_lparam(self.fake_u32.posted[0][3])
        self.assertLessEqual(abs(px - 400), 2)
        self.assertLessEqual(abs(py - 300), 2)

    def test_broadcast_text_shared_and_per_line(self) -> None:
        sync = WindowSynchronizer()
        sync.set_master(1)
        sync.set_slaves([2, 3])
        with patch.object(synchronizer, "user32", self.fake_u32):
            sent = sync.broadcast_text("line1\nline2", per_slave_lines=True)
        self.assertEqual(sent, 2)
        chars_s2 = "".join(chr(m[2]) for m in self.fake_u32.posted if m[0] == 2)
        chars_s3 = "".join(chr(m[2]) for m in self.fake_u32.posted if m[0] == 3)
        self.assertEqual(chars_s2, "line1")
        self.assertEqual(chars_s3, "line2")

        self.fake_u32.posted.clear()
        with patch.object(synchronizer, "user32", self.fake_u32):
            sent_url = sync.broadcast_url_hotkey("https://example.com")
        self.assertEqual(sent_url, 2)

    def test_poll_keyboard_ignores_f9_hotkey(self) -> None:
        sync = WindowSynchronizer()
        sync.set_master(1)
        sync.set_slaves([2])
        self.fake_u32.foreground_hwnd = 1
        self.fake_u32.async_keys[synchronizer.VK_F9] = 0x8000
        with patch.object(synchronizer, "user32", self.fake_u32):
            sync._poll_keyboard(1)
        self.assertEqual(self.fake_u32.posted, [])

    def test_cdp_dual_dispatch_and_viewport_mapping(self) -> None:
        sync = WindowSynchronizer()
        sync.set_jitter(enabled=False, min_delay_ms=0, max_delay_ms=0, coord_offset_px=0)
        sync.set_master(1)
        sync.set_slaves([2, 3])
        sync.set_debug_ports({1: 9301, 2: 9302}, resolver=lambda h: 9303 if h == 3 else None)
        self.assertEqual(sync.get_debug_port(1), 9301)
        self.assertEqual(sync.get_debug_port(3), 9303)

        cdp_calls: list[tuple[int, str, dict]] = []

        def fake_call(port: int, method: str, params=None, timeout: float = 1.5):
            cdp_calls.append((port, method, dict(params or {})))
            if method == "Runtime.evaluate":
                w = 800.0 if port in (9301, 9302) else 1000.0
                h = 500.0 if port in (9301, 9302) else 700.0
                return {"result": {"value": {"iw": w, "ih": h, "ow": w, "oh": 600.0, "dpr": 1.0}}}
            return {}

        with (
            patch.object(synchronizer, "user32", self.fake_u32),
            patch.object(sync._cdp_pool, "call", side_effect=fake_call),
        ):
            # Client height 600 vs innerHeight 500 -> top_ui=100; click inside page at (400, 350) -> y_norm=0.5
            sent_clk = sync.broadcast_click(400, 350)
            self.assertEqual(sent_clk, 2)
            # Click inside toolbar area (y=20 < top_ui=100) must NOT fire inside web pages
            self.assertEqual(sync.broadcast_click(400, 20), 0)
            self.assertEqual(sync.broadcast_mouse_wheel(400, 350, 120), 2)
            self.assertEqual(sync.broadcast_text("xin chào Việt Nam"), 2)
            self.assertEqual(sync.broadcast_url_hotkey("https://example.org"), 2)
            self.assertEqual(sync.broadcast_key(VK_RETURN, is_down=True), 2)
            self.assertEqual(sync.broadcast_char("a"), 2)
            # Return '\r' should not trigger insertText
            sync.broadcast_char("\r")

        self.assertEqual(self.fake_u32.posted, [])
        methods = [c[1] for c in cdp_calls]
        self.assertIn("Input.dispatchMouseEvent", methods)
        self.assertIn("Input.insertText", methods)
        self.assertIn("Page.navigate", methods)
        self.assertIn("Input.dispatchKeyEvent", methods)

        # Verify scaled slave coordinates: slave 2 (800x500 -> 400, 250) & slave 3 (1000x700 -> 500, 350)
        pressed = [c for c in cdp_calls if c[1] == "Input.dispatchMouseEvent" and c[2].get("type") == "mousePressed"]
        self.assertEqual([(p[0], p[2]["x"], p[2]["y"]) for p in pressed], [(9302, 400.0, 250.0), (9303, 500.0, 350.0)])

        # Verify insertText only received 'xin chào Việt Nam' and 'a' (never '\r')
        texts = [c[2]["text"] for c in cdp_calls if c[1] == "Input.insertText"]
        self.assertEqual(texts, ["xin chào Việt Nam", "xin chào Việt Nam", "a", "a"])

    def test_cdp_ws_loopback_handshake_and_call(self) -> None:
        import base64
        import hashlib
        import http.server
        import json
        import socket
        import struct
        import threading

        srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv_sock.bind(("127.0.0.1", 0))
        srv_sock.listen(4)
        port = srv_sock.getsockname()[1]
        received_methods: list[str] = []
        stop_flag = threading.Event()

        def _recv_exact(conn: socket.socket, n: int) -> bytes:
            buf = bytearray()
            while len(buf) < n:
                chunk = conn.recv(n - len(buf))
                if not chunk:
                    raise EOFError()
                buf.extend(chunk)
            return bytes(buf)

        def _serve() -> None:
            while not stop_flag.is_set():
                try:
                    srv_sock.settimeout(0.2)
                    conn, _ = srv_sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                with conn:
                    req = b""
                    while b"\r\n\r\n" not in req:
                        req += conn.recv(4096)
                    header_txt = req.decode("utf-8", errors="ignore")
                    if "GET /json/list" in header_txt:
                        body = json.dumps([
                            {"type": "page", "url": "https://example.com", "webSocketDebuggerUrl": f"ws://127.0.0.1:{port}/devtools/page/1"}
                        ]).encode("utf-8")
                        conn.sendall(
                            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
                            + str(len(body)).encode("ascii")
                            + b"\r\n\r\n"
                            + body
                        )
                        continue
                    ws_key = ""
                    for ln in header_txt.splitlines():
                        if ln.lower().startswith("sec-websocket-key:"):
                            ws_key = ln.split(":", 1)[1].strip()
                    accept = base64.b64encode(
                        hashlib.sha1((ws_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
                    ).decode("ascii")
                    conn.sendall(
                        f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode("ascii")
                    )
                    b1, b2 = _recv_exact(conn, 2)
                    ln = b2 & 0x7F
                    if ln == 126:
                        ln = struct.unpack("!H", _recv_exact(conn, 2))[0]
                    mask = _recv_exact(conn, 4)
                    payload = bytes(b ^ mask[i % 4] for i, b in enumerate(_recv_exact(conn, ln)))
                    msg = json.loads(payload.decode("utf-8"))
                    received_methods.append(msg["method"])
                    reply = json.dumps({"id": msg["id"], "result": {"ok": True}}).encode("utf-8")
                    hdr = bytes([0x81, len(reply)])
                    conn.sendall(hdr + reply)
                    stop_flag.set()

        t = threading.Thread(target=_serve, daemon=True)
        t.start()
        try:
            pool = synchronizer._CdpSessionPool()
            res = pool.call(port, "Input.insertText", {"text": "test"})
            self.assertEqual(res, {"ok": True})
            self.assertEqual(received_methods, ["Input.insertText"])
            pool.close_all()
        finally:
            stop_flag.set()
            srv_sock.close()
            t.join(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
