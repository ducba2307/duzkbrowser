"""Zero-dependency MCP (Model Context Protocol) stdio server for DuzkBrowser.

Supports Hybrid operation:
- When the DuzkBrowser Manager GUI is running (LocalAPIServer on 127.0.0.1),
  routes lifecycle and store operations over HTTP Bearer API (bypassing system
  HTTP proxies for loopback) so GUI and AI agents share live sessions.
- When the GUI is closed, falls back transparently to direct ProfileStore,
  ProxyStore, ContentStore, AffiliateLinkStore, and standalone DuzkBrowser
  subprocesses with --remote-debugging-port enabled.
- Connects directly via Playwright CDP for fast token-efficient DOM snapshots,
  JS evaluation, element interaction, tab control, synchronous workflows, and
  base64 screenshots.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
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

if not getattr(sys, "frozen", False):
    _MCP_FILE = Path(__file__).resolve()
    _MCP_ROOT = _MCP_FILE.parents[2] if _MCP_FILE.parent.name == "server" else _MCP_FILE.parent
    for _sub in (
        _MCP_ROOT,
        _MCP_ROOT / "src" / "core",
        _MCP_ROOT / "src" / "automation",
        _MCP_ROOT / "src" / "server",
        _MCP_ROOT / "src" / "ui",
    ):
        _s = str(_sub)
        if _s not in sys.path:
            sys.path.insert(0, _s)

import account_discovery
import account_vault
import analytics_core
import api_server
import automation_scheduler
import content_affiliate
import creator_ops
from duzk_engine import aria_snapshot as aria_snap
from duzk_engine import session_tools
import manager_core as core
import mcp_config_writer
import warmup_presets
import workflow_core
import uuid

# Never log to stdout; stdout is reserved strictly for MCP JSON-RPC frames.
logger = logging.getLogger("duzk_mcp")
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stderr)
    _handler.setFormatter(logging.Formatter("[duzk-mcp] %(levelname)s: %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)

MCP_PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_PROTOCOL_VERSIONS = ("2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

TOOL_REST_PARITY: tuple[tuple[str, str, str], ...] = (
    ("health_check", "GET", "/api/v2/health"),
    ("find_profiles", "GET", "/api/v2/profiles"),
    ("get_profile_detail", "GET", "/api/v2/profiles/{id}"),
    ("create_profile", "POST", "/api/v2/profiles"),
    ("update_profile", "PATCH", "/api/v2/profiles/{id}"),
    ("delete_profile", "DELETE", "/api/v2/profiles/{id}"),
    ("clone_profile", "POST", "/api/v2/profiles/{id}/clone"),
    ("scan_accounts", "POST", "/api/v2/profiles/scan-accounts"),
    ("get_2fa_otp", "GET", "/api/v2/profiles/{id}/otp"),
    ("list_proxies", "GET", "/api/v2/proxies"),
    ("create_proxy", "POST", "/api/v2/proxies"),
    ("test_proxy", "POST", "/api/v2/proxies/{id}/test"),
    ("start_profile", "POST", "/api/v1/profiles/{id}/start"),
    ("stop_profile", "POST", "/api/v1/profiles/{id}/stop"),
    ("get_cookies", "GET", "/api/v1/profiles/{id}/cookies"),
    ("set_cookies", "POST", "/api/v1/profiles/{id}/cookies"),
    ("run_workflow", "POST", "/api/v2/profiles/{id}/workflow-sync"),
    ("sync_profile_platforms", "POST", "/api/v2/profiles/sync-platforms"),
    ("diversify_fingerprints", "POST", "/api/v2/profiles/diversify-fingerprints"),
    ("clean_profile_caches", "POST", "/api/v2/maintenance/clean-caches"),
    ("content_library", "GET", "/api/v2/contents"),
    ("content_library", "POST", "/api/v2/contents"),
    ("affiliate_links", "GET", "/api/v2/affiliate/links"),
    ("affiliate_links", "POST", "/api/v2/affiliate/links"),
    ("prepare_social_post", "POST", "/api/v2/profiles/{id}/publish"),
    ("check_account_health", "POST", "/api/v2/profiles/{id}/health"),
    ("collect_channel_metrics", "POST", "/api/v2/analytics/collect"),
    ("get_channel_analytics", "GET", "/api/v2/analytics/summary"),
    ("get_channel_analytics", "GET", "/api/v2/analytics/history"),
    ("get_channel_insights", "GET", "/api/v2/analytics/insights"),
    ("manage_campaigns", "GET", "/api/v2/campaigns"),
    ("manage_campaigns", "POST", "/api/v2/campaigns"),
    ("manage_campaigns", "GET", "/api/v2/campaigns/{id}/plan"),
    ("run_campaign", "POST", "/api/v2/campaigns/{id}/run"),
    ("warmup_schedule", "GET", "/api/v2/warmup-schedule"),
    ("warmup_schedule", "POST", "/api/v2/warmup-schedule"),
    ("run_cookie_robot", "POST", "/api/v2/cookie-robot/run"),
    ("manage_schedules", "GET", "/api/v2/schedules"),
    ("manage_schedules", "POST", "/api/v2/schedules"),
    ("manage_schedules", "DELETE", "/api/v2/schedules/{id}"),
    ("manage_schedules", "POST", "/api/v2/schedules/{id}/run"),
)


_safe_unprotect = core.reveal_secret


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
    """Manages DuzkBrowser child processes when GUI LocalAPIServer is offline.

    Thread-safe and fail-closed on proxy misconfiguration:
    - Profiles without proxy launch via raw Chromium binary subprocess.
    - Unauthenticated proxies pass ``--proxy-server=<server>`` directly.
    - Authenticated proxies launch via ``duzk_engine.launcher``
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
        urls = core.safe_launch_urls(
            [start_url] if start_url else [profile.get("home_url"), *(profile.get("start_pages") or [])]
        )
        extension_paths = core.launch_extension_paths(profile)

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

                    ctx = duzk_engine.launch_persistent_context(
                        folder,
                        **core.build_profile_launch_kwargs(
                            profile, proxy, headless=headless, debug_port=port
                        ),
                    )
                    state["ws"] = self._normalize_ws(self._probe_ws_endpoint(port, timeout=15.0), port)
                    ready.set()
                    page = ctx.pages[0] if ctx.pages else ctx.new_page()
                    for idx, u in enumerate(urls):
                        target = page if idx == 0 else ctx.new_page()
                        with suppress(Exception):
                            target.goto(u, wait_until="domcontentloaded", timeout=30000)
                    while duzk_engine.pump_session(ctx, stop_evt, 0.5):
                        pass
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

            active_kind = str(info.get("kind") or duzk_engine.DEFAULT_ENGINE_KIND)
            adapter = duzk_engine.get_adapter(active_kind)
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
                command.extend(duzk_engine.proxy_privacy_args(active_kind, proxy))
            if headless:
                command.append("--headless=new")
            if os.name == "nt":
                command.extend([
                    "--ignore-gpu-blocklist",
                    "--disable-features=AutoDeElevate",
                    "--edge-skip-compat-layer-relaunch",
                ])

            bridge_dir = duzk_engine.ensure_runtime_bridge_extension(
                folder,
                int(profile["fingerprint_seed"]),
                profile,
                engine_kind=active_kind,
            )
            if bridge_dir is not None and not headless:
                extension_paths = [str(bridge_dir), *extension_paths]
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
                    "pid": proc.pid,
                    "creation_time": session_tools.get_process_creation_time(proc.pid),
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
                    killed = session_tools.kill_process_tree_verified(
                        int(entry.get("pid") or proc.pid),
                        expected_creation_time=entry.get("creation_time"),
                        force=True,
                    )
                    if not killed and entry.get("creation_time") is None:
                        proc.kill()
                    with suppress(Exception):
                        proc.wait(timeout=2.0)
            return True
        finally:
            if lock_obj is not None:
                with suppress(Exception):
                    lock_obj.release()


