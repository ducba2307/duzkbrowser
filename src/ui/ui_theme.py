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

import ui_icons


DEFAULT_MODE = "dark"
VALID_MODES = ("dark", "light")
_THEME_FILE = Path(__file__).resolve()
_PROJECT_ROOT = _THEME_FILE.parents[2] if _THEME_FILE.parent.name == "ui" else _THEME_FILE.parent
DEFAULT_PREFS_PATH = _PROJECT_ROOT / "data" / "ui-theme.json"

DARK_PALETTE: dict[str, str] = {
    "bg": "#101218",
    "surface": "#171A22",
    "sidebar": "#171A22",
    "muted": "#20242E",
    "border": "#2A2F3B",
    "fg": "#ECEEF3",
    "muted_fg": "#9AA2B3",
    "accent": "#5B5FE8",
    "accent_hover": "#4C50D6",
    "primary": "#5B5FE8",
    "primary_hover": "#4C50D6",
    "danger": "#CF3F39",
    "danger_hover": "#B5332E",
    "success": "#3CCB8C",
    "warning": "#F0B14A",
    "selection": "#252A4A",
    "stripe": "#171A22",
    "danger_fg": "#F2807B",
    "info": "#A3A7FF",
    "disabled_fg": "#5F6778",
}

LIGHT_PALETTE: dict[str, str] = {
    "bg": "#F6F7FA",
    "surface": "#FFFFFF",
    "sidebar": "#FFFFFF",
    "muted": "#EEF0F5",
    "border": "#DDE1EA",
    "fg": "#1B1F2A",
    "muted_fg": "#565F71",
    "accent": "#4F53D9",
    "accent_hover": "#4145C2",
    "primary": "#4F53D9",
    "primary_hover": "#4145C2",
    "danger": "#C2362F",
    "danger_hover": "#A62B25",
    "success": "#12734A",
    "warning": "#8A5208",
    "selection": "#E6E7FC",
    "stripe": "#FFFFFF",
    "danger_fg": "#B8322B",
    "info": "#4347C9",
    "disabled_fg": "#9BA3B3",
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


def _style_title_bar(window: tk.Misc, dark: bool, background: str, foreground: str) -> None:
    """Match the Windows title bar to the theme; older Windows versions ignore it."""
    if os.name != "nt":
        return
    try:
        user32, dwm = ctypes.WinDLL("user32"), ctypes.WinDLL("dwmapi")
        user32.GetParent.restype = ctypes.c_void_p
        user32.GetParent.argtypes = [ctypes.c_void_p]
        user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]
        dwm.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        window.update_idletasks()
        handle = user32.GetParent(window.winfo_id())
        if not handle:
            return

        def colorref(value: str) -> int:
            red, green, blue = (int(value[i : i + 2], 16) for i in (1, 3, 5))
            return red | green << 8 | blue << 16

        # 20 = dark mode, 35 = caption colour, 36 = caption text colour.
        for attribute, value in ((20, int(dark)), (35, colorref(background)), (36, colorref(foreground))):
            number = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(handle, attribute, ctypes.byref(number), 4)
        # Redraw the frame without moving, resizing, raising or focusing the window.
        user32.SetWindowPos(handle, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
    except (AttributeError, OSError, tk.TclError):
        pass


def _fit_dialog_later(window: tk.Toplevel) -> None:
    """Enlarge a dialog once if its fixed size would cut off content (e.g. at 125% scale)."""
    if getattr(window, "_fit_scheduled", False):
        return
    window._fit_scheduled = True

    def fit() -> None:
        try:
            window.update_idletasks()
            width, height = window.winfo_width(), window.winfo_height()
            max_width = window.winfo_screenwidth() - 40
            max_height = window.winfo_screenheight() - 100
            new_width = max(width, min(window.winfo_reqwidth(), max_width))
            new_height = max(height, min(window.winfo_reqheight(), max_height))
            if (new_width, new_height) == (width, height):
                return
            bottom = window.winfo_rooty() + new_height
            limit = window.winfo_screenheight() - 60
            if window.winfo_ismapped() and bottom > limit:
                y = max(0, window.winfo_y() - (bottom - limit))
                window.geometry(f"{new_width}x{new_height}+{window.winfo_x()}+{y}")
            else:
                window.geometry(f"{new_width}x{new_height}")
        except tk.TclError:
            pass

    job = window.after_idle(fit)

    def cancel(event: tk.Event) -> None:
        if event.widget is window:
            try:
                window.after_cancel(job)
            except tk.TclError:
                pass

    window.bind("<Destroy>", cancel, add="+")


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
            lightcolor=p["surface"],
            darkcolor=p["surface"],
            relief="raised",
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
            lightcolor=p["surface"],
            darkcolor=p["surface"],
            relief="raised",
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
            lightcolor=p["muted"],
            darkcolor=p["muted"],
            focuscolor=p["primary"],
            font=("Segoe UI", 10),
            padding=(12, 6),
            relief="raised",
            borderwidth=1,
        )
        style.map(
            "TButton",
            background=[
                ("disabled", p["muted"]),
                ("pressed", p["border"]),
                ("active", p["border"]),
            ],
            foreground=[("disabled", p["disabled_fg"])],
            lightcolor=[("pressed", p["border"]), ("active", p["border"])],
            darkcolor=[("pressed", p["border"]), ("active", p["border"])],
            bordercolor=[("focus", p["primary"])],
        )

        button_variants = (
            ("Accent.TButton", p["accent"], p["accent_hover"]),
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
                padding=(12, 6),
                relief="raised",
                borderwidth=1,
            )
            style.map(
                style_name,
                background=[
                    ("disabled", p["muted"]),
                    ("pressed", hover_bg),
                    ("active", hover_bg),
                ],
                foreground=[
                    ("disabled", p["disabled_fg"]),
                    ("active", "#FFFFFF"),
                    ("pressed", "#FFFFFF"),
                ],
                **{
                    edge: [("disabled", p["muted"]), ("pressed", hover_bg), ("active", hover_bg)]
                    for edge in ("lightcolor", "darkcolor")
                },
                bordercolor=[("disabled", p["border"]), ("focus", p["fg"]), ("active", hover_bg)],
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
            foreground=[("disabled", p["disabled_fg"])],
            lightcolor=[("active", p["muted"])],
            darkcolor=[("active", p["muted"])],
            bordercolor=[("focus", p["primary"]), ("active", p["muted"])],
        )

        # Secondary emphasis: tinted, so a screen keeps a single solid button.
        style.configure(
            "Primary.TButton",
            background=p["selection"],
            foreground=p["info"],
            bordercolor=p["selection"],
            lightcolor=p["selection"],
            darkcolor=p["selection"],
            focuscolor=p["selection"],
            font=("Segoe UI Semibold", 10),
            padding=(12, 6),
            relief="raised",
            borderwidth=1,
        )
        style.map(
            "Primary.TButton",
            background=[("disabled", p["muted"]), ("active", p["primary"])],
            foreground=[("disabled", p["disabled_fg"]), ("active", "#FFFFFF")],
            lightcolor=[("disabled", p["muted"]), ("active", p["primary"])],
            darkcolor=[("disabled", p["muted"]), ("active", p["primary"])],
            bordercolor=[("disabled", p["border"]), ("focus", p["primary"]), ("active", p["primary"])],
        )

        # Filter chips: a pressed-in chip marks the filter in use.
        for chip_style, chip_bg, chip_fg, chip_edge in (
            ("Chip.TButton", p["surface"], p["muted_fg"], p["border"]),
            ("ChipActive.TButton", p["selection"], p["fg"], p["primary"]),
        ):
            hover = p["selection"] if chip_style == "ChipActive.TButton" else p["muted"]
            style.configure(
                chip_style,
                background=chip_bg,
                foreground=chip_fg,
                bordercolor=chip_edge,
                lightcolor=chip_bg,
                darkcolor=chip_bg,
                focuscolor=chip_bg,
                font=("Segoe UI", 10),
                padding=(10, 5),
                width=-1,
                relief="raised",
                borderwidth=1,
            )
            style.map(
                chip_style,
                background=[("active", hover)],
                foreground=[("active", p["fg"])],
                lightcolor=[("active", hover)],
                darkcolor=[("active", hover)],
                bordercolor=[("focus", p["primary"])],
            )

        # Square icon buttons, on the window background and on a card.
        for icon_style, icon_bg in (("Icon.TButton", p["bg"]), ("CardIcon.TButton", p["surface"])):
            style.configure(
                icon_style,
                background=icon_bg,
                foreground=p["muted_fg"],
                bordercolor=icon_bg,
                lightcolor=icon_bg,
                darkcolor=icon_bg,
                focuscolor=icon_bg,
                padding=(7, 7),
                width=-1,
                anchor="center",
                relief="raised",
                borderwidth=1,
            )
            style.map(
                icon_style,
                background=[("disabled", icon_bg), ("active", p["muted"])],
                foreground=[("disabled", p["disabled_fg"]), ("active", p["fg"])],
                lightcolor=[("active", p["muted"])],
                darkcolor=[("active", p["muted"])],
                bordercolor=[("focus", p["primary"]), ("active", p["muted"])],
            )

        style.configure(
            "SidebarSection.TButton",
            background=p["sidebar"],
            foreground=p["muted_fg"],
            bordercolor=p["sidebar"],
            lightcolor=p["sidebar"],
            darkcolor=p["sidebar"],
            focuscolor=p["sidebar"],
            font=("Segoe UI Semibold", 9),
            padding=(8, 5),
            anchor="w",
            relief="flat",
            borderwidth=0,
        )
        style.map(
            "SidebarSection.TButton",
            background=[("active", p["muted"])],
            foreground=[("active", p["fg"])],
        )
        style.configure(
            "CardTitle.TLabel", background=p["surface"], foreground=p["fg"], font=("Segoe UI Semibold", 13)
        )
        style.configure(
            "Placeholder.TLabel", background=p["surface"], foreground=p["muted_fg"], font=("Segoe UI", 10)
        )

        # Inputs
        style.configure(
            "TEntry",
            fieldbackground=p["surface"],
            foreground=p["fg"],
            insertcolor=p["fg"],
            bordercolor=p["border"],
            lightcolor=p["surface"],
            darkcolor=p["surface"],
            selectbackground=p["selection"],
            selectforeground=p["fg"],
            padding=(8, 6),
        )
        style.map(
            "TEntry",
            bordercolor=[("focus", p["primary"])],
            background=[("readonly", p["surface"])],
            lightcolor=[("focus", p["surface"]), ("disabled", p["muted"]), ("readonly", p["muted"])],
            fieldbackground=[("disabled", p["muted"]), ("readonly", p["muted"])],
            foreground=[("disabled", p["muted_fg"])],
        )

        style.configure(
            "TCombobox",
            fieldbackground=p["surface"],
            background=p["surface"],
            foreground=p["fg"],
            arrowcolor=p["muted_fg"],
            bordercolor=p["border"],
            lightcolor=p["surface"],
            darkcolor=p["surface"],
            selectbackground=p["selection"],
            selectforeground=p["fg"],
            padding=(8, 5),
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", p["surface"]), ("disabled", p["muted"])],
            foreground=[("readonly", p["fg"]), ("disabled", p["muted_fg"])],
            background=[("active", p["muted"])],
            arrowcolor=[("disabled", p["disabled_fg"]), ("active", p["fg"])],
            bordercolor=[("focus", p["primary"])],
            lightcolor=[("focus", p["surface"])],
        )

        style.configure(
            "TSpinbox",
            fieldbackground=p["surface"],
            background=p["surface"],
            foreground=p["fg"],
            insertcolor=p["fg"],
            arrowcolor=p["muted_fg"],
            bordercolor=p["border"],
            lightcolor=p["surface"],
            darkcolor=p["surface"],
            selectbackground=p["primary"],
            selectforeground="#FFFFFF",
            padding=(8, 5),
            arrowsize=11,
        )
        style.map(
            "TSpinbox",
            background=[("readonly", p["surface"])],
            bordercolor=[("focus", p["primary"])],
            fieldbackground=[("disabled", p["muted"]), ("readonly", p["surface"])],
            foreground=[("disabled", p["disabled_fg"])],
        )

        # Treeview
        style.configure(
            "Treeview",
            background=p["surface"],
            fieldbackground=p["surface"],
            foreground=p["fg"],
            bordercolor=p["border"],
            lightcolor=p["surface"],
            darkcolor=p["surface"],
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
            bordercolor=p["muted"],
            lightcolor=p["muted"],
            darkcolor=p["muted"],
            relief="flat",
            font=("Segoe UI Semibold", 9),
            padding=(4, 8),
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
            lightcolor=p["bg"],
            darkcolor=p["bg"],
            tabmargins=(0, 0, 0, 0),
        )
        style.configure(
            "TNotebook.Tab",
            background=p["bg"],
            foreground=p["muted_fg"],
            bordercolor=p["bg"],
            lightcolor=p["bg"],
            darkcolor=p["bg"],
            padding=(14, 8),
            font=("Segoe UI Semibold", 10),
        )
        style.map(
            "TNotebook.Tab",
            background=[("selected", p["selection"]), ("active", p["muted"])],
            foreground=[("selected", p["fg"]), ("active", p["fg"])],
            bordercolor=[("selected", p["selection"]), ("active", p["muted"])],
            lightcolor=[("selected", p["selection"]), ("active", p["muted"])],
            darkcolor=[("selected", p["selection"]), ("active", p["muted"])],
            padding=[("selected", (14, 8))],
            expand=[("selected", (0, 0, 0, 0))],
        )

        # Scrollbar
        style.configure(
            "TScrollbar",
            background=p["border"],
            troughcolor=p["surface"],
            bordercolor=p["surface"],
            lightcolor=p["border"],
            darkcolor=p["border"],
            arrowcolor=p["muted_fg"],
            gripcount=0,
            arrowsize=11,
            relief="flat",
        )
        style.layout("Borderless.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        # A slim bar without arrow buttons; the wheel and dragging still work.
        for orient, side in (("Vertical", "ns"), ("Horizontal", "we")):
            style.layout(
                f"{orient}.TScrollbar",
                [
                    (
                        f"{orient}.Scrollbar.trough",
                        {"sticky": side, "children": [(f"{orient}.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]},
                    )
                ],
            )
        style.map(
            "TScrollbar",
            background=[("disabled", p["surface"]), ("pressed", p["muted_fg"]), ("active", p["disabled_fg"])],
            lightcolor=[("disabled", p["surface"])],
            darkcolor=[("disabled", p["surface"])],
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

        self._draw_check_boxes(style)

        # Labelframe & Separator
        style.configure(
            "TLabelframe",
            background=p["bg"],
            bordercolor=p["border"],
            lightcolor=p["bg"],
            darkcolor=p["bg"],
            relief="raised",
            borderwidth=1,
        )
        style.configure(
            "TLabelframe.Label",
            background=p["bg"],
            foreground=p["fg"],
            font=("Segoe UI Semibold", 10),
        )
        style.configure("TSeparator", background=p["border"])

    def _draw_check_boxes(self, style: ttk.Style) -> None:
        """Replace clam's crossed box with a tick; keep clam's box if it cannot be drawn."""
        p = self.palette
        element = f"{self._mode}Check.indicator"
        root = style.master
        empty = ui_icons.check_box(root, 15, p["surface"], p["muted_fg"], None)
        if empty is None:
            return
        if element not in style.element_names():
            ticked = ui_icons.check_box(root, 15, p["primary"], p["primary"], "#FFFFFF")
            off = ui_icons.check_box(root, 15, p["muted"], p["border"], None)
            off_ticked = ui_icons.check_box(root, 15, p["muted"], p["border"], p["disabled_fg"])
            style.element_create(
                element,
                "image",
                empty,
                ("disabled", "selected", off_ticked),
                ("disabled", off),
                ("selected", ticked),
                sticky="w",
            )
        style.layout(
            "TCheckbutton",
            [
                (
                    "Checkbutton.padding",
                    {
                        "sticky": "nswe",
                        "children": [
                            (element, {"side": "left", "sticky": ""}),
                            (
                                "Checkbutton.focus",
                                {"side": "left", "sticky": "w", "children": [("Checkbutton.label", {"sticky": "nswe"})]},
                            ),
                        ],
                    },
                )
            ],
        )

    def configure_treeview(self, tree: ttk.Treeview) -> None:
        """Apply semantic status and zebra-stripe tags on a ttk.Treeview."""
        p = self.palette
        tag_styles: dict[str, dict[str, str]] = {
            "running": {"foreground": p["success"]},
            "proxy_error": {"foreground": p["danger_fg"]},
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
                for column in widget.cget("columns") or ():
                    widget.heading(column, anchor=str(widget.column(column, "anchor")))
                return

            if isinstance(widget, (ttk.Label, ttk.Checkbutton, ttk.Radiobutton)):
                # A plain label on a card would otherwise show a patch of window colour.
                parent_style = str(widget.master.cget("style")) if isinstance(widget.master, ttk.Frame) else ""
                if not str(widget.cget("style")) and parent_style in ("Card.TFrame", "Surface.TFrame"):
                    widget.configure(style=f"Card.{widget.winfo_class()}")
                return

            if isinstance(widget, (tk.Tk, tk.Toplevel)):
                widget.configure(background=p["bg"])
                _style_title_bar(widget, self._mode == "dark", p["sidebar"], p["fg"])
                if isinstance(widget, tk.Toplevel):
                    _fit_dialog_later(widget)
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
                    relief="flat",
                    borderwidth=0,
                    highlightthickness=1,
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
                    relief="flat",
                    borderwidth=0,
                    highlightthickness=1,
                )
            elif isinstance(widget, tk.Canvas):
                widget.configure(
                    background=p[getattr(widget, "theme_role", "bg")],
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
                    relief="raised",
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
