"""Enterprise Dark/Light theme engine and HiDPI helper for DuzkBrowser."""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import tempfile
import tkinter as tk
from tkinter import ttk
from typing import Any


DEFAULT_MODE = "dark"
VALID_MODES = ("dark", "light")
_THEME_FILE = Path(__file__).resolve()
_PROJECT_ROOT = _THEME_FILE.parents[2] if _THEME_FILE.parent.name == "ui" else _THEME_FILE.parent
DEFAULT_PREFS_PATH = _PROJECT_ROOT / "data" / "ui-theme.json"

DARK_PALETTE: dict[str, str] = {
    "bg": "#020617",
    "surface": "#0E1223",
    "sidebar": "#0B1120",
    "muted": "#1A1E2F",
    "border": "#334155",
    "fg": "#F8FAFC",
    "muted_fg": "#94A3B8",
    "accent": "#16A34A",
    "accent_hover": "#15803D",
    "primary": "#2563EB",
    "primary_hover": "#1D4ED8",
    "danger": "#DC2626",
    "danger_hover": "#B91C1C",
    "success": "#10B981",
    "warning": "#F59E0B",
    "selection": "#1E3A5F",
    "stripe": "#111827",
}

LIGHT_PALETTE: dict[str, str] = {
    "bg": "#F5F8FC",
    "surface": "#FFFFFF",
    "sidebar": "#FFFFFF",
    "muted": "#E9EFF7",
    "border": "#D3DDE9",
    "fg": "#0F172A",
    "muted_fg": "#526077",
    "accent": "#15803D",
    "accent_hover": "#166534",
    "primary": "#2563EB",
    "primary_hover": "#1D4ED8",
    "danger": "#DC2626",
    "danger_hover": "#B91C1C",
    "success": "#047857",
    "warning": "#B45309",
    "selection": "#DCE9FF",
    "stripe": "#F8FAFD",
}

PALETTES: dict[str, dict[str, str]] = {
    "dark": DARK_PALETTE,
    "light": LIGHT_PALETTE,
}


def enable_dpi_awareness() -> bool:
    """Enable per-monitor/system DPI awareness on Windows without raising."""
    if os.name != "nt":
        return False
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return False

    try:
        shcore = getattr(windll, "shcore", None)
        if shcore is not None and hasattr(shcore, "SetProcessDpiAwareness"):
            shcore.SetProcessDpiAwareness(1)
            return True
    except Exception:
        pass

    try:
        user32 = getattr(windll, "user32", None)
        if user32 is not None and hasattr(user32, "SetProcessDPIAware"):
            user32.SetProcessDPIAware()
            return True
    except Exception:
        pass

    return False


def _normalize_mode(mode: str) -> str:
    if not isinstance(mode, str):
        raise ValueError(f"Unsupported theme mode: {mode!r}")
    normalized = mode.strip().lower()
    if normalized not in VALID_MODES:
        raise ValueError(f"Unsupported theme mode: {mode!r}")
    return normalized


