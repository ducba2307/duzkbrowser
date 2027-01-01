"""Background thread that runs one browser profile and reports its state."""

from __future__ import annotations

import ctypes
import json
import os
import queue
import subprocess
import threading
import time
import traceback
import urllib.parse
import urllib.request
from contextlib import suppress
from datetime import datetime
from pathlib import Path

import manager_core as core
import workflow_core


NO_CONTROL_PORT = (
    "Hồ sơ đang mở ở chế độ thường (không có cổng điều khiển). "
    "Hãy đóng rồi mở lại bằng “Mở kèm tự động hóa” hoặc qua API/MCP."
)


class BrowserWorker(threading.Thread):
    def __init__(self, profile: dict, proxy_item: dict, events: queue.Queue, debug_port: int | None = None):
        super().__init__(daemon=True, name=f"browser-{profile['id']}")
        self.profile = json.loads(json.dumps(profile))
        self.proxy_item = json.loads(json.dumps(proxy_item))
        self.events = events
        self.debug_port: int | None = int(debug_port) if debug_port else None
        self.ws_endpoint: str | None = None
        self.process_pid: int | None = None
        self.start_error: str | None = None
        self.ready_event = threading.Event()
        self.stop_event = threading.Event()
        self.workflow_queue: queue.Queue = queue.Queue()

    @property
    def can_automate(self) -> bool:
        """Workflows need a control port, or the Playwright session used for proxied profiles."""
        return bool(self.debug_port or core.build_proxy(self.proxy_item))

    @staticmethod
    def _probe_ws_endpoint(port: int | None, timeout: float = 4.0) -> str | None:
        if not port:
            return None
        deadline = time.time() + timeout
        url = f"http://127.0.0.1:{port}/json/version"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while time.time() < deadline:
            try:
                with opener.open(url, timeout=0.6) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    ws = data.get("webSocketDebuggerUrl")
                    if ws:
                        return str(ws)
            except Exception:
                time.sleep(0.15)
        return None

    def stop(self) -> None:
        self.stop_event.set()

    def submit_workflow(
        self,
        steps: list[dict],
        variables: dict[str, Any] | None = None,
        *,
        done_event: threading.Event | None = None,
        result_box: dict[str, Any] | None = None,
    ) -> None:
        self.workflow_queue.put({
            "steps": json.loads(json.dumps(steps)),
            "variables": json.loads(json.dumps(variables)) if variables else None,
            "done_event": done_event,
            "result_box": result_box,
        })

    def submit_workflow_sync(
        self,
        steps: list[dict],
        variables: dict[str, Any] | None = None,
        *,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        done = threading.Event()
        result_box: dict[str, Any] = {}
        self.submit_workflow(steps, variables=variables, done_event=done, result_box=result_box)
        if not done.wait(timeout=max(1.0, float(timeout))):
            raise TimeoutError(f"Workflow execution timed out after {timeout}s")
        return result_box

    @staticmethod
    def _close_standalone_browser(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        if os.name == "nt":
            user32 = ctypes.windll.user32
            target_pid = process.pid

            @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            def close_window(hwnd, _lparam):
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value == target_pid and user32.IsWindowVisible(hwnd):
                    user32.PostMessageW(hwnd, 0x0010, 0, 0)
                return True

            user32.EnumWindows(close_window, 0)
        try:
            process.wait(timeout=10)
            return
        except subprocess.TimeoutExpired:
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    @staticmethod
    def _normalize_ws_endpoint(ws: str | None, port: int | None) -> str | None:
        if not ws or not port:
            return ws
        parsed = urllib.parse.urlparse(str(ws))
        return f"ws://127.0.0.1:{int(port)}{parsed.path or ''}"

    def _run_standalone(self, profile_id: str, folder: Path) -> None:
        import duzk_engine

        info = core.resolve_browser_binary()
        binary = Path(info.get("binary_path") or "")
        if not binary.is_file():
            raise RuntimeError("Không tìm thấy lõi Chromium để mở hồ sơ.")
        core.sync_profile_bookmarks(folder, self.profile.get("bookmarks") or None)
        locale = self.profile.get("locale") or "vi-VN"
        timezone = self.profile.get("timezone") or "Asia/Ho_Chi_Minh"
        urls = core.safe_launch_urls(
            [self.profile.get("home_url"), *(self.profile.get("start_pages") or [])]
        )
        active_kind = str(info.get("kind") or duzk_engine.DEFAULT_ENGINE_KIND)
        adapter = duzk_engine.get_adapter(active_kind)
        command = [
            str(binary),
            f"--user-data-dir={folder}",
            "--no-first-run",
            "--no-default-browser-check",
            "--new-window",
            *core.secure_browser_args(self.profile["fingerprint_seed"], self.profile),
            *adapter.build_locale_timezone_args(locale, timezone),
        ]
        if os.name == "nt":
            command.extend([
                "--ignore-gpu-blocklist",
                "--disable-features=AutoDeElevate",
                "--edge-skip-compat-layer-relaunch",
            ])
        if self.debug_port:
            command.extend([
                f"--remote-debugging-port={self.debug_port}",
                "--remote-debugging-address=127.0.0.1",
            ])
        extension_paths = core.launch_extension_paths(self.profile)
        bridge_dir = duzk_engine.ensure_runtime_bridge_extension(
            folder,
            int(self.profile["fingerprint_seed"]),
            self.profile,
            engine_kind=active_kind,
        )
        if bridge_dir is not None:
            extension_paths = [str(bridge_dir), *extension_paths]
        if extension_paths:
            joined = ",".join(extension_paths)
            command.extend([f"--disable-extensions-except={joined}", f"--load-extension={joined}"])
        command.extend(urls)
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = subprocess.Popen(command, creationflags=creationflags)
        self.process_pid = int(process.pid)
        if self.debug_port:
            self.ws_endpoint = self._normalize_ws_endpoint(
                self._probe_ws_endpoint(self.debug_port), self.debug_port
            )
        self.ready_event.set()
        self.events.put(
            (
                "started",
                profile_id,
                {
                    "opened_at": datetime.now().isoformat(timespec="seconds"),
                    "debug_port": self.debug_port,
                    "ws_endpoint": self.ws_endpoint,
                },
            )
        )
        self.events.put(("log", profile_id, "Chế độ trình duyệt độc lập: tab mới chạy trực tiếp trong Chromium."))
        try:
            while not self.stop_event.wait(0.6):
                if process.poll() is not None:
                    break
                try:
                    payload = self.workflow_queue.get_nowait()
                except queue.Empty:
                    payload = None
                if not payload:
                    continue
                wf_steps = payload["steps"] if isinstance(payload, dict) else payload
                wf_vars = core.profile_workflow_variables(
                    self.profile, payload.get("variables") if isinstance(payload, dict) else None
                )
                done_event = payload.get("done_event") if isinstance(payload, dict) else None
                result_box = payload.get("result_box") if isinstance(payload, dict) else None
                wf_logs: list[str] = []

                def _log_step(msg: str) -> None:
                    wf_logs.append(msg)
                    self.events.put(("log", profile_id, msg))

                if self.debug_port:
                    try:
                        from playwright.sync_api import sync_playwright
                        import duzk_engine

                        with sync_playwright() as pw:
                            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{self.debug_port}")
                            try:
                                h_mode = str(self.profile.get("humanize_mode") or "default").strip().lower()
                                if h_mode in ("default", "careful"):
                                    with suppress(Exception):
                                        duzk_engine.humanize_browser(browser, human_preset=h_mode)
                                ctx = browser.contexts[0] if browser.contexts else browser.new_context()
                                active = ctx.pages[-1] if ctx.pages else ctx.new_page()
                                result = workflow_core.execute_playwright_workflow(
                                    active,
                                    wf_steps,
                                    on_log=_log_step,
                                    stop_event=self.stop_event,
                                    screenshot_dir=core.DATA_ROOT / "screenshots" / profile_id,
                                    variables=wf_vars,
                                )
                                if result.get("ok"):
                                    self.events.put(("log", profile_id, f"Đã hoàn tất quy trình {result.get('completed', len(wf_steps))} bước (CDP)"))
                                else:
                                    self.events.put(("log", profile_id, f"Quy trình dừng/lỗi: {result.get('error', '')}"))
                                if result_box is not None:
                                    result_box.update(result)
                                    result_box["logs"] = wf_logs
                            finally:
                                with suppress(Exception):
                                    browser.close()
                                if done_event is not None:
                                    done_event.set()
                        continue
                    except Exception as exc:
                        self.events.put(("log", profile_id, f"CDP workflow fallback ({exc})"))
                completed = 0
                skipped: list[str] = []
                for step in wf_steps:
                    if self.stop_event.is_set():
                        break
                    action = step.get("action")
                    if action in ("goto", "open_url"):
                        try:
                            url = core.normalize_url(
                                workflow_core.substitute_variables(step["url"], wf_vars)
                            )
                        except ValueError as exc:
                            skipped.append(str(action))
                            self.events.put(("log", profile_id, f"Bỏ qua URL không hợp lệ: {exc}"))
                            continue
                        subprocess.run(
                            [str(binary), f"--user-data-dir={folder}", url],
                            creationflags=creationflags,
                            timeout=15,
                            check=False,
                        )
                        completed += 1
                    elif action == "wait":
                        self.stop_event.wait(min(60.0, float(step.get("seconds", 3))))
                        completed += 1
                    else:
                        skipped.append(str(action))
                        self.events.put(
                            ("log", profile_id, f"Bỏ qua bước '{action}' (cần debug_port CDP hoặc Playwright).")
                        )
                if result_box is not None:
                    all_done = completed == len(wf_steps)
                    result_box.setdefault("ok", all_done)
                    result_box.setdefault("completed", completed)
                    if not all_done:
                        result_box.setdefault(
                            "error",
                            "Không chạy được bước: " + ", ".join(skipped) if skipped else "Quy trình bị dừng",
                        )
                    result_box.setdefault("total", len(wf_steps))
                    result_box["logs"] = wf_logs
                if done_event is not None:
                    done_event.set()
        finally:
            self._close_standalone_browser(process)

    def run(self) -> None:
        profile_id = self.profile["id"]
        context = None
        lock = core.ProfileLock(core.profile_folder(profile_id))
        try:
            self.events.put(("state", profile_id, {"state": "Kiểm tra"}))
            proxy = core.build_proxy(self.proxy_item)
            health = self.proxy_item.get("health", {})
            if proxy and (
                not health.get("ok")
                or not health.get("checked_at")
                or time.time()
                - datetime.fromisoformat(health["checked_at"]).timestamp()
                > 1800
            ):
                health = core.test_proxy(self.proxy_item)
                self.events.put(("health", profile_id, health))

            warnings = core.geo_warnings(self.profile, health) if proxy else []
            if warnings:
                self.events.put(("warning", profile_id, "\n".join(warnings)))

            lock.acquire()
            self.events.put(("state", profile_id, {"state": "Đang mở"}))
            if not proxy:
                self._run_standalone(profile_id, core.profile_folder(profile_id))
                return
            from duzk_engine import launch_persistent_context, pump_session

            folder = core.profile_folder(profile_id)
            core.sync_profile_bookmarks(folder, self.profile.get("bookmarks") or None)
            context = launch_persistent_context(
                folder,
                **core.build_profile_launch_kwargs(
                    self.profile, proxy, headless=False, debug_port=self.debug_port
                ),
            )
            page = context.pages[0] if context.pages else context.new_page()
            if self.debug_port:
                self.ws_endpoint = self._normalize_ws_endpoint(
                    self._probe_ws_endpoint(self.debug_port), self.debug_port
                )
            self.ready_event.set()
            self.events.put(
                (
                    "started",
                    profile_id,
                    {
                        "opened_at": datetime.now().isoformat(timespec="seconds"),
                        "debug_port": self.debug_port,
                        "ws_endpoint": self.ws_endpoint,
                    },
                )
            )
            urls = core.safe_launch_urls(
                [self.profile.get("home_url"), *(self.profile.get("start_pages") or [])]
            )
            for index, url in enumerate(urls):
                target = page if index == 0 else context.new_page()
                try:
                    target.goto(url, wait_until="domcontentloaded", timeout=30_000)
                except Exception as exc:
                    self.events.put(("log", profile_id, f"Không tải được {url}: {exc}"))

            while pump_session(context, self.stop_event, 0.6):
                try:
                    payload = self.workflow_queue.get_nowait()
                except queue.Empty:
                    payload = None
                if payload:
                    wf_steps = payload["steps"] if isinstance(payload, dict) else payload
                    wf_vars = core.profile_workflow_variables(
                        self.profile, payload.get("variables") if isinstance(payload, dict) else None
                    )
                    done_event = payload.get("done_event") if isinstance(payload, dict) else None
                    result_box = payload.get("result_box") if isinstance(payload, dict) else None
                    wf_logs: list[str] = []

                    def _log_ctx_step(msg: str) -> None:
                        wf_logs.append(msg)
                        self.events.put(("log", profile_id, msg))

                    try:
                        active = context.pages[-1]
                        result = workflow_core.execute_playwright_workflow(
                            active,
                            wf_steps,
                            on_log=_log_ctx_step,
                            stop_event=self.stop_event,
                            screenshot_dir=core.DATA_ROOT / "screenshots" / profile_id,
                            variables=wf_vars,
                        )
                        if result.get("ok"):
                            self.events.put(("log", profile_id, f"Đã hoàn tất quy trình {result.get('completed', len(wf_steps))} bước"))
                        else:
                            self.events.put(("log", profile_id, f"Quy trình dừng/lỗi: {result.get('error', '')}"))
                        if result_box is not None:
                            result_box.update(result)
                            result_box["logs"] = wf_logs
                    except Exception as exc:
                        self.events.put(("log", profile_id, f"Quy trình cục bộ gặp lỗi: {exc}"))
                        if result_box is not None:
                            result_box.update({"ok": False, "error": str(exc), "logs": wf_logs})
                    finally:
                        if done_event is not None:
                            done_event.set()
        except Exception as exc:
            self.start_error = str(exc)
            self.ready_event.set()
            core.audit(
                "browser.worker_traceback",
                profile_id=profile_id,
                profile_name=self.profile.get("name", ""),
                detail=traceback.format_exc()[-6000:],
                status="error",
            )
            self.events.put(("error", profile_id, str(exc)))
        finally:
            self.ready_event.set()
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
            lock.release()
            self.events.put(
                (
                    "stopped",
                    profile_id,
                    {"closed_at": datetime.now().isoformat(timespec="seconds")},
                )
            )