class CdpPageController:
    """Direct Playwright CDP automation & LLM-friendly data extraction."""

    def __init__(self) -> None:
        self._refs: dict[tuple[str, int], dict[str, dict[str, Any]]] = {}
        self._snapshots: dict[tuple[str, int], str] = {}
        self._rec_lock = threading.RLock()
        self._recorders: dict[tuple[str, int], dict[str, Any]] = {}

    _SNAPSHOT_JS = """(opts) => {
        const maxText = opts.maxText || 4000;
        const maxLinks = opts.maxLinks || 30;
        const maxInteractive = opts.maxInteractive || 45;
        const clean = (s) => String(s || '').replace(/\\s+/g, ' ').trim();
        const isVisible = (el) => {
            if (!el || el.nodeType !== 1) return false;
            if (typeof el.checkVisibility === 'function') {
                return el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
            }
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
        with sync_playwright() as pw:
            browser = None
            last_err: Exception | None = None
            for attempt in range(max(1, int(retries))):
                try:
                    browser = pw.chromium.connect_over_cdp(endpoint)
                    break
                except Exception as exc:
                    last_err = exc
                    if attempt + 1 < retries:
                        time.sleep(0.35)
            if browser is None:
                assert last_err is not None
                raise last_err
            yield browser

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
        include_aria: bool = True,
        mode: str = "full",
        highlight_refs: bool = False,
    ) -> dict[str, Any]:
        snap_mode = str(mode or "full").strip().lower()
        if snap_mode not in ("full", "compact", "diff"):
            raise ValueError(f"Unsupported snapshot mode {mode!r}. Expected: full, compact, diff")

        endpoint = self._endpoint_for(debug_port, ws_endpoint)
        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            page, pages = self._pick_page(browser, tab_index=tab_index)
            data = page.evaluate(
                self._SNAPSHOT_JS,
                {
                    "maxText": int(max_text_chars),
                    "includeLinks": bool(include_links) if snap_mode == "full" else False,
                    "includeInteractive": bool(include_interactive) if snap_mode == "full" else False,
                    "maxLinks": int(max_links),
                    "maxInteractive": int(max_interactive),
                },
            )
            tidx = pages.index(page) if page in pages else 0
            aria_text = ""
            refs: dict[str, dict[str, Any]] = {}
            if include_aria or snap_mode in ("compact", "diff"):
                raw_aria = ""
                with suppress(Exception):
                    root_loc = page.locator(":root")
                    if hasattr(root_loc, "aria_snapshot"):
                        raw_aria = str(root_loc.aria_snapshot() or "")
                if raw_aria:
                    aria_text, refs = aria_snap.annotate_aria_snapshot(raw_aria)
                    self._refs[(endpoint, tidx)] = refs

            prev_aria = self._snapshots.get((endpoint, tidx), "")
            if aria_text:
                self._snapshots[(endpoint, tidx)] = aria_text

            data["ok"] = True
            data["mode"] = snap_mode
            data["tab_index"] = tidx
            data["tabs_count"] = len(pages)

            if snap_mode == "compact":
                compact_text = aria_snap.compact_aria_snapshot(aria_text) if aria_text else ""
                if aria_text:
                    data.pop("visible_text", None)
                    data.pop("links", None)
                    data.pop("interactive", None)
                data["aria_snapshot"] = compact_text
                if refs:
                    data["refs"] = refs
                    data["aria_refs_count"] = len(refs)
            elif snap_mode == "diff":
                diff_info = aria_snap.diff_aria_snapshots(prev_aria, aria_text)
                if aria_text or prev_aria:
                    data.pop("visible_text", None)
                    data.pop("links", None)
                    data.pop("interactive", None)
                data["unchanged"] = diff_info["unchanged"]
                data["diff"] = diff_info["diff"]
                data["added"] = diff_info["added"]
                data["removed"] = diff_info["removed"]
                data["saved_chars"] = diff_info["saved_chars"]
                data["aria_snapshot"] = diff_info["diff"]
                if refs:
                    data["refs"] = refs
                    data["aria_refs_count"] = len(refs)
            else:
                if aria_text:
                    data["aria_snapshot"] = aria_text
                    data["refs"] = refs
                    data["aria_refs_count"] = len(refs)

            if highlight_refs and refs:
                data["highlight_result"] = aria_snap.highlight_aria_refs(page, refs)
            return data

    def highlight_refs(
        self,
        *,
        debug_port: int | None,
        ws_endpoint: str | None,
        clear: bool = False,
        tab_index: int | None = None,
        refresh_snapshot: bool = True,
    ) -> dict[str, Any]:
        endpoint = self._endpoint_for(debug_port, ws_endpoint)
        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            page, pages = self._pick_page(browser, tab_index=tab_index)
            tidx = pages.index(page) if page in pages else 0
            if clear:
                cleared = aria_snap.clear_aria_highlights(page)
                return {
                    "ok": True,
                    "cleared": bool(cleared),
                    "url": page.url,
                    "tab_index": tidx,
                }
            if refresh_snapshot or (endpoint, tidx) not in self._refs:
                refs = self._capture_aria_refs(page, endpoint, tidx)
            else:
                refs = dict(self._refs.get((endpoint, tidx)) or {})
            res = aria_snap.highlight_aria_refs(page, refs)
            return {
                "cleared": False,
                "url": page.url,
                "tab_index": tidx,
                **res,
            }

    def _find_recorder_entry(
        self,
        key_prefix: str,
        tab_index: int | None,
    ) -> tuple[tuple[str, int] | None, dict[str, Any] | None]:
        with self._rec_lock:
            if tab_index is not None:
                key = (key_prefix, int(tab_index))
                entry = self._recorders.get(key)
                return (key, entry) if entry is not None else (None, None)
            active = [
                (k, v)
                for k, v in self._recorders.items()
                if k[0] == key_prefix and v.get("recording")
            ]
            if active:
                return active[-1]
            matches = [(k, v) for k, v in self._recorders.items() if k[0] == key_prefix]
            if matches:
                return matches[-1]
            return None, None

    def record_actions(
        self,
        *,
        debug_port: int | None = None,
        ws_endpoint: str | None = None,
        action: str = "status",
        tab_index: int | None = None,
        profile_id: str = "",
        name: str = "",
        recording_root: Path | None = None,
    ) -> dict[str, Any]:
        act = str(action or "status").strip().lower()
        if act not in ("start", "status", "stop", "to_workflow"):
            raise ValueError(
                f"Unsupported recording action {action!r}. Expected: start, status, stop, to_workflow"
            )

        key_prefix = str(profile_id or "").strip() or (
            self._endpoint_for(debug_port, ws_endpoint) if (debug_port or ws_endpoint) else "default"
        )

        if act == "start":
            existing_key, existing_entry = self._find_recorder_entry(key_prefix, tab_index)
            if (
                existing_entry is not None
                and existing_entry.get("recording")
                and existing_entry.get("thread") is not None
                and existing_entry["thread"].is_alive()
            ):
                rec_obj: session_tools.LiveCdpActionRecorder = existing_entry["recorder"]
                events = rec_obj.get_events()
                steps = rec_obj.to_workflow_steps()
                return {
                    "ok": True,
                    "action": "start",
                    "recording": True,
                    "already_recording": True,
                    "tab_index": existing_entry["tab_index"],
                    "recording_dir": str(rec_obj.recording_dir),
                    "events_count": len(events),
                    "steps_count": len(steps),
                }

            self._endpoint_for(debug_port, ws_endpoint)
            base_dir = Path(recording_root) if recording_root else (core.DATA_ROOT / "recordings")
            rec_dir = base_dir / f"rec_{uuid.uuid4().hex[:10]}"
            recorder = session_tools.LiveCdpActionRecorder(
                rec_dir,
                name=name or key_prefix,
                title=name or key_prefix,
            )
            ready_evt = threading.Event()
            stop_evt = threading.Event()
            state: dict[str, Any] = {"tab_index": int(tab_index or 0), "url": "", "error": None, "exported": None}

            def _rec_worker() -> None:
                try:
                    with self._cdp_browser(debug_port, ws_endpoint) as browser:
                        page, pages = self._pick_page(browser, tab_index=tab_index)
                        tidx = pages.index(page) if page in pages else 0
                        state["tab_index"] = tidx
                        state["url"] = str(getattr(page, "url", "") or "")
                        recorder.attach(page)
                        ready_evt.set()
                        while not stop_evt.is_set():
                            t0 = time.monotonic()
                            with suppress(Exception):
                                if hasattr(page, "wait_for_timeout"):
                                    page.wait_for_timeout(120)
                            if (time.monotonic() - t0) < 0.05:
                                stop_evt.wait(0.12)
                        state["exported"] = recorder.stop_and_export()
                except Exception as exc:
                    state["error"] = str(exc) or exc.__class__.__name__
                    with suppress(Exception):
                        recorder.detach()
                    ready_evt.set()

            thread = threading.Thread(
                target=_rec_worker,
                name=f"cdp-rec-{key_prefix[:8]}",
                daemon=True,
            )
            thread.start()
            if not ready_evt.wait(timeout=15.0):
                stop_evt.set()
                raise RuntimeError("Timed out starting LiveCdpActionRecorder over CDP.")
            if state.get("error"):
                raise RuntimeError(str(state["error"]))

            tidx_bound = int(state["tab_index"])
            with self._rec_lock:
                self._recorders[(key_prefix, tidx_bound)] = {
                    "recorder": recorder,
                    "thread": thread,
                    "stop_event": stop_evt,
                    "state": state,
                    "recording": True,
                    "tab_index": tidx_bound,
                }
            return {
                "ok": True,
                "action": "start",
                "recording": True,
                "tab_index": tidx_bound,
                "url": state["url"],
                "recording_dir": str(recorder.recording_dir),
                "events_count": 0,
                "steps_count": 0,
            }

        rec_key, entry = self._find_recorder_entry(key_prefix, tab_index)
        if act == "status":
            if entry is None:
                return {
                    "ok": True,
                    "action": "status",
                    "recording": False,
                    "events_count": 0,
                    "steps_count": 0,
                    "events": [],
                    "steps": [],
                }
            rec_obj = entry["recorder"]
            events = rec_obj.get_events()
            steps = rec_obj.to_workflow_steps()
            is_rec = bool(entry.get("recording") and entry.get("thread") is not None and entry["thread"].is_alive())
            return {
                "ok": True,
                "action": "status",
                "recording": is_rec,
                "tab_index": entry["tab_index"],
                "events_count": len(events),
                "steps_count": len(steps),
                "events": events,
                "steps": steps,
            }

        if entry is None:
            raise KeyError("Chưa có phiên ghi thao tác nào cho hồ sơ/tab này; hãy gọi action='start' trước.")

        if act == "stop":
            entry["stop_event"].set()
            th = entry.get("thread")
            if th is not None and th.is_alive():
                th.join(timeout=10.0)
            entry["recording"] = False
            exported = entry["state"].get("exported")
            if not isinstance(exported, dict):
                exported = entry["recorder"].stop_and_export()
            return {
                "ok": True,
                "action": "stop",
                "recording": False,
                "tab_index": entry["tab_index"],
                **exported,
            }

        # to_workflow
        raw_steps = entry["recorder"].to_workflow_steps()
        steps = workflow_core.validate_workflow_steps(raw_steps) if raw_steps else []
        is_rec = bool(entry.get("recording") and entry.get("thread") is not None and entry["thread"].is_alive())
        return {
            "ok": True,
            "action": "to_workflow",
            "recording": is_rec,
            "tab_index": entry["tab_index"],
            "steps_count": len(steps),
            "steps": steps,
        }

    def _capture_aria_refs(self, page: Any, endpoint: str, tab_idx: int) -> dict[str, dict[str, Any]]:
        raw_aria = ""
        with suppress(Exception):
            root_loc = page.locator(":root")
            if hasattr(root_loc, "aria_snapshot"):
                raw_aria = str(root_loc.aria_snapshot() or "")
        if not raw_aria:
            return dict(self._refs.get((endpoint, tab_idx)) or {})
        _, refs = aria_snap.annotate_aria_snapshot(raw_aria)
        self._refs[(endpoint, tab_idx)] = refs
        return refs

    def _resolve_ref_info(
        self,
        page: Any,
        endpoint: str,
        tab_idx: int,
        ref: str,
        *,
        expected_role: str = "",
        expected_accessible_name: str = "",
    ) -> dict[str, Any]:
        ref_key = str(ref or "").strip()
        if not ref_key:
            raise ValueError("Thiếu tham số ref (ví dụ 'e1').")
        refs = self._refs.get((endpoint, tab_idx))
        if not refs or ref_key not in refs:
            refs = self._capture_aria_refs(page, endpoint, tab_idx)
        info = (refs or {}).get(ref_key)
        if not info:
            raise KeyError(f"Không tìm thấy phần tử '{ref_key}' trong ARIA snapshot; hãy gọi browser_snapshot lại.")
        if expected_role and str(info.get("role") or "").lower() != expected_role.strip().lower():
            raise ValueError(
                f"Ref {ref_key} có role='{info.get('role')}', không khớp expected_role='{expected_role}'."
            )
        if expected_accessible_name:
            got_name = aria_snap.normalized_accessible_name(info.get("name"))
            want_name = aria_snap.normalized_accessible_name(expected_accessible_name)
            if want_name not in got_name:
                raise ValueError(
                    f"Ref {ref_key} có name='{info.get('name')}', không khớp expected_accessible_name='{expected_accessible_name}'."
                )
        return info

    def click_ref(
        self,
        *,
        debug_port: int | None,
        ws_endpoint: str | None,
        ref: str,
        expected_role: str = "",
        expected_accessible_name: str = "",
        timeout_ms: int = 15000,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        endpoint = self._endpoint_for(debug_port, ws_endpoint)
        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            page, pages = self._pick_page(browser, tab_index=tab_index)
            tidx = pages.index(page) if page in pages else 0
            info = self._resolve_ref_info(
                page,
                endpoint,
                tidx,
                ref,
                expected_role=expected_role,
                expected_accessible_name=expected_accessible_name,
            )
            loc = aria_snap.resolve_ref_locator(page, info)
            loc.click(timeout=int(timeout_ms))
            return {"ok": True, "ref": ref, "role": info["role"], "name": info.get("name", ""), "url": page.url}

    def type_ref(
        self,
        *,
        debug_port: int | None,
        ws_endpoint: str | None,
        ref: str,
        text: str,
        clear_first: bool = True,
        slate_mode: bool = True,
        timeout_ms: int = 15000,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        endpoint = self._endpoint_for(debug_port, ws_endpoint)
        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            page, pages = self._pick_page(browser, tab_index=tab_index)
            tidx = pages.index(page) if page in pages else 0
            info = self._resolve_ref_info(page, endpoint, tidx, ref)
            loc = aria_snap.resolve_ref_locator(page, info)
            loc.click(timeout=int(timeout_ms))
            used_slate = False
            if slate_mode:
                used_slate = creator_ops.fill_rich_editor_playwright(page, loc, text)
            if not used_slate:
                if clear_first:
                    loc.fill(text, timeout=int(timeout_ms))
                else:
                    loc.type(text, delay=35, timeout=int(timeout_ms))
            return {"ok": True, "ref": ref, "slate_mode": used_slate, "url": page.url}

    def extract_schema(
        self,
        *,
        debug_port: int | None,
        ws_endpoint: str | None,
        schema: dict[str, Any],
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        endpoint = self._endpoint_for(debug_port, ws_endpoint)
        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            page, pages = self._pick_page(browser, tab_index=tab_index)
            tidx = pages.index(page) if page in pages else 0
            refs = self._capture_aria_refs(page, endpoint, tidx)
            extracted = aria_snap.extract_deterministic(schema, refs)
            return {
                "ok": True,
                "url": page.url,
                "refs_count": len(refs),
                "data": extracted,
            }

    def upload_file(
        self,
        *,
        debug_port: int | None,
        ws_endpoint: str | None,
        file_paths: list[str],
        selector: str = "",
        ref: str = "",
        timeout_ms: int = 15000,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        files = [str(Path(p).resolve()) for p in (file_paths or []) if str(p or "").strip()]
        if not files or any(not Path(p).is_file() for p in files):
            raise FileNotFoundError("Không tìm thấy một hoặc nhiều file cần upload.")
        endpoint = self._endpoint_for(debug_port, ws_endpoint)
        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            page, pages = self._pick_page(browser, tab_index=tab_index)
            tidx = pages.index(page) if page in pages else 0
            if ref:
                info = self._resolve_ref_info(page, endpoint, tidx, ref)
                loc = aria_snap.resolve_ref_locator(page, info)
            elif selector:
                loc = page.locator(selector).first
            else:
                loc = page.locator("input[type='file']").first
            loc.set_input_files(files if len(files) > 1 else files[0], timeout=int(timeout_ms))
            return {"ok": True, "uploaded_count": len(files), "files": files, "url": page.url}

    def wait_for_network_idle(
        self,
        *,
        debug_port: int | None,
        ws_endpoint: str | None,
        timeout_ms: int = 10000,
        idle_ms: int = 500,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        with self._cdp_browser(debug_port, ws_endpoint) as browser:
            page, _ = self._pick_page(browser, tab_index=tab_index)
            res = aria_snap.wait_for_network_idle_page(page, timeout_ms=timeout_ms, idle_ms=idle_ms)
            return {**res, "url": page.url}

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
        self.downloads = session_tools.DownloadCaptureManager(self.data_root / "downloads")
        self.page_leases = session_tools.PageLeaseTracker()
        self._opener = _no_proxy_opener()

    def _api_credentials(self) -> tuple[str, str]:
        cfg = self._load_api_config()
        port = int(cfg.get("port") or api_server.DEFAULT_PORT)
        token = str(cfg.get("token") or "").strip()
        return f"http://127.0.0.1:{port}", token

    def _pin_blocked(self, profile: dict[str, Any]) -> bool:
        return bool(profile.get("pin_hash")) and not self._load_api_config().get("allow_pin_locked", False)

    def _require_unlocked(self, profile: dict[str, Any] | None) -> None:
        """Apply the GUI's PIN policy when MCP works directly on the stores."""
        if profile and self._pin_blocked(profile):
            raise PermissionError("Hồ sơ đang khóa PIN và chưa cho phép truy cập qua API/MCP.")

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

    def _writable(self, factory: Any) -> Any:
        """Open a store for direct writing, refusing while a GUI owns the same files.

        The GUI keeps profiles in memory and rewrites the whole file on save, so a
        direct write made while it is open would be silently lost.
        """
        if core.manager_instance_running(self.data_root):
            raise RuntimeError(
                "DuzkBrowser Manager đang mở nhưng Local API không phản hồi. "
                "Hãy bật Local API trong app (hoặc đóng app) rồi thử lại."
            )
        return factory()

    def _record_profile(self, profile_id: str, fields: dict[str, Any]) -> None:
        """Save runtime metadata on a freshly loaded store; skipped while a GUI owns the data."""
        if core.manager_instance_running(self.data_root):
            return
        store = self._profile_store_factory()
        profile = store.get(profile_id)
        if profile:
            profile.update(fields)
            store.save()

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
        locked = self._pin_blocked(profile)
        detail = _serialize_profile_for_mcp(profile, include_secrets=not locked)
        detail.pop("pin_hash", None)
        detail["secrets_locked"] = locked
        if locked:
            detail["account_password"] = ""
            detail["account_2fa_secret"] = ""
        return {
            "ok": True,
            "mode": "standalone",
            "profile": detail,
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
        store = self._writable(self._profile_store_factory)
        stats = core.scan_all_profiles_accounts(store, profile_ids=[pid] if pid else None)
        return {"ok": True, "mode": "standalone", **stats}

    def create_profile(self, fields: dict[str, Any]) -> dict[str, Any]:
        if self.gui_api_available():
            return self._api_request("POST", "/api/v2/profiles", body=fields, timeout=10.0)
        store = self._writable(self._profile_store_factory)
        payload = dict(fields)
        account_vault.apply_account_fields(payload, payload, encrypt_fn=core.protect_secret)
        created = store.upsert(payload)
        return {"ok": True, "mode": "standalone", "profile": _serialize_profile_for_mcp(created, include_secrets=True)}

    def update_profile(self, profile_ref: str, fields: dict[str, Any]) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            return self._api_request("PATCH", f"/api/v2/profiles/{urllib.parse.quote(pid)}", body=fields, timeout=10.0)
        store = self._writable(self._profile_store_factory)
        existing = store.get(pid)
        if not existing:
            raise KeyError(f"Profile '{pid}' not found")
        self._require_unlocked(existing)
        patch = dict(fields)
        for protected in ("id", "fingerprint_seed", "pin_hash"):
            patch.pop(protected, None)
        account_vault.apply_account_fields(patch, patch, encrypt_fn=core.protect_secret, partial=True)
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
        store = self._writable(self._profile_store_factory)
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
        store = self._writable(self._profile_store_factory)
        profile = store.get(pid)
        if not profile:
            raise KeyError(f"Profile '{pid}' not found")
        self._require_unlocked(profile)
        if self.browser_manager.is_running(pid):
            self.browser_manager.stop(pid)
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
        self._require_unlocked(profile)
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
        store = self._writable(self._proxy_store_factory)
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
        if not core.manager_instance_running(self.data_root):
            store = self._proxy_store_factory()
            current = store.get(proxy_id)
            if current:
                current["health"] = health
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
        self._require_unlocked(profile)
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
        self._record_profile(pid, {"last_opened_at": datetime.now().isoformat(timespec="seconds")})
        return {"mode": "standalone", **res}

    def stop_profile(self, profile_ref: str) -> dict[str, Any]:
        pid = self.resolve_profile_id(profile_ref)
        if self.gui_api_available():
            return self._api_request("POST", f"/api/v1/profiles/{urllib.parse.quote(pid)}/stop", body={}, timeout=15.0)
        stopped = self.browser_manager.stop(pid)
        profile = self._profile_store_factory().get(pid)
        if profile:
            fields: dict[str, Any] = {}
            with suppress(Exception):
                fields.update(
                    account_discovery.scan_profile_accounts(core.profile_folder(pid), profile=profile)
                )
            fields["last_closed_at"] = datetime.now().isoformat(timespec="seconds")
            self._record_profile(pid, fields)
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
                raise RuntimeError("Hồ sơ đang được người dùng mở ở chế độ thường (không có cổng điều khiển). Hãy nhờ họ đóng hồ sơ, rồi gọi start_profile.")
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
        self._require_unlocked(self._profile_store_factory().get(pid))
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
        self._require_unlocked(self._profile_store_factory().get(pid))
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
        mode: str = "full",
        highlight_refs: bool = False,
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
                mode=mode,
                highlight_refs=highlight_refs,
            ),
        }

    def browser_highlight_refs(
        self,
        profile_ref: str,
        *,
        clear: bool = False,
        tab_index: int | None = None,
        refresh_snapshot: bool = True,
    ) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=False)
        return {
            "profile_id": pid,
            **self.cdp.highlight_refs(
                debug_port=port,
                ws_endpoint=ws,
                clear=clear,
                tab_index=tab_index,
                refresh_snapshot=refresh_snapshot,
            ),
        }

    def browser_record_actions(
        self,
        profile_ref: str,
        *,
        action: str = "status",
        tab_index: int | None = None,
        name: str = "",
        save_workflow: bool = False,
        auto_start: bool = False,
    ) -> dict[str, Any]:
        act = str(action or "status").strip().lower()
        if act == "start":
            pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=auto_start)
        else:
            pid = self.resolve_profile_id(profile_ref)
            port, ws = None, None
            with suppress(Exception):
                _, port, ws = self._running_cdp_endpoint(pid, auto_start=False)
        res = self.cdp.record_actions(
            debug_port=port,
            ws_endpoint=ws,
            action=act,
            tab_index=tab_index,
            profile_id=pid,
            name=name,
            recording_root=self.data_root / "recordings",
        )
        out = {"profile_id": pid, **res}
        if act == "to_workflow" and save_workflow:
            steps = list(out.get("steps") or [])
            if not steps:
                raise ValueError("Không có bước workflow nào đã ghi để lưu.")
            wf_store = workflow_core.WorkflowStore(self.data_root / "workflows.json")
            wf_name = str(name or f"Recorded {pid[:8]} {datetime.now().strftime('%H:%M:%S')}").strip()
            saved_wf = wf_store.create(wf_name, steps, description="Recorded via LiveCdpActionRecorder")
            out["workflow"] = saved_wf
        return out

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

    def browser_click_ref(
        self,
        profile_ref: str,
        *,
        ref: str,
        expected_role: str = "",
        expected_accessible_name: str = "",
        timeout_ms: int = 15000,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=False)
        return {
            "profile_id": pid,
            **self.cdp.click_ref(
                debug_port=port,
                ws_endpoint=ws,
                ref=ref,
                expected_role=expected_role,
                expected_accessible_name=expected_accessible_name,
                timeout_ms=timeout_ms,
                tab_index=tab_index,
            ),
        }

    def browser_type_ref(
        self,
        profile_ref: str,
        *,
        ref: str,
        text: str,
        clear_first: bool = True,
        slate_mode: bool = True,
        timeout_ms: int = 15000,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=False)
        return {
            "profile_id": pid,
            **self.cdp.type_ref(
                debug_port=port,
                ws_endpoint=ws,
                ref=ref,
                text=text,
                clear_first=clear_first,
                slate_mode=slate_mode,
                timeout_ms=timeout_ms,
                tab_index=tab_index,
            ),
        }

    def browser_extract_schema(
        self,
        profile_ref: str,
        *,
        schema: dict[str, Any],
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=False)
        return {
            "profile_id": pid,
            **self.cdp.extract_schema(
                debug_port=port,
                ws_endpoint=ws,
                schema=schema,
                tab_index=tab_index,
            ),
        }

    def browser_upload_file(
        self,
        profile_ref: str,
        *,
        file_paths: list[str],
        selector: str = "",
        ref: str = "",
        timeout_ms: int = 15000,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=False)
        return {
            "profile_id": pid,
            **self.cdp.upload_file(
                debug_port=port,
                ws_endpoint=ws,
                file_paths=file_paths,
                selector=selector,
                ref=ref,
                timeout_ms=timeout_ms,
                tab_index=tab_index,
            ),
        }

    def browser_wait_for_network_idle(
        self,
        profile_ref: str,
        *,
        timeout_ms: int = 10000,
        idle_ms: int = 500,
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        pid, port, ws = self._running_cdp_endpoint(profile_ref, auto_start=False)
        return {
            "profile_id": pid,
            **self.cdp.wait_for_network_idle(
                debug_port=port,
                ws_endpoint=ws,
                timeout_ms=timeout_ms,
                idle_ms=idle_ms,
                tab_index=tab_index,
            ),
        }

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
        profile = self._profile_store_factory().get(pid) or {}
        if not self._pin_blocked(profile):
            variables = core.profile_workflow_variables(profile, variables)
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
            "cookie_robot": warmup_presets.cookie_robot_presets(),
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
        store = (
            self._profile_store_factory()
            if self.gui_api_available()
            else self._writable(self._profile_store_factory)
        )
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
        min_interval_seconds: float = 0.0,
        max_daily_posts: int = 0,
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
            min_interval_seconds=min_interval_seconds,
            max_daily_posts=max_daily_posts,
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

    def diversify_fingerprints(
        self,
        *,
        profile_ref: str = "",
        profile_ids: list[str] | None = None,
        force_duplicates: bool = True,
        force_all: bool = False,
        include_params: bool = True,
    ) -> dict[str, Any]:
        targets: list[str] = []
        if profile_ref:
            targets.append(self.resolve_profile_id(profile_ref))
        for raw_ref in profile_ids or []:
            s = str(raw_ref or "").strip()
            if s:
                targets.append(self.resolve_profile_id(s))
        unique_targets = list(dict.fromkeys(targets))
        body: dict[str, Any] = {
            "force_duplicates": bool(force_duplicates),
            "force_all": bool(force_all),
            "include_params": bool(include_params),
        }
        if unique_targets:
            body["profile_ids"] = unique_targets
        if self.gui_api_available():
            with suppress(Exception):
                return self._api_request("POST", "/api/v2/profiles/diversify-fingerprints", body=body, timeout=30.0)
        store = self._writable(self._profile_store_factory)
        return core.diversify_profiles(
            store,
            profile_ids=unique_targets or None,
            force_duplicates=bool(force_duplicates),
            force_all=bool(force_all),
            include_params=bool(include_params),
        )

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

    def browser_macros(
        self,
        *,
        action: str = "list",
        macro: str = "",
        query: str = "",
        profile_ref: str = "",
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        act = str(action or "list").strip().lower()
        if act == "list":
            return {"ok": True, "macros": session_tools.get_supported_macros()}
        expanded = session_tools.expand_macro(macro, query)
        if not expanded:
            raise ValueError(
                f"Unknown macro {macro!r}. Supported: {', '.join(session_tools.get_supported_macros())}"
            )
        if act == "expand":
            return {"ok": True, "macro": macro, "query": query, "url": expanded}
        if act == "navigate":
            if not profile_ref:
                raise ValueError("profile is required when action='navigate'")
            return {"ok": True, "macro": macro, "url": expanded, **self.browser_navigate(profile_ref, url=expanded, tab_index=tab_index)}
        raise ValueError("action không hợp lệ. Hỗ trợ: list, expand, navigate")

    def browser_downloads(
        self,
        profile_ref: str = "",
        *,
        action: str = "list",
        blob_url: str = "",
        filename: str = "",
        tab_index: int | None = None,
    ) -> dict[str, Any]:
        act = str(action or "list").strip().lower()
        pid = self.resolve_profile_id(profile_ref) if profile_ref else ""
        if act == "list":
            items = self.downloads.list_downloads(profile_id=pid)
            return {"ok": True, "count": len(items), "downloads": items}
        if act == "cleanup":
            removed = self.downloads.cleanup_expired(profile_id=pid)
            return {"ok": True, "removed": removed}
        if act == "attach":
            if not pid:
                raise ValueError("profile is required for action='attach'")
            _, port, ws = self._running_cdp_endpoint(pid, auto_start=False)
            with self.cdp._cdp_browser(port, ws) as browser:
                page, _ = self.cdp._pick_page(browser, tab_index=tab_index)
                attached = self.downloads.attach_to_page(page, pid)
                return {"ok": True, "profile_id": pid, "attached": attached}
        if act == "fetch_blob":
            if not pid or not blob_url:
                raise ValueError("profile and blob_url are required for action='fetch_blob'")
            _, port, ws = self._running_cdp_endpoint(pid, auto_start=False)
            with self.cdp._cdp_browser(port, ws) as browser:
                page, _ = self.cdp._pick_page(browser, tab_index=tab_index)
                blob_res = page.evaluate(
                    session_tools.DECODE_BLOB_JS,
                    {"url": str(blob_url), "maxBytes": self.downloads.max_bytes},
                )
                raw = base64.b64decode(str((blob_res or {}).get("dataBase64") or ""))
                mime = str((blob_res or {}).get("mimeType") or "")
                fname = filename or f"blob_{uuid.uuid4().hex[:8]}.bin"
                rec = self.downloads.register_bytes(pid, fname, raw, source_url=blob_url, mime_type=mime)
                return {"ok": True, "download": rec}
        raise ValueError("action không hợp lệ. Hỗ trợ: list, cleanup, attach, fetch_blob")

    def build_sticky_proxy(
        self,
        *,
        provider: str = "generic",
        host: str,
        port: int,
        base_username: str,
        password: str,
        protocol: str = "http",
        country: str = "",
        state: str = "",
        city: str = "",
        session_id: str = "",
        session_duration_minutes: int | None = None,
        save_to_proxy_store: bool = False,
        name: str = "",
    ) -> dict[str, Any]:
        built = session_tools.build_sticky_proxy(
            provider=provider,
            host=host,
            port=port,
            base_username=base_username,
            password=password,
            protocol=protocol,
            country=country,
            state=state,
            city=city,
            session_id=session_id,
            session_duration_minutes=session_duration_minutes,
        )
        if save_to_proxy_store:
            created = self.create_proxy(
                name=name or f"{built['provider']}-{built['country'] or 'sticky'}-{built['session_id'][:6]}",
                proxy_server=built["server"],
                proxy_username=built["username"],
                proxy_password=built["password"],
            )
            built["saved_proxy"] = created
        return built

    def media_intake_ytdlp(
        self,
        *,
        url: str,
        profile_ref: str = "",
        proxy_url: str = "",
        max_filesize_mb: int = 120,
    ) -> dict[str, Any]:
        eff_proxy = str(proxy_url or "").strip()
        if not eff_proxy and profile_ref:
            pid = self.resolve_profile_id(profile_ref)
            detail = self.get_profile_detail(pid)
            prof = detail.get("profile") or {}
            pstore = self._proxy_store_factory()
            p_item = pstore.get(prof.get("proxy_id", "")) if prof.get("proxy_id") else None
            resolved = self.browser_manager._resolve_proxy(prof, p_item)
            if resolved:
                eff_proxy = resolved
        return session_tools.download_media_ytdlp(
            url,
            output_dir=self.data_root / "media_intake",
            proxy_url=eff_proxy,
            max_filesize_mb=max_filesize_mb,
        )

    def _try_gui_api(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any] | None:
        """Attempt GUI REST call when GUI is live, returning None on HTTP 501 fallback."""
        if not self.gui_api_available():
            return None
        try:
            return self._api_request(method, path, body=body, timeout=timeout)
        except RuntimeError as exc:
            if str(exc).startswith("HTTP 501"):
                return None
            raise

    def run_cookie_robot(
        self,
        *,
        action: str = "run",
        profile_ref: str = "",
        profile_ids: list[str] | None = None,
        preset_id: str = "",
        custom_urls: list[str] | str | None = None,
        max_concurrent: int = 2,
        headless: bool = True,
    ) -> dict[str, Any]:
        act = str(action or "run").strip().lower()
        if act == "list_presets":
            return {"ok": True, "presets": warmup_presets.cookie_robot_presets()}
        if act != "run":
            raise ValueError("action không hợp lệ. Hỗ trợ: run, list_presets")

        store = self._profile_store_factory()
        pstore = self._proxy_store_factory()
        all_profiles = list(store.profiles)
        if profile_ref:
            pid = self.resolve_profile_id(profile_ref)
            target_profiles = [p for p in all_profiles if p.get("id") == pid]
        elif profile_ids:
            wanted: list[str] = []
            for ref in profile_ids:
                clean_ref = str(ref or "").strip()
                if not clean_ref:
                    continue
                if any(p.get("id") == clean_ref for p in all_profiles):
                    wanted.append(clean_ref)
                else:
                    wanted.append(self.resolve_profile_id(clean_ref))
            wanted_set = set(wanted)
            target_profiles = [p for p in all_profiles if p.get("id") in wanted_set]
        else:
            target_profiles = all_profiles

        gui_res = self._try_gui_api(
            "POST",
            "/api/v2/cookie-robot/run",
            body={
                "profile_ids": [str(p.get("id") or "") for p in target_profiles if p.get("id")],
                "preset_id": preset_id,
                "custom_urls": custom_urls,
                "max_concurrent": int(max_concurrent),
                "headless": bool(headless),
            },
            timeout=120.0,
        )
        if gui_res is not None:
            return gui_res

        res = warmup_presets.run_cookie_robot_batch(
            target_profiles,
            proxy_store=pstore,
            preset_id=preset_id,
            custom_urls=custom_urls,
            max_concurrent=max_concurrent,
            headless=headless,
        )
        return {
            "ok": int(res.get("failed") or 0) == 0,
            "mode": "standalone",
            "succeeded": int(res.get("ok") or 0),
            "failed": int(res.get("failed") or 0),
            "skipped": int(res.get("skipped") or 0),
            "total": int(res.get("total") or 0),
            "stopped": bool(res.get("stopped", False)),
            "preset_id": res.get("preset_id", ""),
            "preset_name": res.get("preset_name", ""),
            "results": list(res.get("results") or []),
        }

    def _execute_schedule_and_record(
        self,
        sched: dict[str, Any],
        sched_store: automation_scheduler.AutomationScheduleStore,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        store = self._profile_store_factory()
        pstore = self._proxy_store_factory()
        ledger = creator_ops.CampaignLedger(self.data_root / "campaign_history.jsonl")
        cstore = creator_ops.CampaignStore(self.data_root / "campaigns.json")
        wf_store = workflow_core.WorkflowStore(self.data_root / "workflows.json")
        params = dict(sched.get("params") or {})
        auto_start = bool(params.get("auto_start", True))

        def _campaign_runner(task: dict[str, Any]) -> dict[str, Any]:
            _, port, ws = self._running_cdp_endpoint(task["profile_id"], auto_start=auto_start)
            return creator_ops.execute_seeding_task_cdp(
                task=task,
                debug_port=port,
                ws_endpoint=ws,
                auto_submit=bool(params.get("auto_submit", False)),
            )

        def _analytics_runner(profile: dict[str, Any], platform: str = "") -> dict[str, Any]:
            pid = str(profile.get("id") or "")
            return self.collect_channel_metrics(
                pid,
                platform=platform or str(profile.get("platform") or "TikTok Studio"),
                auto_start=auto_start,
            )

        has_explicit_cdp = bool(params.get("debug_ports") or params.get("ws_endpoints"))
        res = creator_ops.run_scheduled_target(
            sched,
            store=store,
            proxy_store=pstore,
            ledger=ledger,
            runner_fn=None if has_explicit_cdp else _campaign_runner,
            analytics_fn=None if has_explicit_cdp else _analytics_runner,
            campaign_store=cstore,
            workflow_store=wf_store,
        )
        updated = sched_store.mark_ran(
            str(sched["id"]),
            summary=str(res.get("summary") or ""),
            status="ok" if res.get("ok") else "failed",
            now=now,
        )
        return {"schedule_id": sched["id"], "schedule": updated, **res}

    def manage_schedules(
        self,
        *,
        action: str = "list",
        schedule: dict[str, Any] | None = None,
        schedule_id: str = "",
        enabled_only: bool = False,
        target_type: str = "",
        now_iso: str = "",
    ) -> dict[str, Any]:
        act = str(action or "list").strip().lower()
        sched_store = automation_scheduler.AutomationScheduleStore(self.data_root / "automation_schedules.json")

        if act == "list":
            q_parts: list[str] = []
            if enabled_only:
                q_parts.append("enabled_only=1")
            if target_type:
                q_parts.append(f"target_type={urllib.parse.quote(target_type)}")
            suffix = f"?{'&'.join(q_parts)}" if q_parts else ""
            gui_res = self._try_gui_api("GET", f"/api/v2/schedules{suffix}", timeout=8.0)
            if gui_res is not None:
                return gui_res
            items = sched_store.list_schedules(enabled_only=enabled_only, target_type=target_type)
            return {"ok": True, "count": len(items), "schedules": items}

        if act == "upsert":
            if not isinstance(schedule, dict) or not schedule:
                raise ValueError("Cần dict 'schedule' để tạo/cập nhật lịch tự động.")
            gui_res = self._try_gui_api("POST", "/api/v2/schedules", body=schedule, timeout=8.0)
            if gui_res is not None:
                return gui_res
            saved = sched_store.upsert(schedule)
            return {"ok": True, "schedule": saved}

        if act == "delete":
            sid = str(schedule_id or "").strip()
            if not sid:
                raise ValueError("Cần 'schedule_id' để xóa lịch tự động.")
            gui_res = self._try_gui_api("DELETE", f"/api/v2/schedules/{urllib.parse.quote(sid)}", timeout=8.0)
            if gui_res is not None:
                return gui_res
            return {"ok": True, "schedule_id": sid, "removed": sched_store.remove(sid)}

        if act == "run_one":
            sid = str(schedule_id or "").strip()
            if not sid:
                raise ValueError("Cần 'schedule_id' để chạy lịch tự động.")
            gui_res = self._try_gui_api("POST", f"/api/v2/schedules/{urllib.parse.quote(sid)}/run", body={}, timeout=120.0)
            if gui_res is not None:
                return gui_res
            sched = sched_store.get(sid)
            if sched is None:
                raise KeyError(f"Không tìm thấy lịch tự động '{sid}'.")
            return self._execute_schedule_and_record(sched, sched_store)

        if act == "run_due":
            now_dt: datetime | None = None
            if str(now_iso or "").strip():
                now_dt = datetime.fromisoformat(str(now_iso).strip())
            due = sched_store.evaluate_due(now=now_dt)
            results = [self._execute_schedule_and_record(item, sched_store, now=now_dt) for item in due]
            return {
                "ok": all(bool(r.get("ok")) for r in results),
                "due_count": len(due),
                "ran_count": len(results),
                "results": results,
            }

        raise ValueError("action không hợp lệ. Hỗ trợ: list, upsert, delete, run_due, run_one")

    def get_channel_insights(
        self,
        *,
        collect_batch: bool = False,
        profile_ref: str = "",
        profile_ids: list[str] | None = None,
        platform: str = "",
        auto_start: bool = True,
        max_concurrent: int = 2,
        stale_hours: float = 48.0,
        follower_drop_pct: float = 5.0,
        view_spike_ratio: float = 1.5,
        view_spike_min_delta: int = 1000,
    ) -> dict[str, Any]:
        metrics_store = analytics_core.ChannelMetricsStore(self.data_root / "channel_metrics.json")
        _, all_profiles = self._list_all_profiles_raw()

        if profile_ref:
            pid = self.resolve_profile_id(profile_ref)
            target_profiles = [p for p in all_profiles if str(p.get("id") or "") == pid]
        elif profile_ids:
            wanted = {str(x).strip() for x in profile_ids if str(x).strip()}
            target_profiles = [p for p in all_profiles if str(p.get("id") or "") in wanted]
        else:
            target_profiles = list(all_profiles)

        batch_res: dict[str, Any] | None = None
        if collect_batch:
            gui_collect = self._try_gui_api(
                "POST",
                "/api/v2/analytics/collect",
                body={
                    "profile_ids": [str(p.get("id") or "") for p in target_profiles if p.get("id")],
                    "platform": platform,
                    "auto_start": bool(auto_start),
                    "max_concurrent": int(max_concurrent),
                },
                timeout=120.0,
            )
            if gui_collect is not None:
                batch_res = gui_collect
            else:
                targets = [
                    {
                        "profile": p,
                        "platform": platform or str(p.get("platform") or ""),
                    }
                    for p in target_profiles
                ]
                batch_res = analytics_core.collect_batch_channel_metrics(
                    targets,
                    store=metrics_store,
                    endpoint_resolver=lambda prof: self._running_cdp_endpoint(
                        str(prof.get("id") or ""),
                        auto_start=auto_start,
                    )[1:],
                    default_platform=platform,
                    max_concurrent=max_concurrent,
                )

        if not collect_batch:
            gui_insights = self._try_gui_api("GET", "/api/v2/analytics/insights", timeout=10.0)
            if gui_insights is not None:
                return gui_insights

        insights = analytics_core.compute_channel_insights(
            metrics_store,
            profiles=target_profiles,
            stale_hours=float(stale_hours),
            follower_drop_pct=float(follower_drop_pct),
            view_spike_ratio=float(view_spike_ratio),
            view_spike_min_delta=int(view_spike_min_delta),
        )
        if batch_res is not None:
            insights["batch_collection"] = batch_res
        return insights

    def install_mcp_config(
        self,
        *,
        client: str,
        transport: str = "stdio",
        target_path: str = "",
        workspace_dir: str = "",
        server_name: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "transport": str(transport or "stdio").strip().lower(),
            "target_path": target_path or None,
            "workspace_dir": workspace_dir or None,
            "server_name": server_name or None,
            "dry_run": bool(dry_run),
            "api_config_loader": self._load_api_config,
        }
        if getattr(sys, "frozen", False):
            kwargs["exe_path"] = sys.executable
        else:
            kwargs["python_exe"] = sys.executable
            kwargs["app_dir"] = str(core.APP_ROOT)
        return mcp_config_writer.write_mcp_client_config(client, **kwargs)


# ---- MCP Tool & Resource Schema Definitions ----

def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "health_check",
            "description": "Check DuzkBrowser Manager mode (gui_api vs standalone), active profiles, and Chromium binary readiness.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "find_profiles",
            "description": "Search and filter DuzkBrowser profiles by name, logged-in account (email/@handle/FB UID), platform, group, or running status.",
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
                    "async_task": {"type": "boolean", "default": False, "description": "Run in background and return an MCP task handle for polling via get_async_task."},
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
            "description": "Launch a DuzkBrowser profile with its fixed fingerprint seed and return debug_port and ws_endpoint for Playwright/CDP.",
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
            "description": "Extract a token-efficient ARIA [eN] snapshot + visible interactive selectors/refs of the active page (supports mode='full'|'compact'|'diff', highlight_refs, browser_click_ref, browser_type_ref, and browser_extract_schema).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "tab_index": {"type": "integer"},
                    "max_text_chars": {"type": "integer", "default": 4000},
                    "include_links": {"type": "boolean", "default": True},
                    "include_interactive": {"type": "boolean", "default": True},
                    "auto_start": {"type": "boolean", "default": False},
                    "mode": {
                        "type": "string",
                        "enum": ["full", "compact", "diff"],
                        "default": "full",
                        "description": "Snapshot verbosity: 'full' (default), 'compact' (landmarks/headings/[eN] refs only), or 'diff' (line diff against previous snapshot on this tab).",
                    },
                    "highlight_refs": {
                        "type": "boolean",
                        "default": False,
                        "description": "Render non-destructive visual [eN] badges on interactive elements during snapshot.",
                    },
                },
                "required": ["profile"],
            },
        },
        {
            "name": "browser_click_ref",
            "description": "Click an element by ARIA [eN] ref from the latest browser_snapshot with stale-ref role/name guards.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "ref": {"type": "string", "description": "Element reference ID from browser_snapshot (e.g. e1)."},
                    "expected_role": {"type": "string", "description": "Optional ARIA role guard to reject stale refs."},
                    "expected_accessible_name": {"type": "string", "description": "Optional accessible name substring guard."},
                    "timeout_ms": {"type": "integer", "default": 15000},
                    "tab_index": {"type": "integer"},
                },
                "required": ["profile", "ref"],
            },
        },
        {
            "name": "browser_type_ref",
            "description": "Focus and type into an ARIA [eN] ref element (uses Slate/Draft.js execCommand mode for social rich editors, with clean fallback).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "ref": {"type": "string"},
                    "text": {"type": "string"},
                    "clear_first": {"type": "boolean", "default": True},
                    "slate_mode": {"type": "boolean", "default": True},
                    "timeout_ms": {"type": "integer", "default": 15000},
                    "tab_index": {"type": "integer"},
                },
                "required": ["profile", "ref", "text"],
            },
        },
        {
            "name": "browser_extract_schema",
            "description": "Zero-LLM-hop deterministic JSON extraction over current ARIA refs using JSON Schema x-ref role/name bindings.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "schema": {"type": "object", "description": "JSON Schema object whose properties specify x-ref: {role, name, name_contains}."},
                    "tab_index": {"type": "integer"},
                },
                "required": ["profile", "schema"],
            },
        },
        {
            "name": "browser_upload_file",
            "description": "Upload local image/video files into a file input targeted by ARIA ref, CSS selector, or default input[type=file].",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "file_paths": {"type": "array", "items": {"type": "string"}},
                    "selector": {"type": "string"},
                    "ref": {"type": "string"},
                    "timeout_ms": {"type": "integer", "default": 15000},
                    "tab_index": {"type": "integer"},
                },
                "required": ["profile", "file_paths"],
            },
        },
        {
            "name": "browser_wait_for_network_idle",
            "description": "Wait until page network activity settles using in-page ResourceTiming quiet-window heuristics.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "timeout_ms": {"type": "integer", "default": 10000},
                    "idle_ms": {"type": "integer", "default": 500},
                    "tab_index": {"type": "integer"},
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
            "description": "Execute a saved seeding/affiliate campaign automatically over CDP with anti-duplicate ledger tracking, rate limiting, bounded concurrency, and jitter.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "campaign_id": {"type": "string", "description": "ID of the saved campaign in CampaignStore."},
                    "auto_submit": {"type": "boolean", "default": False, "description": "Automatically press Enter / click submit after filling comments."},
                    "max_concurrent": {"type": "integer", "default": 2, "description": "Maximum concurrent profiles (1-4)."},
                    "min_interval_seconds": {"type": "number", "default": 0, "description": "Minimum cross-run cooldown seconds per profile."},
                    "max_daily_posts": {"type": "integer", "default": 0, "description": "Maximum successful actions per profile per day (0 = unlimited)."},
                    "auto_start": {"type": "boolean", "default": True, "description": "Auto-launch stopped profiles before executing tasks."},
                    "async_task": {"type": "boolean", "default": False, "description": "Run asynchronously and return a task handle for get_async_task."},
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
                    "async_task": {"type": "boolean", "default": False},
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
        {
            "name": "get_async_task",
            "description": "Inspect status or retrieve completion result of a background MCP task started via async_task=true or params.task.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "wait": {"type": "boolean", "default": False},
                    "wait_timeout_sec": {"type": "number", "default": 5.0},
                },
                "required": ["task_id"],
            },
        },
        {
            "name": "browser_macros",
            "description": "Expand or execute platform search URL macros (@tiktok_search, @youtube_search, @fb_search, @shopee_search, etc.) on a profile tab.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "expand", "navigate"], "default": "list"},
                    "macro": {"type": "string", "description": "e.g. @tiktok_search, @youtube_search, @fb_search, @shopee_search."},
                    "query": {"type": "string"},
                    "profile": {"type": "string"},
                    "tab_index": {"type": "integer"},
                },
            },
        },
        {
            "name": "browser_downloads",
            "description": "Manage SHA-256 captured downloads and blob: resource capture (action: list, cleanup, attach, fetch_blob).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "cleanup", "attach", "fetch_blob"], "default": "list"},
                    "profile": {"type": "string"},
                    "blob_url": {"type": "string"},
                    "filename": {"type": "string"},
                    "tab_index": {"type": "integer"},
                },
            },
        },
        {
            "name": "build_sticky_proxy",
            "description": "Build a provider-formatted sticky backconnect residential proxy URL (decodo, oxylabs, brightdata, generic) and optionally save to ProxyStore.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "provider": {"type": "string", "enum": ["decodo", "oxylabs", "brightdata", "generic"], "default": "generic"},
                    "host": {"type": "string"},
                    "port": {"type": "integer"},
                    "base_username": {"type": "string"},
                    "password": {"type": "string"},
                    "protocol": {"type": "string", "default": "http"},
                    "country": {"type": "string"},
                    "state": {"type": "string"},
                    "city": {"type": "string"},
                    "session_id": {"type": "string"},
                    "session_duration_minutes": {"type": "integer"},
                    "save_to_proxy_store": {"type": "boolean", "default": False},
                    "name": {"type": "string"},
                },
                "required": ["host", "port", "base_username", "password"],
            },
        },
        {
            "name": "media_intake_ytdlp",
            "description": "Optionally download a social video/audio asset via yt-dlp routed through a profile proxy into data/media_intake for publishing pipelines.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "profile": {"type": "string", "description": "Optional profile whose assigned proxy routes the download."},
                    "proxy_url": {"type": "string"},
                    "max_filesize_mb": {"type": "integer", "default": 120},
                },
                "required": ["url"],
            },
        },
        {
            "name": "browser_highlight_refs",
            "description": "Render or clear non-destructive visual [eN] bounding-box badges over ARIA interactive elements on the active tab.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "clear": {"type": "boolean", "default": False},
                    "tab_index": {"type": "integer"},
                    "refresh_snapshot": {"type": "boolean", "default": True},
                },
                "required": ["profile"],
            },
        },
        {
            "name": "browser_record_actions",
            "description": "Record live Playwright/CDP user interactions per profile/tab with secret scrubbing and export validated workflow_core steps (action: start, status, stop, to_workflow).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string"},
                    "action": {
                        "type": "string",
                        "enum": ["start", "status", "stop", "to_workflow"],
                        "default": "status",
                    },
                    "tab_index": {"type": "integer"},
                    "name": {"type": "string"},
                    "save_workflow": {"type": "boolean", "default": False},
                    "auto_start": {"type": "boolean", "default": False},
                },
                "required": ["profile", "action"],
            },
        },
        {
            "name": "run_cookie_robot",
            "description": "Run Cookie Robot trust-building browsing batches (VN, Global, Shopee-Creator, or custom URLs) across profiles before account login, or list Cookie Robot presets.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["run", "list_presets"], "default": "run"},
                    "profile": {"type": "string", "description": "Optional single profile ID/name/account."},
                    "profile_ids": {"type": "array", "items": {"type": "string"}},
                    "preset_id": {"type": "string", "description": "e.g. preset-cookie-robot-vn, preset-cookie-robot-global, preset-cookie-robot-shopee-creator."},
                    "custom_urls": {"type": "array", "items": {"type": "string"}},
                    "max_concurrent": {"type": "integer", "default": 2},
                    "headless": {"type": "boolean", "default": True},
                    "async_task": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "manage_schedules",
            "description": "Create, list, delete, or trigger generic automation schedules (daily, interval_minutes, weekdays, cron) targeting workflows, campaigns, cookie_robot, or analytics_collect.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "upsert", "delete", "run_due", "run_one"],
                        "default": "list",
                    },
                    "schedule": {"type": "object"},
                    "schedule_id": {"type": "string"},
                    "enabled_only": {"type": "boolean", "default": False},
                    "target_type": {"type": "string"},
                    "now_iso": {"type": "string"},
                },
            },
        },
        {
            "name": "get_channel_insights",
            "description": "Compute portfolio channel totals, engagement rates, top movers, and actionable alerts (follower drops, view spikes, Checkpoint/Die, stale metrics), optionally collecting fresh batch KPIs first.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "collect_batch": {"type": "boolean", "default": False},
                    "profile": {"type": "string"},
                    "profile_ids": {"type": "array", "items": {"type": "string"}},
                    "platform": {"type": "string"},
                    "auto_start": {"type": "boolean", "default": True},
                    "max_concurrent": {"type": "integer", "default": 2},
                    "stale_hours": {"type": "number", "default": 48.0},
                    "follower_drop_pct": {"type": "number", "default": 5.0},
                    "view_spike_ratio": {"type": "number", "default": 1.5},
                    "view_spike_min_delta": {"type": "integer", "default": 1000},
                },
            },
        },
        {
            "name": "install_mcp_config",
            "description": "Install or merge DuzkBrowser MCP server config (stdio or HTTP) into Antigravity, Cursor, Claude Desktop, or project .mcp.json with .bak backup and dry_run support.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "client": {
                        "type": "string",
                        "enum": ["antigravity", "cursor", "claude_desktop", "claude_code"],
                    },
                    "transport": {"type": "string", "enum": ["stdio", "http"], "default": "stdio"},
                    "target_path": {"type": "string"},
                    "workspace_dir": {"type": "string"},
                    "server_name": {"type": "string"},
                    "dry_run": {"type": "boolean", "default": False},
                },
                "required": ["client"],
            },
        },
        {
            "name": "diversify_fingerprints",
            "description": "Assign unique real-device hardware, GPU, screen, DPR, taskbar, storage quota, color scheme, and WebRTC parameters across profiles without changing seeds or cookies.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "profile": {"type": "string", "description": "Optional single profile ID, name, or account handle."},
                    "profile_ids": {"type": "array", "items": {"type": "string"}},
                    "force_duplicates": {"type": "boolean", "default": True, "description": "Also reassign profiles whose hardware collides with another profile."},
                    "force_all": {"type": "boolean", "default": False, "description": "Re-randomize hardware and parameters for all targeted profiles."},
                    "include_params": {"type": "boolean", "default": True, "description": "Populate DPR, taskbar height, storage quota, color scheme, WebRTC policy, and humanize mode."},
                },
            },
        },
    ]


