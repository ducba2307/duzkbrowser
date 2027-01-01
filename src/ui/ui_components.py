"""Reusable Enterprise Tkinter/ttk UI components for DuzkBrowser."""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import ttk
from typing import Callable

import ui_icons


DEFAULT_KPI_CARDS: tuple[tuple[str, str], ...] = (
    ("total", "Tất cả"),
    ("running", "Đang mở"),
    ("proxy_error", "Proxy lỗi"),
    ("attention", "Cần chú ý"),
)


def _format_tags(tags_value) -> list[str]:
    """Normalize profile tags from list/tuple/string into clean non-empty strings."""
    if not tags_value:
        return []
    if isinstance(tags_value, str):
        return [item.strip() for item in tags_value.replace(";", ",").split(",") if item.strip()]
    if isinstance(tags_value, (list, tuple, set)):
        return [str(item).strip() for item in tags_value if str(item).strip()]
    return [str(tags_value).strip()] if str(tags_value).strip() else []


def _format_extensions(extensions_value) -> tuple[int, list[str]]:
    """Return extension count and readable names from a profile extensions list."""
    if not extensions_value:
        return 0, []
    names: list[str] = []
    for entry in extensions_value:
        if isinstance(entry, dict):
            name = str(entry.get("name") or entry.get("slug") or entry.get("id") or entry.get("path") or "").strip()
        else:
            raw = str(entry or "").strip()
            name = os.path.basename(os.path.normpath(raw)) if raw else ""
        if name:
            names.append(name)
    return len(extensions_value), names


def _format_gpu_override(profile: dict) -> str:
    vendor = str(profile.get("fp_gpu_vendor") or "").strip()
    renderer = str(profile.get("fp_gpu_renderer") or "").strip()
    if vendor and renderer:
        return f"{vendor} / {renderer}"
    if vendor:
        return vendor
    if renderer:
        return renderer
    return "Mặc định"


def _format_hardware_override(profile: dict) -> str:
    cores = str(profile.get("fp_hardware_concurrency") or "").strip()
    memory = str(profile.get("fp_device_memory") or "").strip()
    parts: list[str] = []
    if cores:
        parts.append(f"{cores} cores")
    if memory:
        parts.append(f"{memory} GB RAM")
    quota_raw = str(profile.get("fp_storage_quota") or "").strip()
    if quota_raw.isdigit() and int(quota_raw) >= 1024:
        parts.append(f"{int(quota_raw) // 1024} GB Quota")
    return " / ".join(parts) if parts else "Mặc định"


def _format_screen_override(profile: dict) -> str:
    width = str(profile.get("fp_screen_width") or "").strip()
    height = str(profile.get("fp_screen_height") or "").strip()
    base = ""
    if width and height:
        base = f"{width}x{height}"
    elif width:
        base = f"Rộng {width}"
    elif height:
        base = f"Cao {height}"
    if not base:
        return "Mặc định"
    extras: list[str] = []
    dpr = str(profile.get("fp_dpr") or "").strip()
    if dpr:
        extras.append(f"@{dpr}x")
    scheme = str(profile.get("fp_color_scheme") or "").strip().lower()
    if scheme in ("light", "dark"):
        extras.append(scheme.capitalize())
    taskbar = str(profile.get("fp_taskbar_height") or "").strip()
    if taskbar:
        extras.append(f"TB {taskbar}px")
    return f"{base} ({', '.join(extras)})" if extras else base


def _style_icon(widget: tk.Misc, name: str, style_name: str, size: int = 16) -> tuple | str:
    """Return a ttk image spec for *name* in the style's own text colours, or ''."""
    style = ttk.Style(widget)
    normal = ui_icons.icon(widget, name, size, str(style.lookup(style_name, "foreground")))
    if normal is None:
        return ""
    spec: list = [normal]
    for state in ("disabled", "active"):
        color = str(style.lookup(style_name, "foreground", (state,)))
        image = ui_icons.icon(widget, name, size, color)
        if image is not None:
            spec += [state, image]
    return tuple(spec)


def set_button_icon(button: ttk.Button, name: str, size: int = 16, icon_only: bool = False) -> None:
    """Put a line icon on a button; the text stays as the label and as the fallback."""
    spec = _style_icon(button, name, str(button.cget("style") or "TButton"), size)
    compound = ("image" if icon_only else "left") if spec else "none"
    button.configure(image=spec, compound=compound)


