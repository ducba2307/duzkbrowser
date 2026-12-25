"""Zero-dependency MCP (Model Context Protocol) stdio server for CloakBrowserApp.

Supports Hybrid operation:
- When the CloakBrowser Manager GUI is running (LocalAPIServer on 127.0.0.1),
  routes lifecycle and store operations over HTTP Bearer API (bypassing system
  HTTP proxies for loopback) so GUI and AI agents share live sessions.
- When the GUI is closed, falls back transparently to direct ProfileStore,
  ProxyStore, ContentStore, AffiliateLinkStore, and standalone CloakBrowser
  subprocesses with --remote-debugging-port enabled.
- Connects directly via Playwright CDP for fast token-efficient DOM snapshots,
  JS evaluation, element interaction, tab control, synchronous workflows, and
  base64 screenshots.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager, suppress
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

import account_discovery
import account_vault
import analytics_core
import api_server
import content_affiliate
import creator_ops
import manager_core as core
import warmup_presets
import workflow_core

# Never log to stdout; stdout is reserved strictly for MCP JSON-RPC frames.
logger = logging.getLogger("cloak_mcp")
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stderr)
    _handler.setFormatter(logging.Formatter("[cloak-mcp] %(levelname)s: %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)

MCP_PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")


def _safe_unprotect(value: str) -> str:
    if not value:
        return ""
    try:
        return core.unprotect_secret(value)
    except Exception:
        return value


def _no_proxy_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _serialize_profile_for_mcp(profile: dict[str, Any], *, include_secrets: bool = False) -> dict[str, Any]:
    """Return profile dict; decrypts vault fields when full details are requested."""
    out = dict(profile)
    if include_secrets:
        secrets = account_vault.read_account_secrets(profile, decrypt_fn=_safe_unprotect)
        out["account_password"] = secrets.get("account_password", "")
        out["account_2fa_secret"] = secrets.get("account_2fa_secret", "")
    return out


class StandaloneBrowserManager:
    """Manages CloakBrowser child processes when GUI LocalAPIServer is offline.

    Thread-safe and fail-closed on proxy misconfiguration:
    - Profiles without proxy launch via raw Chromium binary subprocess.
    - Unauthenticated proxies pass ``--proxy-server=<server>`` directly.
    - Authenticated proxies launch via ``cloakbrowser.launch_persistent_context``
      on a background daemon thread exposing ``--remote-debugging-port``.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._procs: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _probe_ws_endpoint(port: int, timeout: float = 12.0) -> str | None:
        opener = _no_proxy_opener()
        deadline = time.time() + timeout
        url = f"http://127.0.0.1:{port}/json/version"
        while time.time() < deadline:
            with suppress(Exception):
                with opener.open(url, timeout=0.8) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    ws = payload.get("webSocketDebuggerUrl")
                    if ws:
                        return str(ws)
            time.sleep(0.2)
        return None

    @staticmethod
    def _resolve_proxy(profile: dict[str, Any], proxy_item: dict[str, Any] | None) -> str | None:
        pid_ref = str(profile.get("proxy_id") or "").strip()
        raw_server = str(profile.get("proxy_server") or "").strip()
        if pid_ref:
            if not proxy_item:
                raise RuntimeError(
                    f"Hồ sơ tham chiếu proxy_id='{pid_ref}' nhưng không tìm thấy trong ProxyStore; từ chối mở trực tiếp để tránh lộ IP thật."
                )
            built = core.build_proxy(proxy_item)
            if not built:
                raise RuntimeError(
                    f"Proxy '{proxy_item.get('name') or pid_ref}' không hợp lệ; từ chối mở trực tiếp để tránh lộ IP thật."
                )
            return built
        if raw_server:
            built = core.build_proxy(profile)
            if not built:
                raise RuntimeError("proxy_server của hồ sơ không hợp lệ; từ chối mở trực tiếp để tránh lộ IP thật.")
            return built
        return None

    def is_running(self, profile_id: str) -> bool:
        with self._lock:
            entry = self._procs.get(profile_id)
            if not entry:
                return False
            proc = entry.get("proc")
            thread = entry.get("thread")
            if proc is not None and proc.poll() is not None:
                self._procs.pop(profile_id, None)
                return False
            if thread is not None and not thread.is_alive():
                self._procs.pop(profile_id, None)
                return False
            return True

    def get_connection(self, profile_id: str) -> tuple[int | None, str | None]:
        if not self.is_running(profile_id):
            return None, None
        with self._lock:
            entry = self._procs.get(profile_id) or {}
            return entry.get("port"), entry.get("ws")

    def running_ids(self) -> list[str]:
        with self._lock:
            keys = list(self._procs.keys())
        return [pid for pid in keys if self.is_running(pid)]

    def start(
        self,
        profile: dict[str, Any],
        *,
        proxy_item: dict[str, Any] | None = None,
        debug_port: int | None = None,
        headless: bool = False,
        start_url: str | None = None,
    ) -> dict[str, Any]:
        pid = str(profile["id"])
        if self.is_running(pid):
            port, ws = self.get_connection(pid)
            return {
                "ok": True,
                "profile_id": pid,
                "debug_port": port,
                "debug_address": f"127.0.0.1:{port}" if port else None,
                "ws_endpoint": ws,
                "already_running": True,
            }

        proxy = self._resolve_proxy(profile, proxy_item)
        folder = core.profile_folder(pid)
        folder.mkdir(parents=True, exist_ok=True)
        core.sync_profile_bookmarks(folder, profile.get("bookmarks") or None)

        profile_lock = core.ProfileLock(folder)
        profile_lock.acquire()

        port = int(debug_port) if debug_port else api_server.find_free_port()
        locale = profile.get("locale") or "vi-VN"
        timezone = profile.get("timezone") or "Asia/Ho_Chi_Minh"
        urls = [start_url] if start_url else [profile.get("home_url") or core.DEFAULT_HOME, *(profile.get("start_pages") or [])]
        urls = [str(u).strip() for u in urls if str(u or "").strip()]
        extension_paths = [
            str(Path(path))
            for path in (profile.get("extensions") or [])
            if Path(path).is_dir()
        ]

        # Authenticated proxy requires Playwright/duzk_engine context to inject creds safely
        proxy_parsed = urllib.parse.urlparse(proxy) if proxy else None
        if proxy and proxy_parsed is not None and (proxy_parsed.username or proxy_parsed.password):
            ready = threading.Event()
            stop_evt = threading.Event()
            state: dict[str, Any] = {"ws": None, "error": None}

            def _pw_worker() -> None:
                ctx = None
                try:
                    import duzk_engine
                    import fingerprint_pool

                    extra_args = list(core.secure_browser_args(int(profile["fingerprint_seed"]), profile))
                    extra_args.extend(
                        [
                            f"--remote-debugging-port={port}",
                            "--remote-debugging-address=127.0.0.1",
                        ]
                    )
                    auto_geo = bool(profile.get("auto_geo", True))
                    h_mode = str(profile.get("humanize_mode") or "default").strip().lower()
                    use_humanize = h_mode in ("default", "careful")
                    mobile_kwargs = fingerprint_pool.get_mobile_context_kwargs(profile)
                    ctx = duzk_engine.launch_persistent_context(
                        folder,
                        headless=bool(headless),
                        proxy=proxy,
                        geoip=auto_geo,
                        geoip_strict=False,
                        stealth_args=False,
                        chromium_sandbox=True,
                        locale=None if auto_geo else locale,
                        timezone=None if auto_geo else timezone,
                        humanize=use_humanize,
                        human_preset=h_mode if use_humanize else "default",
                        extension_paths=extension_paths or None,
                        args=extra_args,
                        **mobile_kwargs,
                    )
                    state["ws"] = self._normalize_ws(self._probe_ws_endpoint(port, timeout=15.0), port)
                    ready.set()
                    page = ctx.pages[0] if ctx.pages else ctx.new_page()
                    for idx, u in enumerate(urls):
                        target = page if idx == 0 else ctx.new_page()
                        with suppress(Exception):
                            target.goto(u, wait_until="domcontentloaded", timeout=30000)
                    while not stop_evt.wait(0.5):
                        try:
                            if not ctx.pages:
                                break
                        except Exception:
                            break
                except Exception as exc:
                    state["error"] = str(exc)
                    ready.set()
                finally:
                    if ctx is not None:
                        with suppress(Exception):
                            ctx.close()
                    with suppress(Exception):
                        profile_lock.release()

            worker_thread = threading.Thread(target=_pw_worker, name=f"mcp-browser-{pid[:8]}", daemon=True)
            worker_thread.start()
            ready.wait(timeout=25.0)
            if state.get("error"):
                with suppress(Exception):
                    profile_lock.release()
                raise RuntimeError(f"Không thể khởi chạy hồ sơ qua proxy: {state['error']}")
            with self._lock:
                self._procs[pid] = {
                    "proc": None,
                    "thread": worker_thread,
                    "stop_event": stop_evt,
                    "lock": profile_lock,
                    "port": port,
                    "ws": state.get("ws"),
                    "proxy_used": True,
                }
            return {
                "ok": True,
                "profile_id": pid,
                "debug_port": port,
                "debug_address": f"127.0.0.1:{port}",
                "ws_endpoint": state.get("ws"),
                "proxy_used": True,
            }

        try:
            import duzk_engine

            info = core.resolve_browser_binary()
            binary = Path(info.get("binary_path") or "")
            if not binary.is_file():
                raise RuntimeError("Không tìm thấy lõi Chromium DuzkBrowser để mở hồ sơ.")

            extra_args = list(core.secure_browser_args(int(profile["fingerprint_seed"]), profile))
            if proxy and bool(profile.get("auto_geo", True)):
                geo_tz, geo_locale, exit_ip = duzk_engine.maybe_resolve_geoip(
                    True, proxy, None, None, extra_args, strict=False, timeout=5.0
                )
                if geo_tz:
                    timezone = geo_tz
                if geo_locale:
                    locale = geo_locale
                if exit_ip and not any(a.startswith("--fingerprint-webrtc-ip") for a in extra_args):
                    extra_args.append(f"--fingerprint-webrtc-ip={exit_ip}")

            adapter = duzk_engine.get_adapter(str(info.get("kind") or duzk_engine.DEFAULT_ENGINE_KIND))
            command = [
                str(binary),
                f"--user-data-dir={folder}",
                "--no-first-run",
                "--no-default-browser-check",
                "--new-window",
                *extra_args,
                *adapter.build_locale_timezone_args(locale, timezone),
                f"--remote-debugging-port={port}",
                "--remote-debugging-address=127.0.0.1",
            ]
            if proxy:
                command.append(f"--proxy-server={proxy}")
            if headless:
                command.append("--headless=new")
            if os.name == "nt":
                command.append("--ignore-gpu-blocklist")

            if extension_paths:
                joined = ",".join(extension_paths)
                command.extend([f"--disable-extensions-except={joined}", f"--load-extension={joined}"])
            command.extend(urls)

            creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proc = subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            ws = self._normalize_ws(self._probe_ws_endpoint(port, timeout=15.0), port)
            if not ws and proc.poll() is not None:
                raise RuntimeError(f"Chromium thoát sớm với mã {proc.returncode}")
            with self._lock:
                self._procs[pid] = {
                    "proc": proc,
                    "thread": None,
                    "stop_event": None,
                    "lock": profile_lock,
                    "port": port,
                    "ws": ws,
                    "proxy_used": bool(proxy),
                }
            return {
                "ok": True,
                "profile_id": pid,
                "debug_port": port,
                "debug_address": f"127.0.0.1:{port}",
                "ws_endpoint": ws,
                "proxy_used": bool(proxy),
            }
        except Exception:
            with suppress(Exception):
                profile_lock.release()
            raise

    @staticmethod
    def _normalize_ws(ws: str | None, port: int) -> str | None:
        if not ws:
            return ws
        parsed = urllib.parse.urlparse(ws)
        path = parsed.path or ""
        return f"ws://127.0.0.1:{int(port)}{path}"

    def stop(self, profile_id: str, timeout: float = 6.0) -> bool:
        with self._lock:
            entry = self._procs.pop(profile_id, None)
        if not entry:
            return False
        lock_obj = entry.get("lock")
        try:
            stop_evt = entry.get("stop_event")
            thread = entry.get("thread")
            if stop_evt is not None:
                stop_evt.set()
                if thread is not None and thread.is_alive():
                    thread.join(timeout=timeout)
                return True
            proc = entry.get("proc")
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
            return True
        finally:
            if lock_obj is not None:
                with suppress(Exception):
                    lock_obj.release()