# Risk hints let an MCP client ask the user before a tool deletes, overwrites or publishes.
# A tool with several actions is labelled by its riskiest one. Anything not listed in
# _READ_ONLY_TOOLS or _ADDITIVE_TOOLS counts as destructive, so a new tool starts out cautious.
_READ_ONLY_TOOLS = frozenset(
    {
        "health_check",
        "find_profiles",
        "get_profile_detail",
        "get_2fa_otp",
        "list_proxies",
        "get_cookies",
        "browser_snapshot",
        "browser_extract_schema",
        "browser_wait_for_network_idle",
        "list_warmup_presets",
        "get_async_task",
    }
)
_ADDITIVE_TOOLS = frozenset(
    {
        "scan_accounts",
        "create_profile",
        "clone_profile",
        "create_proxy",
        "test_proxy",
        "start_profile",
        "stop_profile",
        "browser_navigate",
        "browser_screenshot",
        "prepare_social_post",
        "export_campaign_report",
        "collect_channel_metrics",
        "get_channel_analytics",
        "get_channel_insights",
        "browser_macros",
        "build_sticky_proxy",
        "media_intake_ytdlp",
        "browser_highlight_refs",
        "browser_record_actions",
        "run_cookie_robot",
    }
)
_IDEMPOTENT_TOOLS = frozenset(
    {
        "scan_accounts",
        "update_profile",
        "test_proxy",
        "start_profile",
        "stop_profile",
        "set_cookies",
        "sync_profile_platforms",
        "clean_profile_caches",
        "browser_highlight_refs",
        "install_mcp_config",
    }
)
_OPEN_WORLD_TOOLS = frozenset(
    {
        "test_proxy",
        "start_profile",
        "run_workflow",
        "check_account_health",
        "prepare_social_post",
        "run_campaign",
        "collect_channel_metrics",
        "get_channel_insights",
        "media_intake_ytdlp",
        "run_cookie_robot",
        "manage_schedules",
    }
)