class Tooltip:
    """Small hint shown after a short hover, mainly for icon-only buttons."""

    def __init__(self, widget: tk.Misc, text: str) -> None:
        self.widget = widget
        self.text = text
        self._job: str | None = None
        self._tip: tk.Toplevel | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        for event in ("<Leave>", "<ButtonPress>", "<Destroy>"):
            widget.bind(event, self._hide, add="+")

    def _schedule(self, _event=None) -> None:
        self._hide()
        self._job = self.widget.after(500, self._show)

    def _show(self) -> None:
        self._job = None
        try:
            tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            x = self.widget.winfo_rootx()
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
            ttk.Label(tip, text=self.text, style="Pill.TLabel").pack()
            tip.wm_geometry(f"+{x}+{y}")
            self._tip = tip
        except tk.TclError:
            pass

    def _hide(self, _event=None) -> None:
        try:
            if self._job is not None:
                self.widget.after_cancel(self._job)
            if self._tip is not None:
                self._tip.destroy()
        except tk.TclError:
            pass
        self._job = self._tip = None


class ScrollArea(ttk.Frame):
    """Vertical scrolling container; the bar appears only when content overflows."""

    def __init__(self, parent, style: str, theme_role: str, padding=0) -> None:
        super().__init__(parent, style=style)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, width=1, height=1)
        self.canvas.theme_role = theme_role
        self.canvas.configure(background=str(ttk.Style(self).lookup(style, "background")) or None)
        self._bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = ttk.Frame(self.canvas, style=style, padding=padding)
        self._window = self.canvas.create_window(0, 0, anchor="nw", window=self.inner)
        self.inner.bind("<Configure>", lambda _e: self._sync())
        self.canvas.bind("<Configure>", lambda e: (self.canvas.itemconfigure(self._window, width=e.width), self._sync()))
        # A shared bind tag lets the wheel work over every child without a global binding.
        self._wheel_tag = f"Wheel{self}"
        self.bind_class(self._wheel_tag, "<MouseWheel>", self._on_wheel)

    def _tag_children(self, widget: tk.Misc) -> None:
        tags = widget.bindtags()
        if self._wheel_tag not in tags:
            widget.bindtags((*tags, self._wheel_tag))
        for child in widget.winfo_children():
            self._tag_children(child)

    def _sync(self) -> None:
        self._tag_children(self.canvas)
        self.canvas.configure(scrollregion=(0, 0, self.inner.winfo_reqwidth(), self.inner.winfo_reqheight()))

    def _overflows(self) -> bool:
        return self.inner.winfo_reqheight() > self.canvas.winfo_height() > 1

    def _on_scroll(self, first: str, last: str) -> None:
        self._bar.set(first, last)
        if self._overflows():
            if not self._bar.winfo_manager():
                self._bar.pack(side="right", fill="y", before=self.canvas)
        elif self._bar.winfo_manager():
            self._bar.pack_forget()

    def _on_wheel(self, event: tk.Event) -> None:
        if self._overflows():
            self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def refresh_background(self, style: str) -> None:
        self.canvas.configure(background=str(ttk.Style(self).lookup(style, "background")))


