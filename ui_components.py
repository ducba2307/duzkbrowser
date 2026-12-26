"""Reusable Enterprise Tkinter/ttk UI components for CloakBrowserApp."""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import ttk
from typing import Callable


DEFAULT_KPI_CARDS: tuple[tuple[str, str], ...] = (
    ("total", "Tổng hồ sơ"),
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


class SidebarNav(ttk.Frame):
    """Collapsible enterprise left navigation rail with grouped sections and badges."""

    EXPANDED_WIDTH = 220
    COLLAPSED_WIDTH = 56

    def __init__(
        self,
        parent,
        items: list[dict] | None = None,
        on_select: Callable[[str], None] | None = None,
        active_key: str | None = None,
        collapsed: bool = False,
        title: str = "CloakBrowser",
        expanded_width: int = EXPANDED_WIDTH,
        collapsed_width: int = COLLAPSED_WIDTH,
        on_toggle_collapse: Callable[[bool], None] | None = None,
        **kwargs,
    ):
        kwargs.setdefault("style", "Sidebar.TFrame")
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
            style="Sidebar.TLabel",
            font=("Segoe UI Semibold", 11),
        )
        self.toggle_button = ttk.Button(
            self._header,
            text="▶" if self._collapsed else "◀",
            style="Sidebar.TButton",
            width=3,
            command=self.toggle_collapsed,
        )

        self._sep = ttk.Separator(self, orient="horizontal")
        self._sep.pack(fill="x", padx=8, pady=(0, 6))

        self._nav_container = ttk.Frame(self, style="Sidebar.TFrame", padding=(6, 4))
        self._nav_container.pack(fill="both", expand=True)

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
                sec_lbl = ttk.Label(
                    self._nav_container,
                    text=section_text.upper(),
                    style="Sidebar.TLabel",
                    font=("Segoe UI Semibold", 8),
                )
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

    def _format_button_text(self, item: dict) -> str:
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
            self.toggle_button.pack(anchor="center")
        else:
            self.title_label.pack(side="left", anchor="w")
            self.toggle_button.configure(text="◀")
            self.toggle_button.pack(side="right", anchor="e")

        for kind, payload in self._layout_entries:
            if kind == "section":
                payload.pack_forget()
            else:
                _, btn = payload
                btn.pack_forget()

        for kind, payload in self._layout_entries:
            if kind == "section":
                if not self._collapsed:
                    payload.pack(fill="x", anchor="w", padx=6, pady=(10, 3))
            else:
                key, btn = payload
                item = self._item_by_key.get(key, {})
                btn.configure(text=self._format_button_text(item))
                btn.pack(fill="x", pady=2)

    def _handle_select(self, key: str) -> None:
        self.set_active(key)
        if callable(self._on_select):
            self._on_select(key)

    def set_active(self, key: str | None) -> None:
        """Highlight the active navigation item using SidebarActive.TButton."""
        self._active_key = key
        for item_key, btn in self._buttons.items():
            btn.configure(style="SidebarActive.TButton" if item_key == key else "Sidebar.TButton")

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
        """Accept theme palette updates; styling comes from ttk styles."""
        self._palette = dict(palette) if palette else None