def _tool_annotations(name: str) -> dict[str, bool]:
    """Return the MCP risk hints for a tool."""
    read_only = name in _READ_ONLY_TOOLS
    return {
        "readOnlyHint": read_only,
        "destructiveHint": not read_only and name not in _ADDITIVE_TOOLS,
        "idempotentHint": read_only or name in _IDEMPOTENT_TOOLS,
        "openWorldHint": name in _OPEN_WORLD_TOOLS or name.startswith("browser_"),
    }


_TOOL_OUTPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "health_check": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "mode": {"type": "string"},
            "app_version": {"type": "string"},
            "total_profiles": {"type": "integer"},
            "running_profiles": {"type": "integer"},
            "browser_ready": {"type": "boolean"},
        },
        "required": ["ok", "mode"],
    },
    "find_profiles": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "mode": {"type": "string"},
            "count": {"type": "integer"},
            "total": {"type": "integer"},
            "profiles": {"type": "array", "items": {"type": "object"}},
        },
        "required": ["ok", "count", "profiles"],
    },
    "check_account_health": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "profile_id": {"type": "string"},
            "status": {"type": "string"},
            "health": {"type": "object"},
        },
        "required": ["ok", "profile_id"],
    },
    "get_channel_analytics": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "count": {"type": "integer"},
        },
        "required": ["ok"],
    },
    "run_campaign": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "campaign_id": {"type": "string"},
            "total": {"type": "integer"},
            "ok_count": {"type": "integer"},
            "failed_count": {"type": "integer"},
            "skipped_count": {"type": "integer"},
        },
        "required": ["ok"],
    },
    "browser_snapshot": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "profile_id": {"type": "string"},
            "url": {"type": "string"},
            "title": {"type": "string"},
            "aria_snapshot": {"type": "string"},
            "refs": {"type": "object"},
        },
        "required": ["ok", "url"],
    },
    "browser_extract_schema": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "url": {"type": "string"},
            "refs_count": {"type": "integer"},
            "data": {"type": "object"},
        },
        "required": ["ok", "data"],
    },
    "get_async_task": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "task": {"type": "object"},
            "result": {"type": "object"},
        },
        "required": ["ok", "task"],
    },
    "browser_macros": {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "url": {"type": "string"}, "macros": {"type": "array", "items": {"type": "string"}}},
        "required": ["ok"],
    },
    "browser_downloads": {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "count": {"type": "integer"}},
        "required": ["ok"],
    },
    "build_sticky_proxy": {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "provider": {"type": "string"}, "session_id": {"type": "string"}, "server": {"type": "string"}},
        "required": ["ok", "provider", "session_id"],
    },
    "media_intake_ytdlp": {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "path": {"type": "string"}, "sha256": {"type": "string"}},
        "required": ["ok"],
    },
    "browser_highlight_refs": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "profile_id": {"type": "string"},
            "url": {"type": "string"},
            "highlighted": {"type": "integer"},
            "skipped": {"type": "integer"},
            "cleared": {"type": "boolean"},
            "refs": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["ok"],
    },
    "browser_record_actions": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "profile_id": {"type": "string"},
            "action": {"type": "string"},
            "recording": {"type": "boolean"},
            "events_count": {"type": "integer"},
            "steps_count": {"type": "integer"},
            "steps": {"type": "array", "items": {"type": "object"}},
        },
        "required": ["ok"],
    },
    "run_cookie_robot": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "succeeded": {"type": "integer"},
            "failed": {"type": "integer"},
            "skipped": {"type": "integer"},
            "total": {"type": "integer"},
            "preset_id": {"type": "string"},
            "results": {"type": "array", "items": {"type": "object"}},
        },
        "required": ["ok"],
    },
    "manage_schedules": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "count": {"type": "integer"},
            "schedules": {"type": "array", "items": {"type": "object"}},
            "schedule": {"type": "object"},
        },
        "required": ["ok"],
    },
    "get_channel_insights": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "totals": {"type": "object"},
            "by_platform": {"type": "object"},
            "channels": {"type": "array", "items": {"type": "object"}},
            "alerts": {"type": "array", "items": {"type": "object"}},
            "alert_counts": {"type": "object"},
        },
        "required": ["ok", "totals", "alerts"],
    },
    "install_mcp_config": {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "dry_run": {"type": "boolean"},
            "client": {"type": "string"},
            "transport": {"type": "string"},
            "server_name": {"type": "string"},
            "path": {"type": "string"},
            "config": {"type": "object"},
        },
        "required": ["ok", "client", "transport", "path"],
    },
}


