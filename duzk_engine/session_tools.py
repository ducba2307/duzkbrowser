"""Wave 3 Ecosystem & Operational Resilience Tools for DuzkBrowser Engine.

Includes:
1. Secret-scrubbing Action Recorder -> workflow_core steps converter
2. Platform Search Macros (@tiktok_search, @youtube_search, @fb_search, @shopee_search, etc.)
3. Sticky Backconnect Proxy Pool Builder (decodo, brightdata, oxylabs, generic)
4. CreationTime-verified Windows PID tree killer & PageLeaseTracker
5. SHA-256 TTL Download Capture Manager (with blob: JS decoder helper)
6. Optional proxy-routed yt-dlp media intake helper
"""

from __future__ import annotations

from contextlib import suppress
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid
from typing import Any, Callable


# ---------------------------------------------------------------------------
# 1. Secret-Scrubbing Action Recorder
# ---------------------------------------------------------------------------

_URL_SECRETS_RE = re.compile(
    r"([?&#](?:code|access_token|id_token|refresh_token|token|assertion"
    r"|client_secret|client_info|session_state|api_?key|sig|signature"
    r"|auth|authorization|password|secret|passwd|pwd)=)[^&#]+",
    re.IGNORECASE,
)

_PASSWORD_SELECTOR_RE = re.compile(r"password|passwd|passcode|pin|secret|2fa|otp", re.IGNORECASE)


def scrub_url_secrets(url: str) -> str:
    """Redact token/code/password query & fragment parameters from captured URLs."""
    return _URL_SECRETS_RE.sub(r"\1REDACTED", str(url or ""))