class CdpPageController:
    """Direct Playwright CDP automation & LLM-friendly data extraction."""

    _SNAPSHOT_JS = """(opts) => {
        const maxText = opts.maxText || 4000;
        const maxLinks = opts.maxLinks || 30;
        const maxInteractive = opts.maxInteractive || 45;
        const clean = (s) => String(s || '').replace(/\\s+/g, ' ').trim();
        const isVisible = (el) => {
            if (!el) return false;
            const style = window.getComputedStyle(el);
            if (!style || style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) return false;
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
        };
        const cssPath = (el) => {
            if (!el || el.nodeType !== 1) return '';
            if (el.id && /^[A-Za-z_][A-Za-z0-9_:-]*$/.test(el.id)) return '#' + el.id;
            const nameAttr = el.getAttribute('name');
            if (nameAttr && ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)) {
                return el.tagName.toLowerCase() + '[name="' + nameAttr.replace(/"/g, '\\\\"') + '"]';
            }
            const aria = el.getAttribute('aria-label');
            if (aria && aria.length <= 60) {
                return el.tagName.toLowerCase() + '[aria-label="' + aria.replace(/"/g, '\\\\"') + '"]';
            }
            const parts = [];
            let cur = el;
            while (cur && cur.nodeType === 1 && parts.length < 4) {
                let seg = cur.tagName.toLowerCase();
                if (cur.id && /^[A-Za-z_][A-Za-z0-9_:-]*$/.test(cur.id)) {
                    parts.unshift('#' + cur.id);
                    break;
                }
                const parent = cur.parentElement;
                if (parent) {
                    const sibs = Array.from(parent.children).filter(c => c.tagName === cur.tagName);
                    if (sibs.length > 1) {
                        seg += ':nth-of-type(' + (sibs.indexOf(cur) + 1) + ')';
                    }
                }
                parts.unshift(seg);
                cur = parent;
            }
            return parts.join(' > ');
        };

        const bodyText = clean(document.body ? document.body.innerText : '');
        const text = bodyText.length > maxText ? bodyText.slice(0, maxText) + ' ...[truncated]' : bodyText;

        const links = [];
        if (opts.includeLinks) {
            for (const a of document.querySelectorAll('a[href]')) {
                if (links.length >= maxLinks) break;
                const href = a.href || '';
                if (!href || href.startsWith('javascript:')) continue;
                const t = clean(a.innerText || a.getAttribute('aria-label') || a.title || '');
                links.push({ text: t.slice(0, 100), href });
            }
        }

        const interactive = [];
        if (opts.includeInteractive) {
            const nodes = document.querySelectorAll('button, a[href], input, textarea, select, [role="button"], [role="textbox"], [contenteditable="true"]');
            for (const el of nodes) {
                if (interactive.length >= maxInteractive) break;
                if (!isVisible(el)) continue;
                interactive.push({
                    idx: interactive.length,
                    tag: el.tagName.toLowerCase(),
                    type: el.getAttribute('type') || undefined,
                    role: el.getAttribute('role') || undefined,
                    text: clean(el.innerText || el.value || '').slice(0, 80) || undefined,
                    placeholder: el.getAttribute('placeholder') || undefined,
                    aria_label: el.getAttribute('aria-label') || undefined,
                    selector: cssPath(el),
                });
            }
        }

        return {
            url: window.location.href,
            title: document.title || '',
            visible_text: text,
            text_length: bodyText.length,
            links,
            interactive,
        };
    }"""

    @staticmethod
    def _endpoint_for(debug_port: int | None, ws_endpoint: str | None) -> str:
        if ws_endpoint:
            return ws_endpoint
        if debug_port:
            return f"http://127.0.0.1:{int(debug_port)}"
        raise ValueError("Hồ sơ chưa mở hoặc thiếu debug_port / ws_endpoint.")

    @staticmethod
    def _pick_page(browser: Any, tab_index: int | None = None) -> tuple[Any, list[Any]]:
        contexts = list(browser.contexts or [])
        if not contexts:
            raise RuntimeError("Không tìm thấy BrowserContext đang mở qua CDP.")
        ctx = contexts[0]
        pages = list(ctx.pages or [])
        if not pages:
            pages = [ctx.new_page()]
        if tab_index is None:
            page = pages[-1]
        else:
            idx = int(tab_index)
            if idx < 0 or idx >= len(pages):
                raise IndexError(f"tab_index={idx} nằm ngoài phạm vi 0..{len(pages) - 1}")
            page = pages[idx]
        return page, pages

    @contextmanager
    def _cdp_browser(self, debug_port: int | None, ws_endpoint: str | None, *, retries: int = 2):
        from playwright.sync_api import sync_playwright

        endpoint = self._endpoint_for(debug_port, ws_endpoint)
        last_err: Exception | None = None
        for attempt in range(max(1, int(retries))):
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.connect_over_cdp(endpoint)
                    yield browser
                    return
            except Exception as exc:
                last_err = exc
                if attempt + 1 < retries:
                    time.sleep(0.35)
        assert last_err is not None
        raise last_err

    def navigate(
        self,
        *,
        debug_port: int | None,
        ws_endpoint: str | None,
        url: str,
        tab_index: int | None = None,
        new_tab: bool = False,
        wait_until: str = "domcontentloaded",
        timeout_ms: int = 30000,
    ) -> dict[str, Any]:
        target_url = str(url or "").strip()
        if not target_url:
            raise ValueError("Thiếu tham số url.")
        if "://" not in target_url and not target_url.startswith("about:"):
            target_url = "https://" + target_url

        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            page, pages = self._pick_page(browser, tab_index=tab_index)
            if new_tab:
                page = browser.contexts[0].new_page()
                pages = list(browser.contexts[0].pages)
            page.goto(target_url, wait_until=wait_until or "domcontentloaded", timeout=int(timeout_ms))
            return {
                "ok": True,
                "url": page.url,
                "title": page.title(),
                "tab_index": pages.index(page) if page in pages else len(pages) - 1,
                "tabs_count": len(browser.contexts[0].pages),
            }

    def snapshot(
        self,
        *,
        debug_port: int | None,
        ws_endpoint: str | None,
        tab_index: int | None = None,
        max_text_chars: int = 4000,
        include_links: bool = True,
        include_interactive: bool = True,
        max_links: int = 30,
        max_interactive: int = 45,
    ) -> dict[str, Any]:
        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            page, pages = self._pick_page(browser, tab_index=tab_index)
            data = page.evaluate(
                self._SNAPSHOT_JS,
                {
                    "maxText": int(max_text_chars),
                    "includeLinks": bool(include_links),
                    "includeInteractive": bool(include_interactive),
                    "maxLinks": int(max_links),
                    "maxInteractive": int(max_interactive),
                },
            )
            data["ok"] = True
            data["tab_index"] = pages.index(page) if page in pages else 0
            data["tabs_count"] = len(pages)
            return data

    def eval_js(
        self,
        *,
        debug_port: int | None,
        ws_endpoint: str | None,
        script: str,
        arg: Any = None,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        raw_script = str(script or "").strip()
        if not raw_script:
            raise ValueError("Thiếu script JavaScript.")
        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            page, _ = self._pick_page(browser, tab_index=tab_index)
            result = page.evaluate(raw_script, arg) if arg is not None else page.evaluate(raw_script)
            return {
                "ok": True,
                "url": page.url,
                "result": result,
            }

    def interact(
        self,
        *,
        debug_port: int | None,
        ws_endpoint: str | None,
        action: str,
        selector: str = "",
        text: str = "",
        key: str = "",
        delta_y: int = 600,
        timeout_ms: int = 15000,
        clear_first: bool = True,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        act = str(action or "").strip().lower()
        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            page, _ = self._pick_page(browser, tab_index=tab_index)
            if act == "click":
                page.locator(selector).first.click(timeout=int(timeout_ms))
            elif act in ("type", "fill"):
                loc = page.locator(selector).first
                if clear_first:
                    loc.fill(text, timeout=int(timeout_ms))
                else:
                    loc.type(text, delay=35, timeout=int(timeout_ms))
            elif act == "press":
                if selector:
                    page.locator(selector).first.press(key or "Enter", timeout=int(timeout_ms))
                else:
                    page.keyboard.press(key or "Enter")
            elif act == "hover":
                page.locator(selector).first.hover(timeout=int(timeout_ms))
            elif act == "select":
                page.locator(selector).first.select_option(text, timeout=int(timeout_ms))
            elif act == "scroll":
                page.mouse.wheel(0, int(delta_y))
            elif act == "wait_for_selector":
                page.wait_for_selector(selector, timeout=int(timeout_ms))
            elif act == "wait_for_text":
                page.get_by_text(text).first.wait_for(state="visible", timeout=int(timeout_ms))
            else:
                raise ValueError(
                    "action không hợp lệ. Hỗ trợ: click, type, fill, press, hover, select, scroll, wait_for_selector, wait_for_text"
                )
            return {"ok": True, "action": act, "url": page.url, "title": page.title()}

    def screenshot(
        self,
        *,
        profile_id: str,
        debug_port: int | None,
        ws_endpoint: str | None,
        full_page: bool = False,
        return_base64: bool = True,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        out_dir = core.DATA_ROOT / "screenshots"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        target = out_dir / f"mcp_{profile_id[:8]}_{stamp}.png"

        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            page, _ = self._pick_page(browser, tab_index=tab_index)
            raw_bytes = page.screenshot(path=str(target), full_page=bool(full_page))
            payload: dict[str, Any] = {
                "ok": True,
                "path": str(target),
                "url": page.url,
                "title": page.title(),
                "bytes": len(raw_bytes),
            }
            if return_base64:
                payload["base64_png"] = base64.b64encode(raw_bytes).decode("ascii")
            return payload

    def tabs(
        self,
        *,
        debug_port: int | None,
        ws_endpoint: str | None,
        action: str = "list",
        tab_index: int | None = None,
        url: str = "",
    ) -> dict[str, Any]:
        act = str(action or "list").strip().lower()
        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            ctx = browser.contexts[0]
            pages = list(ctx.pages or [])
            if act == "new":
                page = ctx.new_page()
                if url:
                    target_url = url if "://" in url else f"https://{url}"
                    page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
                pages = list(ctx.pages)
            elif act == "switch":
                page, _ = self._pick_page(browser, tab_index=tab_index)
                page.bring_to_front()
            elif act == "close":
                page, _ = self._pick_page(browser, tab_index=tab_index)
                page.close()
                pages = list(ctx.pages)
            elif act != "list":
                raise ValueError("action tab không hợp lệ. Hỗ trợ: list, new, switch, close")

            tab_list = []
            for idx, p in enumerate(pages):
                with suppress(Exception):
                    tab_list.append({"tab_index": idx, "url": p.url, "title": p.title()})
            return {"ok": True, "action": act, "tabs": tab_list, "count": len(tab_list)}


class HybridBackend:
    """Routes operations to live GUI LocalAPIServer when running, else standalone stores."""

    def __init__(
        self,
        *,
        api_config_loader: Any = core.load_api_config,
        profile_store_factory: Any = core.ProfileStore,
        proxy_store_factory: Any = core.ProxyStore,
        browser_manager: StandaloneBrowserManager | None = None,
        cdp: CdpPageController | None = None,
        data_root: Path | None = None,
    ) -> None:
        self._load_api_config = api_config_loader
        self._profile_store_factory = profile_store_factory
        self._proxy_store_factory = proxy_store_factory
        self.browser_manager = browser_manager or StandaloneBrowserManager()
        self.cdp = cdp or CdpPageController()
        self.data_root = Path(data_root) if data_root else core.DATA_ROOT
        self._opener = _no_proxy_opener()

    def _api_credentials(self) -> tuple[str, str]:
        cfg = self._load_api_config()
        port = int(cfg.get("port") or api_server.DEFAULT_PORT)
        token = str(cfg.get("token") or "").strip()
        return f"http://127.0.0.1:{port}", token

    def _api_request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        base_url, token = self._api_credentials()
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{base_url}{path}", data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {"ok": True}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="ignore")
            try:
                err_json = json.loads(raw) if raw else {}
                msg = err_json.get("error") or raw or str(exc)
            except Exception:
                msg = raw or str(exc)
            raise RuntimeError(f"HTTP {exc.code}: {msg}") from exc

    def gui_api_available(self) -> bool:
        try:
            res = self._api_request("GET", "/api/v1/health", timeout=0.8)
            return bool(res.get("ok"))
        except Exception:
            return False

    def mode(self) -> str:
        return "gui_api" if self.gui_api_available() else "standalone"

    def _list_all_profiles_raw(self) -> tuple[str, list[dict[str, Any]]]:
        if self.gui_api_available():
            res = self._api_request("GET", "/api/v2/profiles", timeout=8.0)
            return "gui_api", list(res.get("profiles") or [])
        store = self._profile_store_factory()
        items = []
        for p in store.profiles:
            pid = p["id"]
            running = self.browser_manager.is_running(pid)
            port, ws = self.browser_manager.get_connection(pid)
            items.append(
                {
                    "id": pid,
                    "name": p.get("name", ""),
                    "group": p.get("group", ""),
                    "tags": list(p.get("tags") or []),
                    "platform": p.get("platform", ""),
                    "account_status": p.get("account_status", ""),
                    "account_username": p.get("account_username", ""),
                    "account_email": p.get("account_email", ""),
                    "detected_summary": p.get("detected_summary", ""),
                    "detected_accounts": p.get("detected_accounts", {}),
                    "detected_searchable": p.get("detected_searchable", ""),
                    "proxy_id": p.get("proxy_id", ""),
                    "status": "running" if running else "stopped",
                    "debug_port": port,
                    "debug_address": f"127.0.0.1:{port}" if port else None,
                    "ws_endpoint": ws,
                }
            )
        return "standalone", items

    def resolve_profile_id(self, ref: str) -> str:
        """Resolve UUID, exact profile name, or unique email/@handle/UID match."""
        needle = str(ref or "").strip()
        if not needle:
            raise ValueError("Thiếu profile_id hoặc tên/tài khoản hồ sơ.")
        _, profiles = self._list_all_profiles_raw()
        for p in profiles:
            if p.get("id") == needle:
                return needle
        low = needle.lower()
        exact_name = [p for p in profiles if str(p.get("name") or "").strip().lower() == low]
        if len(exact_name) == 1:
            return str(exact_name[0]["id"])
        matches = []
        for p in profiles:
            hay = " ".join(
                [
                    str(p.get("name") or ""),
                    str(p.get("detected_summary") or ""),
                    str(p.get("detected_searchable") or ""),
                    str(p.get("account_username") or ""),
                    str(p.get("account_email") or ""),
                ]
            ).lower()
            if low in hay:
                matches.append(p)
        if len(matches) == 1:
            return str(matches[0]["id"])
        if len(matches) > 1:
            names = ", ".join(f"{m.get('name')} ({m.get('id')})" for m in matches[:5])
            raise ValueError(f"'{needle}' khớp nhiều hồ sơ: {names}. Hãy truyền đúng ID hoặc tên đầy đủ.")
        raise KeyError(f"Không tìm thấy hồ sơ '{needle}'.")

    # ---- Tool implementations ----

    def health_check(self) -> dict[str, Any]:
        if self.gui_api_available():
            v2 = self._api_request("GET", "/api/v2/health", timeout=5.0)
            return {"mode": "gui_api", **v2}
        store = self._profile_store_factory()
        binary = core.resolve_browser_binary()
        return {
            "ok": True,
            "mode": "standalone",
            "app_version": core.APP_VERSION,
            "total_profiles": len(store.profiles),
            "running_profiles": len(self.browser_manager.running_ids()),
            "browser_version": binary.get("version"),
            "browser_ready": bool(binary.get("binary_path")),
        }

    def find_profiles(
        self,
        *,
        query: str = "",
        platform: str = "",
        group: str = "",
        status: str = "",
        account: str = "",
        limit: int = 50,
    ) -> dict[str, Any]:
        mode, all_profiles = self._list_all_profiles_raw()
        qmap: dict[str, str] = {}
        if query:
            qmap["q"] = query
        if platform:
            qmap["platform"] = platform
        if group:
            qmap["group"] = group
        if status:
            qmap["status"] = status
        if account:
            qmap["account"] = account
        if limit:
            qmap["limit"] = str(int(limit))
        filtered = api_server._filter_profile_items(all_profiles, qmap) if qmap else all_profiles[: int(limit or 50)]
        return {"ok": True, "mode": mode, "count": len(filtered), "total": len(all_profiles), "profiles": filtered}

    def get_profile_detail(self, profile_ref: str) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            return self._api_request("GET", f"/api/v2/profiles/{urllib.parse.quote(pid)}", timeout=8.0)
        store = self._profile_store_factory()
        profile = store.get(pid)
        if not profile:
            raise KeyError(f"Profile '{pid}' not found")
        running = self.browser_manager.is_running(pid)
        port, ws = self.browser_manager.get_connection(pid)
        return {
            "ok": True,
            "mode": "standalone",
            "profile": _serialize_profile_for_mcp(profile, include_secrets=True),
            "running": running,
            "debug_port": port,
            "debug_address": f"127.0.0.1:{port}" if port else None,
            "ws_endpoint": ws,
        }

    def scan_accounts(self, profile_ref: str = "", *, deep_cdp: bool = False) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref) if profile_ref else ""
        if deep_cdp:
            if not pid:
                raise ValueError("deep_cdp=True yêu cầu chỉ định profile_id cụ thể.")
            detail = self.get_profile_detail(pid)
            profile = detail.get("profile") or {}
            port = detail.get("debug_port")
            pstore = self._proxy_store_factory()
            proxy_item = pstore.get(profile.get("proxy_id", "")) if profile.get("proxy_id") else None
            proxy_server = (proxy_item or profile).get("proxy_server") or None
            bver = str(core.resolve_browser_binary().get("version") or "").strip() or None
            res = account_discovery.deep_probe_profile_accounts(
                profile,
                profile_dir=core.profile_folder(pid),
                debug_port=port,
                proxy=proxy_server,
                browser_version=bver,
                args=core.secure_browser_args(int(profile["fingerprint_seed"]), profile) if not port else [],
            )
            self.update_profile(pid, res)
            return {"ok": True, "profile_id": pid, "deep_cdp": True, **res}

        if self.gui_api_available():
            body = {"profile_ids": [pid]} if pid else {}
            return self._api_request("POST", "/api/v2/profiles/scan-accounts", body=body, timeout=30.0)
        store = self._profile_store_factory()
        stats = core.scan_all_profiles_accounts(store, profile_ids=[pid] if pid else None)
        return {"ok": True, "mode": "standalone", **stats}

    def create_profile(self, fields: dict[str, Any]) -> dict[str, Any]:
        if self.gui_api_available():
            return self._api_request("POST", "/api/v2/profiles", body=fields, timeout=10.0)
        store = self._profile_store_factory()
        payload = dict(fields)
        account_vault.apply_account_fields(payload, payload, encrypt_fn=core.protect_secret)
        created = store.upsert(payload)
        return {"ok": True, "mode": "standalone", "profile": _serialize_profile_for_mcp(created, include_secrets=True)}

    def update_profile(self, profile_ref: str, fields: dict[str, Any]) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            return self._api_request("PATCH", f"/api/v2/profiles/{urllib.parse.quote(pid)}", body=fields, timeout=10.0)
        store = self._profile_store_factory()
        existing = store.get(pid)
        if not existing:
            raise KeyError(f"Profile '{pid}' not found")
        patch = dict(fields)
        patch.pop("id", None)
        patch.pop("fingerprint_seed", None)
        account_vault.apply_account_fields(patch, patch, encrypt_fn=core.protect_secret)
        patch["id"] = pid
        updated = store.upsert(patch)
        return {"ok": True, "mode": "standalone", "profile": _serialize_profile_for_mcp(updated, include_secrets=True)}

    def clone_profile(self, profile_ref: str, *, new_name: str = "") -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            res = self._api_request("POST", f"/api/v2/profiles/{urllib.parse.quote(pid)}/clone", body={}, timeout=10.0)
            cloned = res.get("profile") or {}
            if new_name and cloned.get("id"):
                return self.update_profile(cloned["id"], {"name": new_name})
            return res
        store = self._profile_store_factory()
        cloned = store.clone_config(pid)
        if new_name:
            cloned["name"] = new_name
            store.save()
        return {"ok": True, "mode": "standalone", "profile": _serialize_profile_for_mcp(cloned, include_secrets=True)}

    def delete_profile(self, profile_ref: str, *, permanent: bool = False) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            q = "?permanent=1" if permanent else ""
            return self._api_request("DELETE", f"/api/v2/profiles/{urllib.parse.quote(pid)}{q}", timeout=15.0)
        store = self._profile_store_factory()
        if self.browser_manager.is_running(pid):
            self.browser_manager.stop(pid)
        profile = store.get(pid)
        if not profile:
            raise KeyError(f"Profile '{pid}' not found")
        trash_path = ""
        if permanent:
            folder = core.profile_folder(pid)
            if folder.exists():
                import shutil
                shutil.rmtree(folder, ignore_errors=True)
        else:
            trash_path = str(core.move_profile_to_trash(profile))
        store.remove(pid)
        return {"ok": True, "mode": "standalone", "profile_id": pid, "permanent": permanent, "trash_path": trash_path}

    def get_2fa_otp(self, profile_ref: str) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            return self._api_request("GET", f"/api/v2/profiles/{urllib.parse.quote(pid)}/otp", timeout=5.0)
        store = self._profile_store_factory()
        profile = store.get(pid)
        if not profile:
            raise KeyError(f"Profile '{pid}' not found")
        secrets = account_vault.read_account_secrets(profile, decrypt_fn=_safe_unprotect)
        secret = secrets.get("account_2fa_secret", "").strip()
        if not secret:
            raise ValueError("Hồ sơ này chưa cấu hình 2FA secret.")
        otp, remaining = account_vault.generate_totp(secret)
        return {"ok": True, "profile_id": pid, "otp": otp, "seconds_remaining": remaining}

    def list_proxies(self) -> dict[str, Any]:
        if self.gui_api_available():
            return self._api_request("GET", "/api/v2/proxies", timeout=8.0)
        store = self._proxy_store_factory()
        out = []
        for item in store.proxies:
            rec = dict(item)
            if rec.get("proxy_password"):
                rec["proxy_password"] = _safe_unprotect(str(rec["proxy_password"]))
            out.append(rec)
        return {"ok": True, "mode": "standalone", "count": len(out), "proxies": out}

    def create_proxy(self, fields: dict[str, Any]) -> dict[str, Any]:
        if self.gui_api_available():
            return self._api_request("POST", "/api/v2/proxies", body=fields, timeout=8.0)
        store = self._proxy_store_factory()
        server = core.normalize_proxy_server(str(fields.get("proxy_server") or fields.get("server") or ""))
        if not server:
            raise ValueError("Thiếu proxy_server hợp lệ.")
        rec = store.upsert(
            {
                "name": str(fields.get("name") or server).strip(),
                "proxy_server": server,
                "proxy_username": str(fields.get("proxy_username") or fields.get("username") or "").strip(),
                "proxy_password": core.protect_secret(str(fields.get("proxy_password") or fields.get("password") or "")),
            }
        )
        return {"ok": True, "mode": "standalone", "proxy": rec}

    def test_proxy(self, proxy_id: str) -> dict[str, Any]:
        if self.gui_api_available():
            return self._api_request("POST", f"/api/v2/proxies/{urllib.parse.quote(proxy_id)}/test", body={}, timeout=25.0)
        store = self._proxy_store_factory()
        item = store.get(proxy_id)
        if not item:
            raise KeyError(f"Proxy '{proxy_id}' not found")
        health = core.test_proxy(item)
        item["health"] = health
        store.save()
        return {"ok": True, "mode": "standalone", "proxy_id": proxy_id, "health": health}

    def start_profile(
        self,
        profile_ref: str,
        *,
        debug_port: int | None = None,
        headless: bool = False,
        start_url: str | None = None,
    ) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            body: dict[str, Any] = {}
            if debug_port is not None:
                body["debug_port"] = int(debug_port)
            res = self._api_request("POST", f"/api/v1/profiles/{urllib.parse.quote(pid)}/start", body=body, timeout=35.0)
            if start_url and (res.get("debug_port") or res.get("ws_endpoint")):
                self.cdp.navigate(
                    debug_port=res.get("debug_port"),
                    ws_endpoint=res.get("ws_endpoint"),
                    url=start_url,
                )
            return res

        store = self._profile_store_factory()
        profile = store.get(pid)
        if not profile:
            raise KeyError(f"Profile '{pid}' not found")
        proxy_item = None
        if profile.get("proxy_id"):
            pstore = self._proxy_store_factory()
            proxy_item = pstore.get(str(profile["proxy_id"]))
        res = self.browser_manager.start(
            profile,
            proxy_item=proxy_item,
            debug_port=debug_port,
            headless=headless,
            start_url=start_url,
        )
        profile["last_opened_at"] = datetime.now().isoformat(timespec="seconds")
        store.save()
        return {"mode": "standalone", **res}

    def stop_profile(self, profile_ref: str) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            return self._api_request("POST", f"/api/v1/profiles/{urllib.parse.quote(pid)}/stop", body={}, timeout=15.0)
        stopped = self.browser_manager.stop(pid)
        store = self._profile_store_factory()
        profile = store.get(pid)
        if profile:
            with suppress(Exception):
                scanned = account_discovery.scan_profile_accounts(core.profile_folder(pid), profile=profile)
                profile.update(scanned)
            profile["last_closed_at"] = datetime.now().isoformat(timespec="seconds")
            store.save()
        return {"ok": True, "mode": "standalone", "profile_id": pid, "stopped": stopped}

    def _running_cdp_endpoint(self, profile_ref: str, *, auto_start: bool = False) -> tuple[str, int | None, str | None]:
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            st = self._api_request("GET", f"/api/v1/profiles/{urllib.parse.quote(pid)}/status", timeout=8.0)
            if st.get("running") and (st.get("debug_port") or st.get("ws_endpoint")):
                return pid, st.get("debug_port"), st.get("ws_endpoint")
            if auto_start:
                res = self.start_profile(pid)
                return pid, res.get("debug_port"), res.get("ws_endpoint")
            if st.get("running"):
                raise RuntimeError("Hồ sơ đang mở từ GUI không có debug_port. Hãy đóng và mở lại bằng start_profile.")
            raise RuntimeError(f"Hồ sơ '{pid}' chưa chạy. Hãy gọi start_profile trước (hoặc truyền auto_start=true).")

        port, ws = self.browser_manager.get_connection(pid)
        if port or ws:
            return pid, port, ws
        if auto_start:
            res = self.start_profile(pid)
            return pid, res.get("debug_port"), res.get("ws_endpoint")
        raise RuntimeError(f"Hồ sơ '{pid}' chưa chạy. Hãy gọi start_profile trước (hoặc truyền auto_start=true).")

    def get_cookies(self, profile_ref: str) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            return self._api_request("GET", f"/api/v1/profiles/{urllib.parse.quote(pid)}/cookies", timeout=25.0)
        port, _ = self.browser_manager.get_connection(pid)
        if port:
            cookies = core.export_profile_cookies_cdp(port)
        else:
            store = self._profile_store_factory()
            prof = store.get(pid)
            if not prof:
                raise KeyError(f"Profile '{pid}' not found")
            cookies = core.export_profile_cookies(prof)
        return {"ok": True, "mode": "standalone", "profile_id": pid, "cookies": cookies, "count": len(cookies)}

    def set_cookies(self, profile_ref: str, *, cookies: list[dict[str, Any]] | None = None, raw: str = "") -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            body = {"raw": raw} if raw else {"cookies": cookies or []}
            return self._api_request("POST", f"/api/v1/profiles/{urllib.parse.quote(pid)}/cookies", body=body, timeout=25.0)
        raw_text = raw if raw else json.dumps(cookies or [])
        port, _ = self.browser_manager.get_connection(pid)
        if port:
            res = core.import_profile_cookies_cdp(port, raw_text)
        else:
            store = self._profile_store_factory()
            prof = store.get(pid)
            if not prof:
                raise KeyError(f"Profile '{pid}' not found")
            res = core.import_profile_cookies(prof, raw_text)
        return {"ok": True, "mode": "standalone", "profile_id": pid, **res}

    def browser_navigate(self, profile_ref: str, *, url: str, tab_index: int | None = None, new_tab: bool = False, wait_until: str = "domcontentloaded", auto_start: bool = False) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=auto_start)
        return {"profile_id": pid, **self.cdp.navigate(debug_port=port, ws_endpoint=ws, url=url, tab_index=tab_index, new_tab=new_tab, wait_until=wait_until)}

    def browser_snapshot(
        self,
        profile_ref: str,
        *,
        tab_index: int | None = None,
        max_text_chars: int = 4000,
        include_links: bool = True,
        include_interactive: bool = True,
        auto_start: bool = False,
    ) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=auto_start)
        return {
            "profile_id": pid,
            **self.cdp.snapshot(
                debug_port=port,
                ws_endpoint=ws,
                tab_index=tab_index,
                max_text_chars=max_text_chars,
                include_links=include_links,
                include_interactive=include_interactive,
            ),
        }

    def browser_interact(
        self,
        profile_ref: str,
        *,
        action: str,
        selector: str = "",
        text: str = "",
        key: str = "",
        delta_y: int = 600,
        timeout_ms: int = 15000,
        clear_first: bool = True,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=False)
        return {
            "profile_id": pid,
            **self.cdp.interact(
                debug_port=port,
                ws_endpoint=ws,
                action=action,
                selector=selector,
                text=text,
                key=key,
                delta_y=delta_y,
                timeout_ms=timeout_ms,
                clear_first=clear_first,
                tab_index=tab_index,
            ),
        }

    def browser_eval_js(self, profile_ref: str, *, script: str, arg: Any = None, tab_index: int | None = None) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=False)
        return {"profile_id": pid, **self.cdp.eval_js(debug_port=port, ws_endpoint=ws, script=script, arg=arg, tab_index=tab_index)}

    def browser_screenshot(
        self,
        profile_ref: str,
        *,
        full_page: bool = False,
        return_base64: bool = True,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=False)
        return self.cdp.screenshot(
            profile_id=pid,
            debug_port=port,
            ws_endpoint=ws,
            full_page=full_page,
            return_base64=return_base64,
            tab_index=tab_index,
        )

    def browser_tabs(
        self,
        profile_ref: str,
        *,
        action: str = "list",
        tab_index: int | None = None,
        url: str = "",
    ) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=False)
        return {"profile_id": pid, **self.cdp.tabs(debug_port=port, ws_endpoint=ws, action=action, tab_index=tab_index, url=url)}

    def run_workflow(
        self,
        profile_ref: str,
        *,
        steps: list[dict[str, Any]] | None = None,
        preset_id: str = "",
        variables: dict[str, Any] | None = None,
        sync: bool = True,
        timeout_sec: float = 60.0,
    ) -> dict[str, Any]:
        resolved_steps = list(steps or [])
        if not resolved_steps and preset_id:
            all_presets = [*workflow_core.builtin_presets(), *warmup_presets.social_warmup_presets()]
            found = next((p for p in all_presets if p.get("id") == preset_id), None)
            if not found:
                wf_store = workflow_core.WorkflowStore(self.data_root / "workflows.json")
                found = wf_store.get(preset_id)
            if not found:
                raise KeyError(f"Không tìm thấy workflow/preset '{preset_id}'.")
            resolved_steps = list(found.get("steps") or [])

        validated = workflow_core.validate_workflow_steps(resolved_steps)
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            endpoint = f"/api/v2/profiles/{urllib.parse.quote(pid)}/workflow-sync" if sync else f"/api/v1/profiles/{urllib.parse.quote(pid)}/workflow"
            return self._api_request(
                "POST",
                endpoint,
                body={"steps": validated, "variables": variables or {}, "timeout": timeout_sec},
                timeout=max(15.0, float(timeout_sec) + 5.0),
            )

        from playwright.sync_api import sync_playwright

        _, port, ws = self._running_cdp_endpoint(pid, auto_start=False)
        cdp_ep = CdpPageController._endpoint_for(port, ws)
        logs: list[str] = []
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(cdp_ep)
            page, _ = CdpPageController._pick_page(browser)
            res = workflow_core.execute_playwright_workflow(
                page,
                validated,
                on_log=logs.append,
                screenshot_dir=self.data_root / "screenshots" / pid,
                variables=variables,
            )
        return {"ok": bool(res.get("ok")), "mode": "standalone", "profile_id": pid, "logs": logs, **res}

    def list_warmup_presets(self) -> dict[str, Any]:
        wf_store = workflow_core.WorkflowStore(self.data_root / "workflows.json")
        return {
            "ok": True,
            "builtin": workflow_core.builtin_presets(),
            "social_warmup": warmup_presets.social_warmup_presets(),
            "custom": wf_store.workflows,
        }

    def content_library(self, *, action: str = "list", platform: str = "", item: dict[str, Any] | None = None, text: str = "", variables: dict[str, Any] | None = None, item_id: str = "") -> dict[str, Any]:
        store = content_affiliate.ContentStore(self.data_root / "contents.json")
        act = str(action or "list").strip().lower()
        if act == "list":
            items = store.list_items(platform=platform)
            return {"ok": True, "count": len(items), "items": items}
        if act == "create":
            if not isinstance(item, dict):
                raise ValueError("Cần dict 'item' để tạo content.")
            saved = store.upsert(item)
            return {"ok": True, "item": saved}
        if act == "delete":
            return {"ok": True, "removed": store.remove(item_id)}
        if act == "render_spintax":
            return {"ok": True, "rendered": content_affiliate.render_spintax(text, variables=variables)}
        raise ValueError("action không hợp lệ. Hỗ trợ: list, create, delete, render_spintax")

    def affiliate_links(self, *, action: str = "list", network: str = "", item: dict[str, Any] | None = None, item_id: str = "", base_url: str = "", profile_ref: str = "", source: str = "", sub_id: str = "") -> dict[str, Any]:
        store = content_affiliate.AffiliateLinkStore(self.data_root / "affiliate_links.json")
        act = str(action or "list").strip().lower()
        if act == "list":
            items = store.list_items(network=network)
            return {"ok": True, "count": len(items), "items": items}
        if act == "create":
            if not isinstance(item, dict):
                raise ValueError("Cần dict 'item' để lưu affiliate link.")
            saved = store.upsert(item)
            return {"ok": True, "item": saved}
        if act == "delete":
            return {"ok": True, "removed": store.remove(item_id)}
        if act == "build_url":
            profile_name = ""
            if profile_ref:
                pid = self.resolve_profile_id(profile_ref)
                profile_name = pid
                with suppress(Exception):
                    detail = self.get_profile_detail(pid)
                    profile_name = str((detail.get("profile") or {}).get("name") or pid)
            tracked = content_affiliate.build_tracked_affiliate_url(
                base_url,
                profile_name=profile_name,
                utm_source=source,
                sub_id=sub_id,
            )
            return {"ok": True, "tracked_url": tracked}
        raise ValueError("action không hợp lệ. Hỗ trợ: list, create, delete, build_url")

    def sync_profile_platforms(self, *, profile_ref: str = "", overwrite_existing: bool = False) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref) if profile_ref else ""
        store = self._profile_store_factory()
        res = creator_ops.sync_platforms_from_detected_accounts(
            store,
            profile_ids=[pid] if pid else None,
            overwrite_existing=overwrite_existing,
        )
        # If GUI API is running, mirror updated platform/tags back to live GUI store
        if self.gui_api_available() and res.get("details"):
            for d in res["details"]:
                with suppress(Exception):
                    self.update_profile(d["profile_id"], {"platform": d["platform"], "tags": d["tags"]})
        return res

    def check_account_health(
        self,
        profile_ref: str,
        *,
        platform: str = "",
        auto_update_status: bool = True,
        auto_start: bool = False,
    ) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=auto_start)
        snap = self.cdp.snapshot(
            debug_port=port,
            ws_endpoint=ws,
            max_text_chars=2500,
            include_links=False,
            include_interactive=False,
        )
        verdict = creator_ops.detect_account_health_from_page(
            snap.get("url", ""),
            snap.get("title", ""),
            snap.get("visible_text", ""),
            platform=platform,
        )
        if auto_update_status and verdict.get("suggested_account_status"):
            with suppress(Exception):
                self.update_profile(pid, {"account_status": verdict["suggested_account_status"]})
        return {"ok": True, "profile_id": pid, **verdict}

    def warmup_schedule(self, *, action: str = "get", config: dict[str, Any] | None = None, date: str = "", limit: int = 50) -> dict[str, Any]:
        sched_store = creator_ops.WarmupScheduleStore(self.data_root / "warmup_schedule.json")
        log_store = creator_ops.WarmupLogStore(self.data_root / "warmup_logs.jsonl")
        act = str(action or "get").strip().lower()
        if act == "get":
            return {
                "ok": True,
                "schedule": sched_store.load(),
                "is_due": sched_store.is_due(),
                "today_summary": log_store.daily_summary(),
            }
        if act == "update":
            saved = sched_store.save(dict(config or {}))
            return {"ok": True, "schedule": saved, "is_due": sched_store.is_due()}
        if act == "logs":
            return {
                "ok": True,
                "summary": log_store.daily_summary(date or None),
                "logs": log_store.list_logs(date=date, limit=limit),
            }
        raise ValueError("action không hợp lệ. Hỗ trợ: get, update, logs")

    def prepare_social_post(
        self,
        profile_ref: str,
        *,
        platform: str = "Facebook",
        caption_template: str = "",
        title_template: str = "",
        affiliate_base_url: str = "",
        affiliate_source: str = "",
        affiliate_sub_id: str = "",
        hashtags: str = "",
        media_paths: list[str] | None = None,
        open_in_browser: bool = False,
        auto_start: bool = False,
    ) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        detail = self.get_profile_detail(pid)
        profile = detail.get("profile") or {"id": pid, "name": pid}
        pkg = creator_ops.build_publish_package(
            profile,
            platform=platform,
            caption_template=caption_template,
            title_template=title_template,
            affiliate_base_url=affiliate_base_url,
            affiliate_source=affiliate_source,
            affiliate_sub_id=affiliate_sub_id,
            hashtags=hashtags,
            media_paths=media_paths,
        )
        if not open_in_browser:
            return pkg
        _, port, ws = self._running_cdp_endpoint(pid, auto_start=auto_start)
        cdp_res = creator_ops.prepare_publish_via_cdp(debug_port=port, ws_endpoint=ws, package=pkg)
        return {**pkg, "browser_result": cdp_res}

    def manage_campaigns(
        self,
        *,
        action: str = "list",
        campaign: dict[str, Any] | None = None,
        campaign_id: str = "",
        record: dict[str, Any] | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        cstore = creator_ops.CampaignStore(self.data_root / "campaigns.json")
        ledger = creator_ops.CampaignLedger(self.data_root / "campaign_history.jsonl")
        act = str(action or "list").strip().lower()
        if act == "list":
            return {"ok": True, "count": len(cstore.campaigns), "campaigns": cstore.campaigns}
        if act == "upsert":
            if not isinstance(campaign, dict):
                raise ValueError("Cần dict 'campaign'.")
            saved = cstore.upsert(campaign)
            return {"ok": True, "campaign": saved}
        if act == "delete":
            return {"ok": True, "removed": cstore.remove(campaign_id)}
        if act == "plan":
            camp = cstore.get(campaign_id)
            if not camp:
                raise KeyError(f"Không tìm thấy chiến dịch '{campaign_id}'.")
            _, all_profiles = self._list_all_profiles_raw()
            return ledger.plan_tasks(camp, all_profiles)
        if act == "record":
            if not isinstance(record, dict):
                raise ValueError("Cần dict 'record'.")
            saved_rec = ledger.record_action(
                campaign_id=str(record.get("campaign_id") or campaign_id),
                campaign_name=str(record.get("campaign_name") or ""),
                profile_id=str(record.get("profile_id") or ""),
                profile_name=str(record.get("profile_name") or ""),
                platform=str(record.get("platform") or ""),
                target_url=str(record.get("target_url") or ""),
                rendered_text=str(record.get("rendered_text") or ""),
                tracked_url=str(record.get("tracked_url") or ""),
                status=str(record.get("status") or "ok"),
                error=str(record.get("error") or ""),
            )
            return {"ok": True, "record": saved_rec}
        if act == "history":
            rows = ledger.list_records(campaign_id=campaign_id, limit=limit)
            return {"ok": True, "count": len(rows), "records": rows}
        raise ValueError("action không hợp lệ. Hỗ trợ: list, upsert, delete, plan, record, history")

    def export_campaign_report(self, *, output_path: str = "", campaign_id: str = "", fmt: str = "csv") -> dict[str, Any]:
        ledger = creator_ops.CampaignLedger(self.data_root / "campaign_history.jsonl")
        if output_path:
            target = Path(output_path)
        else:
            ext = "xlsx" if str(fmt).lower() == "xlsx" else "csv"
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            target = self.data_root / "exports" / f"campaign_report_{stamp}.{ext}"
        return ledger.export_report(target, campaign_id=campaign_id)

    def run_campaign(
        self,
        campaign_id: str,
        *,
        auto_submit: bool = False,
        max_concurrent: int = 2,
        auto_start: bool = True,
    ) -> dict[str, Any]:
        cstore = creator_ops.CampaignStore(self.data_root / "campaigns.json")
        camp = cstore.get(campaign_id)
        if not camp:
            raise KeyError(f"Không tìm thấy chiến dịch '{campaign_id}'.")
        ledger = creator_ops.CampaignLedger(self.data_root / "campaign_history.jsonl")
        _, all_profiles = self._list_all_profiles_raw()

        def _runner(task: dict[str, Any]) -> dict[str, Any]:
            _, port, ws = self._running_cdp_endpoint(task["profile_id"], auto_start=auto_start)
            return creator_ops.execute_seeding_task_cdp(
                task=task,
                debug_port=port,
                ws_endpoint=ws,
                auto_submit=auto_submit,
            )

        return creator_ops.run_campaign_tasks(
            camp,
            all_profiles,
            ledger=ledger,
            runner_fn=_runner,
            max_concurrent=max_concurrent,
        )

    def collect_channel_metrics(
        self,
        profile_ref: str,
        *,
        platform: str = "TikTok Studio",
        auto_start: bool = True,
    ) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        detail = self.get_profile_detail(pid)
        profile = detail.get("profile") or {"id": pid, "name": pid}
        _, port, ws = self._running_cdp_endpoint(pid, auto_start=auto_start)
        collected = analytics_core.collect_channel_metrics_via_cdp(
            profile=profile,
            platform=platform,
            debug_port=port,
            ws_endpoint=ws,
        )
        store = analytics_core.ChannelMetricsStore(self.data_root / "channel_metrics.json")
        saved = store.record_snapshot(
            profile_id=str(collected.get("profile_id") or pid),
            profile_name=str(collected.get("profile_name") or profile.get("name") or pid),
            platform=str(collected.get("platform") or platform),
            url=str(collected.get("url") or ""),
            followers=collected.get("followers"),
            views=collected.get("views"),
            likes=collected.get("likes"),
            videos=collected.get("videos"),
            health_status=str(collected.get("health_status") or "Live"),
            raw_metrics=collected.get("raw_metrics"),
            timestamp=collected.get("timestamp"),
        )
        return {"ok": True, **saved}

    def get_channel_analytics(
        self,
        *,
        action: str = "summary",
        profile_ref: str = "",
        platform: str = "",
        fmt: str = "csv",
        output_path: str = "",
        limit: int = 100,
    ) -> dict[str, Any]:
        store = analytics_core.ChannelMetricsStore(self.data_root / "channel_metrics.json")
        act = str(action or "summary").strip().lower()
        pid = self.resolve_profile_id(profile_ref) if profile_ref else ""

        if act == "summary":
            rows = store.summarize_channels()
            if pid:
                rows = [r for r in rows if str(r.get("profile_id") or "") == pid]
            if platform:
                plat_filter = analytics_core.normalize_platform_name(platform).lower()
                rows = [
                    r
                    for r in rows
                    if analytics_core.normalize_platform_name(str(r.get("platform") or "")).lower() == plat_filter
                    or str(r.get("platform") or "").strip().lower() == plat_filter
                ]
            rows = rows[: max(1, int(limit))]
            return {"ok": True, "count": len(rows), "channels": rows}
        if act == "history":
            rows = store.list_snapshots(profile_id=pid, platform=platform, limit=limit)
            return {"ok": True, "count": len(rows), "snapshots": rows}
        if act == "export":
            if output_path:
                target = Path(output_path)
            else:
                ext = "xlsx" if str(fmt).lower() == "xlsx" else "csv"
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                target = self.data_root / "exports" / f"channel_analytics_{stamp}.{ext}"
            return store.export_report(target, platform=platform)
        raise ValueError("action không hợp lệ. Hỗ trợ: summary, history, export")

    def clean_profile_caches(self, *, profile_ref: str = "", dry_run: bool = False) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref) if profile_ref else ""
        if self.gui_api_available():
            body: dict[str, Any] = {"dry_run": bool(dry_run)}
            if pid:
                body["profile_ids"] = [pid]
            with suppress(Exception):
                return self._api_request("POST", "/api/v2/maintenance/clean-caches", body=body, timeout=60.0)
        return core.clean_profile_caches(
            profile_ids=[pid] if pid else None,
            dry_run=bool(dry_run),
            profile_root=self.data_root / "profiles",
        )