class SidebarNav(ttk.Frame):
    """Collapsible left navigation rail with foldable sections and badges."""

    EXPANDED_WIDTH = 220
    COLLAPSED_WIDTH = 56

    def __init__(
        self,
        parent,
        items: list[dict] | None = None,
        on_select: Callable[[str], None] | None = None,
        active_key: str | None = None,
        collapsed: bool = False,
        title: str = "DuzkBrowser",
        expanded_width: int = EXPANDED_WIDTH,
        collapsed_width: int = COLLAPSED_WIDTH,
        on_toggle_collapse: Callable[[bool], None] | None = None,
        folded_sections: tuple[str, ...] = (),
        **kwargs,
    ):
        kwargs.setdefault("style", "Sidebar.TFrame")
        self._foldable = {str(name) for name in folded_sections}
        self._folded = set(self._foldable)
        self._expanded_width = int(expanded_width)
        self._collapsed_width = int(collapsed_width)
        self._collapsed = bool(collapsed)
        kwargs.setdefault("width", self._collapsed_width if self._collapsed else self._expanded_width)
        super().__init__(parent, **kwargs)
        self.pack_propagate(False)
        self.grid_propagate(False)

        self._on_select = on_select
        self._on_toggle_collapse = on_toggle_collapse
        self._title_text = title
        self._active_key = active_key
        self._items: list[dict] = []
        self._item_by_key: dict[str, dict] = {}
        self._buttons: dict[str, ttk.Button] = {}
        self._layout_entries: list[tuple[str, object]] = []
        self._palette: dict | None = None

        self._header = ttk.Frame(self, style="Sidebar.TFrame", padding=(10, 12, 10, 8))
        self._header.pack(fill="x")

        self.title_label = ttk.Label(
            self._header,
            text=self._title_text,
            style="CardTitle.TLabel",
        )
        self.toggle_button = ttk.Button(
            self._header,
            text="▶" if self._collapsed else "◀",
            style="CardIcon.TButton",
            command=self.toggle_collapsed,
        )
        Tooltip(self.toggle_button, "Thu gọn / mở rộng menu")

        self._scroll = ScrollArea(self, "Sidebar.TFrame", "sidebar", padding=(8, 0, 8, 8))
        self._scroll.pack(fill="both", expand=True)
        self._nav_container = self._scroll.inner

        self.set_items(items or [])
        self._apply_layout_state()

    def set_items(self, items: list[dict]) -> None:
        """Rebuild navigation sections and item buttons from item specs."""
        for child in self._nav_container.winfo_children():
            child.destroy()

        self._items = [dict(item) for item in items]
        self._item_by_key = {}
        self._buttons = {}
        self._layout_entries = []

        last_section: str | None = None
        for item in self._items:
            key = str(item.get("key") or "")
            if not key:
                continue
            self._item_by_key[key] = item

            section = item.get("section")
            section_text = str(section).strip() if section else ""
            if section_text and section_text != last_section:
                if section_text in self._foldable:
                    sec_lbl = ttk.Button(
                        self._nav_container,
                        style="SidebarSection.TButton",
                        command=lambda s=section_text: self.toggle_section(s),
                    )
                else:
                    sec_lbl = ttk.Label(self._nav_container, text=section_text, style="Sidebar.TLabel")
                sec_lbl.section_name = section_text
                self._layout_entries.append(("section", sec_lbl))
                last_section = section_text

            btn = ttk.Button(
                self._nav_container,
                text="",
                style="SidebarActive.TButton" if key == self._active_key else "Sidebar.TButton",
                command=lambda k=key: self._handle_select(k),
            )
            self._buttons[key] = btn
            self._layout_entries.append(("item", (key, btn)))

        self._apply_layout_state()

    def toggle_section(self, section: str) -> None:
        """Fold or unfold a foldable section."""
        self._folded ^= {section}
        self._apply_layout_state()

    def _section_of(self, key: str) -> str:
        return str(self._item_by_key.get(key, {}).get("section") or "").strip()

    def _format_button_text(self, item: dict) -> str:
        if str(item.get("icon") or "") in ui_icons.GLYPHS:
            item = {**item, "icon": ""}
        icon = str(item.get("icon") or "").strip()
        label = str(item.get("label") or item.get("key") or "").strip()
        badge = item.get("badge")
        badge_text = str(badge).strip() if badge is not None else ""

        if self._collapsed:
            if icon:
                return icon
            return label[:2].upper() if label else "•"

        base = f"{icon}  {label}" if icon else label
        if badge_text:
            return f"{base}  ({badge_text})"
        return base

    def _apply_layout_state(self) -> None:
        target_width = self._collapsed_width if self._collapsed else self._expanded_width
        self.configure(width=target_width)

        self.title_label.pack_forget()
        self.toggle_button.pack_forget()
        if self._collapsed:
            self.toggle_button.configure(text="▶")
            set_button_icon(self.toggle_button, "chevron_right", 12, icon_only=True)
            self.toggle_button.pack(anchor="center")
        else:
            self.title_label.pack(side="left", anchor="w")
            self.toggle_button.configure(text="◀")
            set_button_icon(self.toggle_button, "chevron_left", 12, icon_only=True)
            self.toggle_button.pack(side="right", anchor="e")

        for kind, payload in self._layout_entries:
            if kind == "section":
                payload.pack_forget()
            else:
                _, btn = payload
                btn.pack_forget()

        for kind, payload in self._layout_entries:
            if kind == "section":
                if self._collapsed:
                    continue
                name = payload.section_name
                if name in self._foldable:
                    count = sum(self._section_of(key) == name for key in self._item_by_key)
                    payload.configure(text=f" {name} ({count})")
                    chevron = "chevron_right" if name in self._folded else "chevron_down"
                    set_button_icon(payload, chevron, 10)
                    payload.pack(fill="x", pady=(10, 2))
                else:
                    payload.pack(fill="x", anchor="w", padx=8, pady=(12, 4))
            else:
                key, btn = payload
                item = self._item_by_key.get(key, {})
                btn.configure(text=self._format_button_text(item))
                self._paint_icon(key)
                if self._collapsed or self._section_of(key) not in self._folded:
                    btn.pack(fill="x", pady=1)

    def _paint_icon(self, key: str) -> None:
        name = str(self._item_by_key.get(key, {}).get("icon") or "")
        if name not in ui_icons.GLYPHS:
            return
        button = self._buttons[key]
        set_button_icon(button, name, icon_only=self._collapsed)
        if not self._collapsed and button.cget("image"):
            button.configure(text=f"  {self._format_button_text(self._item_by_key[key])}")

    def _handle_select(self, key: str) -> None:
        self.set_active(key)
        if callable(self._on_select):
            self._on_select(key)

    def set_active(self, key: str | None) -> None:
        """Highlight the active navigation item using SidebarActive.TButton."""
        self._active_key = key
        for item_key, btn in self._buttons.items():
            btn.configure(style="SidebarActive.TButton" if item_key == key else "Sidebar.TButton")
            self._paint_icon(item_key)

    def get_active(self) -> str | None:
        """Return the currently active item key."""
        return self._active_key

    def update_badge(self, key: str, text: str | None) -> None:
        """Update or clear the badge text for a navigation item."""
        item = self._item_by_key.get(key)
        if item is None:
            return
        cleaned = str(text).strip() if text is not None else ""
        item["badge"] = cleaned or None
        btn = self._buttons.get(key)
        if btn is not None:
            btn.configure(text=self._format_button_text(item))
            self._paint_icon(key)

    def get_badge(self, key: str) -> str | None:
        """Return the current badge text for an item, or None."""
        item = self._item_by_key.get(key)
        return item.get("badge") if item is not None else None

    def set_collapsed(self, collapsed: bool) -> None:
        """Expand (220px) or collapse (56px) the sidebar rail."""
        new_state = bool(collapsed)
        if new_state == self._collapsed:
            return
        self._collapsed = new_state
        self._apply_layout_state()
        if callable(self._on_toggle_collapse):
            self._on_toggle_collapse(self._collapsed)

    def toggle_collapsed(self) -> bool:
        """Toggle collapsed state and return the resulting boolean state."""
        self.set_collapsed(not self._collapsed)
        return self._collapsed

    def is_collapsed(self) -> bool:
        """Return True when the sidebar rail is collapsed."""
        return self._collapsed

    def apply_palette(self, palette: dict | None) -> None:
        """Redraw icons after a theme change; other colours come from ttk styles."""
        self._palette = dict(palette) if palette else None
        self._scroll.refresh_background("Sidebar.TFrame")
        self._apply_layout_state()