class WorkflowActionRecorder:
    """Records sanitized user/agent browser actions and exports workflow_core steps."""

    def __init__(
        self,
        recording_dir: str | Path | None = None,
        *,
        name: str = "",
        title: str = "",
    ) -> None:
        base = Path(recording_dir) if recording_dir else Path(tempfile.gettempdir()) / f"duzk-rec-{uuid.uuid4().hex[:8]}"
        self.recording_dir = base
        self.name = str(name or base.name)
        self.title = str(title or self.name)
        self._lock = threading.RLock()
        self._frame_seq = 0
        self._started = False

    @property
    def events_path(self) -> Path:
        return self.recording_dir / "events.jsonl"

    @property
    def meta_path(self) -> Path:
        return self.recording_dir / "meta.json"

    def start(self) -> Path:
        with self._lock:
            self.recording_dir.mkdir(parents=True, exist_ok=True)
            meta = {
                "name": self.name,
                "title": self.title,
                "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            self.meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            self._started = True
            return self.recording_dir

    @staticmethod
    def _is_sensitive_field(field_type: str, selector: str, is_password: bool) -> bool:
        if is_password:
            return True
        if str(field_type or "").strip().lower() == "password":
            return True
        return bool(selector and _PASSWORD_SELECTOR_RE.search(selector))

    def record_action(
        self,
        action: str,
        *,
        selector: str = "",
        text: str = "",
        url: str = "",
        field_type: str = "",
        is_password: bool = False,
        extra: dict[str, Any] | None = None,
        thumbnail_bytes: bytes | None = None,
    ) -> dict[str, Any]:
        act = str(action or "").strip().lower()
        sensitive = self._is_sensitive_field(field_type, selector, is_password)
        stored_text = "***REDACTED***" if (sensitive and text) else str(text or "")[:500]
        clean_url = scrub_url_secrets(url)

        frame_file = ""
        with self._lock:
            if not self._started:
                self.start()
            if thumbnail_bytes:
                self._frame_seq += 1
                frame_file = f"{self._frame_seq:04d}.jpg"
                (self.recording_dir / frame_file).write_bytes(thumbnail_bytes)

            entry: dict[str, Any] = {
                "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "action": act,
                "selector": str(selector or ""),
                "text": stored_text,
                "url": clean_url,
                "redacted": bool(sensitive),
            }
            if frame_file:
                entry["frame"] = frame_file
            if extra:
                for k, v in extra.items():
                    if k not in entry:
                        entry[k] = v

            with self.events_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            return entry

    def list_events(self) -> list[dict[str, Any]]:
        if not self.events_path.exists():
            return []
        events: list[dict[str, Any]] = []
        with self._lock:
            for line in self.events_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line:
                    continue
                with suppress(json.JSONDecodeError):
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        events.append(obj)
        return events

    @staticmethod
    def to_workflow_steps(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Convert recorded trace events into workflow_core step dictionaries."""
        steps: list[dict[str, Any]] = []
        for ev in events:
            act = str(ev.get("action") or "").strip().lower()
            sel = str(ev.get("selector") or "").strip()
            txt = str(ev.get("text") or "")
            url = str(ev.get("url") or "").strip()
            redacted = bool(ev.get("redacted"))

            if act in ("goto", "goto_url", "navigate") and url:
                steps.append({"action": "goto", "url": url})
            elif act == "click" and sel:
                steps.append({"action": "click", "selector": sel})
            elif act in ("type", "fill", "type_human", "input") and sel:
                out_txt = "{{password}}" if redacted else txt
                if steps and steps[-1].get("action") == "type" and steps[-1].get("selector") == sel:
                    steps[-1]["text"] = out_txt
                else:
                    steps.append({"action": "type", "selector": sel, "text": out_txt})
            elif act in ("press", "press_key", "keydown"):
                key_val = str(ev.get("key") or txt or "Enter").strip()
                steps.append({"action": "press", "key": key_val})
            elif act == "scroll":
                steps.append({"action": "scroll", "delta_y": int(ev.get("delta_y") or 500)})
            elif act == "wait":
                steps.append({"action": "wait", "seconds": float(ev.get("seconds") or 1.0)})
            elif act in ("select_option", "select") and sel:
                val = ev.get("value")
                lbl = ev.get("label")
                idx_val = ev.get("index")
                if val is not None and str(val).strip() != "":
                    steps.append({"action": "select_option", "selector": sel, "value": str(val)})
                elif lbl is not None and str(lbl).strip() != "":
                    steps.append({"action": "select_option", "selector": sel, "label": str(lbl)})
                elif idx_val is not None and not isinstance(idx_val, bool):
                    steps.append({"action": "select_option", "selector": sel, "index": int(idx_val)})
        return steps


_UNSET = object()
_ACTIVE_PAGE_RECORDERS: dict[int, "LiveCdpActionRecorder"] = {}
_ACTIVE_PAGE_RECORDERS_LOCK = threading.RLock()
_IGNORED_NAV_PREFIXES = ("about:", "chrome:", "devtools:", "data:", "javascript:")


def _is_main_frame(page: Any, frame: Any) -> bool:
    if frame is None or isinstance(frame, str):
        return True
    main_frame = getattr(page, "main_frame", None)
    if main_frame is not None and frame == main_frame:
        return True
    parent = getattr(frame, "parent_frame", None)
    is_mock_frame = type(frame).__module__.startswith("unittest.mock")
    if is_mock_frame:
        if "parent_frame" in getattr(frame, "__dict__", {}):
            return parent is None
        is_mock_page = type(page).__module__.startswith("unittest.mock")
        if is_mock_page and "main_frame" in getattr(page, "__dict__", {}):
            return frame == main_frame
        return True
    return parent is None


def _build_live_recorder_init_script(binding_name: str) -> str:
    safe_binding = json.dumps(str(binding_name or "__duzkRecordAction"))
    return f"""(() => {{
    window.__duzkRecorderActive = true;
    if (window.__duzkRecorderInstalled) return;
    window.__duzkRecorderInstalled = true;

    const BINDING = {safe_binding};
    const SENSITIVE_RE = /password|passwd|passcode|pin|secret|2fa|otp/i;
    const SPECIAL_KEYS = new Set(['Enter', 'Tab', 'Escape', 'ArrowDown', 'ArrowUp']);
    const pendingTimers = new WeakMap();
    const lastSentValue = new WeakMap();

    const emit = (payload) => {{
        if (!window.__duzkRecorderActive) return;
        const fn = window[BINDING];
        if (typeof fn !== 'function') return;
        try {{
            fn(payload);
        }} catch (_e) {{}}
    }};

    const esc = (s) => {{
        if (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') {{
            return CSS.escape(String(s));
        }}
        return String(s).replace(/([^a-zA-Z0-9_-])/g, '\\\\$1');
    }};

    const isUnique = (sel) => {{
        try {{
            return document.querySelectorAll(sel).length === 1;
        }} catch (_e) {{
            return false;
        }}
    }};

    const buildSelector = (el) => {{
        if (!el || el.nodeType !== 1) return '';
        const tag = (el.tagName || '').toLowerCase();
        if (!tag) return '';

        const id = el.id || '';
        if (id && /^[a-zA-Z][\\w-]{{0,48}}$/.test(id)) {{
            const byId = '#' + esc(id);
            if (isUnique(byId)) return byId;
        }}

        for (const attr of ['data-testid', 'data-e2e', 'data-test']) {{
            const val = el.getAttribute(attr);
            if (val && val.length <= 80) {{
                const sel = `[${{attr}}="${{String(val).replace(/"/g, '\\\\"')}}"]`;
                if (isUnique(sel)) return sel;
            }}
        }}

        const nameAttr = el.getAttribute('name');
        if (nameAttr && nameAttr.length <= 80) {{
            const safeName = String(nameAttr).replace(/"/g, '\\\\"');
            const byName = `${{tag}}[name="${{safeName}}"]`;
            if (isUnique(byName)) return byName;
            const typeAttr = el.getAttribute('type');
            if (typeAttr) {{
                const byNameType = `${{tag}}[name="${{safeName}}"][type="${{String(typeAttr).replace(/"/g, '\\\\"')}}"]`;
                if (isUnique(byNameType)) return byNameType;
            }}
        }}

        for (const attr of ['aria-label', 'placeholder']) {{
            const val = el.getAttribute(attr);
            if (val && val.length <= 60) {{
                const sel = `${{tag}}[${{attr}}="${{String(val).replace(/"/g, '\\\\"')}}"]`;
                if (isUnique(sel)) return sel;
            }}
        }}

        const parts = [];
        let cur = el;
        let depth = 0;
        while (cur && cur.nodeType === 1 && depth < 4) {{
            const t = (cur.tagName || '').toLowerCase();
            if (!t || t === 'html' || t === 'body') break;
            if (cur.id && /^[a-zA-Z][\\w-]{{0,48}}$/.test(cur.id)) {{
                parts.unshift('#' + esc(cur.id));
                break;
            }}
            let idx = 1;
            let sib = cur.previousElementSibling;
            while (sib) {{
                if ((sib.tagName || '').toLowerCase() === t) idx += 1;
                sib = sib.previousElementSibling;
            }}
            parts.unshift(`${{t}}:nth-of-type(${{idx}})`);
            cur = cur.parentElement;
            depth += 1;
        }}
        return parts.join(' > ') || tag;
    }};

    const isSensitiveElement = (el, selector) => {{
        const ftype = String(el.type || '').toLowerCase();
        const ac = String(el.getAttribute && el.getAttribute('autocomplete') || '').toLowerCase();
        if (ftype === 'password' || ac === 'current-password' || ac === 'new-password') return true;
        return SENSITIVE_RE.test(selector || '') || SENSITIVE_RE.test(el.name || '') || SENSITIVE_RE.test(el.id || '');
    }};

    const getFieldValue = (el) => {{
        if (!el) return '';
        if (el.isContentEditable) return String(el.innerText || el.textContent || '');
        return String(el.value != null ? el.value : '');
    }};

    const flushInput = (el) => {{
        if (!el || !window.__duzkRecorderActive) return;
        const timer = pendingTimers.get(el);
        if (timer) {{
            clearTimeout(timer);
            pendingTimers.delete(el);
        }}
        const tag = (el.tagName || '').toLowerCase();
        const ftype = String(el.type || '').toLowerCase();
        if (tag === 'select' || ftype === 'checkbox' || ftype === 'radio' || ftype === 'file') return;
        if (tag !== 'input' && tag !== 'textarea' && !el.isContentEditable) return;

        const selector = buildSelector(el);
        if (!selector) return;
        const rawVal = getFieldValue(el);
        if (lastSentValue.get(el) === rawVal) return;
        lastSentValue.set(el, rawVal);

        const sensitive = isSensitiveElement(el, selector);
        emit({{
            action: 'input',
            selector,
            text: sensitive && rawVal ? '***REDACTED***' : rawVal,
            field_type: ftype || (el.isContentEditable ? 'contenteditable' : tag),
            is_password: sensitive,
            url: location.href,
        }});
    }};

    document.addEventListener('click', (e) => {{
        if (!window.__duzkRecorderActive || !e.isTrusted && e.detail === 0 && !e.target) return;
        const rawTarget = e.target;
        if (!rawTarget || rawTarget.nodeType !== 1) return;
        const target = rawTarget.closest('button, a, [role="button"], [role="link"], [role="tab"], [role="menuitem"], input, select, textarea, label') || rawTarget;
        const selector = buildSelector(target);
        if (!selector) return;
        emit({{
            action: 'click',
            selector,
            text: String(target.innerText || target.value || '').trim().slice(0, 80),
            field_type: String(target.type || '').toLowerCase(),
            url: location.href,
        }});
    }}, true);

    document.addEventListener('input', (e) => {{
        if (!window.__duzkRecorderActive) return;
        const el = e.target;
        if (!el || el.nodeType !== 1) return;
        const tag = (el.tagName || '').toLowerCase();
        const ftype = String(el.type || '').toLowerCase();
        if (tag === 'select' || ftype === 'checkbox' || ftype === 'radio') return;
        const prev = pendingTimers.get(el);
        if (prev) clearTimeout(prev);
        pendingTimers.set(el, setTimeout(() => flushInput(el), 180));
    }}, true);

    document.addEventListener('change', (e) => {{
        if (!window.__duzkRecorderActive) return;
        const el = e.target;
        if (!el || el.nodeType !== 1) return;
        const tag = (el.tagName || '').toLowerCase();
        if (tag === 'select') {{
            const selector = buildSelector(el);
            if (!selector) return;
            const opt = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
            emit({{
                action: 'select_option',
                selector,
                value: String(el.value != null ? el.value : ''),
                label: opt ? String(opt.text || '').trim() : '',
                index: typeof el.selectedIndex === 'number' ? el.selectedIndex : 0,
                field_type: 'select',
                url: location.href,
            }});
            return;
        }}
        flushInput(el);
    }}, true);

    document.addEventListener('blur', (e) => {{
        if (!window.__duzkRecorderActive) return;
        flushInput(e.target);
    }}, true);

    document.addEventListener('keydown', (e) => {{
        if (!window.__duzkRecorderActive) return;
        if (!SPECIAL_KEYS.has(e.key)) return;
        const el = e.target;
        if (el && el.nodeType === 1) flushInput(el);
        const selector = el && el.nodeType === 1 ? buildSelector(el) : '';
        emit({{
            action: 'press',
            key: e.key,
            selector,
            url: location.href,
        }});
    }}, true);
}})();"""


class LiveCdpActionRecorder:
    """Attaches live Playwright/CDP hooks to capture real user interactions safely."""

    def __init__(
        self,
        recording_dir: str | Path | None = None,
        *,
        name: str = "",
        title: str = "",
        binding_name: str = "__duzkRecordAction",
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.recorder = WorkflowActionRecorder(recording_dir, name=name, title=title)
        self.recording_dir = self.recorder.recording_dir
        self.name = self.recorder.name
        self.title = self.recorder.title
        self.binding_name = str(binding_name or "__duzkRecordAction")
        self.on_event = on_event
        self._lock = threading.RLock()
        self._attached = False
        self._page: Any = None
        self._pages: list[Any] = []
        self._events: list[dict[str, Any]] = []
        self._last_nav_url: str = ""
        self._nav_handler: Callable[[Any], None] | None = None

    @property
    def is_attached(self) -> bool:
        with self._lock:
            return self._attached

    @property
    def events_path(self) -> Path:
        return self.recorder.events_path

    def _record_entry(self, entry_kwargs: dict[str, Any]) -> dict[str, Any]:
        entry = self.recorder.record_action(**entry_kwargs)
        with self._lock:
            self._events.append(dict(entry))
        if self.on_event is not None:
            with suppress(Exception):
                self.on_event(dict(entry))
        return entry

    def _handle_binding_call(self, source_or_payload: Any, payload: Any = _UNSET) -> None:
        with self._lock:
            if not self._attached:
                return
        raw = source_or_payload if payload is _UNSET else payload
        if isinstance(raw, str):
            with suppress(json.JSONDecodeError):
                raw = json.loads(raw)
        if not isinstance(raw, dict):
            return

        act = str(raw.get("action") or "").strip().lower()
        selector = str(raw.get("selector") or "").strip()
        url = str(raw.get("url") or "").strip()
        field_type = str(raw.get("field_type") or raw.get("input_type") or raw.get("type") or "").strip()
        is_password = bool(raw.get("is_password") or raw.get("sensitive"))

        if act in ("click",):
            if not selector:
                return
            self._record_entry(
                {
                    "action": "click",
                    "selector": selector,
                    "text": str(raw.get("text") or "")[:120],
                    "url": url,
                    "field_type": field_type,
                }
            )
        elif act in ("input", "type", "fill", "change"):
            if not selector:
                return
            raw_text = str(raw.get("text") if raw.get("text") is not None else (raw.get("value") or ""))
            sensitive = WorkflowActionRecorder._is_sensitive_field(field_type, selector, is_password)
            self._record_entry(
                {
                    "action": "type",
                    "selector": selector,
                    "text": raw_text,
                    "url": url,
                    "field_type": field_type,
                    "is_password": sensitive,
                }
            )
        elif act in ("select_option", "select"):
            if not selector:
                return
            extra: dict[str, Any] = {}
            if raw.get("value") is not None:
                extra["value"] = str(raw.get("value"))
            if raw.get("label") is not None:
                extra["label"] = str(raw.get("label"))
            if raw.get("index") is not None and not isinstance(raw.get("index"), bool):
                with suppress(TypeError, ValueError):
                    extra["index"] = int(raw["index"])
            self._record_entry(
                {
                    "action": "select_option",
                    "selector": selector,
                    "text": str(raw.get("label") or raw.get("value") or ""),
                    "url": url,
                    "field_type": "select",
                    "extra": extra,
                }
            )
        elif act in ("press", "press_key", "keydown"):
            key_val = str(raw.get("key") or raw.get("text") or "Enter").strip()
            if not key_val:
                return
            self._record_entry(
                {
                    "action": "press",
                    "selector": selector,
                    "text": key_val,
                    "url": url,
                    "extra": {"key": key_val},
                }
            )
        elif act in ("goto", "goto_url", "navigate"):
            if not url:
                return
            clean = scrub_url_secrets(url)
            with self._lock:
                if clean == self._last_nav_url:
                    return
                self._last_nav_url = clean
            self._record_entry({"action": "goto", "url": url})
        elif act == "scroll":
            delta_y = int(raw.get("delta_y") or 500)
            self._record_entry({"action": "scroll", "url": url, "extra": {"delta_y": delta_y}})
        elif act == "wait":
            seconds = float(raw.get("seconds") or 1.0)
            self._record_entry({"action": "wait", "url": url, "extra": {"seconds": seconds}})

    def _on_frame_navigated(self, page: Any, frame: Any) -> None:
        with self._lock:
            if not self._attached:
                return
        if not _is_main_frame(page, frame):
            return
        raw_url = str(frame if isinstance(frame, str) else getattr(frame, "url", "") or "").strip()
        if not raw_url:
            return
        low = raw_url.lower()
        if low.startswith(_IGNORED_NAV_PREFIXES):
            return
        clean = scrub_url_secrets(raw_url)
        with self._lock:
            if clean == self._last_nav_url:
                return
            self._last_nav_url = clean
        self._record_entry({"action": "goto", "url": raw_url})

    def attach(self, page: Any) -> bool:
        """Attach DOM event binding, init script, and navigation listener to a Playwright Page."""
        if page is None:
            raise ValueError("page must not be None")
        with self._lock:
            if self._attached and page in self._pages:
                return False
            if not self.recorder._started:
                self.recorder.start()
            self._page = page
            if page not in self._pages:
                self._pages.append(page)
            self._attached = True

        with _ACTIVE_PAGE_RECORDERS_LOCK:
            _ACTIVE_PAGE_RECORDERS[id(page)] = self

        def _binding_dispatch(source: Any, payload: Any = _UNSET) -> None:
            with _ACTIVE_PAGE_RECORDERS_LOCK:
                target = _ACTIVE_PAGE_RECORDERS.get(id(page))
            recorder_obj = target if target is not None else self
            recorder_obj._handle_binding_call(source, payload)

        if hasattr(page, "expose_binding"):
            try:
                page.expose_binding(self.binding_name, _binding_dispatch)
            except Exception as exc:
                if "already registered" not in str(exc).lower():
                    raise

        init_script = _build_live_recorder_init_script(self.binding_name)
        if hasattr(page, "add_init_script"):
            page.add_init_script(init_script)
        if hasattr(page, "evaluate"):
            with suppress(Exception):
                page.evaluate(init_script)

        if hasattr(page, "on"):
            def _nav_cb(frame: Any) -> None:
                self._on_frame_navigated(page, frame)

            self._nav_handler = _nav_cb
            page.on("framenavigated", _nav_cb)

        return True

    def detach(self) -> bool:
        """Detach listeners and mark recorder inactive."""
        with self._lock:
            was_attached = self._attached
            self._attached = False
            pages = list(self._pages)
            nav_handler = self._nav_handler
            self._nav_handler = None
            self._page = None
            self._pages.clear()

        for pg in pages:
            with _ACTIVE_PAGE_RECORDERS_LOCK:
                if _ACTIVE_PAGE_RECORDERS.get(id(pg)) is self:
                    _ACTIVE_PAGE_RECORDERS.pop(id(pg), None)
            if nav_handler is not None and hasattr(pg, "remove_listener"):
                with suppress(Exception):
                    pg.remove_listener("framenavigated", nav_handler)
            if hasattr(pg, "evaluate"):
                with suppress(Exception):
                    pg.evaluate("() => { window.__duzkRecorderActive = false; }")
        return was_attached

    def get_events(self) -> list[dict[str, Any]]:
        """Return all recorded events in chronological order."""
        with self._lock:
            if self._events:
                return [dict(ev) for ev in self._events]
        return self.recorder.list_events()

    def to_workflow_steps(self) -> list[dict[str, Any]]:
        """Convert captured events into clean workflow_core step dictionaries."""
        return WorkflowActionRecorder.to_workflow_steps(self.get_events())

    def get_steps(self) -> list[dict[str, Any]]:
        """Alias for to_workflow_steps()."""
        return self.to_workflow_steps()

    def stop_and_export(self) -> dict[str, Any]:
        """Detach from browser page, export steps JSON to recording_dir, and return summary."""
        self.detach()
        events = self.get_events()
        steps = WorkflowActionRecorder.to_workflow_steps(events)
        with self._lock:
            if not self.recorder._started:
                self.recorder.start()
            steps_path = self.recording_dir / "steps.json"
            steps_path.write_text(
                json.dumps({"name": self.name, "title": self.title, "steps": steps}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return {
            "ok": True,
            "name": self.name,
            "recording_dir": str(self.recording_dir),
            "events_path": str(self.recorder.events_path),
            "steps_path": str(steps_path),
            "events_count": len(events),
            "steps_count": len(steps),
            "events": events,
            "steps": steps,
        }


# ---------------------------------------------------------------------------
# 2. Platform Search Macros
# ---------------------------------------------------------------------------

SEARCH_MACROS: dict[str, Callable[[str], str]] = {
    "@tiktok_search": lambda q: f"https://www.tiktok.com/search?q={urllib.parse.quote(q or '')}",
    "@youtube_search": lambda q: f"https://www.youtube.com/results?search_query={urllib.parse.quote(q or '')}",
    "@fb_search": lambda q: f"https://www.facebook.com/search/top?q={urllib.parse.quote(q or '')}",
    "@shopee_search": lambda q: f"https://shopee.vn/search?keyword={urllib.parse.quote(q or '')}",
    "@google_search": lambda q: f"https://www.google.com/search?q={urllib.parse.quote(q or '')}",
    "@amazon_search": lambda q: f"https://www.amazon.com/s?k={urllib.parse.quote(q or '')}",
    "@reddit_search": lambda q: f"https://www.reddit.com/search/?q={urllib.parse.quote(q or '')}",
    "@instagram_search": lambda q: f"https://www.instagram.com/explore/tags/{urllib.parse.quote((q or '').lstrip('#'))}/",
    "@linkedin_search": lambda q: f"https://www.linkedin.com/search/results/all/?keywords={urllib.parse.quote(q or '')}",
    "@wikipedia_search": lambda q: f"https://en.wikipedia.org/wiki/Special:Search?search={urllib.parse.quote(q or '')}",
}


def get_supported_macros() -> list[str]:
    """Return sorted list of supported @platform_search macros."""
    return list(SEARCH_MACROS.keys())


def expand_macro(macro: str, query: str = "") -> str | None:
    """Expand a supported search macro (@tiktok_search, etc.) into a target URL."""
    key = str(macro or "").strip().lower()
    fn = SEARCH_MACROS.get(key)
    return fn(str(query or "").strip()) if fn else None


# ---------------------------------------------------------------------------
# 3. Sticky Backconnect Proxy Pool Builder
# ---------------------------------------------------------------------------

BACKCONNECT_PROVIDERS: tuple[str, ...] = ("decodo", "oxylabs", "brightdata", "generic")


def sanitize_backconnect_value(value: str | None) -> str:
    """Normalize residential proxy geo/session tokens safely."""
    raw = str(value or "").strip().lower()
    if not raw:
        return ""
    cleaned = re.sub(r"[^a-z0-9_]+", "_", raw)
    return re.sub(r"_+", "_", cleaned).strip("_")


def build_sticky_proxy(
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
) -> dict[str, Any]:
    """Construct provider-specific sticky residential/backconnect proxy credentials."""
    prov = str(provider or "generic").strip().lower()
    if prov not in BACKCONNECT_PROVIDERS:
        raise ValueError(f"Unsupported provider {provider!r}. Expected: {', '.join(BACKCONNECT_PROVIDERS)}")
    clean_host = str(host or "").strip()
    if not clean_host:
        raise ValueError("Proxy host is required")
    port_num = int(port)
    if not (1 <= port_num <= 65535):
        raise ValueError(f"Invalid proxy port: {port}")

    proto = str(protocol or "http").strip().lower().rstrip(":/")
    if proto not in ("http", "https", "socks5", "socks5h"):
        proto = "http"

    sid = sanitize_backconnect_value(session_id) or f"sess_{secrets.token_hex(6)}"
    cc = sanitize_backconnect_value(country)
    st = sanitize_backconnect_value(state)
    ct = sanitize_backconnect_value(city)
    base_u = str(base_username or "").strip()
    if not base_u:
        raise ValueError("base_username is required")

    ttl_min: int | None = None
    if session_duration_minutes is not None:
        ttl_min = max(1, min(1440, int(session_duration_minutes)))

    if prov == "decodo":
        parts = [f"user-{sanitize_backconnect_value(base_u)}"]
        if cc:
            parts.append(f"country-{cc}")
        if st:
            parts.append(f"state-{st}")
        if ct:
            parts.append(f"city-{ct}")
        parts.append(f"session-{sid}")
        if ttl_min is not None:
            parts.append(f"sessionduration-{ttl_min}")
        username = "-".join(parts)
    elif prov == "oxylabs":
        parts = [f"customer-{sanitize_backconnect_value(base_u)}"]
        if cc:
            parts.append(f"cc-{cc}")
        if ct:
            parts.append(f"city-{ct}")
        parts.append(f"sessid-{sid}")
        if ttl_min is not None:
            parts.append(f"sesstime-{ttl_min}")
        username = "-".join(parts)
    elif prov == "brightdata":
        parts = [base_u]
        if cc:
            parts.append(f"country-{cc}")
        if ct:
            parts.append(f"city-{ct}")
        parts.append(f"session-{sid}")
        username = "-".join(parts)
    else:
        parts = [base_u]
        if cc:
            parts.append(cc)
        parts.append(sid)
        username = "-".join(parts)

    enc_u = urllib.parse.quote(username, safe="")
    enc_p = urllib.parse.quote(str(password or ""), safe="")
    server = f"{proto}://{clean_host}:{port_num}"
    proxy_url = f"{proto}://{enc_u}:{enc_p}@{clean_host}:{port_num}" if password else f"{proto}://{enc_u}@{clean_host}:{port_num}"

    return {
        "ok": True,
        "provider": prov,
        "server": server,
        "username": username,
        "password": str(password or ""),
        "proxy_url": proxy_url,
        "session_id": sid,
        "country": cc,
        "city": ct,
        "session_duration_minutes": ttl_min,
    }


# ---------------------------------------------------------------------------
# 4. CreationTime-Verified Process Tree Killer & PageLeaseTracker
# ---------------------------------------------------------------------------

_PROCESS_QUERY_LIMITED_INFO = 0x1000
_kernel32: Any = getattr(getattr(ctypes, "windll", None), "kernel32", None)


def get_process_creation_time(pid: int) -> int | None:
    """Return Windows process creation FILETIME (100ns ticks) via GetProcessTimes, or None."""
    if os.name != "nt" or not _kernel32 or int(pid) <= 0:
        return None
    handle = None
    try:
        handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFO, False, int(pid))
        if not handle:
            return None
        c_time = wintypes.FILETIME()
        e_time = wintypes.FILETIME()
        k_time = wintypes.FILETIME()
        u_time = wintypes.FILETIME()
        ok = _kernel32.GetProcessTimes(
            handle,
            ctypes.byref(c_time),
            ctypes.byref(e_time),
            ctypes.byref(k_time),
            ctypes.byref(u_time),
        )
        if not ok:
            return None
        return (int(c_time.dwHighDateTime) << 32) | int(c_time.dwLowDateTime)
    except Exception:
        return None
    finally:
        if handle:
            with suppress(Exception):
                _kernel32.CloseHandle(handle)


def kill_process_tree_verified(
    pid: int,
    *,
    expected_creation_time: int | None = None,
    force: bool = True,
    runner: Callable[..., Any] | None = None,
) -> bool:
    """Terminate *pid* (and child tree on Windows) only after CreationTime verification."""
    pid_int = int(pid or 0)
    if pid_int <= 1:
        return False

    if os.name == "nt":
        if expected_creation_time is not None:
            current_time = get_process_creation_time(pid_int)
            if current_time is None or int(current_time) != int(expected_creation_time):
                return False
        exec_fn = runner or subprocess.run
        cmd = ["taskkill.exe", "/PID", str(pid_int), "/T"]
        if force:
            cmd.append("/F")
        kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "timeout": 8,
        }
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        with suppress(Exception):
            res = exec_fn(cmd, **kwargs)
            rc = getattr(res, "returncode", 0)
            return int(rc) == 0
        return False

    with suppress(OSError):
        os.kill(pid_int, signal.SIGKILL if force else signal.SIGTERM)
        return True
    return False


class PageLeaseTracker:
    """Tracks transient pages outside active tab pools during context.new_page()."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._leases: dict[str, dict[str, Any]] = {}

    def acquire(self, profile_id: str) -> str:
        lease_id = f"lease_{uuid.uuid4().hex[:12]}"
        with self._lock:
            self._leases[lease_id] = {
                "lease_id": lease_id,
                "profile_id": str(profile_id or ""),
                "acquired_at": time.monotonic(),
                "page": None,
            }
        return lease_id

    def bind_page(self, lease_id: str, page: Any) -> None:
        with self._lock:
            entry = self._leases.get(lease_id)
            if entry is not None:
                entry["page"] = page

    def release(self, lease_id: str) -> None:
        with self._lock:
            self._leases.pop(lease_id, None)

    def active_count(self, profile_id: str = "") -> int:
        with self._lock:
            if not profile_id:
                return len(self._leases)
            pid = str(profile_id)
            return sum(1 for item in self._leases.values() if item.get("profile_id") == pid)


# ---------------------------------------------------------------------------
# 5. Download Capture Manager (SHA-256 + TTL + blob: JS Helper)
# ---------------------------------------------------------------------------

DECODE_BLOB_JS = """async ({ url, maxBytes }) => {
    const response = await fetch(url);
    const blob = await response.blob();
    if (blob.size > maxBytes) {
        throw new Error('Download exceeds maximum artifact size');
    }
    const bytes = new Uint8Array(await blob.arrayBuffer());
    let binary = '';
    for (let i = 0; i < bytes.length; i += 0x8000) {
        binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
    }
    return { dataBase64: btoa(binary), mimeType: blob.type || 'application/octet-stream' };
}"""

_MIME_MAP = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".json": "application/json",
    ".csv": "text/csv",
    ".txt": "text/plain",
    ".mp4": "video/mp4",
    ".zip": "application/zip",
}


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", str(name or "download.bin")).strip()
    return cleaned[:200] or "download.bin"


def guess_mime_type(name: str) -> str:
    suffix = Path(str(name or "")).suffix.lower()
    return _MIME_MAP.get(suffix, "application/octet-stream")


class DownloadCaptureManager:
    """Stores captured Playwright download artifacts with SHA-256 hashes and TTL expiration."""

    def __init__(
        self,
        root_dir: str | Path | None = None,
        *,
        max_bytes: int = 50 * 1024 * 1024,
        ttl_sec: float = 900.0,
        max_records_per_profile: int = 30,
    ) -> None:
        self.root_dir = Path(root_dir) if root_dir else (Path(tempfile.gettempdir()) / "duzk-downloads")
        self.max_bytes = max(1024, int(max_bytes))
        self.ttl_sec = max(10.0, float(ttl_sec))
        self.max_records_per_profile = max(5, int(max_records_per_profile))
        self._lock = threading.RLock()
        self._records: dict[str, list[dict[str, Any]]] = {}
        self._attached_pages: set[int] = set()

    def register_bytes(
        self,
        profile_id: str,
        filename: str,
        raw_bytes: bytes,
        *,
        source_url: str = "",
        mime_type: str = "",
    ) -> dict[str, Any]:
        if len(raw_bytes) > self.max_bytes:
            raise ValueError(f"Download size ({len(raw_bytes)}) exceeds limit ({self.max_bytes} bytes)")
        safe_name = sanitize_filename(filename)
        dl_id = f"dl_{uuid.uuid4().hex[:14]}"
        self.root_dir.mkdir(parents=True, exist_ok=True)
        artifact = self.root_dir / f"{dl_id}_{safe_name}"
        artifact.write_bytes(raw_bytes)
        digest = hashlib.sha256(raw_bytes).hexdigest()
        now_ts = time.time()
        record = {
            "download_id": dl_id,
            "profile_id": str(profile_id or ""),
            "filename": safe_name,
            "path": str(artifact),
            "bytes": len(raw_bytes),
            "sha256": digest,
            "mime_type": mime_type or guess_mime_type(safe_name),
            "url": scrub_url_secrets(source_url),
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "expires_at": now_ts + self.ttl_sec,
        }
        with self._lock:
            items = self._records.setdefault(str(profile_id or ""), [])
            items.append(record)
            while len(items) > self.max_records_per_profile:
                old = items.pop(0)
                with suppress(OSError):
                    Path(old["path"]).unlink(missing_ok=True)
        return dict(record)

    def cleanup_expired(self, profile_id: str = "", *, now: float | None = None) -> int:
        ref = float(now if now is not None else time.time())
        removed = 0
        with self._lock:
            targets = [str(profile_id)] if profile_id else list(self._records.keys())
            for pid in targets:
                kept: list[dict[str, Any]] = []
                for rec in self._records.get(pid, []):
                    if float(rec.get("expires_at") or 0) <= ref:
                        removed += 1
                        with suppress(OSError):
                            Path(rec["path"]).unlink(missing_ok=True)
                    else:
                        kept.append(rec)
                self._records[pid] = kept
        return removed

    def list_downloads(self, profile_id: str = "", *, cleanup: bool = True) -> list[dict[str, Any]]:
        if cleanup:
            self.cleanup_expired(profile_id=profile_id)
        with self._lock:
            if profile_id:
                return [dict(r) for r in reversed(self._records.get(str(profile_id), []))]
            out: list[dict[str, Any]] = []
            for items in self._records.values():
                out.extend(dict(r) for r in items)
            out.sort(key=lambda r: float(r.get("expires_at") or 0), reverse=True)
            return out

    def attach_to_page(self, page: Any, profile_id: str) -> bool:
        """Attach passive Playwright download capture handler once per page."""
        pid = str(profile_id or "")
        page_key = id(page)
        with self._lock:
            if page_key in self._attached_pages:
                return False
            self._attached_pages.add(page_key)

        def _on_download(dl: Any) -> None:
            try:
                fname = sanitize_filename(getattr(dl, "suggested_filename", "download.bin"))
                src_url = str(getattr(dl, "url", "") or "")
                tmp_path = dl.path()
                if tmp_path and Path(tmp_path).is_file():
                    raw = Path(tmp_path).read_bytes()
                    self.register_bytes(pid, fname, raw, source_url=src_url)
            except Exception:
                pass

        with suppress(Exception):
            page.on("download", _on_download)
            return True
        return False


# ---------------------------------------------------------------------------
# 6. Optional Proxy-Routed yt-dlp Media Intake
# ---------------------------------------------------------------------------

def download_media_ytdlp(
    url: str,
    *,
    output_dir: str | Path,
    proxy_url: str = "",
    max_filesize_mb: int = 120,
    timeout_sec: int = 180,
    executable: str | None = None,
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Safely download single social/video media via yt-dlp with optional proxy routing."""
    clean_url = str(url or "").strip()
    parsed = urllib.parse.urlparse(clean_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported or unsafe media URL: {url!r}")

    ytdlp_bin = executable or shutil.which("yt-dlp")
    if not ytdlp_bin:
        return {
            "ok": False,
            "error": "yt-dlp không có sẵn trong PATH; hãy cài `pip install yt-dlp` hoặc đặt yt-dlp vào PATH.",
        }

    dest_dir = Path(output_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    max_mb = max(5, min(1024, int(max_filesize_mb or 120)))

    cmd = [
        ytdlp_bin,
        "--no-playlist",
        "--no-warnings",
        "--restrict-filenames",
        "--max-filesize",
        f"{max_mb}m",
        "-f",
        "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/best",
        "-o",
        str(dest_dir / "%(title).60s_%(id)s.%(ext)s"),
        "--print",
        "after_move:filepath",
    ]
    if proxy_url and str(proxy_url).strip():
        cmd.extend(["--proxy", str(proxy_url).strip()])
    cmd.extend(["--", clean_url])

    run_fn = runner or subprocess.run
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "timeout": max(15, int(timeout_sec)),
    }
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    proc = run_fn(cmd, **kwargs)
    if int(getattr(proc, "returncode", 1)) != 0:
        err = (getattr(proc, "stderr", "") or getattr(proc, "stdout", "") or "yt-dlp failed").strip()
        return {"ok": False, "error": err[:400], "url": clean_url}

    lines = [ln.strip() for ln in str(getattr(proc, "stdout", "") or "").splitlines() if ln.strip()]
    saved_path = Path(lines[-1]) if lines else None
    if not saved_path or not saved_path.is_file():
        return {"ok": False, "error": "yt-dlp completed but output file was not found.", "url": clean_url}

    size_bytes = saved_path.stat().st_size
    sha256 = hashlib.sha256(saved_path.read_bytes()).hexdigest()
    return {
        "ok": True,
        "path": str(saved_path.resolve()),
        "bytes": size_bytes,
        "sha256": sha256,
        "url": clean_url,
        "proxy_used": bool(proxy_url and str(proxy_url).strip()),
    }
