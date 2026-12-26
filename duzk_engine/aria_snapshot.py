"""ARIA [eN] snapshot annotator, deterministic x-ref extractor, and browser-harness DOM/network helpers.

Adapted patterns from camofox-browser (MIT) and browser-harness for DuzkBrowser MCP.
"""

from __future__ import annotations

from contextlib import suppress
import difflib
import re
import time
from typing import Any


INTERACTIVE_ROLES: frozenset[str] = frozenset(
    {
        "button",
        "link",
        "textbox",
        "checkbox",
        "radio",
        "menuitem",
        "listitem",
        "combobox",
        "tab",
        "searchbox",
        "slider",
        "spinbutton",
        "switch",
    }
)

LANDMARK_ROLES: frozenset[str] = frozenset(
    {
        "banner",
        "complementary",
        "contentinfo",
        "dialog",
        "alertdialog",
        "form",
        "main",
        "navigation",
        "region",
        "search",
    }
)

HEADING_ROLES: frozenset[str] = frozenset({"heading"})

ARIA_HIGHLIGHT_ROOT_ID = "__duzk_aria_highlight_root"

SKIP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"datepicker", re.IGNORECASE),
    re.compile(r"date.?picker", re.IGNORECASE),
    re.compile(r"calendar", re.IGNORECASE),
    re.compile(r"^date$", re.IGNORECASE),
)

_ARIA_BULLET_RE = re.compile(r"^(\s*-\s+)(.+)$")
_ARIA_NODE_RE = re.compile(r'^(\w+)(\s+"((?:[^"\\]|\\.)*)")?(.*)$')
_REF_MARKER_RE = re.compile(r"\[e\d+\]")
_SUPPORTED_EXTRACT_TYPES: frozenset[str] = frozenset(
    {"string", "number", "integer", "boolean", "object", "null"}
)

HIGHLIGHT_ARIA_OVERLAY_JS = """(items) => {
    const ROOT_ID = "__duzk_aria_highlight_root";
    const existing = document.getElementById(ROOT_ID);
    if (existing && existing.parentNode) {
        existing.parentNode.removeChild(existing);
    }
    if (!Array.isArray(items) || items.length === 0) {
        return { cleared: true, count: 0 };
    }
    const host = document.documentElement || document.body;
    if (!host) {
        return { cleared: true, count: 0 };
    }
    const root = document.createElement("div");
    root.id = ROOT_ID;
    root.setAttribute("aria-hidden", "true");
    root.setAttribute("data-duzk-overlay", "aria-refs");
    root.style.cssText = [
        "position: fixed",
        "inset: 0",
        "width: 100vw",
        "height: 100vh",
        "pointer-events: none",
        "z-index: 2147483647",
        "overflow: visible",
    ].join("; ");

    const roleColors = {
        button: "#2563EB",
        link: "#059669",
        textbox: "#D97706",
        searchbox: "#D97706",
        combobox: "#7C3AED",
        checkbox: "#0891B2",
        radio: "#0891B2",
        switch: "#0891B2",
        tab: "#DB2777",
        menuitem: "#4F46E5",
    };

    for (const item of items) {
        if (!item) continue;
        const x = Number(item.x) || 0;
        const y = Number(item.y) || 0;
        const w = Math.max(2, Number(item.width) || 0);
        const h = Math.max(2, Number(item.height) || 0);
        const color = roleColors[String(item.role || "").toLowerCase()] || "#DC2626";

        const box = document.createElement("div");
        box.style.cssText = [
            "position: fixed",
            `left: ${x}px`,
            `top: ${y}px`,
            `width: ${w}px`,
            `height: ${h}px`,
            `border: 2px solid ${color}`,
            "border-radius: 4px",
            "box-sizing: border-box",
            "background: rgba(37, 99, 235, 0.06)",
            "pointer-events: none",
        ].join("; ");
        root.appendChild(box);

        const badge = document.createElement("div");
        badge.textContent = `[${item.ref}]`;
        const badgeTop = Math.max(0, y - 17);
        const badgeLeft = Math.max(0, x);
        badge.style.cssText = [
            "position: fixed",
            `left: ${badgeLeft}px`,
            `top: ${badgeTop}px`,
            `background: ${color}`,
            "color: #FFFFFF",
            "font: 700 11px/1.2 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
            "padding: 1px 5px",
            "border-radius: 3px",
            "box-shadow: 0 1px 3px rgba(0,0,0,0.4)",
            "white-space: nowrap",
            "pointer-events: none",
        ].join("; ");
        root.appendChild(badge);
    }

    host.appendChild(root);
    return { cleared: false, count: items.length };
}"""

CLEAR_ARIA_OVERLAY_JS = """() => {
    const existing = document.getElementById("__duzk_aria_highlight_root");
    if (existing && existing.parentNode) {
        existing.parentNode.removeChild(existing);
        return true;
    }
    return false;
}"""