class McpTaskStore:
    """In-memory store for MCP 2025-11-25/2026 async background tool tasks."""

    def __init__(self, *, max_tasks: int = 200, default_ttl_ms: int = 3_600_000) -> None:
        self._lock = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._events: dict[str, threading.Event] = {}
        self._max_tasks = max(20, int(max_tasks))
        self._default_ttl_ms = max(60_000, int(default_ttl_ms))

    @staticmethod
    def _now_iso() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def _public_view(entry: dict[str, Any]) -> dict[str, Any]:
        return {
            "taskId": entry["taskId"],
            "status": entry["status"],
            "statusMessage": entry.get("statusMessage", ""),
            "createdAt": entry["createdAt"],
            "lastUpdatedAt": entry["lastUpdatedAt"],
            "ttl": entry["ttl"],
            "pollInterval": entry["pollInterval"],
        }

    def _evict_if_needed_locked(self) -> None:
        if len(self._tasks) < self._max_tasks:
            return
        terminal = sorted(
            ((tid, item) for tid, item in self._tasks.items() if item["status"] != "working"),
            key=lambda kv: kv[1].get("lastUpdatedAt", ""),
        )
        for tid, _ in terminal[: max(1, len(self._tasks) - self._max_tasks + 1)]:
            self._tasks.pop(tid, None)
            self._events.pop(tid, None)

    def create_and_start(
        self,
        fn: Any,
        *,
        tool_name: str = "",
        ttl_ms: int | None = None,
    ) -> dict[str, Any]:
        task_id = f"task_{uuid.uuid4().hex[:16]}"
        now = self._now_iso()
        ttl = max(5_000, int(ttl_ms)) if ttl_ms else self._default_ttl_ms
        evt = threading.Event()
        entry: dict[str, Any] = {
            "taskId": task_id,
            "toolName": str(tool_name or ""),
            "status": "working",
            "statusMessage": f"Running {tool_name}" if tool_name else "Working",
            "createdAt": now,
            "lastUpdatedAt": now,
            "ttl": ttl,
            "pollInterval": 1000,
            "result": None,
        }
        with self._lock:
            self._evict_if_needed_locked()
            self._tasks[task_id] = entry
            self._events[task_id] = evt

        def _worker() -> None:
            try:
                res = fn()
                with self._lock:
                    cur = self._tasks.get(task_id)
                    if cur and cur["status"] != "cancelled":
                        is_err = isinstance(res, dict) and bool(res.get("isError"))
                        cur["status"] = "failed" if is_err else "completed"
                        cur["statusMessage"] = "Failed" if is_err else "Completed"
                        cur["result"] = res
                        cur["lastUpdatedAt"] = self._now_iso()
            except Exception as exc:
                with self._lock:
                    cur = self._tasks.get(task_id)
                    if cur and cur["status"] != "cancelled":
                        cur["status"] = "failed"
                        cur["statusMessage"] = str(exc) or exc.__class__.__name__
                        cur["result"] = {
                            "content": [{"type": "text", "text": f"Task error ({tool_name}): {exc}"}],
                            "isError": True,
                        }
                        cur["lastUpdatedAt"] = self._now_iso()
            finally:
                evt.set()

        t = threading.Thread(target=_worker, name=f"McpTask-{task_id[:12]}", daemon=True)
        t.start()
        return self._public_view(entry)

    def get_task(self, task_id: str) -> dict[str, Any]:
        with self._lock:
            entry = self._tasks.get(str(task_id or "").strip())
            if not entry:
                raise KeyError(f"Unknown taskId: {task_id}")
            return self._public_view(entry)

    def get_task_result(self, task_id: str, *, wait_timeout_sec: float = 5.0) -> dict[str, Any]:
        clean_id = str(task_id or "").strip()
        with self._lock:
            entry = self._tasks.get(clean_id)
            evt = self._events.get(clean_id)
            if not entry:
                raise KeyError(f"Unknown taskId: {task_id}")
        if evt is not None and entry["status"] == "working" and wait_timeout_sec > 0:
            evt.wait(timeout=min(float(wait_timeout_sec), 30.0))
        with self._lock:
            cur = self._tasks.get(clean_id)
            if not cur:
                raise KeyError(f"Unknown taskId: {task_id}")
            if cur["status"] == "cancelled":
                return {
                    "content": [{"type": "text", "text": "Task was cancelled."}],
                    "isError": True,
                    "_meta": {"io.modelcontextprotocol/related-task": {"taskId": clean_id}},
                }
            if cur["status"] == "working":
                raise RuntimeError(f"Task '{clean_id}' is still working.")
            res = dict(cur.get("result") or {"content": [], "isError": False})
            meta = dict(res.get("_meta") or {})
            meta["io.modelcontextprotocol/related-task"] = {"taskId": clean_id}
            res["_meta"] = meta
            return res

    def peek_task_state(self, task_id: str, *, wait_timeout_sec: float = 0.0) -> dict[str, Any]:
        """Return task metadata plus completion result if available."""
        clean_id = str(task_id or "").strip()
        with self._lock:
            entry = self._tasks.get(clean_id)
            evt = self._events.get(clean_id)
            if not entry:
                raise KeyError(f"Unknown taskId: {task_id}")
        if evt is not None and wait_timeout_sec > 0 and entry["status"] == "working":
            evt.wait(timeout=min(float(wait_timeout_sec), 30.0))
        with self._lock:
            cur = self._tasks[clean_id]
            return {
                "ok": True,
                "task": self._public_view(cur),
                "result": cur.get("result"),
            }

    def list_tasks(self, *, limit: int = 50) -> dict[str, Any]:
        with self._lock:
            ordered = sorted(
                self._tasks.values(),
                key=lambda item: item.get("createdAt", ""),
                reverse=True,
            )[: max(1, int(limit))]
            return {"tasks": [self._public_view(item) for item in ordered]}

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        clean_id = str(task_id or "").strip()
        with self._lock:
            entry = self._tasks.get(clean_id)
            evt = self._events.get(clean_id)
            if not entry:
                raise KeyError(f"Unknown taskId: {task_id}")
            if entry["status"] == "working":
                entry["status"] = "cancelled"
                entry["statusMessage"] = "Cancelled by caller"
                entry["lastUpdatedAt"] = self._now_iso()
            if evt is not None:
                evt.set()
            return self._public_view(entry)


