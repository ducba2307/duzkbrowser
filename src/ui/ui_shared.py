"""Helpers shared by the main window and its dialogs: theme lookup, names, dates, sorting."""

from __future__ import annotations

import re
import tkinter as tk
from datetime import datetime

import manager_core as core
import ui_theme


_safe_unprotect_secret = core.reveal_secret


_PROFILE_NUM_RE = re.compile(r"^\s*profile\s+(\d+)\b", re.IGNORECASE)


def _natural_sort_key(text: str) -> tuple:
    parts: list[tuple[int, int | str]] = []
    for chunk in re.split(r"(\d+)", (text or "").strip()):
        if not chunk:
            continue
        if chunk.isdigit():
            parts.append((0, int(chunk)))
        else:
            parts.append((1, chunk.casefold()))
    return tuple(parts)


def _default_profile_sort_key(profile: dict) -> tuple:
    name = str(profile.get("name") or "")
    m = _PROFILE_NUM_RE.match(name)
    if m:
        return (not bool(profile.get("pinned", False)), 0, int(m.group(1)), name.casefold())
    return (not bool(profile.get("pinned", False)), 1, _natural_sort_key(name))


APP_NAME = "DuzkBrowser Manager"


_ACTIVE_THEME_MANAGER: ui_theme.ThemeManager | None = None


def _create_theme_manager() -> ui_theme.ThemeManager:
    global _ACTIVE_THEME_MANAGER
    tm = ui_theme.ThemeManager(
        mode=ui_theme.DEFAULT_MODE,
        prefs_path=core.DATA_ROOT / "ui-prefs.json",
    )
    tm.load_preference()
    _ACTIVE_THEME_MANAGER = tm
    return tm


def set_active_theme_manager(tm: ui_theme.ThemeManager) -> None:
    """Make *tm* the fallback for dialogs that have no themed parent."""
    global _ACTIVE_THEME_MANAGER
    _ACTIVE_THEME_MANAGER = tm


def _get_theme_manager(widget: tk.Misc | None = None) -> ui_theme.ThemeManager:
    global _ACTIVE_THEME_MANAGER
    cur = widget
    while cur is not None:
        tm = getattr(cur, "theme_manager", None)
        if isinstance(tm, ui_theme.ThemeManager):
            return tm
        cur = getattr(cur, "master", None)
    if _ACTIVE_THEME_MANAGER is None:
        return _create_theme_manager()
    return _ACTIVE_THEME_MANAGER


def _theme_palette(widget: tk.Misc | None = None) -> dict[str, str]:
    return _get_theme_manager(widget).palette


def _status_fg(kind: str, widget: tk.Misc | None = None) -> str:
    tm = _get_theme_manager(widget)
    p = tm.palette
    if kind in ("ready", "ok", "protected", "success"):
        return p["success"]
    if kind in ("warning", "attention", "stale"):
        return p["warning"]
    if kind in ("critical", "blocked", "missing", "danger", "error"):
        return p["danger_fg"]
    if kind in ("info", "primary"):
        return p["info"]
    return p["muted_fg"]


def _theme_dialog(dialog: tk.Toplevel) -> None:
    tm = _get_theme_manager(dialog)
    dialog.theme_manager = tm
    tm.theme_widget_tree(dialog)


def personal_user() -> dict:
    return {
        "id": "personal-local",
        "username": "personal",
        "display_name": "Người dùng cá nhân",
        "role": "admin",
        "active": 1,
        "totp_enabled": 0,
    }


def friendly_time(value: str) -> str:
    if not value:
        return "Chưa mở"
    try:
        then = datetime.fromisoformat(value)
    except ValueError:
        return value
    seconds = max(0, int((datetime.now() - then).total_seconds()))
    if seconds < 60:
        return "Vừa xong"
    if seconds < 3600:
        return f"{seconds // 60} phút trước"
    if seconds < 86400:
        return f"{seconds // 3600} giờ trước"
    if seconds < 604800:
        return f"{seconds // 86400} ngày trước"
    return then.strftime("%d/%m/%Y")