# Ancestor-aware visibility check (prefers native Element.checkVisibility)
VISIBILITY_CHECK_JS = """(el) => {
    if (!el || el.nodeType !== 1) return false;
    if (typeof el.checkVisibility === 'function') {
        return el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
    }
    const style = window.getComputedStyle(el);
    if (!style || style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) {
        return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
}"""


def normalized_accessible_name(value: str | None) -> str:
    """Collapse internal whitespace and lowercase an accessible name."""
    return re.sub(r"\s+", " ", str(value or "")).strip().lower()


def _unescape_aria_name(raw: str) -> str:
    return raw.replace('\\"', '"').replace("\\\\", "\\")


def _parse_aria_line(line: str) -> tuple[str, str, str, str, str, str] | None:
    """Parse normal or Playwright YAML-single-quoted ARIA line.

    Returns ``(prefix, head_text, role, name, suffix, trailing_colon)`` or None.
    Playwright wraps nodes containing colons/special chars in single quotes, e.g.
    ``- 'link "Followers: 42,500"':``.
    """
    bullet_match = _ARIA_BULLET_RE.match(line)
    if not bullet_match:
        return None
    prefix, body = bullet_match.groups()

    inner = body
    after_quote = ""
    head_text = ""
    if body.startswith("'"):
        idx = 1
        chars: list[str] = []
        n = len(body)
        closed = False
        while idx < n:
            ch = body[idx]
            if ch == "'":
                if idx + 1 < n and body[idx + 1] == "'":
                    chars.append("'")
                    idx += 2
                    continue
                closed = True
                idx += 1
                break
            chars.append(ch)
            idx += 1
        if closed:
            inner = "".join(chars)
            after_quote = body[idx:]
            head_text = body[:idx]
        else:
            return None

    node_match = _ARIA_NODE_RE.match(inner)
    if not node_match:
        return None
    role, name_chunk, raw_name, inner_suffix = node_match.groups()
    role_low = role.lower()
    name = _unescape_aria_name(raw_name) if raw_name is not None else ""

    if head_text:
        combined_suffix = after_quote
    else:
        head_text = f"{role}{name_chunk or ''}"
        combined_suffix = inner_suffix

    if combined_suffix.endswith(":"):
        trailing_colon = ":"
        mid_suffix = combined_suffix[:-1]
    else:
        trailing_colon = ""
        mid_suffix = combined_suffix
    return prefix, head_text, role_low, name, mid_suffix, trailing_colon


def annotate_aria_snapshot(
    aria_yaml: str,
    *,
    start_index: int = 1,
    max_refs: int = 200,
) -> tuple[str, dict[str, dict[str, Any]]]:
    """Annotate Playwright aria_snapshot() YAML with [eN] refs and return ref metadata map.

    Returns ``(annotated_yaml, refs)`` where ``refs["e1"]`` contains
    ``{"role": str, "name": str, "nth": int}``.
    """
    if not aria_yaml:
        return "", {}

    role_counts: dict[tuple[str, str], int] = {}
    refs: dict[str, dict[str, Any]] = {}
    out_lines: list[str] = []
    next_idx = max(1, int(start_index))

    for line in str(aria_yaml).splitlines():
        parsed = _parse_aria_line(line)
        if not parsed:
            out_lines.append(line)
            continue
        prefix, head_text, role_low, name, mid_suffix, trailing_colon = parsed

        if name and any(pat.search(name) for pat in SKIP_PATTERNS):
            out_lines.append(line)
            continue
        if role_low not in INTERACTIVE_ROLES or len(refs) >= max_refs:
            out_lines.append(line)
            continue

        key = (role_low, name)
        nth = role_counts.get(key, 0)
        role_counts[key] = nth + 1

        ref_id = f"e{next_idx}"
        next_idx += 1
        refs[ref_id] = {
            "role": role_low,
            "name": name,
            "nth": nth,
        }
        out_lines.append(f"{prefix}{head_text}{mid_suffix} [{ref_id}]{trailing_colon}")

    return "\n".join(out_lines), refs


def resolve_ref_locator(page: Any, ref_info: dict[str, Any]) -> Any:
    """Resolve an annotated [eN] ref dictionary into a Playwright Locator."""
    role = str(ref_info.get("role") or "").strip().lower()
    if not role:
        raise ValueError("Ref info missing 'role'")
    name = str(ref_info.get("name") or "")
    nth = max(0, int(ref_info.get("nth") or 0))
    if name:
        return page.get_by_role(role, name=name, exact=True).nth(nth)
    return page.get_by_role(role).nth(nth)