class KpiStrip(ttk.Frame):
    """Uniform 4-column clickable KPI summary strip."""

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

        self.cards: dict[str, ttk.Frame] = {}
        self.count_vars: dict[str, tk.StringVar] = {}
        self.value_labels: dict[str, ttk.Label] = {}
        self.caption_labels: dict[str, ttk.Label] = {}

        for col in range(len(self._card_specs)):
            self.columnconfigure(col, weight=1, uniform="kpi")

        for idx, (key, title) in enumerate(self._card_specs):
            card = ttk.Frame(self, style="Card.TFrame", padding=(14, 10), cursor="hand2")
            card.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else 8, 0))

            var = tk.StringVar(value="0")
            val_lbl = ttk.Label(card, textvariable=var, style="KpiValue.TLabel", cursor="hand2")
            val_lbl.pack(anchor="w")

            cap_lbl = ttk.Label(card, text=title, style="KpiLabel.TLabel", cursor="hand2")
            cap_lbl.pack(anchor="w", pady=(2, 0))

            for widget in (card, val_lbl, cap_lbl):
                widget.bind("<Button-1>", lambda _event, k=key: self._handle_click(k))

            self.cards[key] = card
            self.count_vars[key] = var
            self.value_labels[key] = val_lbl
            self.caption_labels[key] = cap_lbl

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
    """Collapsible right-side detail drawer showing specs for the selected profile."""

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

    def __init__(
        self,
        parent,
        on_open: Callable[[], None] | None = None,
        on_edit: Callable[[], None] | None = None,
        on_close: Callable[[], None] | None = None,
        on_copy_2fa: Callable[[], None] | None = None,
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
        self._profile: dict | None = None
        self._palette: dict | None = None

        self._body = ttk.Frame(self, style="Surface.TFrame", padding=(12, 12))
        if not self._collapsed:
            self._body.pack(fill="both", expand=True)

        header = ttk.Frame(self._body, style="Surface.TFrame")
        header.pack(fill="x", pady=(0, 8))
        ttk.Label(header, text="Chi tiết hồ sơ", style="Card.TLabel", font=("Segoe UI Semibold", 12)).pack(side="left", anchor="w")
        self.close_button = ttk.Button(
            header,
            text="Đóng panel",
            style="Ghost.TButton",
            command=self._handle_close,
        )
        self.close_button.pack(side="right", anchor="e")

        actions = ttk.Frame(self._body, style="Surface.TFrame")
        actions.pack(fill="x", pady=(0, 8))
        self.open_button = ttk.Button(
            actions,
            text="Mở / Đóng",
            style="Accent.TButton",
            command=self._handle_open,
        )
        self.open_button.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.edit_button = ttk.Button(
            actions,
            text="Sửa",
            style="TButton",
            command=self._handle_edit,
        )
        self.edit_button.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.copy_2fa_button = ttk.Button(
            actions,
            text="Copy 2FA",
            style="TButton",
            command=self._handle_copy_2fa,
        )
        self.copy_2fa_button.pack(side="left", fill="x", expand=True)

        ttk.Separator(self._body, orient="horizontal").pack(fill="x", pady=(0, 8))

        self._empty_var = tk.StringVar(value="Chưa chọn hồ sơ")
        self.empty_label = ttk.Label(
            self._body,
            textvariable=self._empty_var,
            style="CardMuted.TLabel",
            wraplength=max(160, self._drawer_width - 32),
            justify="left",
        )
        self.empty_label.pack(fill="x", anchor="w", pady=(0, 8))

        self._fields_frame = ttk.Frame(self._body, style="Surface.TFrame")
        self._fields_frame.pack(fill="both", expand=True)

        self._field_vars: dict[str, tk.StringVar] = {}
        self._value_labels: dict[str, ttk.Label] = {}
        wrap_px = max(160, self._drawer_width - 36)

        for key, label in self._FIELD_SPECS:
            row = ttk.Frame(self._fields_frame, style="Surface.TFrame")
            row.pack(fill="x", pady=(0, 3))
            ttk.Label(row, text=label, style="CardMuted.TLabel").pack(anchor="w")
            var = tk.StringVar(value="—")
            val_lbl = ttk.Label(
                row,
                textvariable=var,
                style="Card.TLabel",
                wraplength=wrap_px,
                justify="left",
            )
            val_lbl.pack(anchor="w", fill="x")
            self._field_vars[key] = var
            self._value_labels[key] = val_lbl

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
            self._empty_var.set("Chưa chọn hồ sơ. Chọn một hồ sơ để xem thông số.")
            if not self.empty_label.winfo_manager():
                self.empty_label.pack(fill="x", anchor="w", pady=(0, 8), before=self._fields_frame)
            for key, var in self._field_vars.items():
                var.set("0 (Không có)" if key == "extensions" else "—")
            self.open_button.configure(state="disabled")
            self.edit_button.configure(state="disabled")
            self.copy_2fa_button.configure(state="disabled")
            return

        self._profile = dict(profile)
        self._empty_var.set("")
        self.empty_label.pack_forget()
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
        """Accept theme palette updates; styling comes from ttk styles."""
        self._palette = dict(palette) if palette else None


__all__ = [
    "DEFAULT_KPI_CARDS",
    "KpiStrip",
    "ProfileInspector",
    "SidebarNav",
]