class KpiStrip(ttk.Frame):
    """Row of filter chips, each showing how many profiles it would list."""

    def __init__(
        self,
        parent,
        on_select_filter: Callable[[str], None] | None = None,
        cards: tuple[tuple[str, str], ...] | list[tuple[str, str]] | None = None,
        **kwargs,
    ):
        kwargs.setdefault("style", "TFrame")
        super().__init__(parent, **kwargs)
        self._on_select_filter = on_select_filter
        self._card_specs = tuple(cards) if cards else DEFAULT_KPI_CARDS
        self._palette: dict | None = None
        self._titles = dict(self._card_specs)

        self.cards: dict[str, ttk.Button] = {}
        self.count_vars: dict[str, tk.StringVar] = {}

        for idx, (key, title) in enumerate(self._card_specs):
            var = tk.StringVar(master=self, value="0")
            chip = ttk.Button(
                self, text=f"{title}  0", style="Chip.TButton", command=lambda k=key: self._handle_click(k)
            )
            chip.pack(side="left", padx=(0 if idx == 0 else 6, 0))
            var.trace_add("write", lambda *_a, k=key: self._render(k))
            self.cards[key] = chip
            self.count_vars[key] = var
        if self._card_specs:
            self.set_active(self._card_specs[0][0])

    def _render(self, key: str) -> None:
        self.cards[key].configure(text=f"{self._titles[key]}  {self.count_vars[key].get()}")

    def set_active(self, key: str | None) -> None:
        """Mark the chip whose filter is in use, or none."""
        for chip_key, chip in self.cards.items():
            chip.configure(style="ChipActive.TButton" if chip_key == key else "Chip.TButton")

    def _handle_click(self, key: str) -> None:
        if callable(self._on_select_filter):
            self._on_select_filter(key)

    def trigger_filter(self, key: str) -> None:
        """Programmatically trigger a KPI card click for the given key."""
        if key in self.cards:
            self._handle_click(key)

    def update_counts(self, counts: dict[str, int] | None) -> None:
        """Update displayed KPI counters from a mapping of card keys to integers."""
        source = counts or {}
        for key, var in self.count_vars.items():
            raw = source.get(key, 0)
            try:
                value = int(raw if raw is not None else 0)
            except (TypeError, ValueError):
                value = 0
            var.set(str(value))

    def get_counts(self) -> dict[str, int]:
        """Return current integer values shown on each KPI card."""
        result: dict[str, int] = {}
        for key, var in self.count_vars.items():
            try:
                result[key] = int(var.get())
            except ValueError:
                result[key] = 0
        return result

    def apply_palette(self, palette: dict | None) -> None:
        """Accept theme palette updates; styling comes from ttk styles."""
        self._palette = dict(palette) if palette else None