def compact_aria_snapshot(aria_yaml: str) -> str:
    """Strip non-interactive boilerplate from ARIA YAML while keeping headings, landmarks, and [eN] lines."""
    if not aria_yaml or not str(aria_yaml).strip():
        return ""

    out_lines: list[str] = []
    indent_stack: list[int] = []

    for line in str(aria_yaml).splitlines():
        if not line.strip():
            continue
        orig_indent = len(line) - len(line.lstrip(" "))
        stripped = line.lstrip(" ")

        parsed = _parse_aria_line(line)
        keep = False
        if parsed is not None:
            _prefix, _head_text, role_low, _name, mid_suffix, _trailing_colon = parsed
            keep = (
                role_low in HEADING_ROLES
                or role_low in LANDMARK_ROLES
                or bool(_REF_MARKER_RE.search(mid_suffix))
            )
        elif re.match(r"^-\s+.*\[e\d+\](?::)?\s*$", stripped):
            keep = True

        if not keep:
            continue

        while indent_stack and indent_stack[-1] >= orig_indent:
            indent_stack.pop()
        out_indent = len(indent_stack) * 2
        out_lines.append(f"{' ' * out_indent}{stripped}")
        indent_stack.append(orig_indent)

    return "\n".join(out_lines)


def diff_aria_snapshots(prev_yaml: str, curr_yaml: str) -> dict[str, Any]:
    """Compute a token-saving line diff between two ARIA snapshots."""
    prev_str = str(prev_yaml or "")
    curr_str = str(curr_yaml or "")
    prev_lines = [ln.rstrip() for ln in prev_str.splitlines() if ln.strip()]
    curr_lines = [ln.rstrip() for ln in curr_str.splitlines() if ln.strip()]

    if prev_lines == curr_lines:
        return {
            "unchanged": True,
            "diff": "",
            "added": [],
            "removed": [],
            "saved_chars": len(curr_str),
        }

    added: list[str] = []
    removed: list[str] = []
    matcher = difflib.SequenceMatcher(None, prev_lines, curr_lines)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("delete", "replace"):
            removed.extend(ln.strip() for ln in prev_lines[i1:i2] if ln.strip())
        if tag in ("insert", "replace"):
            added.extend(ln.strip() for ln in curr_lines[j1:j2] if ln.strip())

    raw_diff = list(difflib.unified_diff(prev_lines, curr_lines, n=1, lineterm=""))
    # Strip the two dummy file-header lines ('--- ', '+++ ') to save tokens.
    if len(raw_diff) >= 2 and raw_diff[0].startswith("---") and raw_diff[1].startswith("+++"):
        raw_diff = raw_diff[2:]
    diff_text = "\n".join(raw_diff)

    return {
        "unchanged": False,
        "diff": diff_text,
        "added": added,
        "removed": removed,
        "saved_chars": max(0, len(curr_str) - len(diff_text)),
    }


def clear_aria_highlights(page: Any) -> bool:
    """Remove non-destructive ARIA [eN] highlight badges from *page*."""
    if page is None or not hasattr(page, "evaluate"):
        return False
    try:
        page.evaluate(CLEAR_ARIA_OVERLAY_JS)
        return True
    except Exception:
        return False