# ---- MCP Tool & Resource Schema Definitions ----

def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "health_check",
            "description": "Check CloakBrowser Manager mode (gui_api vs standalone), active profiles, and Chromium binary readiness.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "find_profiles",
            "description": "Search and filter CloakBrowser profiles by name, logged-in account (email/@handle/FB UID), platform, group, or running status.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Free-text search across profile name, email, @handle, Facebook UID, notes, tags."},
                    "platform": {"type": "string", "description": "Filter by platform (e.g. Facebook, TikTok, YouTube)."},
                    "group": {"type": "string", "description": "Filter by group name."},
                    "status": {"type": "string", "enum": ["running", "stopped"], "description": "Filter by live browser status."},
                    "account": {"type": "string", "description": "Filter specifically by detected or configured account string."},
                    "limit": {"type": "integer", "default": 50},
                },
            },
        },
        {
            "name": "get_profile_detail",
            "description": "Get full profile configuration, fingerprint, proxy, detected accounts, vault fields, and live CDP address. Accepts profile UUID, name, or unique account identifier.",
            "inputSchema": {
                "type": "object",
                "properties": {"profile": {"type": "string", "description": "Profile ID, exact name, or unique account email/@handle/UID."}},
                "required": ["profile"],
            },
        },
        {
            "name": "scan_accounts",
            "description": "Scan Chromium artifacts (offline SQLite read-only or live CDP if deep_cdp=true) to discover logged-in accounts per profile.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string", "description": "Optional single profile ID/name/account; omit to scan all profiles offline."},
                    "deep_cdp": {"type": "boolean", "default": False, "description": "Probe live cookies via CDP for a specific profile."},
                },
            },
        },
        {
            "name": "create_profile",
            "description": "Create a new browser profile with optional group, platform, proxy_id, tags, notes, and account metadata.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "group": {"type": "string"},
                    "platform": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "proxy_id": {"type": "string"},
                    "proxy_server": {"type": "string"},
                    "notes": {"type": "string"},
                    "home_url": {"type": "string"},
                    "account_username": {"type": "string"},
                    "account_email": {"type": "string"},
                    "account_password": {"type": "string"},
                    "account_2fa_secret": {"type": "string"},
                    "account_status": {"type": "string"},
                },
                "required": ["name"],
            },
        },
        {
            "name": "update_profile",
            "description": "Update metadata, proxy, notes, or account fields on an existing profile (fingerprint_seed stays immutable).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "fields": {"type": "object", "description": "Dictionary of fields to update."},
                },
                "required": ["profile", "fields"],
            },
        },
        {
            "name": "clone_profile",
            "description": "Clone an existing profile's configuration with a fresh fingerprint seed (excludes secrets & detected session state).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "new_name": {"type": "string"},
                },
                "required": ["profile"],
            },
        },
        {
            "name": "delete_profile",
            "description": "Delete a profile (moves to Trash safely by default; set permanent=true to permanently erase).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "permanent": {"type": "boolean", "default": False},
                },
                "required": ["profile"],
            },
        },
        {
            "name": "get_2fa_otp",
            "description": "Generate the current 6-digit RFC 6238 TOTP code and remaining validity seconds for a profile's 2FA secret.",
            "inputSchema": {
                "type": "object",
                "properties": {"profile": {"type": "string"}},
                "required": ["profile"],
            },
        },
        {
            "name": "list_proxies",
            "description": "List all configured proxies with health status and exit IP info.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "create_proxy",
            "description": "Add a new proxy entry (HTTP/HTTPS/SOCKS5) to ProxyStore.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "proxy_server": {"type": "string", "description": "e.g. http://1.2.3.4:8080 or socks5://1.2.3.4:1080"},
                    "proxy_username": {"type": "string"},
                    "proxy_password": {"type": "string"},
                },
                "required": ["proxy_server"],
            },
        },
        {
            "name": "test_proxy",
            "description": "Verify live proxy connectivity, latency, exit IP, and country.",
            "inputSchema": {
                "type": "object",
                "properties": {"proxy_id": {"type": "string"}},
                "required": ["proxy_id"],
            },
        },
        {
            "name": "start_profile",
            "description": "Launch a CloakBrowser profile with its fixed fingerprint seed and return debug_port and ws_endpoint for Playwright/CDP.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "headless": {"type": "boolean", "default": False},
                    "start_url": {"type": "string"},
                    "debug_port": {"type": "integer"},
                },
                "required": ["profile"],
            },
        },
        {
            "name": "stop_profile",
            "description": "Stop a running browser profile cleanly and refresh offline account discovery.",
            "inputSchema": {
                "type": "object",
                "properties": {"profile": {"type": "string"}},
                "required": ["profile"],
            },
        },
        {
            "name": "get_cookies",
            "description": "Export cookies from a profile (via live CDP if running, else Chromium cookie store).",
            "inputSchema": {
                "type": "object",
                "properties": {"profile": {"type": "string"}},
                "required": ["profile"],
            },
        },
        {
            "name": "set_cookies",
            "description": "Import JSON or Netscape cookies into a profile.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "cookies": {"type": "array", "items": {"type": "object"}},
                    "raw": {"type": "string", "description": "Raw JSON or Netscape cookies text if not using 'cookies' array."},
                },
                "required": ["profile"],
            },
        },
        {
            "name": "browser_navigate",
            "description": "Navigate the active (or new) tab of a running profile to a URL via CDP.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "url": {"type": "string"},
                    "tab_index": {"type": "integer"},
                    "new_tab": {"type": "boolean", "default": False},
                    "wait_until": {"type": "string", "enum": ["domcontentloaded", "load", "networkidle"], "default": "domcontentloaded"},
                    "auto_start": {"type": "boolean", "default": False},
                },
                "required": ["profile", "url"],
            },
        },
        {
            "name": "browser_snapshot",
            "description": "Extract a token-efficient structured snapshot of the active page (URL, title, visible text, links, and visible interactive selectors).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "tab_index": {"type": "integer"},
                    "max_text_chars": {"type": "integer", "default": 4000},
                    "include_links": {"type": "boolean", "default": True},
                    "include_interactive": {"type": "boolean", "default": True},
                    "auto_start": {"type": "boolean", "default": False},
                },
                "required": ["profile"],
            },
        },
        {
            "name": "browser_interact",
            "description": "Perform browser page interactions via CDP: click, type, fill, press, hover, select, scroll, wait_for_selector, wait_for_text.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "action": {"type": "string", "enum": ["click", "type", "fill", "press", "hover", "select", "scroll", "wait_for_selector", "wait_for_text"]},
                    "selector": {"type": "string"},
                    "text": {"type": "string"},
                    "key": {"type": "string"},
                    "delta_y": {"type": "integer", "default": 600},
                    "timeout_ms": {"type": "integer", "default": 15000},
                    "clear_first": {"type": "boolean", "default": True},
                    "tab_index": {"type": "integer"},
                },
                "required": ["profile", "action"],
            },
        },
        {
            "name": "browser_eval_js",
            "description": "Execute JavaScript in the active page via CDP and return JSON-serializable structured data.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "script": {"type": "string", "description": "JS expression or arrow function e.g. '() => document.title'."},
                    "arg": {"description": "Optional JSON argument passed to function."},
                    "tab_index": {"type": "integer"},
                },
                "required": ["profile", "script"],
            },
        },
        {
            "name": "browser_screenshot",
            "description": "Capture PNG screenshot of the active tab, save to disk, and optionally return an MCP image content block.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "full_page": {"type": "boolean", "default": False},
                    "return_base64": {"type": "boolean", "default": True},
                    "tab_index": {"type": "integer"},
                },
                "required": ["profile"],
            },
        },
        {
            "name": "browser_tabs",
            "description": "List, open, switch, or close tabs in a running browser profile.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "action": {"type": "string", "enum": ["list", "new", "switch", "close"], "default": "list"},
                    "tab_index": {"type": "integer"},
                    "url": {"type": "string"},
                },
                "required": ["profile"],
            },
        },
        {
            "name": "run_workflow",
            "description": "Execute a validated workflow_core step list or preset_id synchronously on a running profile and return completion & screenshots.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "steps": {"type": "array", "items": {"type": "object"}},
                    "preset_id": {"type": "string"},
                    "variables": {"type": "object"},
                    "sync": {"type": "boolean", "default": True},
                    "timeout_sec": {"type": "number", "default": 60.0},
                },
                "required": ["profile"],
            },
        },
        {
            "name": "list_warmup_presets",
            "description": "List all built-in, social warm-up, and custom user workflow presets.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "content_library",
            "description": "Manage AI content templates or render Spintax variations (list, create, delete, render_spintax).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "create", "delete", "render_spintax"], "default": "list"},
                    "platform": {"type": "string"},
                    "item": {"type": "object"},
                    "item_id": {"type": "string"},
                    "text": {"type": "string"},
                    "variables": {"type": "object"},
                },
            },
        },
        {
            "name": "affiliate_links",
            "description": "Manage affiliate links or build per-profile UTM/sub_id tracked URLs (list, create, delete, build_url).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "create", "delete", "build_url"], "default": "list"},
                    "network": {"type": "string"},
                    "item": {"type": "object"},
                    "item_id": {"type": "string"},
                    "base_url": {"type": "string"},
                    "profile": {"type": "string"},
                    "source": {"type": "string"},
                    "sub_id": {"type": "string"},
                },
            },
        },
        {
            "name": "sync_profile_platforms",
            "description": "Auto-assign profile platform and platform tags from detected_accounts across all or one profile.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string", "description": "Optional single profile; omit to sync all profiles."},
                    "overwrite_existing": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "check_account_health",
            "description": "Inspect a running profile's active page to detect Live, Checkpoint, Restricted, Logged-out, or Die status and optionally update account_status.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "platform": {"type": "string"},
                    "auto_update_status": {"type": "boolean", "default": True},
                    "auto_start": {"type": "boolean", "default": False},
                },
                "required": ["profile"],
            },
        },
        {
            "name": "warmup_schedule",
            "description": "Get/update daily auto-warmup schedule settings or inspect daily warmup & checkpoint logs (action: get, update, logs).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["get", "update", "logs"], "default": "get"},
                    "config": {"type": "object", "description": "Fields for update: enabled, daily_time (HH:MM), max_profiles_per_run, concurrency, headless, platform_filter."},
                    "date": {"type": "string", "description": "YYYY-MM-DD filter for logs."},
                    "limit": {"type": "integer", "default": 50},
                },
            },
        },
        {
            "name": "prepare_social_post",
            "description": "Render Spintax title/caption + per-profile tracked affiliate URL and optionally open Facebook, TikTok Studio, or YouTube Studio via CDP to pre-fill media & caption.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "platform": {"type": "string", "enum": ["Facebook", "TikTok Studio", "YouTube Studio"], "default": "Facebook"},
                    "caption_template": {"type": "string"},
                    "title_template": {"type": "string"},
                    "affiliate_base_url": {"type": "string"},
                    "affiliate_source": {"type": "string"},
                    "affiliate_sub_id": {"type": "string"},
                    "hashtags": {"type": "string"},
                    "media_paths": {"type": "array", "items": {"type": "string"}},
                    "open_in_browser": {"type": "boolean", "default": False},
                    "auto_start": {"type": "boolean", "default": False},
                },
                "required": ["profile", "caption_template"],
            },
        },
        {
            "name": "manage_campaigns",
            "description": "Manage multi-account affiliate/seeding campaigns with anti-duplicate planning and history ledger (action: list, upsert, delete, plan, record, history).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "upsert", "delete", "plan", "record", "history"], "default": "list"},
                    "campaign": {"type": "object"},
                    "campaign_id": {"type": "string"},
                    "record": {"type": "object"},
                    "limit": {"type": "integer", "default": 100},
                },
            },
        },
        {
            "name": "export_campaign_report",
            "description": "Export campaign seeding/affiliate history ledger to CSV or XLSX.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "output_path": {"type": "string"},
                    "campaign_id": {"type": "string"},
                    "fmt": {"type": "string", "enum": ["csv", "xlsx"], "default": "csv"},
                },
            },
        },
        {
            "name": "run_campaign",
            "description": "Execute a saved seeding/affiliate campaign automatically over CDP with anti-duplicate ledger tracking, bounded concurrency, and jitter.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "campaign_id": {"type": "string", "description": "ID of the saved campaign in CampaignStore."},
                    "auto_submit": {"type": "boolean", "default": False, "description": "Automatically press Enter / click submit after filling comments."},
                    "max_concurrent": {"type": "integer", "default": 2, "description": "Maximum concurrent profiles (1-4)."},
                    "auto_start": {"type": "boolean", "default": True, "description": "Auto-launch stopped profiles before executing tasks."},
                },
                "required": ["campaign_id"],
            },
        },
        {
            "name": "collect_channel_metrics",
            "description": "Collect live channel KPIs (followers/subscribers, views, likes, videos, health) from TikTok Studio, YouTube Studio, or Facebook via CDP and persist a snapshot.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string", "description": "Profile ID, exact name, or unique account identifier."},
                    "platform": {
                        "type": "string",
                        "enum": ["TikTok Studio", "YouTube Studio", "Facebook"],
                        "default": "TikTok Studio",
                    },
                    "auto_start": {"type": "boolean", "default": True},
                },
                "required": ["profile"],
            },
        },
        {
            "name": "get_channel_analytics",
            "description": "Query channel KPI summaries with growth deltas, historical snapshots, or export CSV/XLSX reports (action: summary, history, export).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["summary", "history", "export"], "default": "summary"},
                    "profile": {"type": "string", "description": "Optional profile ID/name/account filter."},
                    "platform": {"type": "string", "description": "Optional platform filter (TikTok, YouTube, Facebook)."},
                    "fmt": {"type": "string", "enum": ["csv", "xlsx"], "default": "csv"},
                    "output_path": {"type": "string"},
                    "limit": {"type": "integer", "default": 100},
                },
            },
        },
        {
            "name": "clean_profile_caches",
            "description": "Reclaim disposable Chromium cache folders (Cache, Code Cache, GPUCache, Service Worker CacheStorage) while strictly preserving cookies, sessions, history, and seeds. Skips locked profiles.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string", "description": "Optional single profile ID/name; omit to clean all closed profiles."},
                    "dry_run": {"type": "boolean", "default": False},
                },
            },
        },
    ]