class ThemeManager:
    """Manage Dark/Light design tokens, ttk styles, raw tk theming, and persistence."""

    def __init__(
        self,
        mode: str = DEFAULT_MODE,
        prefs_path: str | Path | None = None,
    ) -> None:
        self._mode = _normalize_mode(mode)
        self.prefs_path = Path(prefs_path) if prefs_path is not None else DEFAULT_PREFS_PATH

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def palette(self) -> dict[str, str]:
        return dict(PALETTES[self._mode])

    def set_mode(self, mode: str) -> str:
        self._mode = _normalize_mode(mode)
        return self._mode

    def toggle(self, root: tk.Misc | None = None) -> str:
        next_mode = "light" if self._mode == "dark" else "dark"
        self.set_mode(next_mode)
        if root is not None:
            self.apply(root)
        return self._mode

    def apply(self, root: tk.Misc) -> ttk.Style:
        """Apply the active theme palette to root, ttk styles, and descendant tk widgets."""
        p = self.palette
        style = ttk.Style(root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        try:
            root.configure(background=p["bg"])
        except tk.TclError:
            pass

        # Ensure combobox dropdown listboxes and tk menus inherit current palette.
        try:
            root.option_add("*TCombobox*Listbox.background", p["surface"])
            root.option_add("*TCombobox*Listbox.foreground", p["fg"])
            root.option_add("*TCombobox*Listbox.selectBackground", p["selection"])
            root.option_add("*TCombobox*Listbox.selectForeground", p["fg"])
        except tk.TclError:
            pass

        self._configure_ttk_styles(style, p)
        self.theme_widget_tree(root)
        return style

    def _configure_ttk_styles(self, style: ttk.Style, p: dict[str, str]) -> None:
        style.configure(
            ".",
            font=("Segoe UI", 10),
            background=p["bg"],
            foreground=p["fg"],
            bordercolor=p["border"],
            focuscolor=p["primary"],
            troughcolor=p["muted"],
            selectbackground=p["selection"],
            selectforeground=p["fg"],
        )

        # Frames
        style.configure("TFrame", background=p["bg"])
        style.configure("Surface.TFrame", background=p["surface"], relief="flat", borderwidth=0)
        style.configure(
            "Card.TFrame",
            background=p["surface"],
            bordercolor=p["border"],
            lightcolor=p["border"],
            darkcolor=p["border"],
            relief="solid",
            borderwidth=1,
        )
        style.configure("Sidebar.TFrame", background=p["sidebar"])
        style.configure(
            "Header.TFrame",
            background=p["surface"],
            bordercolor=p["border"],
        )
        style.configure(
            "Kpi.TFrame",
            background=p["surface"],
            bordercolor=p["border"],
            lightcolor=p["border"],
            darkcolor=p["border"],
            relief="solid",
            borderwidth=1,
        )

        # Labels
        style.configure("TLabel", background=p["bg"], foreground=p["fg"], font=("Segoe UI", 10))
        style.configure(
            "Title.TLabel",
            background=p["bg"],
            foreground=p["fg"],
            font=("Segoe UI Semibold", 20),
        )
        style.configure(
            "Subtitle.TLabel",
            background=p["bg"],
            foreground=p["muted_fg"],
            font=("Segoe UI", 10),
        )
        style.configure(
            "Section.TLabel",
            background=p["bg"],
            foreground=p["fg"],
            font=("Segoe UI Semibold", 13),
        )
        style.configure(
            "Card.TLabel",
            background=p["surface"],
            foreground=p["fg"],
            font=("Segoe UI", 10),
        )
        style.configure(
            "Sidebar.TLabel",
            background=p["sidebar"],
            foreground=p["muted_fg"],
            font=("Segoe UI Semibold", 9),
        )
        style.configure(
            "Muted.TLabel",
            background=p["bg"],
            foreground=p["muted_fg"],
            font=("Segoe UI", 9),
        )
        style.configure(
            "CardMuted.TLabel",
            background=p["surface"],
            foreground=p["muted_fg"],
            font=("Segoe UI", 8),
        )
        style.configure(
            "Pill.TLabel",
            background=p["muted"],
            foreground=p["fg"],
            font=("Segoe UI Semibold", 9),
            padding=(8, 3),
        )
        style.configure(
            "KpiValue.TLabel",
            background=p["surface"],
            foreground=p["fg"],
            font=("Segoe UI Semibold", 20),
        )
        style.configure(
            "KpiLabel.TLabel",
            background=p["surface"],
            foreground=p["muted_fg"],
            font=("Segoe UI", 9),
        )

        # Buttons
        style.configure(
            "TButton",
            background=p["muted"],
            foreground=p["fg"],
            bordercolor=p["border"],
            lightcolor=p["border"],
            darkcolor=p["border"],
            focuscolor=p["primary"],
            font=("Segoe UI Semibold", 10),
            padding=(12, 7),
            relief="flat",
            borderwidth=1,
        )
        style.map(
            "TButton",
            background=[
                ("disabled", p["muted"]),
                ("pressed", p["border"]),
                ("active", p["border"]),
            ],
            foreground=[("disabled", p["muted_fg"])],
        )

        button_variants = (
            ("Accent.TButton", p["accent"], p["accent_hover"]),
            ("Primary.TButton", p["primary"], p["primary_hover"]),
            ("Danger.TButton", p["danger"], p["danger_hover"]),
        )
        for style_name, normal_bg, hover_bg in button_variants:
            style.configure(
                style_name,
                background=normal_bg,
                foreground="#FFFFFF",
                bordercolor=normal_bg,
                lightcolor=normal_bg,
                darkcolor=normal_bg,
                focuscolor=hover_bg,
                font=("Segoe UI Semibold", 10),
                padding=(12, 7),
                relief="flat",
                borderwidth=0,
            )
            style.map(
                style_name,
                background=[
                    ("disabled", p["muted"]),
                    ("pressed", hover_bg),
                    ("active", hover_bg),
                ],
                foreground=[
                    ("disabled", p["muted_fg"]),
                    ("active", "#FFFFFF"),
                    ("pressed", "#FFFFFF"),
                ],
            )

        style.configure(
            "Sidebar.TButton",
            background=p["sidebar"],
            foreground=p["muted_fg"],
            bordercolor=p["sidebar"],
            lightcolor=p["sidebar"],
            darkcolor=p["sidebar"],
            focuscolor=p["sidebar"],
            font=("Segoe UI", 10),
            padding=(12, 9),
            anchor="w",
            relief="flat",
            borderwidth=0,
        )
        style.map(
            "Sidebar.TButton",
            background=[
                ("disabled", p["sidebar"]),
                ("pressed", p["muted"]),
                ("active", p["muted"]),
            ],
            foreground=[
                ("disabled", p["muted_fg"]),
                ("active", p["fg"]),
                ("pressed", p["fg"]),
            ],
        )

        style.configure(
            "SidebarActive.TButton",
            background=p["selection"],
            foreground=p["fg"],
            bordercolor=p["primary"],
            lightcolor=p["selection"],
            darkcolor=p["selection"],
            focuscolor=p["selection"],
            font=("Segoe UI Semibold", 10),
            padding=(12, 9),
            anchor="w",
            relief="flat",
            borderwidth=0,
        )
        style.map(
            "SidebarActive.TButton",
            background=[
                ("disabled", p["selection"]),
                ("pressed", p["selection"]),
                ("active", p["selection"]),
            ],
            foreground=[("active", p["fg"]), ("pressed", p["fg"])],
        )

        style.configure(
            "Ghost.TButton",
            background=p["bg"],
            foreground=p["fg"],
            bordercolor=p["bg"],
            lightcolor=p["bg"],
            darkcolor=p["bg"],
            focuscolor=p["muted"],
            font=("Segoe UI", 10),
            padding=(10, 6),
            relief="flat",
            borderwidth=0,
        )
        style.map(
            "Ghost.TButton",
            background=[
                ("disabled", p["bg"]),
                ("pressed", p["muted"]),
                ("active", p["muted"]),
            ],
            foreground=[("disabled", p["muted_fg"])],
        )

        # Inputs
        style.configure(
            "TEntry",
            fieldbackground=p["surface"],
            foreground=p["fg"],
            insertcolor=p["fg"],
            bordercolor=p["border"],
            lightcolor=p["border"],
            darkcolor=p["border"],
            selectbackground=p["selection"],
            selectforeground=p["fg"],
            padding=(8, 6),
        )
        style.map(
            "TEntry",
            bordercolor=[("focus", p["primary"]), ("disabled", p["muted"])],
            fieldbackground=[("disabled", p["muted"])],
            foreground=[("disabled", p["muted_fg"])],
        )

        style.configure(
            "TCombobox",
            fieldbackground=p["surface"],
            background=p["muted"],
            foreground=p["fg"],
            arrowcolor=p["fg"],
            bordercolor=p["border"],
            lightcolor=p["border"],
            darkcolor=p["border"],
            selectbackground=p["selection"],
            selectforeground=p["fg"],
            padding=(8, 5),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", p["surface"]), ("disabled", p["muted"])],
            foreground=[("readonly", p["fg"]), ("disabled", p["muted_fg"])],
            background=[("active", p["border"])],
            bordercolor=[("focus", p["primary"])],
        )

        # Treeview
        style.configure(
            "Treeview",
            background=p["surface"],
            fieldbackground=p["surface"],
            foreground=p["fg"],
            bordercolor=p["border"],
            lightcolor=p["border"],
            darkcolor=p["border"],
            rowheight=38,
            borderwidth=0,
            font=("Segoe UI", 10),
        )
        style.map(
            "Treeview",
            background=[("selected", p["selection"])],
            foreground=[("selected", p["fg"])],
        )

        style.configure(
            "Treeview.Heading",
            background=p["muted"],
            foreground=p["muted_fg"],
            bordercolor=p["border"],
            lightcolor=p["muted"],
            darkcolor=p["border"],
            relief="flat",
            font=("Segoe UI Semibold", 9),
            padding=(8, 9),
        )
        style.map(
            "Treeview.Heading",
            background=[("active", p["border"])],
            foreground=[("active", p["fg"])],
        )

        # Notebook
        style.configure(
            "TNotebook",
            background=p["bg"],
            bordercolor=p["border"],
            lightcolor=p["border"],
            darkcolor=p["border"],
            tabmargins=(0, 0, 0, 0),
        )
        style.configure(
            "TNotebook.Tab",
            background=p["muted"],
            foreground=p["muted_fg"],
            bordercolor=p["border"],
            lightcolor=p["muted"],
            darkcolor=p["border"],
            padding=(14, 8),
            font=("Segoe UI Semibold", 9),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", p["surface"]), ("active", p["surface"])],
            foreground=[("selected", p["fg"]), ("active", p["fg"])],
            expand=[("selected", (1, 1, 1, 0))],
        )

        # Scrollbar
        style.configure(
            "TScrollbar",
            background=p["muted"],
            troughcolor=p["bg"],
            bordercolor=p["bg"],
            lightcolor=p["muted"],
            darkcolor=p["muted"],
            arrowcolor=p["muted_fg"],
            relief="flat",
        )
        style.map(
            "TScrollbar",
            background=[("active", p["border"]), ("pressed", p["muted_fg"])],
        )

        # Checkbutton & Radiobutton
        for choice_style in ("TCheckbutton", "TRadiobutton"):
            style.configure(
                choice_style,
                background=p["bg"],
                foreground=p["fg"],
                indicatorcolor=p["surface"],
                indicatorrelief="solid",
                font=("Segoe UI", 10),
            )
            style.map(
                choice_style,
                background=[("active", p["bg"])],
                indicatorcolor=[("selected", p["primary"]), ("disabled", p["muted"])],
                foreground=[("disabled", p["muted_fg"])],
            )

            # Same controls placed on a card instead of the window background.
            style.configure(f"Card.{choice_style}", background=p["surface"])
            style.map(f"Card.{choice_style}", background=[("active", p["surface"])])

        # Labelframe & Separator
        style.configure(
            "TLabelframe",
            background=p["surface"],
            bordercolor=p["border"],
            lightcolor=p["border"],
            darkcolor=p["border"],
            relief="solid",
            borderwidth=1,
        )
        style.configure(
            "TLabelframe.Label",
            background=p["surface"],
            foreground=p["fg"],
            font=("Segoe UI Semibold", 10),
        )
        style.configure("TSeparator", background=p["border"])

    def configure_treeview(self, tree: ttk.Treeview) -> None:
        """Apply semantic status and zebra-stripe tags on a ttk.Treeview."""
        p = self.palette
        tag_styles: dict[str, dict[str, str]] = {
            "running": {"foreground": p["success"]},
            "proxy_error": {"foreground": p["danger"]},
            "attention": {"foreground": p["warning"]},
            "ready": {"foreground": p["fg"]},
            "even": {"background": p["surface"]},
            "odd": {"background": p["stripe"]},
        }
        for tag, options in tag_styles.items():
            try:
                tree.tag_configure(tag, **options)
            except tk.TclError:
                pass

    def theme_widget_tree(self, widget: tk.Misc, _visited: set[int] | None = None) -> None:
        """Recursively theme raw tk widgets and Treeviews in the widget hierarchy."""
        if widget is None:
            return
        if _visited is None:
            _visited = set()
        widget_id = id(widget)
        if widget_id in _visited:
            return
        _visited.add(widget_id)

        p = self.palette
        self._apply_raw_widget_theme(widget, p, _visited)

        try:
            children = widget.winfo_children()
        except tk.TclError:
            return
        for child in children:
            self.theme_widget_tree(child, _visited)

    def _apply_raw_widget_theme(
        self,
        widget: tk.Misc,
        p: dict[str, str],
        visited: set[int],
    ) -> None:
        try:
            if isinstance(widget, ttk.Treeview):
                self.configure_treeview(widget)
                return

            if isinstance(widget, (tk.Tk, tk.Toplevel)):
                widget.configure(background=p["bg"])
                self._theme_attached_menu(widget, visited)
            elif isinstance(widget, tk.Text):
                widget.configure(
                    background=p["surface"],
                    foreground=p["fg"],
                    insertbackground=p["fg"],
                    selectbackground=p["selection"],
                    selectforeground=p["fg"],
                    highlightbackground=p["border"],
                    highlightcolor=p["primary"],
                    relief="solid",
                    borderwidth=1,
                )
            elif isinstance(widget, tk.Listbox):
                widget.configure(
                    background=p["surface"],
                    foreground=p["fg"],
                    selectbackground=p["selection"],
                    selectforeground=p["fg"],
                    highlightbackground=p["border"],
                    highlightcolor=p["primary"],
                    activestyle="none",
                    relief="solid",
                    borderwidth=1,
                )
            elif isinstance(widget, tk.Canvas):
                widget.configure(
                    background=p["bg"],
                    highlightbackground=p["border"],
                    highlightcolor=p["bg"],
                )
            elif isinstance(widget, tk.Menu):
                widget.configure(
                    background=p["surface"],
                    foreground=p["fg"],
                    activebackground=p["selection"],
                    activeforeground=p["fg"],
                    selectcolor=p["accent"],
                    disabledforeground=p["muted_fg"],
                    relief="flat",
                    borderwidth=1,
                )
                self._theme_submenu_entries(widget, visited)
            elif isinstance(widget, tk.Label):
                widget.configure(background=p["bg"], foreground=p["fg"])
            elif isinstance(widget, (tk.Frame, tk.LabelFrame)):
                widget.configure(background=p["bg"], highlightbackground=p["border"])
        except tk.TclError:
            pass

    def _theme_attached_menu(self, window: tk.Misc, visited: set[int]) -> None:
        try:
            menu_name = str(window.cget("menu"))
        except tk.TclError:
            return
        if not menu_name:
            return
        try:
            menu_widget = window.nametowidget(menu_name)
        except (KeyError, tk.TclError):
            return
        self.theme_widget_tree(menu_widget, visited)

    def _theme_submenu_entries(self, menu: tk.Menu, visited: set[int]) -> None:
        try:
            last = menu.index("end")
        except tk.TclError:
            return
        if last is None:
            return
        for idx in range(int(last) + 1):
            try:
                if menu.type(idx) == "cascade":
                    sub_name = menu.entrycget(idx, "menu")
                    if sub_name:
                        submenu = menu.nametowidget(sub_name)
                        self.theme_widget_tree(submenu, visited)
            except (KeyError, tk.TclError):
                continue

    def save_preference(self) -> Path:
        """Atomically persist the current theme mode to prefs_path."""
        target = self.prefs_path or DEFAULT_PREFS_PATH
        target.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {"mode": self._mode}

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(target.parent),
                prefix=".tmp_theme_",
                suffix=".json",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                json.dump(payload, handle, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target)
        except Exception:
            if tmp_path is not None and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise
        return target

    def load_preference(self) -> str:
        """Load the persisted theme mode from prefs_path, falling back safely."""
        target = self.prefs_path or DEFAULT_PREFS_PATH
        if not target.exists():
            return self._mode
        try:
            raw = target.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, json.JSONDecodeError, ValueError):
            return self._mode

        if isinstance(data, dict):
            mode = data.get("mode")
            if isinstance(mode, str):
                try:
                    self._mode = _normalize_mode(mode)
                except ValueError:
                    pass
        return self._mode