def highlight_aria_refs(page: Any, refs: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Inject non-destructive fixed [eN] bounding-box badges onto *page* for visual debugging."""
    if page is None or not hasattr(page, "evaluate"):
        raise ValueError("A Playwright page with evaluate() is required")

    ref_map = dict(refs or {})
    if not ref_map:
        clear_aria_highlights(page)
        return {
            "ok": True,
            "total": 0,
            "highlighted": 0,
            "skipped": 0,
            "refs": [],
        }

    items: list[dict[str, Any]] = []
    skipped = 0

    for ref_id, info in ref_map.items():
        if not isinstance(info, dict) or not str(info.get("role") or "").strip():
            skipped += 1
            continue
        box: Any = None
        with suppress(Exception):
            loc = resolve_ref_locator(page, info)
            if hasattr(loc, "count"):
                cnt = loc.count()
                if isinstance(cnt, int) and cnt <= 0:
                    skipped += 1
                    continue
            if hasattr(loc, "is_visible"):
                vis = loc.is_visible()
                if vis is False:
                    skipped += 1
                    continue
            try:
                box = loc.bounding_box(timeout=400)
            except TypeError:
                box = loc.bounding_box()

        if not isinstance(box, dict):
            skipped += 1
            continue
        try:
            width = float(box.get("width") or 0.0)
            height = float(box.get("height") or 0.0)
            x = float(box.get("x") or 0.0)
            y = float(box.get("y") or 0.0)
        except (TypeError, ValueError):
            skipped += 1
            continue
        if width <= 0.0 or height <= 0.0:
            skipped += 1
            continue

        items.append(
            {
                "ref": str(ref_id),
                "role": str(info.get("role") or "").strip().lower(),
                "name": str(info.get("name") or ""),
                "x": round(x, 2),
                "y": round(y, 2),
                "width": round(width, 2),
                "height": round(height, 2),
            }
        )

    page.evaluate(HIGHLIGHT_ARIA_OVERLAY_JS, items)
    return {
        "ok": True,
        "total": len(ref_map),
        "highlighted": len(items),
        "skipped": skipped,
        "refs": [item["ref"] for item in items],
    }


def validate_extract_schema(schema: dict[str, Any]) -> tuple[bool, str]:
    """Validate JSON Schema passed to deterministic x-ref extraction."""
    if not isinstance(schema, dict):
        return False, "schema must be an object"
    if schema.get("type") != "object":
        return False, "top-level schema must have type: object"
    props = schema.get("properties")
    if not isinstance(props, dict):
        return False, "schema must have a properties object"
    for prop, prop_def in props.items():
        if not isinstance(prop_def, dict):
            return False, f'property "{prop}" must be an object'
        ptype = prop_def.get("type")
        if ptype is not None and ptype not in _SUPPORTED_EXTRACT_TYPES:
            return False, f'property "{prop}" has unsupported type "{ptype}"'
    return True, ""


def _coerce_extracted_value(raw: Any, field_type: str | None) -> Any:
    if raw is None:
        return None
    if not field_type or field_type == "string":
        return str(raw).strip()
    if field_type == "number":
        match = re.search(r"[-+]?\d[\d,]*(?:\.\d+)?(?:[eE][-+]?\d+)?", str(raw).strip())
        if not match:
            return None
        try:
            num = float(match.group(0).replace(",", ""))
        except ValueError:
            return None
        return num if num == num and abs(num) != float("inf") else None
    if field_type == "integer":
        match = re.search(r"[-+]?\d[\d,]*", str(raw).strip())
        if not match:
            return None
        try:
            return int(match.group(0).replace(",", ""), 10)
        except ValueError:
            return None
    if field_type == "boolean":
        low = str(raw).strip().lower()
        if low in ("true", "yes", "1"):
            return True
        if low in ("false", "no", "0"):
            return False
        return None
    return raw


def extract_deterministic(
    schema: dict[str, Any],
    refs: dict[str, dict[str, Any]],
    *,
    text_resolver: Any | None = None,
) -> dict[str, Any]:
    """Deterministically populate JSON-Schema properties referencing [eN] via 'x-ref'."""
    ok, err = validate_extract_schema(schema)
    if not ok:
        raise ValueError(err)

    props = schema["properties"]
    required = set(schema.get("required") or [])
    result: dict[str, Any] = {}

    for prop, prop_def in props.items():
        ref_id = str(prop_def.get("x-ref") or "").strip()
        value: Any = None
        if ref_id:
            info = refs.get(ref_id)
            if info is not None:
                value = info.get("name") or None
                if (value is None or value == "") and callable(text_resolver):
                    value = text_resolver(ref_id, info)
            elif callable(text_resolver):
                value = text_resolver(ref_id, None)
            if value is not None and prop_def.get("type") not in (None, "object"):
                value = _coerce_extracted_value(value, str(prop_def["type"]))

        if value is None and prop in required:
            raise ValueError(f'required property "{prop}" could not be extracted (x-ref={ref_id or "n/a"})')
        result[prop] = value

    return result


def wait_for_network_idle_page(
    page: Any,
    *,
    timeout_ms: int = 10000,
    idle_ms: int = 500,
) -> dict[str, Any]:
    """Wait until active main-frame/subresource requests settle for at least *idle_ms*."""
    timeout_s = max(0.2, float(timeout_ms) / 1000.0)
    idle_s = max(0.1, float(idle_ms) / 1000.0)
    inflight: set[int] = set()
    last_activity = [time.monotonic()]
    total_seen = [0]

    def _on_req(req: Any) -> None:
        with_id = id(req)
        inflight.add(with_id)
        total_seen[0] += 1
        last_activity[0] = time.monotonic()

    def _on_done(req: Any) -> None:
        inflight.discard(id(req))
        last_activity[0] = time.monotonic()

    page.on("request", _on_req)
    page.on("requestfinished", _on_done)
    page.on("requestfailed", _on_done)
    started = time.monotonic()
    deadline = started + timeout_s
    settled = False
    try:
        while time.monotonic() < deadline:
            if not inflight and (time.monotonic() - last_activity[0]) >= idle_s:
                settled = True
                break
            time.sleep(0.05)
    finally:
        for evt, fn in (("request", _on_req), ("requestfinished", _on_done), ("requestfailed", _on_done)):
            try:
                page.remove_listener(evt, fn)
            except Exception:
                pass

    return {
        "ok": True,
        "settled": settled,
        "elapsed_ms": round((time.monotonic() - started) * 1000),
        "pending_count": len(inflight),
        "requests_seen": total_seen[0],
    }