class ProfileInspector(ttk.Frame):
    """Right-side panel with the selected profile's main action and details."""

    DEFAULT_WIDTH = 300

    _FIELD_SPECS: tuple[tuple[str, str], ...] = (
        ("name", "Tên hồ sơ"),
        ("id", "ID"),
        ("status", "Trạng thái"),
        ("platform", "Nền tảng"),
        ("account_status", "Tình trạng nick"),
        ("account_user", "Tài khoản / Email"),
        ("detected_accounts", "Tài khoản đã login"),
        ("channel_url", "Link kênh"),
        ("last_warmed_at", "Lần nuôi cuối"),
        ("group_tags", "Nhóm / Thẻ"),
        ("fingerprint_seed", "Fingerprint Seed"),
        ("gpu", "GPU Override"),
        ("hardware", "Phần cứng Override"),
        ("screen", "Màn hình Override"),
        ("proxy", "Proxy"),
        ("geo", "Khu vực / Geo"),
        ("extensions", "Extensions"),
        ("notes", "Ghi chú"),
    )
    _HEADER_KEYS = frozenset({"name", "status", "platform"})
    _TECH_KEYS = frozenset({"id", "fingerprint_seed", "gpu", "hardware", "screen", "extensions"})
    _RUNNING = frozenset({"Đang mở", "Đang chạy", "Đang đóng"})

    def __init__(
        self,
        parent,
        on_open: Callable[[], None] | None = None,
        on_edit: Callable[[], None] | None = None,
        on_close: Callable[[], None] | None = None,
        on_copy_2fa: Callable[[], None] | None = None,
        on_more: Callable[[tk.Misc], None] | None = None,
        width: int = DEFAULT_WIDTH,
        collapsed: bool = False,
        **kwargs,
    ):
        kwargs.setdefault("style", "Card.TFrame")
        self._drawer_width = int(width)
        self._collapsed = bool(collapsed)
        kwargs.setdefault("width", 0 if self._collapsed else self._drawer_width)
        super().__init__(parent, **kwargs)
        self.pack_propagate(False)
        self.grid_propagate(False)

        self._on_open = on_open
        self._on_edit = on_edit
        self._on_close = on_close
        self._on_copy_2fa = on_copy_2fa
        self._on_more = on_more
        self._profile: dict | None = None
        self._palette: dict | None = None

        self._body = ttk.Frame(self, style="Surface.TFrame", padding=(14, 12, 4, 12))
        if not self._collapsed:
            self._body.pack(fill="both", expand=True)
        wrap_px = max(160, self._drawer_width - 52)

        self._title_var = tk.StringVar(master=self)
        self._meta_var = tk.StringVar(master=self)
        header = ttk.Frame(self._body, style="Surface.TFrame")
        header.pack(fill="x", padx=(0, 10))
        self.close_button = ttk.Button(
            header, text="Đóng panel", style="CardIcon.TButton", command=self._handle_close
        )
        self.close_button.pack(side="right", anchor="n")
        Tooltip(self.close_button, "Ẩn khung chi tiết")
        ttk.Label(
            header, textvariable=self._title_var, style="CardTitle.TLabel", wraplength=wrap_px - 36, justify="left"
        ).pack(side="left", anchor="w")
        self._meta_label = ttk.Label(self._body, textvariable=self._meta_var, style="KpiLabel.TLabel")
        self._meta_label.pack(fill="x", anchor="w", pady=(2, 0))

        self._actions = ttk.Frame(self._body, style="Surface.TFrame")
        self._actions.pack(fill="x", pady=(12, 10), padx=(0, 10))
        self.open_button = ttk.Button(
            self._actions, text="Mở trình duyệt", style="Accent.TButton", command=self._handle_open
        )
        self.open_button.pack(fill="x", pady=(0, 6))
        self.edit_button = ttk.Button(self._actions, text="Sửa", width=-1, command=self._handle_edit)
        self.edit_button.pack(side="left", fill="x", expand=True)
        self.copy_2fa_button = ttk.Button(self._actions, text="Copy 2FA", width=-1, command=self._handle_copy_2fa)
        self.copy_2fa_button.pack(side="left", fill="x", expand=True, padx=(6, 0))
        self.more_button = ttk.Button(self._actions, text="⋯", width=-1, command=self._handle_more)
        Tooltip(self.more_button, "Thao tác khác")
        if callable(self._on_more):
            self.more_button.pack(side="left", padx=(6, 0))

        self._empty_var = tk.StringVar(master=self, value="Chưa chọn hồ sơ")
        self.empty_label = ttk.Label(
            self._body, textvariable=self._empty_var, style="KpiLabel.TLabel", wraplength=wrap_px, justify="left"
        )
        self.empty_label.pack(fill="x", anchor="w", pady=(0, 8))

        self._scroll = ScrollArea(self._body, "Surface.TFrame", "surface", padding=(0, 0, 8, 0))
        self._scroll.pack(fill="both", expand=True)
        self._fields_frame = ttk.Frame(self._scroll.inner, style="Surface.TFrame")
        self._fields_frame.pack(fill="x")
        self.tech_button = ttk.Button(
            self._scroll.inner, text=" Vân tay và phần cứng", style="SidebarSection.TButton", command=self._toggle_tech
        )
        self.tech_button.pack(fill="x", pady=(8, 4))
        self._tech_frame = ttk.Frame(self._scroll.inner, style="Surface.TFrame")

        self._field_vars: dict[str, tk.StringVar] = {}
        self._value_labels: dict[str, ttk.Label] = {}
        self._rows: dict[str, ttk.Frame] = {}

        for key, label in self._FIELD_SPECS:
            var = tk.StringVar(master=self, value="—")
            self._field_vars[key] = var
            if key in self._HEADER_KEYS:
                continue
            parent_frame = self._tech_frame if key in self._TECH_KEYS else self._fields_frame
            row = ttk.Frame(parent_frame, style="Surface.TFrame")
            row.pack(fill="x", pady=(0, 8))
            ttk.Label(row, text=label, style="KpiLabel.TLabel").pack(anchor="w")
            val_lbl = ttk.Label(row, textvariable=var, style="Card.TLabel", wraplength=wrap_px, justify="left")
            val_lbl.pack(anchor="w", fill="x")
            self._rows[key] = row
            self._value_labels[key] = val_lbl

        self._paint_icons()
        self.set_profile(None)

    def _handle_open(self) -> None:
        if callable(self._on_open):
            self._on_open()

    def _handle_edit(self) -> None:
        if callable(self._on_edit):
            self._on_edit()

    def _handle_copy_2fa(self) -> None:
        if callable(self._on_copy_2fa):
            self._on_copy_2fa()

    def _handle_more(self) -> None:
        if callable(self._on_more):
            self._on_more(self.more_button)

    def _toggle_tech(self) -> None:
        if self._tech_frame.winfo_manager():
            self._tech_frame.pack_forget()
        else:
            self._tech_frame.pack(fill="x", padx=(8, 0))
        self._paint_icons()

    def _paint_icons(self) -> None:
        set_button_icon(self.close_button, "close", 12, icon_only=True)
        set_button_icon(self.more_button, "more", 14, icon_only=True)
        set_button_icon(self.tech_button, "chevron_down" if self._tech_frame.winfo_manager() else "chevron_right", 10)

    def _show_filled_rows(self) -> None:
        """Keep field order while leaving out rows that have nothing to say."""
        for key, row in self._rows.items():
            row.pack_forget()
        for key, row in self._rows.items():
            if self._field_vars[key].get() not in ("", "—"):
                row.pack(fill="x", pady=(0, 8))

    def _handle_close(self) -> None:
        if callable(self._on_close):
            self._on_close()
        else:
            self.set_collapsed(True)

    def set_profile(
        self,
        profile: dict | None,
        status: str = "",
        proxy_label: str = "",
        geo_label: str = "",
    ) -> None:
        """Populate the inspector with a profile dict or switch to empty state on None."""
        if profile is None:
            self._profile = None
            self._title_var.set("Chi tiết hồ sơ")
            self._meta_var.set("")
            self._empty_var.set("Chưa chọn hồ sơ. Bấm vào một dòng trong danh sách để xem chi tiết và mở trình duyệt.")
            if not self.empty_label.winfo_manager():
                self.empty_label.pack(fill="x", anchor="w", pady=(0, 8), after=self._meta_label)
            self._actions.pack_forget()
            self._scroll.pack_forget()
            for key, var in self._field_vars.items():
                var.set("0 (Không có)" if key == "extensions" else "—")
            self.open_button.configure(state="disabled")
            self.edit_button.configure(state="disabled")
            self.copy_2fa_button.configure(state="disabled")
            return

        self._profile = dict(profile)
        self._empty_var.set("")
        self.empty_label.pack_forget()
        if not self._actions.winfo_manager():
            self._actions.pack(fill="x", pady=(12, 10), padx=(0, 10))
            self._scroll.pack(fill="both", expand=True)
        self.open_button.configure(state="normal")
        self.edit_button.configure(state="normal")
        has_2fa = bool(str(profile.get("account_2fa_secret") or "").strip())
        self.copy_2fa_button.configure(state="normal" if has_2fa else "disabled")

        name = str(profile.get("name") or "—").strip() or "—"
        profile_id = str(profile.get("id") or "—").strip() or "—"
        status_text = str(status or profile.get("status") or "Sẵn sàng").strip() or "Sẵn sàng"
        platform = str(profile.get("platform") or "Khác").strip() or "Khác"

        acc_status_text = str(profile.get("account_status") or "").strip() or "—"
        acc_username = str(profile.get("account_username") or "").strip()
        acc_email = str(profile.get("account_email") or "").strip()
        if acc_username and acc_email and acc_username != acc_email:
            acc_user_text = f"{acc_username} / {acc_email}"
        else:
            acc_user_text = acc_username or acc_email or "—"
        channel_url_text = str(profile.get("channel_url") or "").strip() or "—"
        last_warmed_text = str(profile.get("last_warmed_at") or "").strip() or "—"

        _plat_names = {
            "facebook": "Facebook",
            "tiktok": "TikTok",
            "youtube": "YouTube",
            "google": "Google",
            "instagram": "Instagram",
            "threads": "Threads",
            "shopee": "Shopee",
        }
        detected_map = profile.get("detected_accounts")
        detected_lines: list[str] = []
        if isinstance(detected_map, dict):
            for plat, info in detected_map.items():
                plat_label = _plat_names.get(str(plat).lower(), str(plat).capitalize())
                if isinstance(info, dict):
                    if not info.get("logged_in") and not info.get("identifier") and not info.get("uid"):
                        continue
                    ident = str(
                        info.get("display") or info.get("identifier") or info.get("email") or ""
                    ).strip()
                    uid = str(info.get("uid") or "").strip()
                    if ident and uid and uid not in ident:
                        detected_lines.append(f"{plat_label}: {ident} (UID: {uid})")
                    elif ident:
                        detected_lines.append(f"{plat_label}: {ident}")
                    elif uid:
                        detected_lines.append(f"{plat_label}: UID {uid}")
                    else:
                        detected_lines.append(f"{plat_label}: Đã đăng nhập")
                elif isinstance(info, list) and info:
                    labels = [
                        str(e.get("display") or e.get("identifier") or "").strip()
                        for e in info
                        if isinstance(e, dict)
                    ]
                    labels = [lbl for lbl in labels if lbl]
                    detected_lines.append(
                        f"{plat_label}: {', '.join(labels)}" if labels else f"{plat_label}: Đã đăng nhập"
                    )
        detected_summary = str(profile.get("detected_summary") or "").strip()
        if detected_lines:
            detected_text = "\n".join(detected_lines)
        elif detected_summary:
            detected_text = detected_summary
        else:
            detected_text = "Chưa phát hiện (Nhấn Quét tài khoản)"
        detected_at = str(profile.get("detected_at") or "").strip()
        if detected_at and detected_lines:
            detected_text = f"{detected_text}\nQuét lúc: {detected_at}"

        group = str(profile.get("group") or "Cá nhân").strip() or "Cá nhân"
        tags = _format_tags(profile.get("tags"))
        group_tags = f"{group} • {', '.join(tags)}" if tags else group

        seed_val = profile.get("fingerprint_seed")
        seed_text = str(seed_val) if seed_val not in (None, "") else "—"

        gpu_text = _format_gpu_override(profile)
        hardware_text = _format_hardware_override(profile)
        screen_text = _format_screen_override(profile)

        proxy_text = (
            str(proxy_label or "").strip()
            or str(profile.get("proxy_server") or "").strip()
            or str(profile.get("proxy_id") or "").strip()
            or "Trực tiếp (Không proxy)"
        )

        geo_parts = [
            str(profile.get("locale") or "").strip(),
            str(profile.get("timezone") or "").strip(),
            str(profile.get("fp_location") or "").strip(),
        ]
        fallback_geo = " • ".join([p for p in geo_parts if p]) or "Tự động"
        geo_text = str(geo_label or "").strip() or fallback_geo

        ext_count, ext_names = _format_extensions(profile.get("extensions"))
        ext_text = f"{ext_count} ({', '.join(ext_names)})" if ext_names else f"{ext_count} (Không có)"

        notes_text = str(profile.get("notes") or "").strip() or "—"

        values = {
            "name": name,
            "id": profile_id,
            "status": status_text,
            "platform": platform,
            "account_status": acc_status_text,
            "account_user": acc_user_text,
            "detected_accounts": detected_text,
            "channel_url": channel_url_text,
            "last_warmed_at": last_warmed_text,
            "group_tags": group_tags,
            "fingerprint_seed": seed_text,
            "gpu": gpu_text,
            "hardware": hardware_text,
            "screen": screen_text,
            "proxy": proxy_text,
            "geo": geo_text,
            "extensions": ext_text,
            "notes": notes_text,
        }
        for key, text in values.items():
            if key in self._field_vars:
                self._field_vars[key].set(text)
        self._title_var.set(name)
        self._meta_var.set(f"{platform} · {status_text}")
        self.open_button.configure(text="Đóng và lưu" if status_text in self._RUNNING else "Mở trình duyệt")
        self._show_filled_rows()

    def get_profile(self) -> dict | None:
        """Return a shallow copy of the currently inspected profile, or None."""
        return dict(self._profile) if self._profile is not None else None

    def get_field_value(self, field_key: str) -> str:
        """Return the rendered text for an inspector field key."""
        var = self._field_vars.get(field_key)
        return var.get() if var is not None else ""

    def set_collapsed(self, collapsed: bool) -> None:
        """Collapse or expand the inspector drawer."""
        new_state = bool(collapsed)
        if new_state == self._collapsed:
            return
        self._collapsed = new_state
        if self._collapsed:
            self._body.pack_forget()
            self.configure(width=0)
        else:
            self.configure(width=self._drawer_width)
            self._body.pack(fill="both", expand=True)

    def is_collapsed(self) -> bool:
        """Return True when the inspector drawer is collapsed."""
        return self._collapsed

    def apply_palette(self, palette: dict | None) -> None:
        """Redraw icons after a theme change; other colours come from ttk styles."""
        self._palette = dict(palette) if palette else None
        self._scroll.refresh_background("Surface.TFrame")
        self._paint_icons()


__all__ = [
    "DEFAULT_KPI_CARDS",
    "KpiStrip",
    "ProfileInspector",
    "ScrollArea",
    "SidebarNav",
    "Tooltip",
    "set_button_icon",
]