class McpStdioServer:
    """Spec-compliant JSON-RPC 2.0 MCP server over stdio & Streamable HTTP."""

    def __init__(self, backend: HybridBackend | None = None, task_store: McpTaskStore | None = None) -> None:
        self.backend = backend or HybridBackend()
        self.tasks = task_store or McpTaskStore()
        raw_tools = _tool_definitions()
        for tool in raw_tools:
            schema = _TOOL_OUTPUT_SCHEMAS.get(tool.get("name", ""))
            if schema is not None:
                tool["outputSchema"] = schema
            tool["annotations"] = _tool_annotations(tool["name"])
        self._tools = raw_tools

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        b = self.backend
        a = dict(args or {})

        if name in ("run_campaign", "scan_accounts", "collect_channel_metrics", "run_cookie_robot") and bool(a.get("async_task", False)):
            sync_args = {k: v for k, v in a.items() if k != "async_task"}
            task_info = self.tasks.create_and_start(
                lambda: self._call_tool(name, sync_args),
                tool_name=name,
            )
            payload = {"ok": True, "async_task": True, "task": task_info}
            return {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                "structuredContent": payload,
                "isError": False,
            }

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
                mode=str(a.get("mode") or "full"),
                highlight_refs=bool(a.get("highlight_refs", False)),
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
        elif name == "browser_click_ref":
            data = b.browser_click_ref(
                str(a["profile"]),
                ref=str(a["ref"]),
                expected_role=str(a.get("expected_role") or ""),
                expected_accessible_name=str(a.get("expected_accessible_name") or ""),
                timeout_ms=int(a.get("timeout_ms") or 15000),
                tab_index=a.get("tab_index"),
            )
        elif name == "browser_type_ref":
            data = b.browser_type_ref(
                str(a["profile"]),
                ref=str(a["ref"]),
                text=str(a["text"]),
                clear_first=bool(a.get("clear_first", True)),
                slate_mode=bool(a.get("slate_mode", True)),
                timeout_ms=int(a.get("timeout_ms") or 15000),
                tab_index=a.get("tab_index"),
            )
        elif name == "browser_extract_schema":
            data = b.browser_extract_schema(
                str(a["profile"]),
                schema=dict(a.get("schema") or {}),
                tab_index=a.get("tab_index"),
            )
        elif name == "browser_upload_file":
            data = b.browser_upload_file(
                str(a["profile"]),
                file_paths=list(a.get("file_paths") or []),
                selector=str(a.get("selector") or ""),
                ref=str(a.get("ref") or ""),
                timeout_ms=int(a.get("timeout_ms") or 15000),
                tab_index=a.get("tab_index"),
            )
        elif name == "browser_wait_for_network_idle":
            data = b.browser_wait_for_network_idle(
                str(a["profile"]),
                timeout_ms=int(a.get("timeout_ms") or 10000),
                idle_ms=int(a.get("idle_ms") or 500),
                tab_index=a.get("tab_index"),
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
                min_interval_seconds=float(a.get("min_interval_seconds") or 0.0),
                max_daily_posts=int(a.get("max_daily_posts") or 0),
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
        elif name == "get_async_task":
            wait_sec = float(a.get("wait_timeout_sec") or 5.0) if bool(a.get("wait", False)) else 0.0
            data = self.tasks.peek_task_state(str(a["task_id"]), wait_timeout_sec=wait_sec)
        elif name == "browser_macros":
            data = b.browser_macros(
                action=str(a.get("action") or "list"),
                macro=str(a.get("macro") or ""),
                query=str(a.get("query") or ""),
                profile_ref=str(a.get("profile") or ""),
                tab_index=a.get("tab_index"),
            )
        elif name == "browser_downloads":
            data = b.browser_downloads(
                str(a.get("profile") or ""),
                action=str(a.get("action") or "list"),
                blob_url=str(a.get("blob_url") or ""),
                filename=str(a.get("filename") or ""),
                tab_index=a.get("tab_index"),
            )
        elif name == "build_sticky_proxy":
            data = b.build_sticky_proxy(
                provider=str(a.get("provider") or "generic"),
                host=str(a["host"]),
                port=int(a["port"]),
                base_username=str(a["base_username"]),
                password=str(a["password"]),
                protocol=str(a.get("protocol") or "http"),
                country=str(a.get("country") or ""),
                state=str(a.get("state") or ""),
                city=str(a.get("city") or ""),
                session_id=str(a.get("session_id") or ""),
                session_duration_minutes=int(a["session_duration_minutes"]) if a.get("session_duration_minutes") else None,
                save_to_proxy_store=bool(a.get("save_to_proxy_store", False)),
                name=str(a.get("name") or ""),
            )
        elif name == "media_intake_ytdlp":
            data = b.media_intake_ytdlp(
                url=str(a["url"]),
                profile_ref=str(a.get("profile") or ""),
                proxy_url=str(a.get("proxy_url") or ""),
                max_filesize_mb=int(a.get("max_filesize_mb") or 120),
            )
        elif name == "browser_highlight_refs":
            data = b.browser_highlight_refs(
                str(a["profile"]),
                clear=bool(a.get("clear", False)),
                tab_index=a.get("tab_index"),
                refresh_snapshot=bool(a.get("refresh_snapshot", True)),
            )
        elif name == "browser_record_actions":
            data = b.browser_record_actions(
                str(a["profile"]),
                action=str(a.get("action") or "status"),
                tab_index=a.get("tab_index"),
                name=str(a.get("name") or ""),
                save_workflow=bool(a.get("save_workflow", False)),
                auto_start=bool(a.get("auto_start", False)),
            )
        elif name == "run_cookie_robot":
            data = b.run_cookie_robot(
                action=str(a.get("action") or "run"),
                profile_ref=str(a.get("profile") or ""),
                profile_ids=a.get("profile_ids"),
                preset_id=str(a.get("preset_id") or ""),
                custom_urls=a.get("custom_urls"),
                max_concurrent=int(a.get("max_concurrent") or 2),
                headless=bool(a.get("headless", True)),
            )
        elif name == "manage_schedules":
            data = b.manage_schedules(
                action=str(a.get("action") or "list"),
                schedule=a.get("schedule"),
                schedule_id=str(a.get("schedule_id") or ""),
                enabled_only=bool(a.get("enabled_only", False)),
                target_type=str(a.get("target_type") or ""),
                now_iso=str(a.get("now_iso") or ""),
            )
        elif name == "get_channel_insights":
            data = b.get_channel_insights(
                collect_batch=bool(a.get("collect_batch", False)),
                profile_ref=str(a.get("profile") or ""),
                profile_ids=a.get("profile_ids"),
                platform=str(a.get("platform") or ""),
                auto_start=bool(a.get("auto_start", True)),
                max_concurrent=int(a.get("max_concurrent") or 2),
                stale_hours=float(a.get("stale_hours") or 48.0),
                follower_drop_pct=float(a.get("follower_drop_pct") or 5.0),
                view_spike_ratio=float(a.get("view_spike_ratio") or 1.5),
                view_spike_min_delta=int(a.get("view_spike_min_delta") or 1000),
            )
        elif name == "install_mcp_config":
            data = b.install_mcp_config(
                client=str(a["client"]),
                transport=str(a.get("transport") or "stdio"),
                target_path=str(a.get("target_path") or ""),
                workspace_dir=str(a.get("workspace_dir") or ""),
                server_name=str(a.get("server_name") or ""),
                dry_run=bool(a.get("dry_run", False)),
            )
        elif name == "diversify_fingerprints":
            data = b.diversify_fingerprints(
                profile_ref=str(a.get("profile") or ""),
                profile_ids=a.get("profile_ids"),
                force_duplicates=bool(a.get("force_duplicates", True)),
                force_all=bool(a.get("force_all", False)),
                include_params=bool(a.get("include_params", True)),
            )
        else:
            raise ValueError(f"Unknown tool: {name}")

        out: dict[str, Any] = {
            "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
            "isError": False,
        }
        if name in _TOOL_OUTPUT_SCHEMAS and isinstance(data, dict):
            out["structuredContent"] = data
        return out

    @staticmethod
    def _json_resource(uri: str, payload: Any) -> dict[str, Any]:
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": json.dumps(payload, ensure_ascii=False, indent=2),
                }
            ]
        }

    def _read_resource(self, uri: str) -> dict[str, Any]:
        """Read a resource; clients set up before the rename may still ask for cloak://."""
        current = "duzk://" + uri[len("cloak://") :] if uri.startswith("cloak://") else uri
        result = self._read_current_resource(current)
        for item in result["contents"]:
            item["uri"] = uri
        return result

    def _read_current_resource(self, uri: str) -> dict[str, Any]:
        if uri == "duzk://profiles":
            return self._json_resource(uri, self.backend.find_profiles(limit=200))
        if uri == "duzk://agent-guide":
            guide = (
                "# DuzkBrowser Manager — AI Agent Guide\n\n"
                "1. Call `find_profiles` (filter by account email, @handle, Facebook UID, platform, or group) to locate the target profile.\n"
                "2. Call `start_profile` to open the browser with its isolated fingerprint & proxy and obtain `debug_port` / `ws_endpoint`.\n"
                "3. Use `browser_snapshot` (`mode='compact'` or `'diff'`) instead of raw HTML to save context tokens and get ready-to-click `[eN]` refs.\n"
                "4. Use `browser_click_ref`, `browser_type_ref`, `browser_highlight_refs`, `browser_record_actions`, or `run_workflow` for automation.\n"
                "5. Call `get_2fa_otp` when a login screen requests TOTP, and `get_channel_insights` to audit KPIs & alerts.\n"
                "6. Call `stop_profile` when finished to save session cookies and update `detected_accounts`.\n"
            )
            return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": guide}]}
        if uri == "duzk://analytics/summary":
            return self._json_resource(uri, self.backend.get_channel_analytics(action="summary", limit=200))
        if uri == "duzk://campaigns":
            return self._json_resource(uri, self.backend.manage_campaigns(action="list"))
        if uri == "duzk://content-library":
            return self._json_resource(uri, self.backend.content_library(action="list"))
        if uri == "duzk://affiliate-links":
            return self._json_resource(uri, self.backend.affiliate_links(action="list"))
        if uri == "duzk://workflows":
            return self._json_resource(uri, self.backend.list_warmup_presets())

        if uri.startswith("duzk://profile/"):
            pid = urllib.parse.unquote(uri[len("duzk://profile/") :]).strip("/")
            if not pid:
                raise KeyError(f"Unknown resource URI: {uri}")
            return self._json_resource(uri, self.backend.get_profile_detail(pid))

        if uri.startswith("duzk://analytics/"):
            pid = urllib.parse.unquote(uri[len("duzk://analytics/") :]).strip("/")
            if not pid:
                raise KeyError(f"Unknown resource URI: {uri}")
            summary = self.backend.get_channel_analytics(action="summary", profile_ref=pid, limit=50)
            history = self.backend.get_channel_analytics(action="history", profile_ref=pid, limit=50)
            return self._json_resource(uri, {"ok": True, "profile": pid, "summary": summary, "history": history})

        if uri.startswith("duzk://campaigns/"):
            cid = urllib.parse.unquote(uri[len("duzk://campaigns/") :]).strip("/")
            if not cid:
                raise KeyError(f"Unknown resource URI: {uri}")
            all_camps = self.backend.manage_campaigns(action="list")
            camp = next((c for c in (all_camps.get("campaigns") or []) if c.get("id") == cid), None)
            if camp is None:
                raise KeyError(f"Unknown campaign resource: {uri}")
            plan = None
            with suppress(Exception):
                plan = self.backend.manage_campaigns(action="plan", campaign_id=cid)
            history = None
            with suppress(Exception):
                history = self.backend.manage_campaigns(action="history", campaign_id=cid, limit=50)
            return self._json_resource(uri, {"ok": True, "campaign": camp, "plan": plan, "history": history})

        raise KeyError(f"Unknown resource URI: {uri}")

    @staticmethod
    def _prompt_definitions() -> list[dict[str, Any]]:
        return [
            {
                "name": "open-account-profile",
                "description": "Find the profile logged into a specific social/Google account, start it, and take a snapshot.",
                "arguments": [{"name": "account", "description": "Email, @handle, or profile name", "required": True}],
            },
            {
                "name": "daily-creator-warmup",
                "description": "Run daily pre-login Cookie Robot or social warm-up across profiles and check account health.",
                "arguments": [
                    {"name": "platform", "description": "Optional platform filter (e.g. Facebook, TikTok, YouTube, Shopee)", "required": False},
                    {"name": "preset_id", "description": "Optional Cookie Robot or warm-up preset ID", "required": False},
                ],
            },
            {
                "name": "affiliate-product-to-post",
                "description": "Turn a saved affiliate product link & content template into a tracked social post and pre-fill it via CDP.",
                "arguments": [
                    {"name": "profile", "description": "Target profile ID, name, or account", "required": True},
                    {"name": "product_query", "description": "Product keyword, link ID, or affiliate URL", "required": False},
                    {"name": "platform", "description": "Target studio platform (Facebook, TikTok Studio, YouTube Studio)", "required": False},
                ],
            },
            {
                "name": "seeding-campaign-launch",
                "description": "Plan, check anti-duplicate ledger & rate limits, and launch a multi-account affiliate seeding campaign.",
                "arguments": [
                    {"name": "campaign_id", "description": "Campaign ID in CampaignStore (or leave blank to list)", "required": False},
                    {"name": "auto_submit", "description": "Whether to auto-submit comments (true/false)", "required": False},
                ],
            },
            {
                "name": "multi-channel-kpi-audit",
                "description": "Collect channel KPIs across TikTok Studio, YouTube Studio, and Facebook and audit insights & alerts.",
                "arguments": [
                    {"name": "platform", "description": "Optional platform filter (TikTok Studio, YouTube Studio, Facebook)", "required": False},
                    {"name": "stale_hours", "description": "Hours threshold before metrics are flagged stale (default 48)", "required": False},
                ],
            },
        ]

    @classmethod
    def _render_prompt(cls, pname: str, pargs: dict[str, Any]) -> dict[str, Any]:
        if pname == "open-account-profile":
            acc = str(pargs.get("account") or "")
            return {
                "description": "Open and inspect a profile by account identifier.",
                "messages": [
                    {
                        "role": "user",
                        "content": {
                            "type": "text",
                            "text": (
                                f"Find the DuzkBrowser profile matching '{acc}' using `find_profiles`, "
                                "launch it with `start_profile`, then call `browser_snapshot` to report the current page."
                            ),
                        },
                    }
                ],
            }
        if pname == "daily-creator-warmup":
            platform = str(pargs.get("platform") or "all platforms").strip()
            preset_id = str(pargs.get("preset_id") or "preset-cookie-robot-vn").strip()
            return {
                "description": "Daily pre-login Cookie Robot / creator warm-up and health check workflow.",
                "messages": [
                    {
                        "role": "user",
                        "content": {
                            "type": "text",
                            "text": (
                                f"1. Call `find_profiles` (filter platform='{platform}' if specific) and `warmup_schedule` (action='get').\n"
                                f"2. Call `list_warmup_presets` or `run_cookie_robot` with `preset_id='{preset_id}'` on eligible profiles.\n"
                                "3. Verify session health with `check_account_health` and summarize warmed/checkpointed accounts."
                            ),
                        },
                    }
                ],
            }
        if pname == "affiliate-product-to-post":
            profile = str(pargs.get("profile") or "").strip()
            product_query = str(pargs.get("product_query") or "").strip()
            platform = str(pargs.get("platform") or "TikTok Studio").strip()
            return {
                "description": "Convert affiliate product offer and content template into a tracked social post package.",
                "messages": [
                    {
                        "role": "user",
                        "content": {
                            "type": "text",
                            "text": (
                                f"1. Inspect `affiliate_links` (action='list') and `content_library` (action='list') for product '{product_query}'.\n"
                                f"2. Call `prepare_social_post` for profile '{profile}' on '{platform}' with `open_in_browser=True`.\n"
                                "3. Verify the pre-filled composer using `browser_snapshot` (mode='compact') before user review."
                            ),
                        },
                    }
                ],
            }
        if pname == "seeding-campaign-launch":
            cid = str(pargs.get("campaign_id") or "").strip()
            auto_sub = str(pargs.get("auto_submit") or "false").strip().lower()
            return {
                "description": "Plan and execute a multi-account seeding campaign with anti-duplicate safety.",
                "messages": [
                    {
                        "role": "user",
                        "content": {
                            "type": "text",
                            "text": (
                                f"1. Call `manage_campaigns` (action='list' or action='plan', campaign_id='{cid}') to review eligible Live profiles and deduplicated targets.\n"
                                f"2. Launch `run_campaign` (campaign_id='{cid}', auto_submit={auto_sub}) respecting cooldown & daily post caps.\n"
                                "3. Export execution results with `export_campaign_report`."
                            ),
                        },
                    }
                ],
            }
        if pname == "multi-channel-kpi-audit":
            platform = str(pargs.get("platform") or "").strip()
            stale_hours = str(pargs.get("stale_hours") or "48").strip()
            return {
                "description": "Collect multi-channel KPIs and audit portfolio alerts & movers.",
                "messages": [
                    {
                        "role": "user",
                        "content": {
                            "type": "text",
                            "text": (
                                f"1. Call `get_channel_insights` (collect_batch=True, platform='{platform}', stale_hours={stale_hours}) to refresh KPIs and detect alerts.\n"
                                "2. Review `alerts` (follower_drop, view_spike, checkpoint_or_die, stale_metrics) and `movers`.\n"
                                "3. Optionally export a spreadsheet via `get_channel_analytics` (action='export', fmt='xlsx')."
                            ),
                        },
                    }
                ],
            }
        raise KeyError(f"Unknown prompt: {pname}")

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
                        "tasks": {
                            "list": {},
                            "cancel": {},
                            "requests": {"tools": {"call": {}}},
                        },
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
                task_param = params.get("task")
                if isinstance(task_param, dict):
                    ttl_raw = task_param.get("ttl")
                    ttl_ms = int(ttl_raw) if isinstance(ttl_raw, (int, float)) else None
                    task_info = self.tasks.create_and_start(
                        lambda: self._call_tool(tname, targs),
                        tool_name=tname,
                        ttl_ms=ttl_ms,
                    )
                    result = {"task": task_info}
                else:
                    try:
                        result = self._call_tool(tname, targs)
                    except Exception as exc:
                        result = {
                            "content": [{"type": "text", "text": f"Error ({tname}): {exc}"}],
                            "isError": True,
                        }
            elif method == "tasks/get":
                result = self.tasks.get_task(str(params.get("taskId") or ""))
            elif method == "tasks/result":
                result = self.tasks.get_task_result(
                    str(params.get("taskId") or ""),
                    wait_timeout_sec=float(params.get("waitTimeoutSec") or 5.0),
                )
            elif method == "tasks/list":
                result = self.tasks.list_tasks(limit=int(params.get("limit") or 50))
            elif method == "tasks/cancel":
                result = self.tasks.cancel_task(str(params.get("taskId") or ""))
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": "duzk://profiles",
                            "name": "DuzkBrowser Profiles & Detected Accounts",
                            "description": "Live profile roster with detected logged-in accounts and CDP endpoints.",
                            "mimeType": "application/json",
                        },
                        {
                            "uri": "duzk://agent-guide",
                            "name": "AI Agent Quickstart Guide",
                            "description": "Best practices for controlling DuzkBrowser profiles via MCP.",
                            "mimeType": "text/markdown",
                        },
                        {
                            "uri": "duzk://analytics/summary",
                            "name": "Channel Analytics Summary",
                            "description": "Latest multi-channel KPI summary with growth deltas.",
                            "mimeType": "application/json",
                        },
                        {
                            "uri": "duzk://campaigns",
                            "name": "Affiliate & Seeding Campaigns",
                            "description": "Configured multi-account seeding and affiliate campaigns.",
                            "mimeType": "application/json",
                        },
                        {
                            "uri": "duzk://content-library",
                            "name": "Content Templates Library",
                            "description": "Saved Spintax social content templates and clipped product metadata.",
                            "mimeType": "application/json",
                        },
                        {
                            "uri": "duzk://affiliate-links",
                            "name": "Affiliate Links Catalog",
                            "description": "Saved Shopee, TikTok Shop, Amazon, and AccessTrade affiliate offers.",
                            "mimeType": "application/json",
                        },
                        {
                            "uri": "duzk://workflows",
                            "name": "Workflow & Cookie Robot Presets",
                            "description": "Built-in, social warm-up, Cookie Robot, and custom user workflow presets.",
                            "mimeType": "application/json",
                        },
                    ]
                }
            elif method == "resources/templates/list":
                result = {
                    "resourceTemplates": [
                        {
                            "uriTemplate": "duzk://profile/{id}",
                            "name": "Profile Detail",
                            "description": "Full profile config, proxy, detected accounts, vault fields, and live CDP state.",
                            "mimeType": "application/json",
                        },
                        {
                            "uriTemplate": "duzk://analytics/{profile_id}",
                            "name": "Profile Channel Analytics",
                            "description": "KPI summary and historical snapshots for a specific profile.",
                            "mimeType": "application/json",
                        },
                        {
                            "uriTemplate": "duzk://campaigns/{id}",
                            "name": "Campaign Detail & Plan",
                            "description": "Campaign config, anti-duplicate task plan, and recent execution history.",
                            "mimeType": "application/json",
                        },
                    ]
                }
            elif method == "resources/read":
                result = self._read_resource(str(params.get("uri") or ""))
            elif method == "prompts/list":
                result = {"prompts": self._prompt_definitions()}
            elif method == "prompts/get":
                pname = str(params.get("name") or "")
                pargs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                result = self._render_prompt(pname, pargs)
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
            "args": [str((root / "src" / "server" / "duzk_mcp_server.py").resolve())],
        }
    return {
        "mcpServers": {
            "duzkbrowser": server_entry,
        }
    }


def main(argv: list[str] | None = None) -> int:
    if os.name != "nt":
        print("DuzkBrowser Manager chỉ hỗ trợ Windows 10/11.", file=sys.stderr)
        return 2
    core.ensure_dirs()
    server = McpStdioServer()
    return server.serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