class McpStdioServer:
    """Spec-compliant JSON-RPC 2.0 MCP server over stdio."""

    def __init__(self, backend: HybridBackend | None = None) -> None:
        self.backend = backend or HybridBackend()
        self._tools = _tool_definitions()

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        b = self.backend
        a = dict(args or {})

        if name == "health_check":
            data = b.health_check()
        elif name == "find_profiles":
            data = b.find_profiles(
                query=str(a.get("query") or ""),
                platform=str(a.get("platform") or ""),
                group=str(a.get("group") or ""),
                status=str(a.get("status") or ""),
                account=str(a.get("account") or ""),
                limit=int(a.get("limit") or 50),
            )
        elif name == "get_profile_detail":
            data = b.get_profile_detail(str(a["profile"]))
        elif name == "scan_accounts":
            data = b.scan_accounts(str(a.get("profile") or ""), deep_cdp=bool(a.get("deep_cdp", False)))
        elif name == "create_profile":
            data = b.create_profile(a)
        elif name == "update_profile":
            data = b.update_profile(str(a["profile"]), dict(a.get("fields") or {}))
        elif name == "clone_profile":
            data = b.clone_profile(str(a["profile"]), new_name=str(a.get("new_name") or ""))
        elif name == "delete_profile":
            data = b.delete_profile(str(a["profile"]), permanent=bool(a.get("permanent", False)))
        elif name == "get_2fa_otp":
            data = b.get_2fa_otp(str(a["profile"]))
        elif name == "list_proxies":
            data = b.list_proxies()
        elif name == "create_proxy":
            data = b.create_proxy(a)
        elif name == "test_proxy":
            data = b.test_proxy(str(a["proxy_id"]))
        elif name == "start_profile":
            data = b.start_profile(
                str(a["profile"]),
                debug_port=int(a["debug_port"]) if a.get("debug_port") else None,
                headless=bool(a.get("headless", False)),
                start_url=str(a["start_url"]) if a.get("start_url") else None,
            )
        elif name == "stop_profile":
            data = b.stop_profile(str(a["profile"]))
        elif name == "get_cookies":
            data = b.get_cookies(str(a["profile"]))
        elif name == "set_cookies":
            data = b.set_cookies(str(a["profile"]), cookies=a.get("cookies"), raw=str(a.get("raw") or ""))
        elif name == "browser_navigate":
            data = b.browser_navigate(
                str(a["profile"]),
                url=str(a["url"]),
                tab_index=a.get("tab_index"),
                new_tab=bool(a.get("new_tab", False)),
                wait_until=str(a.get("wait_until") or "domcontentloaded"),
                auto_start=bool(a.get("auto_start", False)),
            )
        elif name == "browser_snapshot":
            data = b.browser_snapshot(
                str(a["profile"]),
                tab_index=a.get("tab_index"),
                max_text_chars=int(a.get("max_text_chars") or 4000),
                include_links=bool(a.get("include_links", True)),
                include_interactive=bool(a.get("include_interactive", True)),
                auto_start=bool(a.get("auto_start", False)),
            )
        elif name == "browser_interact":
            data = b.browser_interact(
                str(a["profile"]),
                action=str(a["action"]),
                selector=str(a.get("selector") or ""),
                text=str(a.get("text") or ""),
                key=str(a.get("key") or ""),
                delta_y=int(a.get("delta_y") or 600),
                timeout_ms=int(a.get("timeout_ms") or 15000),
                clear_first=bool(a.get("clear_first", True)),
                tab_index=a.get("tab_index"),
            )
        elif name == "browser_eval_js":
            data = b.browser_eval_js(
                str(a["profile"]),
                script=str(a["script"]),
                arg=a.get("arg"),
                tab_index=a.get("tab_index"),
            )
        elif name == "browser_screenshot":
            data = b.browser_screenshot(
                str(a["profile"]),
                full_page=bool(a.get("full_page", False)),
                return_base64=bool(a.get("return_base64", True)),
                tab_index=a.get("tab_index"),
            )
            b64 = data.pop("base64_png", "")
            content: list[dict[str, Any]] = [
                {"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}
            ]
            if b64:
                content.append({"type": "image", "data": b64, "mimeType": "image/png"})
            return {"content": content, "isError": False}
        elif name == "browser_tabs":
            data = b.browser_tabs(
                str(a["profile"]),
                action=str(a.get("action") or "list"),
                tab_index=a.get("tab_index"),
                url=str(a.get("url") or ""),
            )
        elif name == "run_workflow":
            data = b.run_workflow(
                str(a["profile"]),
                steps=a.get("steps"),
                preset_id=str(a.get("preset_id") or ""),
                variables=a.get("variables"),
                sync=bool(a.get("sync", True)),
                timeout_sec=float(a.get("timeout_sec") or 60.0),
            )
        elif name == "list_warmup_presets":
            data = b.list_warmup_presets()
        elif name == "content_library":
            data = b.content_library(
                action=str(a.get("action") or "list"),
                platform=str(a.get("platform") or ""),
                item=a.get("item"),
                item_id=str(a.get("item_id") or ""),
                text=str(a.get("text") or ""),
                variables=a.get("variables"),
            )
        elif name == "affiliate_links":
            data = b.affiliate_links(
                action=str(a.get("action") or "list"),
                network=str(a.get("network") or ""),
                item=a.get("item"),
                item_id=str(a.get("item_id") or ""),
                base_url=str(a.get("base_url") or ""),
                profile_ref=str(a.get("profile") or ""),
                source=str(a.get("source") or ""),
                sub_id=str(a.get("sub_id") or ""),
            )
        elif name == "sync_profile_platforms":
            data = b.sync_profile_platforms(
                profile_ref=str(a.get("profile") or ""),
                overwrite_existing=bool(a.get("overwrite_existing", False)),
            )
        elif name == "check_account_health":
            data = b.check_account_health(
                str(a["profile"]),
                platform=str(a.get("platform") or ""),
                auto_update_status=bool(a.get("auto_update_status", True)),
                auto_start=bool(a.get("auto_start", False)),
            )
        elif name == "warmup_schedule":
            data = b.warmup_schedule(
                action=str(a.get("action") or "get"),
                config=a.get("config"),
                date=str(a.get("date") or ""),
                limit=int(a.get("limit") or 50),
            )
        elif name == "prepare_social_post":
            data = b.prepare_social_post(
                str(a["profile"]),
                platform=str(a.get("platform") or "Facebook"),
                caption_template=str(a.get("caption_template") or ""),
                title_template=str(a.get("title_template") or ""),
                affiliate_base_url=str(a.get("affiliate_base_url") or ""),
                affiliate_source=str(a.get("affiliate_source") or ""),
                affiliate_sub_id=str(a.get("affiliate_sub_id") or ""),
                hashtags=str(a.get("hashtags") or ""),
                media_paths=a.get("media_paths"),
                open_in_browser=bool(a.get("open_in_browser", False)),
                auto_start=bool(a.get("auto_start", False)),
            )
        elif name == "manage_campaigns":
            data = b.manage_campaigns(
                action=str(a.get("action") or "list"),
                campaign=a.get("campaign"),
                campaign_id=str(a.get("campaign_id") or ""),
                record=a.get("record"),
                limit=int(a.get("limit") or 100),
            )
        elif name == "export_campaign_report":
            data = b.export_campaign_report(
                output_path=str(a.get("output_path") or ""),
                campaign_id=str(a.get("campaign_id") or ""),
                fmt=str(a.get("fmt") or "csv"),
            )
        elif name == "run_campaign":
            data = b.run_campaign(
                str(a["campaign_id"]),
                auto_submit=bool(a.get("auto_submit", False)),
                max_concurrent=int(a.get("max_concurrent") or 2),
                auto_start=bool(a.get("auto_start", True)),
            )
        elif name == "collect_channel_metrics":
            data = b.collect_channel_metrics(
                str(a["profile"]),
                platform=str(a.get("platform") or "TikTok Studio"),
                auto_start=bool(a.get("auto_start", True)),
            )
        elif name == "get_channel_analytics":
            data = b.get_channel_analytics(
                action=str(a.get("action") or "summary"),
                profile_ref=str(a.get("profile") or ""),
                platform=str(a.get("platform") or ""),
                fmt=str(a.get("fmt") or "csv"),
                output_path=str(a.get("output_path") or ""),
                limit=int(a.get("limit") or 100),
            )
        elif name == "clean_profile_caches":
            data = b.clean_profile_caches(
                profile_ref=str(a.get("profile") or ""),
                dry_run=bool(a.get("dry_run", False)),
            )
        else:
            raise ValueError(f"Unknown tool: {name}")

        return {
            "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
            "isError": False,
        }

    def _read_resource(self, uri: str) -> dict[str, Any]:
        if uri == "cloak://profiles":
            data = self.backend.find_profiles(limit=200)
            return {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(data, ensure_ascii=False, indent=2),
                    }
                ]
            }
        if uri == "cloak://agent-guide":
            guide = (
                "# DuzkBrowser Manager — AI Agent Guide\n\n"
                "1. Call `find_profiles` (filter by account email, @handle, Facebook UID, platform, or group) to locate the target profile.\n"
                "2. Call `start_profile` to open the browser with its isolated fingerprint & proxy and obtain `debug_port` / `ws_endpoint`.\n"
                "3. Use `browser_snapshot` instead of raw HTML to save context tokens and get ready-to-click selectors.\n"
                "4. Use `browser_interact`, `browser_eval_js`, `browser_screenshot`, or `run_workflow` for automation and data extraction.\n"
                "5. Call `get_2fa_otp` when a login screen requests TOTP.\n"
                "6. Call `stop_profile` when finished to save session cookies and update `detected_accounts`.\n"
            )
            return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": guide}]}
        raise KeyError(f"Unknown resource URI: {uri}")

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = str(msg.get("method") or "")
        msg_id = msg.get("id")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        # Notifications without id receive no JSON-RPC response
        if msg_id is None:
            return None

        try:
            if method == "initialize":
                req_ver = str(params.get("protocolVersion") or MCP_PROTOCOL_VERSION)
                proto = req_ver if req_ver in SUPPORTED_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSION
                result: Any = {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                        "prompts": {"listChanged": False},
                    },
                    "serverInfo": {
                        "name": "duzkbrowser-manager",
                        "version": core.APP_VERSION,
                    },
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self._tools}
            elif method == "tools/call":
                tname = str(params.get("name") or "")
                targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                try:
                    result = self._call_tool(tname, targs)
                except Exception as exc:
                    result = {
                        "content": [{"type": "text", "text": f"Error ({tname}): {exc}"}],
                        "isError": True,
                    }
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": "cloak://profiles",
                            "name": "DuzkBrowser Profiles & Detected Accounts",
                            "description": "Live profile roster with detected logged-in accounts and CDP endpoints.",
                            "mimeType": "application/json",
                        },
                        {
                            "uri": "cloak://agent-guide",
                            "name": "AI Agent Quickstart Guide",
                            "description": "Best practices for controlling DuzkBrowser profiles via MCP.",
                            "mimeType": "text/markdown",
                        },
                    ]
                }
            elif method == "resources/read":
                result = self._read_resource(str(params.get("uri") or ""))
            elif method == "prompts/list":
                result = {
                    "prompts": [
                        {
                            "name": "open-account-profile",
                            "description": "Find the profile logged into a specific social/Google account, start it, and take a snapshot.",
                            "arguments": [{"name": "account", "description": "Email, @handle, or profile name", "required": True}],
                        }
                    ]
                }
            elif method == "prompts/get":
                pname = str(params.get("name") or "")
                pargs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                if pname != "open-account-profile":
                    raise KeyError(f"Unknown prompt: {pname}")
                acc = str(pargs.get("account") or "")
                result = {
                    "description": "Open and inspect a profile by account identifier.",
                    "messages": [
                        {
                            "role": "user",
                            "content": {
                                "type": "text",
                                "text": (
                                    f"Find the CloakBrowser profile matching '{acc}' using `find_profiles`, "
                                    "launch it with `start_profile`, then call `browser_snapshot` to report the current page."
                                ),
                            },
                        }
                    ],
                }
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }

            return {"jsonrpc": "2.0", "id": msg_id, "result": result}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32603, "message": str(exc) or exc.__class__.__name__},
            }

    @staticmethod
    def _read_next_packet(stream: Any) -> tuple[dict[str, Any] | None, str]:
        """Read next JSON-RPC message; supports NDJSON and Content-Length framing."""
        while True:
            line = stream.readline()
            if not line:
                return None, "ndjson"
            stripped = line.strip()
            if not stripped:
                continue
            low = stripped.lower()
            if low.startswith(b"content-length:"):
                length = int(stripped.split(b":", 1)[1].strip())
                # Drain remaining headers up to blank CRLF/LF line
                while True:
                    hdr = stream.readline()
                    if not hdr or hdr.strip() == b"":
                        break
                body = stream.read(length)
                if not body:
                    return None, "lsp"
                return json.loads(body.decode("utf-8")), "lsp"
            return json.loads(stripped.decode("utf-8")), "ndjson"

    @staticmethod
    def _write_packet(stream: Any, payload: dict[str, Any], framing: str = "ndjson") -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if framing == "lsp":
            header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
            stream.write(header + encoded)
        else:
            stream.write(encoded + b"\n")
        stream.flush()

    def serve_stdio(self, stdin: Any = None, stdout: Any = None) -> int:
        in_stream = stdin if stdin is not None else sys.stdin.buffer
        out_stream = stdout if stdout is not None else sys.stdout.buffer
        logger.info("MCP stdio server ready (mode=%s)", self.backend.mode())
        while True:
            try:
                msg, framing = self._read_next_packet(in_stream)
            except Exception as exc:
                logger.error("Malformed input frame: %s", exc)
                self._write_packet(
                    out_stream,
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}},
                )
                continue
            if msg is None:
                break
            resp = self.handle_message(msg)
            if resp is not None:
                self._write_packet(out_stream, resp, framing=framing)
        return 0


def build_mcp_client_config(
    *,
    python_exe: str | None = None,
    app_dir: str | None = None,
    exe_path: str | None = None,
) -> dict[str, Any]:
    """Return copy-paste ready MCP configuration JSON for Antigravity, Claude, and Cursor."""
    if exe_path and Path(exe_path).is_file():
        server_entry: dict[str, Any] = {
            "command": str(Path(exe_path).resolve()),
            "args": ["--mcp"],
        }
    else:
        py = python_exe or sys.executable
        root = Path(app_dir) if app_dir else core.APP_ROOT
        server_entry = {
            "command": str(py),
            "args": [str((root / "cloak_mcp_server.py").resolve())],
        }
    return {
        "mcpServers": {
            "cloakbrowser": server_entry,
        }
    }


def main(argv: list[str] | None = None) -> int:
    core.ensure_dirs()
    server = McpStdioServer()
    return server.serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
