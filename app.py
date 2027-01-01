from __future__ import annotations

import argparse
import contextlib
from contextlib import suppress
import ctypes
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog
import tkinter as tk
from tkinter import ttk


# PyInstaller windowed applications do not have console streams. DuzkBrowser
# writes its startup banner directly to stderr, so provide real file-backed
# sinks before importing or launching the browser engine.
_WINDOWED_STREAM_SINKS = []
for _stream_name in ("stdout", "stderr"):
    if getattr(sys, _stream_name, None) is None:
        _sink = open(os.devnull, "w", encoding="utf-8", buffering=1)
        setattr(sys, _stream_name, _sink)
        _WINDOWED_STREAM_SINKS.append(_sink)

if not getattr(sys, "frozen", False):
    _REPO_ROOT = Path(__file__).resolve().parent
    for _sub in (
        _REPO_ROOT,
        _REPO_ROOT / "src" / "core",
        _REPO_ROOT / "src" / "automation",
        _REPO_ROOT / "src" / "server",
        _REPO_ROOT / "src" / "ui",
    ):
        _s = str(_sub)
        if _s not in sys.path:
            sys.path.insert(0, _s)

import account_discovery
import account_vault
import analytics_core
import api_server
import automation_scheduler
import duzk_mcp_server
import content_affiliate
import creator_ops
import fingerprint_pool
import manager_core as core
import mcp_config_writer
import media_storage
import social_publish
import synchronizer
import team_core as team
import video_studio
import ui_components
import ui_icons
import ui_theme
import warmup_presets
import workflow_core
from browser_worker import BrowserWorker, NO_CONTROL_PORT
from dialogs_creator import ContentAffiliateDialog, WarmupQueueDialog
from dialogs_integrations import CloudSyncDialog, ExtensionLibraryDialog, LocalAPIDialog
from dialogs_maintenance import (
    ActivityDialog,
    BackupCenterDialog,
    BrowserUpdateDialog,
    DataHealthDialog,
    FingerprintReportDialog,
    PreflightDialog,
    ReliabilityCenterDialog,
    RunningDialog,
    SessionRecoveryDialog,
    SnapshotDialog,
    TrashDialog,
)
from dialogs_profiles import (
    BulkOrganizerDialog,
    DefaultBookmarksDialog,
    ProfileDialog,
    ProfileImportPreviewDialog,
    TemplateDialog,
)
from dialogs_proxy import ProxyManagerDialog, StickyProxyDialog
from dialogs_social import SocialHubDialog
from dialogs_team import AccountDialog, AdminSetupDialog, LoginDialog, RecoveryCodesDialog, UserManagerDialog
from dialogs_workflow import AuthenticatorDialog, SafeWorkflowDialog, SynchronizerDialog
from smoke_tests import (
    run_backup_smoke_test,
    run_browser_smoke_test,
    run_bulk_organizer_smoke_test,
    run_bulk_profile_smoke_test,
    run_data_health_smoke_test,
    run_preflight_smoke_test,
    run_proxy_batch_smoke_test,
    run_reliability_smoke_test,
    run_resource_guard_smoke_test,
    run_safe_update_smoke_test,
    run_safety_smoke_test,
    run_session_recovery_smoke_test,
    run_smoke_test,
    run_team_smoke_test,
    run_v6_smoke_test,
)
from ui_shared import (
    APP_NAME,
    _create_theme_manager,
    _default_profile_sort_key,
    _natural_sort_key,
    _safe_unprotect_secret,
    _status_fg,
    friendly_time,
    personal_user,
    set_active_theme_manager,
)


class DuzkManager(tk.Tk):
    def __init__(
        self,
        current_user: dict,
        team_store: team.TeamStore | None = None,
        personal_mode: bool = False,
        enable_recovery: bool = True,
        theme_manager: ui_theme.ThemeManager | None = None,
    ):
        ui_theme.enable_dpi_awareness()
        super().__init__()
        core.ensure_dirs()
        self.theme_manager = theme_manager or _create_theme_manager()
        set_active_theme_manager(self.theme_manager)

        self.current_user = current_user
        self.team_store = team_store
        self.personal_mode = personal_mode
        self.permissions = (
            set(team.PERMISSIONS["admin"])
            if personal_mode
            else team_store.permissions(current_user)
        )
        self.assigned_profile_ids = (
            None
            if personal_mode
            else team_store.assigned_profile_ids(current_user)
        )
        self.store = core.ProfileStore(core.CONFIG_FILE)
        self.proxy_store = core.ProxyStore(core.PROXY_FILE)
        self.config_recovery_events = [
            event
            for event in (self.store.recovery_event, self.proxy_store.recovery_event)
            if event
        ]
        self.session_journal = core.RuntimeJournal(core.RUNTIME_FILE) if enable_recovery else None
        self.interrupted_at = (
            str(self.session_journal.state.get("updated_at", ""))
            if self.session_journal
            else ""
        )
        self.interrupted_profile_ids = (
            self.session_journal.begin_session()
            if self.session_journal
            else []
        )
        self.workers: dict[str, BrowserWorker] = {}
        self.runtime_state: dict[str, str] = {}
        self.events: queue.Queue = queue.Queue()
        self.window_synchronizer = synchronizer.WindowSynchronizer()
        self.api_server: api_server.LocalAPIServer | None = None
        self.closing = False
        self._destroyed = False
        self.logout_requested = False
        self.search_var = tk.StringVar()
        self.group_var = tk.StringVar(value="Tất cả nhóm")
        self.platform_filter_var = tk.StringVar(value="Tất cả nền tảng")
        self.status_filter_var = tk.StringVar(value="Tất cả trạng thái")
        self.account_status_filter_var = tk.StringVar(value="Tất cả nick")
        self.resource_var = tk.StringVar(value="RAM: đang đo…")
        self.readiness_var = tk.StringVar(value="Sẵn sàng: đang kiểm tra…")
        self.readiness_report: dict = {}
        self.last_resource_guard: dict = {}
        self.unlocked_profiles: set[str] = set()
        self._sort_column: str | None = None
        self._sort_reverse: bool = False
        self._inspector_visible: bool = True

        self.title(f"{APP_NAME} {core.APP_VERSION} — Quản lý hồ sơ")
        self.geometry("1340x780")
        self.minsize(1040, 650)
        self.protocol("WM_DELETE_WINDOW", self._request_close)
        self._style()
        ui_icons.set_window_icon(self, self.theme_manager.palette["accent"])
        self._build_ui()
        self._refresh()
        try:
            snapshot = core.create_config_snapshot()
            if snapshot:
                core.audit("snapshot.auto", detail=snapshot.name)
        except Exception as exc:
            core.audit("snapshot.auto", detail=str(exc), status="error")
        core.audit("app.start", detail=f"Phiên bản {core.APP_VERSION}")
        if self.interrupted_profile_ids:
            self.after(700, self._offer_session_recovery)
        if self.config_recovery_events:
            self.after(1200, self._show_config_recovery)
        self.after(200, self._poll_events)
        self.after(400, self._poll_resources)
        self.after(600, self._update_readiness)
        self.after(500, self._maybe_autostart_api)
        self._auto_warmup_running = False
        self._auto_warmup_thread: threading.Thread | None = None
        self._schedule_lock = threading.Lock()
        self._running_schedule_ids: set[str] = set()
        self.after(15000, self._poll_warmup_schedule)
        self.social_service: social_publish.SocialService | None = None
        self.video_service: video_studio.VideoService | None = None
        self.after(5000, self._poll_social_queue)

    def _maybe_autostart_api(self) -> None:
        if self.closing or self._destroyed:
            return
        try:
            cfg = core.load_api_config()
            if cfg.get("auto_start"):
                self._start_api_server(int(cfg.get("port", api_server.DEFAULT_PORT)))
        except Exception as exc:
            core.audit("api_server.autostart_error", detail=str(exc), status="error")

    def _style(self) -> None:
        self.theme_manager.apply(self)
        self._apply_app_styles()

    def _apply_app_styles(self) -> None:
        style = ttk.Style(self)
        p = self.theme_manager.palette
        style.configure(
            "Metric.TLabel",
            background=p["surface"],
            foreground=p["fg"],
            font=("Segoe UI Semibold", 18),
        )
        style.configure(
            "Caption.TLabel",
            background=p["surface"],
            foreground=p["muted_fg"],
            font=("Segoe UI", 9),
        )
        style.configure("Sidebar.TButton", padding=(8, 5))
        style.configure("SidebarActive.TButton", padding=(8, 5))
        style.configure("HeaderTitle.TLabel", background=p["bg"], foreground=p["fg"], font=("Segoe UI Semibold", 18))
        style.configure("HeaderSub.TLabel", background=p["surface"], foreground=p["muted_fg"], font=("Segoe UI", 9))

    def _theme_toggle_label(self) -> str:
        return "Giao diện sáng" if self.theme_manager.mode == "dark" else "Giao diện tối"

    def _build_nav_items(self) -> list[dict]:
        items: list[dict] = [
            {"key": "profiles", "label": "Hồ sơ", "icon": "globe", "section": "Chính"},
            {"key": "ops_dashboard", "label": "Tổng quan", "icon": "chart", "section": "Chính"},
            {"key": "proxies", "label": "Proxy", "icon": "shield", "section": "Chính"},
            {"key": "extensions", "label": "Extensions", "icon": "puzzle", "section": "Chính"},
            {"key": "synchronizer", "label": "Đồng bộ cửa sổ", "icon": "windows", "section": "Tự động hóa"},
            {"key": "local_api", "label": "Local API", "icon": "code", "section": "Tự động hóa", "badge": "Tắt"},
            {"key": "workflow", "label": "Quy trình", "icon": "bolt", "section": "Tự động hóa"},
            {"key": "authenticator_2fa", "label": "Mã 2FA", "icon": "lock", "section": "Tự động hóa"},
            {"key": "warmup_queue", "label": "Nuôi nick", "icon": "clock", "section": "Tự động hóa"},
            {"key": "content_hub", "label": "Content & Affiliate", "icon": "document", "section": "Tự động hóa"},
            {"key": "social_hub", "label": "Video & đăng bài", "icon": "video", "section": "Tự động hóa"},
            {"key": "backup", "label": "Sao lưu", "icon": "save", "section": "Hệ thống"},
            {"key": "cloud_sync", "label": "Đồng bộ E2E", "icon": "cloud", "section": "Hệ thống"},
            {"key": "snapshots", "label": "Bản chụp cấu hình", "icon": "camera", "section": "Hệ thống"},
            {"key": "preflight", "label": "Kiểm tra trước khi mở", "icon": "checklist", "section": "Hệ thống"},
            {"key": "health", "label": "Sức khỏe", "icon": "health", "section": "Hệ thống"},
            {"key": "fingerprint", "label": "Vân tay", "icon": "fingerprint", "section": "Hệ thống"},
            {"key": "update", "label": "Cập nhật lõi", "icon": "sync", "section": "Hệ thống"},
            {"key": "audit", "label": "Nhật ký", "icon": "history", "section": "Hệ thống"},
            {"key": "trash", "label": "Thùng rác", "icon": "trash", "section": "Hệ thống"},
        ]
        if not self.personal_mode:
            if self._can("users.manage"):
                items.append({"key": "users", "label": "Người dùng", "icon": "people", "section": "Đội nhóm"})
            items.append({"key": "account", "label": "Tài khoản", "icon": "person", "section": "Đội nhóm"})
            items.append({"key": "logout", "label": "Đăng xuất", "icon": "sign_out", "section": "Đội nhóm"})
        return items

    def _build_ui(self) -> None:
        app_shell = ttk.Frame(self)
        app_shell.pack(fill="both", expand=True)

        self.sidebar = ui_components.SidebarNav(
            app_shell,
            items=self._build_nav_items(),
            on_select=self._on_nav_select,
            active_key="profiles",
            title="DuzkBrowser",
            expanded_width=228,
            folded_sections=("Hệ thống",),
        )
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.apply_palette(self.theme_manager.palette)

        main_area = ttk.Frame(app_shell, padding=(20, 14, 20, 8))
        main_area.pack(side="left", fill="both", expand=True)

        # Packed before the list so a short window shrinks the list, never the footer.
        self.footer = ttk.Frame(main_area)
        self.footer.pack(side="bottom", fill="x", pady=(8, 0))
        self.status_var = tk.StringVar(value=f"Dữ liệu: {core.DATA_ROOT}")
        ttk.Label(self.footer, textvariable=self.status_var, style="Muted.TLabel").pack(side="left")

        header = ttk.Frame(main_area)
        header.pack(fill="x")
        ttk.Label(header, text="Hồ sơ", style="HeaderTitle.TLabel").pack(side="left")
        if not self.personal_mode:
            role_txt = team.ROLE_LABELS.get(self.current_user["role"], self.current_user["role"])
            self.user_badge = ttk.Label(
                header,
                text=f"{self.current_user['display_name']} · {role_txt}",
                style="Pill.TLabel",
            )
            self.user_badge.pack(side="left", padx=(10, 0))

        self.add_button = ttk.Button(header, text="Thêm hồ sơ", style="Accent.TButton", command=self._add)
        self.add_button.pack(side="right")
        ui_components.Tooltip(self.add_button, "Ctrl+N")
        self.theme_toggle_button = ttk.Button(
            header, text=self._theme_toggle_label(), style="Icon.TButton", command=self._toggle_theme
        )
        self.theme_toggle_button.pack(side="right", padx=(0, 8))
        ui_components.Tooltip(self.theme_toggle_button, "Đổi giao diện sáng / tối")
        self.readiness_label = ttk.Label(
            header, textvariable=self.readiness_var, style="Pill.TLabel", cursor="hand2"
        )
        self.readiness_label.pack(side="right", padx=(0, 8))
        self.readiness_label.bind("<Button-1>", lambda _event: self._readiness_center())
        self.resource_label = ttk.Label(header, textvariable=self.resource_var, style="Pill.TLabel")
        self.resource_label.pack(side="right", padx=(0, 8))

        # Quick status filters, plus actions that do not depend on the details panel.
        chips_row = ttk.Frame(main_area)
        chips_row.pack(fill="x", pady=(12, 8))
        self.more_button = ttk.Button(chips_row, text="Thao tác", command=self._show_more_menu)
        self.more_button.pack(side="right")
        self.scan_accounts_button = ttk.Button(
            chips_row, text="Quét tài khoản", command=self._scan_accounts_offline
        )
        self.scan_accounts_button.pack(side="right", padx=(0, 8))
        self.kpi_strip = ui_components.KpiStrip(chips_row, on_select_filter=self._on_kpi_filter)
        self.kpi_strip.pack(side="left")
        self.metric_vars = self.kpi_strip.count_vars

        search_row = ttk.Frame(main_area)
        search_row.pack(fill="x", pady=(0, 10))
        self.inspector_toggle_button = ttk.Button(
            search_row, text="Chi tiết", style="Icon.TButton", command=self._toggle_inspector
        )
        self.inspector_toggle_button.pack(side="right", padx=(6, 0))
        ui_components.Tooltip(self.inspector_toggle_button, "Hiện / ẩn khung chi tiết")
        self.filter_button = ttk.Button(search_row, text="Bộ lọc", command=self._toggle_filters)
        self.filter_button.pack(side="right", padx=(8, 0))

        # Shown only while the details panel, which has the same actions, is hidden.
        self.selection_bar = ttk.Frame(search_row)
        self.buttons: dict[str, ttk.Button] = {}
        for key, label, command, style_name in (
            ("open", "Mở", self._open_selected, "Accent.TButton"),
            ("close", "Đóng", self._close_selected, "TButton"),
            ("workflow", "Quy trình", self._safe_workflow, "TButton"),
            ("edit", "Sửa", self._edit, "TButton"),
        ):
            btn = ttk.Button(self.selection_bar, text=label, command=command, style=style_name, width=-1)
            btn.pack(side="left", padx=(8, 0))
            self.buttons[key] = btn

        self.search_entry = ttk.Entry(search_row, textvariable=self.search_var)
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.search_hint = ttk.Label(
            self.search_entry,
            text="  Tìm theo tên, email, nhóm, thẻ hoặc ghi chú (Ctrl+F)",
            style="Placeholder.TLabel",
            cursor="xterm",
        )
        self.search_hint.bind("<Button-1>", lambda _event: self.search_entry.focus_set())
        self.clear_search_button = ttk.Button(
            self.search_entry, text="✕", style="CardIcon.TButton", command=self._clear_search
        )
        self.clear_search_button.configure(padding=(4, 3))
        self.search_var.trace_add("write", lambda *_args: self._on_search_changed())
        self.search_entry.bind("<FocusIn>", lambda _event: self._update_search_hint())
        self.search_entry.bind("<FocusOut>", lambda _event: self._update_search_hint(focused=False))
        self.search_entry.bind("<Escape>", lambda _event: self._clear_search())
        self.search_entry.bind("<Down>", lambda _event: self._focus_list())

        self.filter_panel = ttk.Frame(main_area)
        self._filter_anchor = search_row
        self._filter_defaults = (
            (self.group_var, "Tất cả nhóm"),
            (self.platform_filter_var, "Tất cả nền tảng"),
            (self.status_filter_var, "Tất cả trạng thái"),
            (self.account_status_filter_var, "Tất cả nick"),
        )

        def _filter_box(variable: tk.StringVar, values: list[str], width: int) -> ttk.Combobox:
            box = ttk.Combobox(self.filter_panel, textvariable=variable, values=values, state="readonly", width=width)
            box.pack(side="left", padx=(0, 8))
            box.bind("<<ComboboxSelected>>", lambda _event: self._refresh())
            return box

        self.group_box = _filter_box(self.group_var, ["Tất cả nhóm"], 16)
        self.platform_box = _filter_box(
            self.platform_filter_var,
            ["Tất cả nền tảng", "Facebook", "TikTok", "YouTube", "Shopee", "Google", "Khác"],
            16,
        )
        self.status_box = _filter_box(
            self.status_filter_var, ["Tất cả trạng thái", "Sẵn sàng", "Đang mở", "Cần chú ý", "Proxy lỗi"], 16
        )
        self.account_status_box = _filter_box(
            self.account_status_filter_var, ["Tất cả nick", *account_vault.ACCOUNT_STATUSES], 14
        )
        ttk.Button(self.filter_panel, text="Xóa bộ lọc", style="Ghost.TButton", command=self._clear_filters).pack(
            side="left"
        )

        # The details panel is packed first: the list takes whatever width is left.
        self.workspace = ttk.Frame(main_area)
        self.workspace.pack(fill="both", expand=True)
        self.inspector = ui_components.ProfileInspector(
            self.workspace,
            on_open=self._inspector_open_or_close,
            on_edit=self._edit,
            on_close=lambda: self._set_inspector_visible(False),
            on_copy_2fa=self._copy_2fa,
            on_more=self._show_more_menu,
        )
        self.inspector.pack(side="right", fill="y", padx=(12, 0))

        self.tree_card = ttk.Frame(self.workspace, style="Card.TFrame", padding=1)
        self.tree_card.pack(side="left", fill="both", expand=True)
        columns = ("name", "accounts", "group", "platform", "proxy", "geo", "last", "status")
        self._column_labels = {
            "name": "Hồ sơ",
            "accounts": "Tài khoản",
            "group": "Nhóm / Thẻ",
            "platform": "Nền tảng",
            "proxy": "Proxy",
            "geo": "IP / Khu vực",
            "last": "Mở lần cuối",
            "status": "Trạng thái",
        }
        self._column_widths = {
            "name": 165,
            "accounts": 180,
            "group": 130,
            "platform": 90,
            "proxy": 120,
            "geo": 120,
            "last": 100,
            "status": 95,
        }
        self._visible_columns: tuple[str, ...] = ()
        self.tree = ttk.Treeview(
            self.tree_card, columns=columns, show="tree headings", selectmode="extended", height=6, style="Borderless.Treeview"
        )
        self.tree.column("#0", width=ui_icons.scaled(self, 38), minwidth=30, stretch=False)
        for column in columns:
            self.tree.heading(
                column,
                text=self._column_labels[column],
                anchor="w",
                command=lambda col=column: self._sort_by_column(col),
            )
            self.tree.column(column, width=self._column_widths[column], minwidth=60, anchor="w")
        scrollbar = ttk.Scrollbar(self.tree_card, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Double-1>", self._on_tree_double_click)
        self.tree.bind("<Return>", lambda _event: self._open_selected())
        self.tree.bind("<F2>", lambda _event: self._edit())
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._update_buttons())
        self.tree.bind("<Button-3>", self._show_context_menu)
        self.tree.bind("<Configure>", lambda event: self._fit_columns(event.width))
        self.theme_manager.configure_treeview(self.tree)

        self.empty_state = ttk.Frame(self.tree_card, style="Surface.TFrame", padding=16)
        self.empty_title = ttk.Label(self.empty_state, style="CardTitle.TLabel")
        self.empty_title.pack()
        self.empty_hint = ttk.Label(self.empty_state, style="KpiLabel.TLabel", justify="center")
        self.empty_hint.pack(pady=(4, 12))
        self.empty_button = ttk.Button(self.empty_state)
        self.empty_button.pack()

        for sequence, action in (("f", self._focus_search), ("n", self._shortcut_add)):
            for key in (sequence, sequence.upper()):
                self.bind(f"<Control-{key}>", lambda _event, run=action: run())

        self._build_menus()
        self._paint_icons()
        self._update_search_hint(focused=False)
        self._apply_telemetry_colors()
        self._update_buttons()

    def _paint_icons(self) -> None:
        """Draw icons and status dots in the colours of the current theme."""
        ui_components.set_button_icon(self.add_button, "add", 14)
        ui_components.set_button_icon(self.more_button, "more", 14)
        ui_components.set_button_icon(self.filter_button, "filter", 14)
        ui_components.set_button_icon(self.inspector_toggle_button, "panel", 16, icon_only=True)
        ui_components.set_button_icon(self.clear_search_button, "close", 10, icon_only=True)
        moon_or_sun = "sun" if self.theme_manager.mode == "dark" else "moon"
        ui_components.set_button_icon(self.theme_toggle_button, moon_or_sun, 16, icon_only=True)
        p = self.theme_manager.palette
        self.search_hint.configure(
            image=ui_icons.icon(self, "search", 14, p["muted_fg"]) or "", compound="left"
        )
        self._status_dots = {
            tag: ui_icons.dot(self, 9, p[token])
            for tag, token in (
                ("running", "success"),
                ("proxy_error", "danger_fg"),
                ("attention", "warning"),
                ("ready", "disabled_fg"),
            )
        }

    def _fit_columns(self, width: int) -> None:
        """Show as many columns as fit; the most useful ones come first."""
        room = width - int(self.tree.column("#0", "width"))
        chosen: set[str] = set()
        for column in ("name", "status", "accounts", "group", "last", "proxy", "platform", "geo"):
            needed = ui_icons.scaled(self, self._column_widths[column])
            if chosen and needed > room:
                break
            chosen.add(column)
            room -= needed
        visible = tuple(column for column in self._column_labels if column in chosen)
        if visible == self._visible_columns:
            return
        self._visible_columns = visible
        self.tree.configure(displaycolumns=visible)
        spare = max(0, room) // len(visible)
        for column in visible:
            self.tree.column(column, width=ui_icons.scaled(self, self._column_widths[column]) + spare)

    def _on_tree_double_click(self, event: tk.Event) -> None:
        # A double click on a heading sorts twice; it must not also open a browser.
        if self.tree.identify_row(event.y):
            self._open_selected()

    def _focus_search(self) -> str:
        self.search_entry.focus_set()
        self.search_entry.selection_range(0, "end")
        return "break"

    def _shortcut_add(self) -> str:
        self.add_button.invoke()
        return "break"

    def _focus_list(self) -> str:
        rows = self.tree.get_children()
        if rows:
            target = self._selected_id() or rows[0]
            self.tree.focus_set()
            self.tree.focus(target)
            self.tree.selection_set(target)
        return "break"

    def _clear_search(self) -> None:
        self.search_var.set("")

    def _on_search_changed(self) -> None:
        self._update_search_hint(focused=self.focus_get() is self.search_entry)
        self._refresh()

    def _update_search_hint(self, focused: bool = True) -> None:
        has_text = bool(self.search_var.get())
        if has_text or focused:
            self.search_hint.place_forget()
        else:
            self.search_hint.place(x=8, rely=0.5, anchor="w")
        if has_text:
            self.clear_search_button.place(relx=1.0, x=-4, rely=0.5, anchor="e")
        else:
            self.clear_search_button.place_forget()

    def _toggle_filters(self) -> None:
        if self.filter_panel.winfo_manager():
            self.filter_panel.pack_forget()
        else:
            self.filter_panel.pack(fill="x", pady=(0, 10), after=self._filter_anchor)

    def _clear_filters(self) -> None:
        for variable, default in self._filter_defaults:
            variable.set(default)
        self.search_var.set("")
        self._refresh()

    def _update_filter_state(self, shown: int) -> None:
        """Keep chips, filter count and the empty-list message in step with the filters."""
        active = sum(variable.get() != default for variable, default in self._filter_defaults)
        self.filter_button.configure(text=f"Bộ lọc ({active})" if active else "Bộ lọc")
        chip = {
            "Tất cả trạng thái": "total",
            "Đang mở": "running",
            "Proxy lỗi": "proxy_error",
            "Cần chú ý": "attention",
        }.get(self.status_filter_var.get())
        self.kpi_strip.set_active(chip)
        if shown:
            self.empty_state.place_forget()
            return
        if active or self.search_var.get().strip():
            self.empty_title.configure(text="Không có hồ sơ nào khớp")
            self.empty_hint.configure(text="Thử từ khóa khác hoặc bỏ bớt bộ lọc.")
            self.empty_button.configure(text="Xóa bộ lọc", style="TButton", command=self._clear_filters, state="normal")
        else:
            self.empty_title.configure(text="Chưa có hồ sơ nào")
            self.empty_hint.configure(text="Mỗi hồ sơ là một trình duyệt riêng, có cookie và vân tay riêng.")
            self.empty_button.configure(
                text="Thêm hồ sơ đầu tiên",
                style="Accent.TButton",
                command=self._add,
                state="normal" if self._can("profile.create") else "disabled",
            )
        self.empty_state.place(relx=0.5, rely=0.5, anchor="center")

    def _build_menus(self) -> None:
        self.more_menu = tk.Menu(self, tearoff=0)
        self._more_menu_indices: dict[str, int] = {}

        def _add_more(key: str | None, label: str, command=None) -> None:
            if key is None:
                self.more_menu.add_separator()
                return
            self.more_menu.add_command(label=label, command=command)
            idx = self.more_menu.index("end")
            if idx is not None:
                self._more_menu_indices[key] = int(idx)

        _add_more("open", "Mở trình duyệt", self._open_selected)
        _add_more("close", "Đóng và lưu", self._close_selected)
        _add_more("edit", "Sửa hồ sơ", self._edit)
        _add_more("workflow", "Quy trình", self._safe_workflow)
        _add_more(None, "")
        _add_more("quick", "Hồ sơ nhanh", self._quick_add)
        _add_more("disposable", "Phiên 1 lần (Tự hủy)", self._open_disposable_session)
        _add_more("open_automation", "Mở kèm tự động hóa (cổng CDP)", self._open_selected_for_automation)
        _add_more("open_tile", "Mở đã chọn & Xếp lưới", self._open_and_tile_selected)
        _add_more("import", "Nhập Excel / CSV", self._import_profiles)
        _add_more("export", "Xuất Excel / CSV", self._export_profiles)
        _add_more("template", "Mẫu nhập Excel", self._open_import_template)
        _add_more("bookmarks", "Bookmark mặc định", self._default_bookmarks)
        _add_more(None, "")
        _add_more("bulk", "Sắp xếp lô", self._bulk_organize)
        _add_more("running_manager", "Cửa sổ đang chạy (0)", self._running_manager)
        _add_more(None, "")
        _add_more("scan_accounts", "Quét tài khoản (Tất cả)", self._scan_accounts_offline)
        _add_more("deep_scan_accounts", "Quét sâu tài khoản (CDP)", self._deep_scan_selected_accounts)
        _add_more("rename_with_accounts", "Gắn tên tài khoản vào tên Profile", self._rename_profiles_with_accounts)
        _add_more("clean_caches", "Dọn cache trình duyệt (giải phóng GB)", self._clean_profile_caches_ui)
        _add_more("diversify_fp", "Đa dạng hóa phần cứng (FP)", self._diversify_fingerprints_ui)
        _add_more("clear_errors", "Xóa lỗi cũ trên danh sách", self._clear_stale_errors_ui)
        _add_more("test", "Kiểm tra proxy", self._test_profile_proxy)
        _add_more("copy_2fa", "Copy 2FA (OTP)", self._copy_2fa)
        _add_more("authenticator_2fa", "2FA Authenticator (Quản lý OTP)", self._open_authenticator)
        _add_more("notify_settings", "Thông báo Telegram / Webhook", self._open_notifications)
        _add_more("clone", "Nhân bản cấu hình", self._clone)
        _add_more("import_cookies", "Nhập Cookie", self._import_cookies)
        _add_more("export_cookies", "Xuất Cookie", self._export_cookies)
        _add_more("backup", "Sao lưu hồ sơ", self._backup)
        _add_more("pin", "Ghim / Bỏ ghim", self._toggle_pin)
        _add_more("protect", "Bảo vệ PIN", self._profile_pin)
        _add_more("folder", "Mở thư mục", self._open_folder)
        _add_more(None, "")
        _add_more("delete", "Xóa hồ sơ", self._delete)

        self.context_menu = tk.Menu(self, tearoff=0)
        self._context_menu_indices: dict[str, int] = {}

        def _add_ctx(key: str | None, label: str, command=None) -> None:
            if key is None:
                self.context_menu.add_separator()
                return
            self.context_menu.add_command(label=label, command=command)
            idx = self.context_menu.index("end")
            if idx is not None:
                self._context_menu_indices[key] = int(idx)

        _add_ctx("open", "Mở trình duyệt", self._open_selected)
        _add_ctx("open_automation", "Mở kèm tự động hóa (cổng CDP)", self._open_selected_for_automation)
        _add_ctx("open_tile", "Mở đã chọn & Xếp lưới", self._open_and_tile_selected)
        _add_ctx("close", "Đóng & lưu", self._close_selected)
        _add_ctx("workflow", "Quy trình", self._safe_workflow)
        _add_ctx(None, "")
        _add_ctx("edit", "Sửa hồ sơ", self._edit)
        _add_ctx("copy_2fa", "Copy 2FA (OTP)", self._copy_2fa)
        _add_ctx("authenticator_2fa", "Mở 2FA Authenticator", self._open_authenticator)
        _add_ctx("scan_accounts", "Quét tài khoản (Nhanh)", self._scan_selected_accounts_offline)
        _add_ctx("deep_scan_accounts", "Quét sâu tài khoản (CDP)", self._deep_scan_selected_accounts)
        _add_ctx("rename_with_accounts", "Gắn tên tài khoản vào tên Profile", self._rename_profiles_with_accounts)
        _add_ctx("clone", "Nhân bản cấu hình", self._clone)
        _add_ctx("test", "Kiểm tra proxy", self._test_profile_proxy)
        _add_ctx("pin", "Ghim / Bỏ ghim", self._toggle_pin)
        _add_ctx(None, "")
        _add_ctx("import_cookies", "Nhập Cookie", self._import_cookies)
        _add_ctx("export_cookies", "Xuất Cookie", self._export_cookies)
        _add_ctx("backup", "Sao lưu", self._backup)
        _add_ctx("protect", "Bảo vệ PIN", self._profile_pin)
        _add_ctx("folder", "Mở thư mục", self._open_folder)
        _add_ctx(None, "")
        _add_ctx("delete", "Xóa hồ sơ", self._delete)

        self.theme_manager.theme_widget_tree(self.more_menu)
        self.theme_manager.theme_widget_tree(self.context_menu)

    def _toggle_theme(self) -> None:
        self.theme_manager.toggle(self)
        self._apply_app_styles()
        with contextlib.suppress(Exception):
            self.theme_manager.save_preference()
        self.theme_manager.configure_treeview(self.tree)
        p = self.theme_manager.palette
        self.sidebar.apply_palette(p)
        self.kpi_strip.apply_palette(p)
        self.inspector.apply_palette(p)
        self.theme_manager.theme_widget_tree(self.more_menu)
        self.theme_manager.theme_widget_tree(self.context_menu)
        for child in self.winfo_children():
            if isinstance(child, tk.Toplevel):
                self.theme_manager.theme_widget_tree(child)
        self.theme_toggle_button.configure(text=self._theme_toggle_label())
        self._paint_icons()
        self._refresh()
        self._apply_telemetry_colors()

    def _on_nav_select(self, key: str) -> None:
        handlers = {
            "profiles": lambda: None,
            "ops_dashboard": self._open_ops_dashboard,
            "proxies": self._proxy_manager,
            "extensions": self._open_extensions,
            "synchronizer": self._open_synchronizer,
            "local_api": self._open_api_dialog,
            "workflow": self._safe_workflow,
            "authenticator_2fa": self._open_authenticator,
            "warmup_queue": self._open_warmup_queue,
            "content_hub": self._open_content_hub,
            "social_hub": self._open_social_hub,
            "backup": self._backup_center,
            "cloud_sync": self._open_cloud_sync,
            "snapshots": self._snapshots,
            "preflight": self._preflight_center,
            "health": self._data_health,
            "fingerprint": self._fingerprint_report,
            "update": self._update_browser,
            "audit": self._activity,
            "trash": self._trash,
            "users": self._users,
            "account": self._account,
            "logout": self._logout,
        }
        handler = handlers.get(key)
        if handler is not None:
            handler()
        if key != "profiles" and hasattr(self, "sidebar") and self.winfo_exists():
            with contextlib.suppress(tk.TclError):
                self.sidebar.set_active("profiles")

    def _on_kpi_filter(self, key: str) -> None:
        mapping = {
            "total": "Tất cả trạng thái",
            "running": "Đang mở",
            "proxy_error": "Proxy lỗi",
            "attention": "Cần chú ý",
        }
        target = mapping.get(key, "Tất cả trạng thái")
        self.status_filter_var.set(target)
        self._refresh()

    def _sort_by_column(self, column: str) -> None:
        if self._sort_column == column:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_column = column
            self._sort_reverse = False
        for col, base_label in self._column_labels.items():
            if col == self._sort_column:
                arrow = " ▼" if self._sort_reverse else " ▲"
                self.tree.heading(col, text=f"{base_label}{arrow}")
            else:
                self.tree.heading(col, text=base_label)
        self._refresh()

    def _sort_key_for_profile(self, profile: dict, column: str) -> tuple:
        if column == "name":
            return _natural_sort_key(profile.get("name", ""))
        if column == "accounts":
            return ((profile.get("detected_summary") or "").lower(), _natural_sort_key(profile.get("name", "")))
        if column == "group":
            return (profile.get("group", "").lower(), _natural_sort_key(profile.get("name", "")))
        if column == "platform":
            return (profile.get("platform", "").lower(), _natural_sort_key(profile.get("name", "")))
        if column == "proxy":
            return (core.mask_proxy(self._profile_proxy(profile).get("proxy_server", "")).lower(), _natural_sort_key(profile.get("name", "")))
        if column == "geo":
            health = self._profile_proxy(profile).get("health", {})
            return (f"{health.get('country_code', '')} {health.get('ip', '')}".strip().lower(), _natural_sort_key(profile.get("name", "")))
        if column == "last":
            return (profile.get("last_opened_at", ""), _natural_sort_key(profile.get("name", "")))
        if column == "status":
            return (self._profile_status(profile).lower(), _natural_sort_key(profile.get("name", "")))
        return _natural_sort_key(profile.get("name", ""))

    def _set_inspector_visible(self, visible: bool) -> None:
        self._inspector_visible = bool(visible)
        if self._inspector_visible:
            self.inspector.set_collapsed(False)
            if not self.inspector.winfo_manager():
                self.inspector.pack(side="right", fill="y", padx=(12, 0), before=self.tree_card)
            self.selection_bar.pack_forget()
            self._update_inspector()
        else:
            self.inspector.set_collapsed(True)
            self.inspector.pack_forget()
            self.selection_bar.pack(side="right", before=self.search_entry)

    def _toggle_inspector(self) -> None:
        self._set_inspector_visible(not self._inspector_visible)

    def _inspector_open_or_close(self) -> None:
        profile_id = self._selected_id()
        running = bool(profile_id and profile_id in self.workers and self.workers[profile_id].is_alive())
        if running:
            self._close_selected()
        else:
            self._open_selected()

    def _show_more_menu(self, anchor: tk.Misc | None = None) -> None:
        anchor = anchor or self.more_button
        x = anchor.winfo_rootx()
        y = anchor.winfo_rooty() + anchor.winfo_height() + 2
        try:
            self.more_menu.tk_popup(x, y)
        finally:
            self.more_menu.grab_release()

    def _show_context_menu(self, event: tk.Event) -> None:
        row_id = self.tree.identify_row(event.y)
        if row_id and row_id not in self.tree.selection():
            self.tree.selection_set(row_id)
            self.tree.focus(row_id)
            self._update_buttons()
        try:
            self.context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.context_menu.grab_release()

    def _can(self, permission: str) -> bool:
        return permission in self.permissions

    def _require(self, permission: str) -> bool:
        if self._can(permission):
            return True
        messagebox.showerror(
            "Không có quyền",
            "Vai trò hiện tại không được phép thực hiện thao tác này.",
            parent=self,
        )
        core.audit("rbac.denied", detail=permission, status="denied")
        return False

    def _selected_id(self) -> str | None:
        selection = self.tree.selection()
        return selection[0] if selection else None

    def _selected_profile(self) -> dict | None:
        profile_id = self._selected_id()
        return self.store.get(profile_id) if profile_id else None

    def _profile_proxy(self, profile: dict) -> dict:
        return core.resolve_profile_proxy(profile, self.proxy_store)

    def _authorize_profile(self, profile: dict, purpose: str) -> bool:
        pin_hash = profile.get("pin_hash", "")
        if not pin_hash or profile["id"] in self.unlocked_profiles:
            return True
        pin = simpledialog.askstring(
            "Hồ sơ được bảo vệ",
            f"Nhập PIN để {purpose} “{profile.get('name')}”:",
            show="•",
            parent=self,
        )
        if pin is None:
            return False
        if not core.verify_profile_pin(pin, pin_hash):
            core.audit(
                "profile.pin_failed",
                profile_id=profile["id"],
                profile_name=profile.get("name", ""),
                detail=purpose,
                status="denied",
            )
            messagebox.showerror("PIN không đúng", "Không thể mở khóa hồ sơ.", parent=self)
            return False
        self.unlocked_profiles.add(profile["id"])
        core.audit(
            "profile.unlock",
            profile_id=profile["id"],
            profile_name=profile.get("name", ""),
            detail=purpose,
        )
        return True

    def _profile_status(self, profile: dict) -> str:
        profile_id = profile["id"]
        state = self.runtime_state.get(profile_id)
        if state:
            return state
        proxy_item = self._profile_proxy(profile)
        if core.build_proxy(proxy_item):
            health = proxy_item.get("health", {})
            if health.get("error"):
                return "Proxy lỗi"
            if health.get("ip_changed") or not health.get("ok") or core.geo_warnings(profile, health):
                return "Cần chú ý"
        if profile.get("last_error"):
            return "Cần chú ý"
        return "Sẵn sàng"

    def _status_tag(self, status: str) -> str:
        if status in {"Đang mở", "Đang chạy", "Đang đóng"}:
            return "running"
        if status == "Proxy lỗi":
            return "proxy_error"
        if status == "Cần chú ý":
            return "attention"
        return "ready"

    def _filtered_profiles(self) -> list[dict]:
        query = self.search_var.get().strip().lower()
        group_filter = self.group_var.get()
        platform_filter = self.platform_filter_var.get()
        status_filter = self.status_filter_var.get()
        account_status_filter = self.account_status_filter_var.get()
        result = []
        for profile in self.store.profiles:
            if self.assigned_profile_ids is not None and profile["id"] not in self.assigned_profile_ids:
                continue
            searchable = " ".join(
                [
                    profile.get("name", ""),
                    profile.get("platform", ""),
                    profile.get("group", ""),
                    " ".join(profile.get("tags", [])),
                    profile.get("notes", ""),
                    profile.get("account_username", ""),
                    profile.get("account_email", ""),
                    profile.get("account_status", ""),
                    profile.get("channel_url", ""),
                    profile.get("detected_summary", ""),
                    profile.get("detected_searchable", ""),
                ]
            ).lower()
            status = self._profile_status(profile)
            if query and query not in searchable:
                continue
            if group_filter != "Tất cả nhóm" and profile.get("group") != group_filter:
                continue
            if platform_filter != "Tất cả nền tảng":
                prof_platform = (profile.get("platform") or "Khác").strip()
                if prof_platform.casefold() != platform_filter.casefold():
                    continue
            if status_filter != "Tất cả trạng thái":
                if status_filter == "Đang mở":
                    if status not in {"Đang mở", "Đang chạy", "Đang đóng"}:
                        continue
                elif status != status_filter:
                    continue
            if account_status_filter != "Tất cả nick":
                acc_status = (profile.get("account_status") or "Đang nuôi").strip()
                if acc_status.casefold() != account_status_filter.casefold():
                    continue
            result.append(profile)
        if self._sort_column:
            return sorted(
                result,
                key=lambda item: self._sort_key_for_profile(item, self._sort_column or "name"),
                reverse=self._sort_reverse,
            )
        return sorted(result, key=_default_profile_sort_key)

    def _refresh(self, keep: str | None = None) -> None:
        selected = keep or self._selected_id()
        visible_base = [
            profile
            for profile in self.store.profiles
            if self.assigned_profile_ids is None or profile["id"] in self.assigned_profile_ids
        ]
        groups = sorted({profile.get("group", "Cá nhân") for profile in visible_base})
        self.group_box.configure(values=["Tất cả nhóm", *groups])
        if self.group_var.get() not in ["Tất cả nhóm", *groups]:
            self.group_var.set("Tất cả nhóm")

        for item in self.tree.get_children():
            self.tree.delete(item)
        for index, profile in enumerate(self._filtered_profiles()):
            proxy_item = self._profile_proxy(profile)
            health = proxy_item.get("health", {})
            geo = " · ".join(value for value in (health.get("ip"), health.get("country_code")) if value) or "—"
            group_tags = profile.get("group", "Cá nhân")
            if profile.get("tags"):
                group_tags += " · " + ", ".join(profile["tags"][:2])
            name = ("★ " if profile.get("pinned") else "") + profile.get("name", "Chưa đặt tên")
            raw_summary = str(profile.get("detected_summary") or "").strip()
            has_detected = bool(profile.get("detected_accounts"))
            accounts_display = (
                (raw_summary if has_detected else "")
                or str(profile.get("account_email") or "").strip()
                or str(profile.get("account_username") or "").strip()
                or raw_summary
                or ""
            )
            if str(profile.get("account_2fa_secret") or "").strip():
                accounts_display = f"{accounts_display} · [2FA]" if accounts_display else "[2FA]"
            elif not accounts_display:
                accounts_display = "—"
            status_text = self._profile_status(profile)
            stripe_tag = "even" if index % 2 == 0 else "odd"
            self.tree.insert(
                "",
                "end",
                iid=profile["id"],
                image=self._status_dots[self._status_tag(status_text)],
                values=(
                    name,
                    accounts_display,
                    group_tags,
                    profile.get("platform", "Khác"),
                    core.mask_proxy(proxy_item.get("proxy_server", "")),
                    geo,
                    friendly_time(profile.get("last_opened_at", "")),
                    status_text,
                ),
                tags=(stripe_tag, "ready"),
            )
        self._update_filter_state(len(self.tree.get_children()))
        if selected and self.tree.exists(selected):
            self.tree.selection_set(selected)
            self.tree.focus(selected)
        self._update_metrics()
        self._update_buttons()

    def _update_metrics(self) -> None:
        visible_profiles = [
            profile
            for profile in self.store.profiles
            if self.assigned_profile_ids is None or profile["id"] in self.assigned_profile_ids
        ]
        statuses = [self._profile_status(profile) for profile in visible_profiles]
        counts = {
            "total": len(statuses),
            "running": sum(status in {"Đang mở", "Đang chạy", "Đang đóng"} for status in statuses),
            "proxy_error": statuses.count("Proxy lỗi"),
            "attention": statuses.count("Cần chú ý"),
        }
        self.kpi_strip.update_counts(counts)
        running_count = sum(worker.is_alive() for worker in self.workers.values())
        running_idx = self._more_menu_indices.get("running_manager")
        if running_idx is not None:
            self.more_menu.entryconfigure(running_idx, label=f"Cửa sổ đang chạy ({running_count})")

    def _update_inspector(self) -> None:
        if not hasattr(self, "inspector"):
            return
        profile = self._selected_profile()
        if profile is None:
            self.inspector.set_profile(None)
            return
        status = self._profile_status(profile)
        proxy_item = self._profile_proxy(profile)
        proxy_server = str(proxy_item.get("proxy_server") or "").strip()
        if proxy_server:
            proxy_name = str(proxy_item.get("name") or "").strip()
            masked = core.mask_proxy(proxy_server)
            proxy_label = f"{proxy_name} ({masked})" if proxy_name else masked
        else:
            proxy_label = "Trực tiếp (Không proxy)"
        health = proxy_item.get("health", {})
        geo_parts = [
            str(health.get("ip") or "").strip(),
            str(health.get("country_code") or "").strip(),
            str(profile.get("locale") or "").strip(),
            str(profile.get("timezone") or "").strip(),
        ]
        geo_label = " • ".join(part for part in geo_parts if part) or "Tự động"
        self.inspector.set_profile(
            profile,
            status=status,
            proxy_label=proxy_label,
            geo_label=geo_label,
        )

    def _update_buttons(self) -> None:
        profile_id = self._selected_id()
        running = bool(profile_id and profile_id in self.workers and self.workers[profile_id].is_alive())
        self.add_button.configure(state="normal" if self._can("profile.create") else "disabled")
        self.buttons["open"].configure(
            state="normal" if profile_id and not running and self._can("profile.open") else "disabled"
        )
        self.buttons["close"].configure(
            state="normal" if running and self._can("profile.open") else "disabled"
        )
        permission_map = {
            "edit": "profile.edit",
            "clone": "profile.clone",
            "pin": "profile.edit",
            "backup": "profile.backup",
            "import_cookies": "profile.edit",
            "export_cookies": "profile.view",
            "protect": "profile.pin",
            "delete": "profile.delete",
            "folder": "profile.folder",
            "test": "profile.open",
            "workflow": "profile.open",
        }
        action_states: dict[str, bool] = {
            "open": bool(profile_id and not running and self._can("profile.open")),
            "open_automation": bool(profile_id and not running and self._can("profile.open")),
            "open_tile": bool(self.tree.selection() and self._can("profile.open")),
            "disposable": self._can("profile.open"),
            "close": bool(running and self._can("profile.open")),
            "quick": self._can("profile.create"),
            "import": self._can("profile.create"),
            "export": self._can("profile.view"),
            "template": self._can("profile.create"),
            "bookmarks": self._can("profile.edit"),
            "bulk": self._can("profile.edit"),
            "running_manager": True,
            "scan_accounts": self._can("profile.view"),
            "deep_scan_accounts": bool(profile_id and self._can("profile.view")),
            "rename_with_accounts": bool(self.tree.selection() and not running and self._can("profile.edit")),
            "clean_caches": self._can("profile.edit"),
            "diversify_fp": self._can("profile.edit"),
            "clear_errors": self._can("profile.edit"),
        }
        for key, permission in permission_map.items():
            enabled = bool(profile_id and self._can(permission))
            if key == "workflow":
                any_selected_running = any(
                    (pid in self.workers and self.workers[pid].is_alive())
                    for pid in self.tree.selection()
                )
                enabled = bool((running or any_selected_running) and self._can(permission))
            if key in {"edit", "clone", "pin", "backup", "protect", "delete"} and running:
                enabled = False
            action_states[key] = enabled
            if key in self.buttons:
                self.buttons[key].configure(state="normal" if enabled else "disabled")

        selected_prof = self.store.get(profile_id) if profile_id else None
        has_2fa = bool(selected_prof and str(selected_prof.get("account_2fa_secret") or "").strip())
        action_states["copy_2fa"] = bool(has_2fa and self._can("profile.open"))

        for key, idx in self._more_menu_indices.items():
            state = "normal" if action_states.get(key, True) else "disabled"
            self.more_menu.entryconfigure(idx, state=state)
        for key, idx in self._context_menu_indices.items():
            state = "normal" if action_states.get(key, True) else "disabled"
            self.context_menu.entryconfigure(idx, state=state)
        self._update_inspector()

    def _safe_workflow(self) -> None:
        selected_ids = list(self.tree.selection())
        running_targets: list[tuple[dict, BrowserWorker]] = []
        for pid in selected_ids:
            prof = self.store.get(pid)
            w = self.workers.get(pid)
            if prof and w and w.is_alive():
                running_targets.append((prof, w))

        if not running_targets:
            messagebox.showinfo("Hồ sơ chưa mở", "Hãy mở ít nhất 1 hồ sơ trước khi chạy quy trình.", parent=self)
            return

        for prof, worker in running_targets:
            if not worker.can_automate:
                self._offer_control_reopen(prof, worker)
                return

        first_prof, first_worker = running_targets[0]
        title_name = first_prof.get("name", "")
        dialog = SafeWorkflowDialog(
            self,
            title_name,
            batch_count=len(running_targets),
            target_profile=first_prof,
            debug_port=first_worker.debug_port,
            ws_endpoint=first_worker.ws_endpoint,
        )
        self.wait_window(dialog)
        if not dialog.result:
            return

        steps = dialog.result
        var_rows = dialog.variables_rows
        if len(running_targets) == 1:
            prof, worker = running_targets[0]
            row_vars = var_rows[0] if var_rows else None
            worker.submit_workflow(steps, variables=row_vars)
            core.audit(
                "workflow.single_profile",
                profile_id=prof["id"],
                profile_name=prof.get("name", ""),
                detail=f"{len(steps)} bước đã xác nhận",
            )
            self.status_var.set(f"Đã gửi quy trình {len(steps)} bước cho “{prof.get('name', '')}”")
            return

        # Batch Workflow Runner bounded by resource_guard
        guard = core.resource_guard(len(running_targets), core.system_resource_status())
        max_conc = max(1, min(4, int(guard.get("recommended_max_active") or 2)))

        def _submit_one(pid: str, wf_steps: list[dict], row_vars: dict | None) -> dict:
            w = self.workers.get(pid)
            if not w or not w.is_alive():
                return {"ok": False, "error": "Worker stopped"}
            w.submit_workflow(wf_steps, variables=row_vars)
            return {"ok": True}

        target_ids = [prof["id"] for prof, _w in running_targets]
        res = workflow_core.run_batch_workflow(
            target_ids,
            steps,
            _submit_one,
            variables_rows=var_rows or None,
            max_concurrency=max_conc,
        )
        core.audit(
            "workflow.batch",
            detail=f"{res['succeeded']}/{res['total']} hồ sơ (max_concurrency={max_conc})",
        )
        self.status_var.set(f"Batch Workflow: đã gửi cho {res['succeeded']}/{res['total']} hồ sơ")

    def _add(self, preset: dict | None = None) -> None:
        if not self._require("profile.create"):
            return
        dialog = ProfileDialog(self, self.proxy_store, preset=preset)
        self.wait_window(dialog)
        if dialog.result:
            profile = self.store.upsert(dialog.result)
            folder = core.profile_folder(profile["id"])
            folder.mkdir(parents=True, exist_ok=True)
            core.sync_profile_bookmarks(folder, profile.get("bookmarks") or None)
            core.audit(
                "profile.create",
                profile_id=profile["id"],
                profile_name=profile["name"],
                detail=f"Seed {profile['fingerprint_seed']}",
            )
            self._refresh(profile["id"])
            self.status_var.set(f"Đã tạo “{profile['name']}” với danh tính cố định")

    def _quick_add(self) -> None:
        if not self._require("profile.create"):
            return
        picker = TemplateDialog(self)
        self.wait_window(picker)
        if picker.result:
            self._add(picker.result)

    def _default_bookmarks(self) -> None:
        dialog = DefaultBookmarksDialog(self, self.store)
        self.wait_window(dialog)

    def _open_import_template(self) -> None:
        template = core.EXPORT_ROOT / "mau-nhap-ho-so-duzkbrowser.xlsx"
        try:
            if not template.exists():
                core.create_profile_template_xlsx(template)
            os.startfile(template)
        except Exception as exc:
            messagebox.showerror("Không thể mở mẫu Excel", str(exc), parent=self)

    def _import_profiles(self) -> None:
        if not self._require("profile.create"):
            return
        path = filedialog.askopenfilename(
            parent=self,
            title="Chọn danh sách hồ sơ Excel hoặc CSV",
            initialdir=core.APP_ROOT,
            filetypes=[("Excel", "*.xlsx"), ("CSV UTF-8", "*.csv"), ("Tất cả file", "*.*")],
        )
        if not path:
            return
        try:
            valid_rows, errors = core.parse_profile_file(
                Path(path),
                self.proxy_store.proxies,
                {profile.get("name", "") for profile in self.store.profiles},
            )
        except Exception as exc:
            messagebox.showerror("Không thể đọc danh sách", str(exc), parent=self)
            return
        dialog = ProfileImportPreviewDialog(
            self,
            valid_rows,
            errors,
            self.proxy_store.proxies,
        )
        self.wait_window(dialog)
        if not dialog.result:
            return
        created = self.store.create_many(dialog.result)
        for profile in created:
            core.profile_folder(profile["id"]).mkdir(parents=True, exist_ok=True)
        core.audit(
            "profile.import_file",
            detail=f"{len(created)} hồ sơ · {len(errors)} lỗi bỏ qua",
        )
        self._refresh(created[0]["id"] if created else None)
        messagebox.showinfo(
            "Nhập hoàn tất",
            f"Đã tạo {len(created)} hồ sơ mới."
            + (f"\nBỏ qua {len(errors)} dòng lỗi." if errors else ""),
            parent=self,
        )

    def _export_profiles(self) -> None:
        if not self._require("profile.view"):
            return
        core.EXPORT_ROOT.mkdir(parents=True, exist_ok=True)
        default_name = f"duzkbrowser-profiles-{datetime.now():%Y%m%d-%H%M}.xlsx"
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Xuất danh sách hồ sơ",
            initialdir=core.EXPORT_ROOT,
            initialfile=default_name,
            defaultextension=".xlsx",
            filetypes=[("Excel", "*.xlsx"), ("CSV UTF-8", "*.csv")],
        )
        if not path:
            return
        visible_profiles = [
            profile
            for profile in self.store.profiles
            if self.assigned_profile_ids is None
            or profile["id"] in self.assigned_profile_ids
        ]
        try:
            count = core.export_profile_inventory(
                Path(path),
                visible_profiles,
                self.proxy_store.proxies,
            )
        except Exception as exc:
            messagebox.showerror("Không thể xuất danh sách", str(exc), parent=self)
            return
        core.audit("profile.export_file", detail=f"{count} hồ sơ · {Path(path).name}")
        messagebox.showinfo(
            "Xuất hoàn tất",
            f"Đã xuất {count} hồ sơ.\n\nFile không chứa cookie, mật khẩu hoặc fingerprint seed.",
            parent=self,
        )

    def _bulk_organize(self) -> None:
        if not self._require("profile.edit"):
            return
        candidates = [
            profile
            for profile in self._filtered_profiles()
            if not (
                profile["id"] in self.workers
                and self.workers[profile["id"]].is_alive()
            )
        ]
        if not candidates:
            messagebox.showinfo(
                "Không có hồ sơ",
                "Bộ lọc hiện tại không có hồ sơ đang đóng để sắp xếp.",
                parent=self,
            )
            return
        dialog = BulkOrganizerDialog(self, candidates, self.proxy_store.proxies)
        self.wait_window(dialog)
        if not dialog.result:
            return
        updated = self.store.bulk_update_metadata(**dialog.result)
        core.audit(
            "profile.bulk_organize",
            detail=f"{len(updated)} hồ sơ",
        )
        self._refresh(updated[0]["id"] if updated else None)
        messagebox.showinfo(
            "Đã sắp xếp",
            f"Đã cập nhật {len(updated)} hồ sơ.\nFingerprint seed và dữ liệu phiên được giữ nguyên.",
            parent=self,
        )

    def _edit(self) -> None:
        if not self._require("profile.edit"):
            return
        profile = self.store.get(self._selected_id() or "")
        if not profile:
            return
        if not self._authorize_profile(profile, "sửa hồ sơ"):
            return
        dialog = ProfileDialog(self, self.proxy_store, profile=profile)
        self.wait_window(dialog)
        if dialog.result:
            self.store.upsert(dialog.result)
            core.audit(
                "profile.edit",
                profile_id=profile["id"],
                profile_name=profile.get("name", ""),
                detail="Giữ nguyên fingerprint seed",
            )
            self._refresh(profile["id"])
            self.status_var.set("Đã lưu thay đổi; fingerprint seed không đổi")

    def _clone(self) -> None:
        if not self._require("profile.clone"):
            return
        profile_id = self._selected_id()
        if not profile_id:
            return
        source = self.store.get(profile_id)
        if not source or not self._authorize_profile(source, "nhân bản cấu hình"):
            return
        profile = self.store.clone_config(profile_id)
        core.profile_folder(profile["id"]).mkdir(parents=True, exist_ok=True)
        core.audit(
            "profile.clone",
            profile_id=profile["id"],
            profile_name=profile["name"],
            detail=f"Seed mới {profile['fingerprint_seed']}",
        )
        self._refresh(profile["id"])
        self.status_var.set(f"Đã nhân bản cấu hình với seed mới {profile['fingerprint_seed']}")

    def _toggle_pin(self) -> None:
        if not self._require("profile.edit"):
            return
        profile = self.store.get(self._selected_id() or "")
        if profile:
            if not self._authorize_profile(profile, "thay đổi trạng thái ghim"):
                return
            profile["pinned"] = not profile.get("pinned", False)
            self.store.save()
            self._refresh(profile["id"])

    def _delete(self) -> None:
        if not self._require("profile.delete"):
            return
        profile_id = self._selected_id()
        profile = self.store.get(profile_id or "")
        if not profile:
            return
        if not self._authorize_profile(profile, "xóa hồ sơ"):
            return
        if not messagebox.askyesno(
            "Xóa hồ sơ",
            f"Chuyển “{profile['name']}” vào thùng lưu trữ trên ổ D?\n\n"
            "Dữ liệu không bị xóa vĩnh viễn ngay.",
            parent=self,
        ):
            return
        destination = core.move_profile_to_trash(profile)
        self.store.remove(profile_id)
        self.unlocked_profiles.discard(profile_id)
        core.audit(
            "profile.trash",
            profile_id=profile_id,
            profile_name=profile.get("name", ""),
            detail=destination.name,
        )
        self._refresh()
        self.status_var.set("Đã chuyển hồ sơ vào thùng lưu trữ")

    def _proxy_manager(self) -> None:
        if not self._require("proxy.manage"):
            return
        dialog = ProxyManagerDialog(self, self.proxy_store)
        self.wait_window(dialog)
        self.proxy_store.load()
        self.proxy_store.proxies = self.proxy_store.items
        self._refresh()

    def _preflight_center(self) -> None:
        if not self._require("profile.view"):
            return
        profiles = self._filtered_profiles()
        if not profiles:
            messagebox.showinfo(
                "Không có hồ sơ",
                "Không có hồ sơ nào trong bộ lọc hiện tại.",
                parent=self,
            )
            return
        self.status_var.set("Đang kiểm tra trạng thái kỹ thuật…")
        info = core.system_diagnostics()
        report = core.preflight_profiles(
            profiles,
            self.proxy_store.proxies,
            system_info=info,
        )
        core.audit(
            "profile.preflight",
            detail=(
                f"Tổng {report['total']}; sẵn sàng {report['ready']}; "
                f"chú ý {report['attention']}; không nên mở {report['blocked']}"
            ),
        )
        PreflightDialog(self, profiles, self.proxy_store.proxies, info)
        self.status_var.set(
            f"Preflight: {report['ready']} sẵn sàng · "
            f"{report['attention']} cần chú ý · {report['blocked']} không nên mở"
        )

    def _test_profile_proxy(self) -> None:
        if not self._require("profile.open"):
            return
        profile = self.store.get(self._selected_id() or "")
        if not profile:
            return
        if not self._authorize_profile(profile, "kiểm tra proxy"):
            return
        proxy_item = self._profile_proxy(profile)
        if not core.build_proxy(proxy_item):
            messagebox.showinfo("Không dùng proxy", "Hồ sơ này đang dùng IP trực tiếp.", parent=self)
            return
        self.runtime_state[profile["id"]] = "Kiểm tra"
        self.status_var.set("Đang kiểm tra proxy…")
        self._refresh(profile["id"])

        def work():
            try:
                health = core.test_proxy(proxy_item)
                self.events.put(("health", profile["id"], health))
            except Exception as exc:
                self.events.put(("proxy_error", profile["id"], str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _open_selected(self) -> None:
        if not self._require("profile.open"):
            return
        profile = self.store.get(self._selected_id() or "")
        if profile:
            self._open_profile(profile)

    def _open_selected_for_automation(self) -> None:
        if not self._require("profile.open"):
            return
        for profile_id in list(self.tree.selection()):
            profile = self.store.get(profile_id)
            if profile and profile_id not in self.workers:
                self._open_profile(profile, automation=True)

    def _offer_control_reopen(self, profile: dict, worker: BrowserWorker) -> None:
        """Offer to reopen a normally opened profile with a control port."""
        profile_id = profile["id"]
        if not messagebox.askyesno(
            "Cần mở lại hồ sơ",
            f"“{profile.get('name', '')}” đang mở ở chế độ thường nên chức năng này chưa điều khiển được.\n\n"
            "Đóng và mở lại kèm cổng tự động hóa? Các tab đang mở sẽ đóng lại; "
            "hãy lưu nội dung đang nhập trước. Mở xong, bạn chạy lại chức năng này.",
            parent=self,
        ):
            return
        self.runtime_state[profile_id] = "Đang đóng"
        worker.stop()
        self._refresh(profile_id)

        def _reopen(attempts_left: int = 60) -> None:
            if self.closing or self._destroyed:
                return
            if profile_id in self.workers:
                if attempts_left:
                    self.after(500, _reopen, attempts_left - 1)
                else:
                    self.status_var.set("Hồ sơ chưa đóng xong, hãy mở lại bằng tay.")
                return
            current = self.store.get(profile_id)
            if current:
                self._open_profile(current, automation=True)

        self.after(500, _reopen)

    def _open_profile(
        self,
        profile: dict,
        *,
        recovery: bool = False,
        debug_port: int | None = None,
        via_api: bool = False,
        automation: bool = False,
    ) -> bool:
        profile_id = profile.get("id", "")
        if not profile_id or profile_id in self.workers or not self._can("profile.open"):
            return False
        purpose = "khôi phục phiên" if recovery else "mở trình duyệt"
        if not via_api and not self._authorize_profile(profile, purpose):
            return False
        system_info = core.system_diagnostics()
        guard = core.resource_guard(
            sum(worker.is_alive() for worker in self.workers.values()),
            system_info.get("resources"),
        )
        preflight = core.preflight_profile(
            profile,
            self.proxy_store.proxies,
            self.store.profiles,
            system_info=system_info,
        )
        critical = [
            issue["message"]
            for issue in preflight["issues"]
            if issue["level"] == "critical" and issue["code"] != "memory_critical"
        ]
        warnings = [
            issue["message"]
            for issue in preflight["issues"]
            if issue["level"] == "warning" and issue["code"] != "memory_low"
        ]
        if guard["level"] == "blocked":
            critical.insert(0, guard["message"])
        elif guard["level"] == "warning":
            warnings.insert(0, guard["message"])
        if critical:
            if not via_api:
                messagebox.showerror(
                    "Không nên mở hồ sơ",
                    "Preflight phát hiện vấn đề nghiêm trọng:\n\n"
                    + "\n".join(f"• {message}" for message in critical)
                    + "\n\nHãy xử lý trước khi mở.",
                    parent=self,
                )
            core.audit(
                "profile.preflight_blocked",
                profile_id=profile_id,
                profile_name=profile.get("name", ""),
                detail="; ".join(critical),
                status="blocked",
            )
            return False
        if warnings and not via_api and not messagebox.askyesno(
            "Khôi phục hồ sơ cần chú ý" if recovery else "Hồ sơ cần chú ý",
            f"Điểm preflight: {preflight['score']}/100\n\n"
            + "\n".join(f"• {message}" for message in warnings[:6])
            + "\n\nBạn vẫn muốn mở hồ sơ?",
            parent=self,
        ):
            return False
        proxy_item = self._profile_proxy(profile)
        # The control port has no password: any program on this PC could use it to take over
        # the logged-in session, so it is opened only when automation needs it.
        if debug_port is None and (automation or via_api):
            with suppress(Exception):
                debug_port = api_server.find_free_port()
        worker = BrowserWorker(profile, proxy_item, self.events, debug_port=debug_port)
        self.workers[profile_id] = worker
        self.runtime_state[profile_id] = "Đang mở"
        if self.session_journal:
            self.session_journal.mark_active(profile_id)
        core.audit(
            "profile.recovery_open_request" if recovery else "profile.open_request",
            profile_id=profile_id,
            profile_name=profile.get("name", ""),
            detail=f"Seed {profile['fingerprint_seed']}",
        )
        worker.start()
        self.status_var.set(f"Đang mở “{profile['name']}”…")
        self._refresh(profile_id)
        return True

    def _run_on_ui_thread(self, fn, timeout: float = 15.0):
        if threading.current_thread() is threading.main_thread():
            return fn()
        done = threading.Event()
        holder: dict[str, object] = {}

        def _wrapper() -> None:
            try:
                holder["result"] = fn()
            except Exception as exc:
                holder["error"] = exc
            finally:
                done.set()

        self.after(0, _wrapper)
        if not done.wait(timeout=timeout):
            raise TimeoutError("UI thread operation timed out")
        if "error" in holder:
            raise holder["error"]  # type: ignore[misc]
        return holder.get("result")

    def _api_list_profiles(self) -> list[dict]:
        def _collect() -> list[dict]:
            items: list[dict] = []
            for p in self.store.profiles:
                pid = p["id"]
                worker = self.workers.get(pid)
                running = bool(worker and worker.is_alive())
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
                        "debug_port": worker.debug_port if running else None,
                        "debug_address": (
                            f"127.0.0.1:{worker.debug_port}" if (running and worker.debug_port) else None
                        ),
                        "ws_endpoint": worker.ws_endpoint if running else None,
                    }
                )
            return items

        return self._run_on_ui_thread(_collect)

    def _api_profile_status(self, profile_id: str) -> dict | None:
        def _status() -> dict | None:
            profile = self.store.get(profile_id)
            if not profile:
                return None
            worker = self.workers.get(profile_id)
            running = bool(worker and worker.is_alive())
            return {
                "ok": True,
                "profile_id": profile_id,
                "name": profile.get("name", ""),
                "running": running,
                "state": self.runtime_state.get(profile_id, "Đang chạy" if running else "Đã dừng"),
                "debug_port": worker.debug_port if running else None,
                "debug_address": (
                    f"127.0.0.1:{worker.debug_port}" if (running and worker.debug_port) else None
                ),
                "ws_endpoint": worker.ws_endpoint if running else None,
            }

        return self._run_on_ui_thread(_status)

    def _api_start_profile(self, profile_id: str, options: dict) -> dict:
        def _launch() -> tuple[dict | None, BrowserWorker | None]:
            profile = self.store.get(profile_id)
            if not profile:
                return {"ok": False, "status_code": 404, "error": f"Profile '{profile_id}' not found"}, None
            existing = self.workers.get(profile_id)
            if existing and existing.is_alive():
                port = existing.debug_port
                if not port:
                    return {
                        "ok": False,
                        "status_code": 409,
                        "error": NO_CONTROL_PORT,
                    }, None
                return {
                    "ok": True,
                    "profile_id": profile_id,
                    "debug_port": port,
                    "debug_address": f"127.0.0.1:{port}",
                    "ws_endpoint": existing.ws_endpoint,
                }, None
            if profile.get("pin_hash"):
                api_cfg = core.load_api_config()
                if not api_cfg.get("allow_pin_locked", False):
                    return {
                        "ok": False,
                        "status_code": 403,
                        "error": "Profile is PIN-locked and API launch is disabled",
                    }, None
            raw_port = options.get("debug_port")
            if raw_port is not None and raw_port != "":
                port = int(raw_port)
                if not (1 <= port <= 65535):
                    return {"ok": False, "status_code": 400, "error": "debug_port must be between 1 and 65535"}, None
            else:
                port = api_server.find_free_port()
            started = self._open_profile(profile, debug_port=port, via_api=True)
            if not started:
                return {"ok": False, "status_code": 409, "error": "Profile blocked by preflight or permission"}, None
            return None, self.workers.get(profile_id)

        immediate, worker = self._run_on_ui_thread(_launch)
        if immediate is not None:
            return immediate
        if worker is None:
            return {"ok": False, "status_code": 500, "error": "Failed to create browser worker"}
        worker.ready_event.wait(timeout=25.0)
        if worker.start_error:
            return {"ok": False, "status_code": 500, "error": worker.start_error}
        port = worker.debug_port
        return {
            "ok": True,
            "profile_id": profile_id,
            "debug_port": port,
            "debug_address": f"127.0.0.1:{port}" if port else None,
            "ws_endpoint": worker.ws_endpoint,
        }

    def _api_stop_profile(self, profile_id: str) -> dict | bool:
        def _stop() -> dict | bool:
            worker = self.workers.get(profile_id)
            if not worker or not worker.is_alive():
                return False
            self.runtime_state[profile_id] = "Đang đóng"
            worker.stop()
            self._refresh(profile_id)
            return {"ok": True, "profile_id": profile_id}

        return self._run_on_ui_thread(_stop)

    def _api_workflow(self, profile_id: str, payload: dict) -> dict:
        def _submit() -> dict:
            profile = self.store.get(profile_id)
            if not profile:
                return {"ok": False, "status_code": 404, "error": f"Profile '{profile_id}' not found"}
            worker = self.workers.get(profile_id)
            if not worker or not worker.is_alive():
                return {"ok": False, "status_code": 409, "error": "Profile is not running"}
            if not worker.can_automate:
                return {"ok": False, "status_code": 409, "error": NO_CONTROL_PORT}
            raw_steps = payload.get("steps")
            if not isinstance(raw_steps, list) or not raw_steps:
                return {"ok": False, "status_code": 400, "error": "Missing or empty 'steps' list"}
            steps = workflow_core.validate_workflow_steps(raw_steps)
            variables = payload.get("variables") if isinstance(payload.get("variables"), dict) else None
            worker.submit_workflow(steps, variables=variables)
            return {"ok": True, "profile_id": profile_id, "queued_steps": len(steps)}

        return self._run_on_ui_thread(_submit)

    def _api_export_cookies(self, profile_id: str) -> dict:
        def _target() -> tuple[dict, int | None]:
            profile = self.store.get(profile_id)
            if not profile:
                raise api_server.APIError(f"Profile '{profile_id}' not found", 404)
            if profile.get("pin_hash") and not core.load_api_config().get("allow_pin_locked", False):
                raise api_server.APIError("Profile is PIN-locked and API access is disabled", 403)
            worker = self.workers.get(profile_id)
            if worker and worker.is_alive():
                if not worker.debug_port:
                    raise api_server.APIError(NO_CONTROL_PORT, 409)
                return profile, worker.debug_port
            return profile, None

        profile, debug_port = self._run_on_ui_thread(_target)
        cookies = (
            core.export_profile_cookies_cdp(debug_port)
            if debug_port
            else core.export_profile_cookies(profile)
        )
        return {"ok": True, "profile_id": profile_id, "cookies": cookies, "count": len(cookies)}

    def _api_import_cookies(self, profile_id: str, payload: dict) -> dict:
        def _target() -> tuple[dict, int | None]:
            profile = self.store.get(profile_id)
            if not profile:
                raise api_server.APIError(f"Profile '{profile_id}' not found", 404)
            if profile.get("pin_hash") and not core.load_api_config().get("allow_pin_locked", False):
                raise api_server.APIError("Profile is PIN-locked and API access is disabled", 403)
            worker = self.workers.get(profile_id)
            if worker and worker.is_alive():
                if not worker.debug_port:
                    raise api_server.APIError(NO_CONTROL_PORT, 409)
                return profile, worker.debug_port
            return profile, None

        profile, debug_port = self._run_on_ui_thread(_target)
        if isinstance(payload.get("raw"), str):
            raw_text = payload["raw"]
        elif isinstance(payload.get("cookies"), list):
            raw_text = json.dumps(payload["cookies"])
        else:
            raise api_server.APIError("Provide 'cookies' list or 'raw' string", 400)
        res = (
            core.import_profile_cookies_cdp(debug_port, raw_text)
            if debug_port
            else core.import_profile_cookies(profile, raw_text)
        )
        return {"ok": True, "profile_id": profile_id, **res}

    def _api_health_details(self) -> dict:
        def _collect() -> dict:
            binary = core.resolve_browser_binary()
            return {
                "app_version": core.APP_VERSION,
                "total_profiles": len(self.store.profiles),
                "running_profiles": sum(1 for w in self.workers.values() if w.is_alive()),
                "browser_version": binary.get("version"),
                "browser_ready": bool(binary.get("binary_path")),
            }

        return self._run_on_ui_thread(_collect)

    @staticmethod
    def _api_pin_blocked(profile: dict) -> bool:
        return bool(profile.get("pin_hash")) and not core.load_api_config().get("allow_pin_locked", False)

    def _api_get_profile(self, profile_id: str) -> dict | None:
        def _get() -> dict | None:
            profile = self.store.get(profile_id)
            if not profile:
                return None
            worker = self.workers.get(profile_id)
            running = bool(worker and worker.is_alive())
            data = dict(profile)
            data.pop("pin_hash", None)
            locked = self._api_pin_blocked(profile)
            data["secrets_locked"] = locked
            secrets = (
                {}
                if locked
                else account_vault.read_account_secrets(profile, decrypt_fn=_safe_unprotect_secret)
            )
            data["account_password"] = secrets.get("account_password", "")
            data["account_2fa_secret"] = secrets.get("account_2fa_secret", "")
            return {
                "ok": True,
                "profile": data,
                "running": running,
                "debug_port": worker.debug_port if running else None,
                "debug_address": f"127.0.0.1:{worker.debug_port}" if (running and worker.debug_port) else None,
                "ws_endpoint": worker.ws_endpoint if running else None,
            }

        return self._run_on_ui_thread(_get)

    def _api_create_profile(self, payload: dict) -> dict:
        def _create() -> dict:
            data = dict(payload or {})
            data.pop("id", None)
            if not str(data.get("name") or "").strip():
                return {"ok": False, "status_code": 400, "error": "Missing profile 'name'"}
            account_vault.apply_account_fields(data, data, encrypt_fn=core.protect_secret)
            created = self.store.upsert(data)
            self._refresh(created["id"])
            out = dict(created)
            secrets = account_vault.read_account_secrets(created, decrypt_fn=_safe_unprotect_secret)
            out["account_password"] = secrets.get("account_password", "")
            out["account_2fa_secret"] = secrets.get("account_2fa_secret", "")
            return {"ok": True, "profile": out}

        return self._run_on_ui_thread(_create)

    def _api_update_profile(self, profile_id: str, payload: dict) -> dict:
        def _update() -> dict:
            existing = self.store.get(profile_id)
            if not existing:
                return {"ok": False, "status_code": 404, "error": f"Profile '{profile_id}' not found"}
            if self._api_pin_blocked(existing):
                return {"ok": False, "status_code": 403, "error": "Profile is PIN-locked and API access is disabled"}
            patch = dict(payload or {})
            for protected in ("id", "fingerprint_seed", "pin_hash"):
                patch.pop(protected, None)
            account_vault.apply_account_fields(patch, patch, encrypt_fn=core.protect_secret, partial=True)
            patch["id"] = profile_id
            updated = self.store.upsert(patch)
            self._refresh(profile_id)
            self._update_inspector()
            out = dict(updated)
            out.pop("pin_hash", None)
            secrets = account_vault.read_account_secrets(updated, decrypt_fn=_safe_unprotect_secret)
            out["account_password"] = secrets.get("account_password", "")
            out["account_2fa_secret"] = secrets.get("account_2fa_secret", "")
            return {"ok": True, "profile": out}

        return self._run_on_ui_thread(_update)

    def _api_delete_profile(self, profile_id: str, permanent: bool = False) -> dict:
        def _prepare() -> tuple[dict | None, BrowserWorker | None]:
            profile = self.store.get(profile_id)
            if not profile:
                return None, None
            if self._api_pin_blocked(profile):
                raise api_server.APIError("Profile is PIN-locked and API access is disabled", 403)
            worker = self.workers.get(profile_id)
            if worker and worker.is_alive():
                worker.stop()
                return dict(profile), worker
            return dict(profile), None

        profile_snap, worker = self._run_on_ui_thread(_prepare)
        if profile_snap is None:
            return {"ok": False, "status_code": 404, "error": f"Profile '{profile_id}' not found"}
        if worker is not None:
            worker.join(timeout=8.0)

        def _finalize() -> dict:
            profile = self.store.get(profile_id)
            if not profile:
                return {"ok": False, "status_code": 404, "error": f"Profile '{profile_id}' not found"}
            trash_path = ""
            if permanent:
                folder = core.profile_folder(profile_id)
                if folder.exists():
                    shutil.rmtree(folder, ignore_errors=True)
            else:
                trash_path = str(core.move_profile_to_trash(profile))
            self.store.remove(profile_id)
            self._refresh()
            self._update_inspector()
            return {"ok": True, "profile_id": profile_id, "permanent": bool(permanent), "trash_path": trash_path}

        return self._run_on_ui_thread(_finalize)

    def _api_clone_profile(self, profile_id: str) -> dict:
        def _clone() -> dict:
            if not self.store.get(profile_id):
                return {"ok": False, "status_code": 404, "error": f"Profile '{profile_id}' not found"}
            cloned = self.store.clone_config(profile_id)
            self._refresh(cloned["id"])
            return {"ok": True, "profile": dict(cloned)}

        return self._run_on_ui_thread(_clone)

    def _api_scan_accounts(self, payload: dict) -> dict:
        def _scan() -> dict:
            raw_ids = payload.get("profile_ids")
            ids = [str(x) for x in raw_ids] if isinstance(raw_ids, list) and raw_ids else None
            stats = core.scan_all_profiles_accounts(self.store, profile_ids=ids)
            self._refresh()
            self._update_inspector()
            return {"ok": True, **stats}

        return self._run_on_ui_thread(_scan)

    def _api_get_otp(self, profile_id: str) -> dict:
        def _otp() -> dict:
            profile = self.store.get(profile_id)
            if not profile:
                return {"ok": False, "status_code": 404, "error": f"Profile '{profile_id}' not found"}
            if self._api_pin_blocked(profile):
                return {"ok": False, "status_code": 403, "error": "Profile is PIN-locked and API access is disabled"}
            secrets = account_vault.read_account_secrets(profile, decrypt_fn=_safe_unprotect_secret)
            secret = secrets.get("account_2fa_secret", "").strip()
            if not secret:
                return {"ok": False, "status_code": 400, "error": "Profile has no 2FA secret configured"}
            try:
                otp, remaining = account_vault.generate_totp(secret)
            except ValueError as exc:
                return {"ok": False, "status_code": 400, "error": f"Invalid 2FA secret: {exc}"}
            return {"ok": True, "profile_id": profile_id, "otp": otp, "seconds_remaining": remaining}

        return self._run_on_ui_thread(_otp)

    def _api_list_proxies(self) -> list[dict]:
        def _list() -> list[dict]:
            out = []
            for p in self.proxy_store.proxies:
                rec = dict(p)
                if rec.get("proxy_password"):
                    rec["proxy_password"] = _safe_unprotect_secret(str(rec["proxy_password"]))
                out.append(rec)
            return out

        return self._run_on_ui_thread(_list)

    def _api_create_proxy(self, payload: dict) -> dict:
        def _create() -> dict:
            server = core.normalize_proxy_server(str(payload.get("proxy_server") or payload.get("server") or ""))
            if not server:
                return {"ok": False, "status_code": 400, "error": "Invalid or missing 'proxy_server'"}
            rec = self.proxy_store.upsert(
                {
                    "name": str(payload.get("name") or server).strip(),
                    "proxy_server": server,
                    "proxy_username": str(payload.get("proxy_username") or payload.get("username") or "").strip(),
                    "proxy_password": core.protect_secret(str(payload.get("proxy_password") or payload.get("password") or "")),
                }
            )
            return {"ok": True, "proxy": dict(rec)}

        return self._run_on_ui_thread(_create)

    def _api_test_proxy(self, proxy_id: str) -> dict:
        item = self._run_on_ui_thread(lambda: self.proxy_store.get(proxy_id))
        if not item:
            return {"ok": False, "status_code": 404, "error": f"Proxy '{proxy_id}' not found"}
        health = core.test_proxy(dict(item))

        def _save_health() -> dict:
            target = self.proxy_store.get(proxy_id)
            if target:
                target["health"] = health
                self.proxy_store.save()
            return {"ok": True, "proxy_id": proxy_id, "health": health}

        return self._run_on_ui_thread(_save_health)

    def _api_workflow_sync(self, profile_id: str, payload: dict) -> dict:
        def _prepare() -> tuple[dict | None, BrowserWorker | None, list[dict], dict | None]:
            profile = self.store.get(profile_id)
            if not profile:
                return {"ok": False, "status_code": 404, "error": f"Profile '{profile_id}' not found"}, None, [], None
            worker = self.workers.get(profile_id)
            if not worker or not worker.is_alive():
                return {"ok": False, "status_code": 409, "error": "Profile is not running"}, None, [], None
            if not worker.can_automate:
                return {"ok": False, "status_code": 409, "error": NO_CONTROL_PORT}, None, [], None
            raw_steps = payload.get("steps")
            if not isinstance(raw_steps, list) or not raw_steps:
                return {"ok": False, "status_code": 400, "error": "Missing or empty 'steps' list"}, None, [], None
            steps = workflow_core.validate_workflow_steps(raw_steps)
            variables = payload.get("variables") if isinstance(payload.get("variables"), dict) else None
            return None, worker, steps, variables

        err, worker, steps, variables = self._run_on_ui_thread(_prepare)
        if err is not None:
            return err
        assert worker is not None
        timeout = float(payload.get("timeout") or 60.0)
        res = worker.submit_workflow_sync(steps, variables=variables, timeout=timeout)
        return {"ok": bool(res.get("ok", True)), "profile_id": profile_id, **res}

    def _api_sync_platforms(self, payload: dict) -> dict:
        def _sync() -> dict:
            raw_ids = payload.get("profile_ids")
            ids = [str(x) for x in raw_ids] if isinstance(raw_ids, list) and raw_ids else None
            overwrite = bool(payload.get("overwrite_existing", False))
            res = creator_ops.sync_platforms_from_detected_accounts(
                self.store,
                profile_ids=ids,
                overwrite_existing=overwrite,
            )
            self._refresh()
            return res

        return self._run_on_ui_thread(_sync)

    def _api_diversify_fingerprints(self, payload: dict) -> dict:
        def _diversify() -> dict:
            raw_ids = payload.get("profile_ids")
            ids = [str(x) for x in raw_ids] if isinstance(raw_ids, list) and raw_ids else None
            res = core.diversify_profiles(
                self.store,
                profile_ids=ids,
                force_duplicates=bool(payload.get("force_duplicates", True)),
                force_all=bool(payload.get("force_all", False)),
                include_params=bool(payload.get("include_params", True)),
            )
            self._refresh()
            self._update_inspector()
            return res

        return self._run_on_ui_thread(_diversify)

    def _api_clean_caches(self, payload: dict) -> dict:
        raw_ids = payload.get("profile_ids")
        ids = [str(x) for x in raw_ids] if isinstance(raw_ids, list) and raw_ids else None
        dry_run = bool(payload.get("dry_run", False))
        return core.clean_profile_caches(profile_ids=ids, dry_run=dry_run)

    def _api_analytics_summary(self) -> dict:
        store = analytics_core.ChannelMetricsStore(core.DATA_ROOT / "channel_metrics.json")
        rows = store.summarize_channels()
        return {"ok": True, "count": len(rows), "channels": rows}

    def _api_analytics_history(self, query: dict) -> dict:
        store = analytics_core.ChannelMetricsStore(core.DATA_ROOT / "channel_metrics.json")
        limit = int(query.get("limit") or 100)
        rows = store.list_snapshots(
            profile_id=str(query.get("profile_id") or ""),
            platform=str(query.get("platform") or ""),
            limit=limit,
        )
        return {"ok": True, "count": len(rows), "snapshots": rows}

    def _api_list_campaigns(self) -> dict:
        store = creator_ops.CampaignStore(core.DATA_ROOT / "campaigns.json")
        return {"ok": True, "count": len(store.campaigns), "campaigns": store.campaigns}

    def _api_upsert_campaign(self, payload: dict) -> dict:
        store = creator_ops.CampaignStore(core.DATA_ROOT / "campaigns.json")
        saved = store.upsert(payload)
        return {"ok": True, "campaign": saved}

    def _api_get_warmup_schedule(self) -> dict:
        sched = creator_ops.WarmupScheduleStore(core.DATA_ROOT / "warmup_schedule.json")
        logs = creator_ops.WarmupLogStore(core.DATA_ROOT / "warmup_logs.jsonl")
        return {
            "ok": True,
            "schedule": sched.load(),
            "is_due": sched.is_due(),
            "today_summary": logs.daily_summary(),
        }

    def _api_update_warmup_schedule(self, payload: dict) -> dict:
        sched = creator_ops.WarmupScheduleStore(core.DATA_ROOT / "warmup_schedule.json")
        saved = sched.save(payload)
        return {"ok": True, "schedule": saved, "is_due": sched.is_due()}

    def _api_mcp_request(self, message: dict) -> dict | None:
        lock = getattr(self, "_http_mcp_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._http_mcp_lock = lock
        with lock:
            srv = getattr(self, "_http_mcp_server", None)
            if srv is None:
                import duzk_mcp_server

                srv = duzk_mcp_server.McpStdioServer()
                self._http_mcp_server = srv
        return srv.handle_message(message)

    def _api_affiliate_clip(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise api_server.APIError("Payload must be a JSON object")
        name = str(payload.get("name") or payload.get("title") or "").strip()
        base_url = str(
            payload.get("affiliate_url")
            or payload.get("short_link")
            or payload.get("base_url")
            or payload.get("product_url")
            or ""
        ).strip()
        if not name or not base_url:
            raise api_server.APIError("Thiếu tên sản phẩm (name/title) hoặc URL affiliate.")

        raw_meta = payload.get("metadata")
        if raw_meta is not None and not isinstance(raw_meta, dict):
            raise api_server.APIError("metadata must be a dictionary", 400)
        metadata: dict = dict(raw_meta) if isinstance(raw_meta, dict) else {}
        for field in (
            "niche_id",
            "template_id",
            "price",
            "commission_rate",
            "sales_volume",
            "image_urls",
            "video_urls",
            "product_facts",
            "external_id",
        ):
            if field not in payload:
                continue
            val = payload[field]
            if val is None:
                continue
            if isinstance(val, str) and not val.strip() and metadata.get(field):
                continue
            if isinstance(val, (list, tuple)) and not val and metadata.get(field):
                continue
            metadata[field] = list(val) if isinstance(val, tuple) else val
        for ctx_field in ("product_url", "short_link", "shop_id", "source_platform"):
            if ctx_field in payload and payload[ctx_field] and not metadata.get(ctx_field):
                metadata[ctx_field] = payload[ctx_field]

        aff_store = content_affiliate.AffiliateLinkStore(core.DATA_ROOT / "affiliate_links.json")
        saved_link = aff_store.upsert(
            {
                "name": name,
                "network": str(payload.get("network") or "Shopee"),
                "base_url": base_url,
                "default_utm_campaign": str(payload.get("default_utm_campaign") or payload.get("sub_id") or "").strip(),
                "commission_note": str(payload.get("commission_note") or payload.get("commission") or payload.get("price") or "").strip(),
                "metadata": metadata,
            }
        )
        saved_content = None
        if payload.get("also_save_content", True):
            cstore = content_affiliate.ContentStore(core.DATA_ROOT / "contents.json")
            caption = str(payload.get("caption_template") or payload.get("notes") or f"{name}\n{base_url}").strip()
            saved_content = cstore.upsert(
                {
                    "title": name,
                    "platform": str(payload.get("platform") or "Chung"),
                    "caption_template": caption,
                    "hashtags": str(payload.get("hashtags") or "#affiliate #review"),
                    "notes": f"Clipped via Extension · {base_url}",
                    "metadata": metadata,
                }
            )
        return {"ok": True, "link": saved_link, "content": saved_content}

    def _resolve_or_start_cdp(
        self,
        profile_id: str,
        *,
        auto_start: bool = True,
    ) -> tuple[dict, int | None, str | None]:
        def _inspect() -> tuple[dict | None, int | None, str | None, bool, str | None]:
            profile = self.store.get(profile_id)
            if not profile:
                return None, None, None, False, None
            worker = self.workers.get(profile_id)
            if worker and worker.is_alive():
                if worker.debug_port or worker.ws_endpoint:
                    return dict(profile), worker.debug_port, worker.ws_endpoint, True, None
                return dict(profile), None, None, True, NO_CONTROL_PORT
            return dict(profile), None, None, False, None

        profile, port, ws, running, err = self._run_on_ui_thread(_inspect)
        if profile is None:
            raise api_server.APIError(f"Profile '{profile_id}' not found", 404)
        if err:
            raise api_server.APIError(err, 409)
        if running:
            return profile, port, ws
        if not auto_start:
            raise api_server.APIError(f"Profile '{profile_id}' is not running", 409)
        start_res = self._api_start_profile(profile_id, {})
        if not start_res.get("ok"):
            raise api_server.APIError(
                str(start_res.get("error") or "Failed to start profile"),
                int(start_res.get("status_code") or 409),
            )
        return profile, start_res.get("debug_port"), start_res.get("ws_endpoint")

    def _execute_automation_schedule(
        self,
        sched: dict,
        sched_store: automation_scheduler.AutomationScheduleStore,
        *,
        store: core.ProfileStore | None = None,
        proxy_store: core.ProxyStore | None = None,
    ) -> dict:
        params = dict(sched.get("params") or {})
        auto_start = bool(params.get("auto_start", True))
        has_explicit_cdp = bool(params.get("debug_ports") or params.get("ws_endpoints"))
        ledger = creator_ops.CampaignLedger(core.DATA_ROOT / "campaign_history.jsonl")
        cstore = creator_ops.CampaignStore(core.DATA_ROOT / "campaigns.json")
        wf_store = workflow_core.WorkflowStore(core.DATA_ROOT / "workflows.json")

        def _campaign_runner(task: dict) -> dict:
            _, port, ws = self._resolve_or_start_cdp(str(task["profile_id"]), auto_start=auto_start)
            return creator_ops.execute_seeding_task_cdp(
                task=task,
                debug_port=port,
                ws_endpoint=ws,
                auto_submit=bool(params.get("auto_submit", False)),
            )

        def _analytics_runner(profile: dict, platform: str = "") -> dict:
            pid = str(profile.get("id") or "")
            _, port, ws = self._resolve_or_start_cdp(pid, auto_start=auto_start)
            plat = platform or str(profile.get("platform") or "TikTok Studio")
            collected = analytics_core.collect_channel_metrics_via_cdp(
                profile=profile,
                platform=plat,
                debug_port=port,
                ws_endpoint=ws,
            )
            metrics_store = analytics_core.ChannelMetricsStore(core.DATA_ROOT / "channel_metrics.json")
            saved = metrics_store.record_snapshot(
                profile_id=str(collected.get("profile_id") or pid),
                profile_name=str(collected.get("profile_name") or profile.get("name") or pid),
                platform=str(collected.get("platform") or plat),
                url=str(collected.get("url") or ""),
                followers=collected.get("followers"),
                views=collected.get("views"),
                likes=collected.get("likes"),
                videos=collected.get("videos"),
                health_status=str(collected.get("health_status") or "Live"),
                raw_metrics=collected.get("raw_metrics"),
                timestamp=collected.get("timestamp"),
            )
            return {"ok": True, "snapshot": saved}

        if store is None or proxy_store is None:
            eff_store, eff_proxy_store = self._run_on_ui_thread(lambda: (self.store, self.proxy_store))
        else:
            eff_store, eff_proxy_store = store, proxy_store

        res = creator_ops.run_scheduled_target(
            sched,
            store=eff_store,
            proxy_store=eff_proxy_store,
            ledger=ledger,
            runner_fn=None if has_explicit_cdp else _campaign_runner,
            analytics_fn=None if has_explicit_cdp else _analytics_runner,
            campaign_store=cstore,
            workflow_store=wf_store,
        )
        sid = str(sched.get("id") or "")
        updated = sched_store.mark_ran(
            sid,
            summary=str(res.get("summary") or res.get("error") or ""),
            status="ok" if res.get("ok") else "failed",
        )
        return {"schedule_id": sid, "schedule": updated, **res}

    def _api_list_affiliate_links(self, query: dict | None = None) -> dict:
        q = query or {}
        network = str(q.get("network") or "").strip()
        store = content_affiliate.AffiliateLinkStore(core.DATA_ROOT / "affiliate_links.json")
        items = store.list_items(network=network)
        return {"ok": True, "count": len(items), "links": items}

    def _api_upsert_affiliate_link(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise api_server.APIError("Payload must be a JSON object", 400)
        store = content_affiliate.AffiliateLinkStore(core.DATA_ROOT / "affiliate_links.json")
        saved = store.upsert(payload)
        return {"ok": True, "link": saved}

    def _api_list_contents(self, query: dict | None = None) -> dict:
        q = query or {}
        platform = str(q.get("platform") or "").strip()
        store = content_affiliate.ContentStore(core.DATA_ROOT / "contents.json")
        items = store.list_items(platform=platform)
        return {"ok": True, "count": len(items), "contents": items}

    def _api_upsert_content(self, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise api_server.APIError("Payload must be a JSON object", 400)
        store = content_affiliate.ContentStore(core.DATA_ROOT / "contents.json")
        saved = store.upsert(payload)
        return {"ok": True, "content": saved}

    def _api_analytics_collect(self, payload: dict | None = None) -> dict:
        body = payload if isinstance(payload, dict) else {}
        default_plat = str(body.get("platform") or "").strip()
        auto_start = bool(body.get("auto_start", True))
        max_concurrent = max(1, min(4, int(body.get("max_concurrent") or 2)))
        timeout_ms = int(body.get("timeout_ms") or 30000)

        all_profiles = self._run_on_ui_thread(lambda: [dict(p) for p in self.store.profiles])
        by_id = {str(p.get("id") or ""): p for p in all_profiles if p.get("id")}

        targets: list[dict] = []
        raw_targets = body.get("targets")
        if isinstance(raw_targets, list):
            for entry in raw_targets:
                if not isinstance(entry, dict):
                    continue
                if isinstance(entry.get("profile"), dict):
                    targets.append(dict(entry))
                else:
                    pid = str(entry.get("profile_id") or entry.get("id") or "").strip()
                    prof = by_id.get(pid)
                    if prof is not None:
                        targets.append({"profile": prof, "platform": str(entry.get("platform") or default_plat or prof.get("platform") or "")})
        else:
            raw_ids = body.get("profile_ids")
            single_id = str(body.get("profile_id") or "").strip()
            wanted_ids: list[str] = []
            if isinstance(raw_ids, list):
                wanted_ids.extend(str(x).strip() for x in raw_ids if str(x or "").strip())
            if single_id:
                wanted_ids.append(single_id)
            if wanted_ids:
                selected = [by_id[pid] for pid in wanted_ids if pid in by_id]
                if not selected and len(wanted_ids) == 1:
                    return {"ok": False, "status_code": 404, "error": f"Profile '{wanted_ids[0]}' not found"}
            else:
                selected = all_profiles
            targets = [
                {"profile": p, "platform": default_plat or str(p.get("platform") or "")}
                for p in selected
            ]

        metrics_store = analytics_core.ChannelMetricsStore(core.DATA_ROOT / "channel_metrics.json")

        def _resolver(prof: dict) -> tuple[int | None, str | None]:
            _, port, ws = self._resolve_or_start_cdp(str(prof.get("id") or ""), auto_start=auto_start)
            return port, ws

        return analytics_core.collect_batch_channel_metrics(
            targets,
            store=metrics_store,
            endpoint_resolver=_resolver,
            default_platform=default_plat,
            max_concurrent=max_concurrent,
            timeout_ms=timeout_ms,
        )

    def _api_analytics_insights(self, query: dict | None = None) -> dict:
        q = query or {}
        metrics_store = analytics_core.ChannelMetricsStore(core.DATA_ROOT / "channel_metrics.json")
        profiles = self._run_on_ui_thread(lambda: [dict(p) for p in self.store.profiles])
        kwargs: dict = {}
        for fkey in ("stale_hours", "follower_drop_pct", "view_spike_ratio"):
            if q.get(fkey):
                with contextlib.suppress(ValueError):
                    kwargs[fkey] = float(q[fkey])
        if q.get("view_spike_min_delta"):
            with contextlib.suppress(ValueError):
                kwargs["view_spike_min_delta"] = int(q["view_spike_min_delta"])
        return analytics_core.compute_channel_insights(metrics_store, profiles=profiles, **kwargs)

    def _api_plan_campaign(self, campaign_id: str, _query: dict | None = None) -> dict | None:
        cstore = creator_ops.CampaignStore(core.DATA_ROOT / "campaigns.json")
        camp = cstore.get(campaign_id)
        if camp is None:
            return None
        ledger = creator_ops.CampaignLedger(core.DATA_ROOT / "campaign_history.jsonl")
        profiles = self._run_on_ui_thread(lambda: [dict(p) for p in self.store.profiles])
        return ledger.plan_tasks(camp, profiles)

    def _api_run_campaign(self, campaign_id: str, payload: dict | None = None) -> dict:
        body = payload if isinstance(payload, dict) else {}
        cstore = creator_ops.CampaignStore(core.DATA_ROOT / "campaigns.json")
        camp = cstore.get(campaign_id)
        if camp is None:
            return {"ok": False, "status_code": 404, "error": f"Campaign '{campaign_id}' not found"}
        ledger = creator_ops.CampaignLedger(core.DATA_ROOT / "campaign_history.jsonl")
        profiles = self._run_on_ui_thread(lambda: [dict(p) for p in self.store.profiles])
        auto_start = bool(body.get("auto_start", True))
        auto_submit = bool(body.get("auto_submit", False))
        max_concurrent = int(body.get("max_concurrent") or 2)
        min_interval_seconds = float(body.get("min_interval_seconds") or 0.0)
        max_daily_posts = int(body.get("max_daily_posts") or 0)

        def _runner(task: dict) -> dict:
            _, port, ws = self._resolve_or_start_cdp(str(task["profile_id"]), auto_start=auto_start)
            return creator_ops.execute_seeding_task_cdp(
                task=task,
                debug_port=port,
                ws_endpoint=ws,
                auto_submit=auto_submit,
            )

        return creator_ops.run_campaign_tasks(
            camp,
            profiles,
            ledger=ledger,
            runner_fn=_runner,
            max_concurrent=max_concurrent,
            min_interval_seconds=min_interval_seconds,
            max_daily_posts=max_daily_posts,
        )

    def _api_run_cookie_robot(self, payload: dict | None = None) -> dict:
        body = payload if isinstance(payload, dict) else {}
        raw_pids = body.get("profile_ids")
        if body.get("profile_id"):
            raw_pids = [body["profile_id"]]

        def _load_targets() -> tuple[list[dict], core.ProxyStore]:
            all_p = [dict(p) for p in self.store.profiles]
            if isinstance(raw_pids, list):
                wanted = {str(x).strip() for x in raw_pids if str(x or "").strip()}
                selected = [p for p in all_p if p.get("id") in wanted]
            else:
                selected = all_p
            return selected, self.proxy_store

        target_profiles, proxy_store = self._run_on_ui_thread(_load_targets)
        res = warmup_presets.run_cookie_robot_batch(
            target_profiles,
            proxy_store=proxy_store,
            preset_id=str(body.get("preset_id") or ""),
            custom_urls=body.get("custom_urls"),
            max_concurrent=int(body.get("max_concurrent") or 2),
            headless=bool(body.get("headless", True)),
        )
        return {
            "ok": int(res.get("failed") or 0) == 0,
            "mode": "gui_api",
            "succeeded": int(res.get("ok") or 0),
            "failed": int(res.get("failed") or 0),
            "skipped": int(res.get("skipped") or 0),
            "total": int(res.get("total") or 0),
            "stopped": bool(res.get("stopped", False)),
            "preset_id": res.get("preset_id", ""),
            "preset_name": res.get("preset_name", ""),
            "results": list(res.get("results") or []),
        }

    def _api_list_schedules(self, query: dict | None = None) -> dict:
        q = query or {}
        enabled_only = str(q.get("enabled_only") or "").strip().lower() in ("1", "true", "yes")
        target_type = str(q.get("target_type") or "").strip()
        sched_store = automation_scheduler.AutomationScheduleStore(
            core.DATA_ROOT / "automation_schedules.json"
        )
        items = sched_store.list_schedules(enabled_only=enabled_only, target_type=target_type)
        return {"ok": True, "count": len(items), "schedules": items}

    def _api_upsert_schedule(self, payload: dict) -> dict:
        if not isinstance(payload, dict) or not payload:
            raise api_server.APIError("Payload must be a non-empty JSON object", 400)
        sched_store = automation_scheduler.AutomationScheduleStore(
            core.DATA_ROOT / "automation_schedules.json"
        )
        saved = sched_store.upsert(payload)
        return {"ok": True, "schedule": saved}

    def _api_delete_schedule(self, schedule_id: str) -> bool:
        sched_store = automation_scheduler.AutomationScheduleStore(
            core.DATA_ROOT / "automation_schedules.json"
        )
        return sched_store.remove(schedule_id)

    def _api_run_schedule(self, schedule_id: str, _payload: dict | None = None) -> dict | None:
        sched_store = automation_scheduler.AutomationScheduleStore(
            core.DATA_ROOT / "automation_schedules.json"
        )
        sched = sched_store.get(schedule_id)
        if sched is None:
            return None
        return self._execute_automation_schedule(sched, sched_store)

    def _api_publish_profile(self, profile_id: str, payload: dict | None = None) -> dict:
        body = payload if isinstance(payload, dict) else {}
        profile = self._run_on_ui_thread(lambda: self.store.get(profile_id))
        if not profile:
            return {"ok": False, "status_code": 404, "error": f"Profile '{profile_id}' not found"}
        pkg = creator_ops.build_publish_package(
            dict(profile),
            platform=str(body.get("platform") or profile.get("platform") or "Facebook"),
            caption_template=str(body.get("caption_template") or body.get("caption") or ""),
            title_template=str(body.get("title_template") or body.get("title") or ""),
            affiliate_base_url=str(body.get("affiliate_base_url") or ""),
            affiliate_source=str(body.get("affiliate_source") or ""),
            affiliate_sub_id=str(body.get("affiliate_sub_id") or ""),
            hashtags=str(body.get("hashtags") or ""),
            media_paths=body.get("media_paths") if isinstance(body.get("media_paths"), list) else None,
            variables=body.get("variables") if isinstance(body.get("variables"), dict) else None,
        )
        if not bool(body.get("open_in_browser", False)):
            return pkg
        auto_start = bool(body.get("auto_start", False))
        _, port, ws = self._resolve_or_start_cdp(profile_id, auto_start=auto_start)
        cdp_res = creator_ops.prepare_publish_via_cdp(
            debug_port=port,
            ws_endpoint=ws,
            package=pkg,
        )
        return {**pkg, "browser_result": cdp_res}

    def _api_check_health(self, profile_id: str, payload: dict | None = None) -> dict:
        body = payload if isinstance(payload, dict) else {}
        auto_start = bool(body.get("auto_start", False))
        auto_update_status = bool(body.get("auto_update_status", True))
        platform = str(body.get("platform") or "").strip()
        profile, port, ws = self._resolve_or_start_cdp(profile_id, auto_start=auto_start)
        if not platform:
            platform = str(profile.get("platform") or "").strip()
        endpoint = ws or (f"http://127.0.0.1:{int(port)}" if port else "")
        if not endpoint:
            raise api_server.APIError("Profile is running without a CDP endpoint", 409)

        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(endpoint)
            contexts = list(browser.contexts or [])
            if not contexts:
                raise api_server.APIError("No active BrowserContext found over CDP", 409)
            ctx = contexts[0]
            pages = list(ctx.pages or [])
            page = pages[-1] if pages else ctx.new_page()
            target_url = str(body.get("url") or "").strip()
            if target_url:
                page.goto(target_url, wait_until="domcontentloaded", timeout=int(body.get("timeout_ms") or 20000))
            verdict = creator_ops.check_page_health_playwright(page, platform=platform)

        if auto_update_status and verdict.get("suggested_account_status"):
            suggested = str(verdict["suggested_account_status"])

            def _apply_status() -> None:
                target = self.store.get(profile_id)
                if target is not None:
                    target["account_status"] = suggested
                    self.store.save()
                    self._refresh(profile_id)
                    self._update_inspector()

            self._run_on_ui_thread(_apply_status)

        return {"ok": True, "profile_id": profile_id, **verdict}

    def _clean_profile_caches_ui(self) -> None:
        if not self._require("profile.edit"):
            return
        preview = core.clean_profile_caches(dry_run=True)
        if preview["reclaimed_bytes"] <= 0:
            messagebox.showinfo(
                "Cache đã sạch",
                "Không có cache tạm nào cần dọn (hoặc các hồ sơ đang chạy).",
                parent=self,
            )
            return
        if not messagebox.askyesno(
            "Dọn cache trình duyệt",
            f"Phát hiện {preview['reclaimed_mb']:.1f} MB cache tạm ({preview['removed_files']:,} file) "
            f"trong {preview['cleaned_profiles']} hồ sơ đã đóng.\n\n"
            "Giữ nguyên toàn bộ Cookie, phiên đăng nhập, Local Storage, History và fingerprint seed.\n"
            "Bắt đầu dọn ngay?",
            parent=self,
        ):
            return
        self.status_var.set("Đang dọn cache trình duyệt…")

        def _work() -> None:
            res = core.clean_profile_caches(dry_run=False)
            core.audit(
                "maintenance.clean_caches",
                detail=f"reclaimed_mb={res['reclaimed_mb']}; profiles={res['cleaned_profiles']}; skipped={len(res['skipped_locked'])}",
            )
            def _finish_clean() -> None:
                if self.closing or self._destroyed:
                    return
                self.status_var.set(
                    f"Đã giải phóng {res['reclaimed_mb']:.1f} MB cache ({res['cleaned_profiles']} hồ sơ)."
                )
                messagebox.showinfo(
                    "Dọn cache hoàn tất",
                    f"Đã giải phóng: {res['reclaimed_mb']:.1f} MB ({res['removed_files']:,} file)\n"
                    f"Số hồ sơ đã dọn: {res['cleaned_profiles']}\n"
                    f"Bỏ qua (đang mở/khóa): {len(res['skipped_locked'])}",
                    parent=self,
                )

            with contextlib.suppress(tk.TclError, RuntimeError):
                self.after(0, _finish_clean)

        threading.Thread(target=_work, daemon=True).start()

    def _diversify_fingerprints_ui(self) -> None:
        if not self._require("profile.edit"):
            return
        profiles = self.store.profiles
        if not profiles:
            messagebox.showinfo("Chưa có hồ sơ", "Danh sách hồ sơ đang trống.", parent=self)
            return

        seen_sigs: set[tuple] = set()
        missing_count = 0
        duplicate_count = 0
        for prof in profiles:
            if not fingerprint_pool.has_configured_hardware(prof):
                missing_count += 1
            else:
                sig = fingerprint_pool.profile_hardware_signature(prof)
                if sig in seen_sigs:
                    duplicate_count += 1
                else:
                    seen_sigs.add(sig)

        force_all = False
        if missing_count == 0 and duplicate_count == 0:
            if not messagebox.askyesno(
                "Đã đa dạng hóa",
                f"Toàn bộ {len(profiles)} hồ sơ đã có phần cứng riêng biệt (0 trùng lặp).\n\n"
                "Bạn có muốn XÁO TRỘN & LÀM MỚI LẠI cấu hình (GPU, CPU, RAM, Màn hình, DPR, "
                "Storage Quota, Taskbar, Color Scheme, WebRTC, Win/Mac/Linux) cho tất cả hồ sơ?\n\n"
                "Giữ nguyên tuyệt đối fingerprint_seed, cookie và phiên đăng nhập.",
                parent=self,
            ):
                return
            force_all = True
        else:
            if not messagebox.askyesno(
                "Đa dạng hóa phần cứng (FP)",
                f"Phát hiện {missing_count} hồ sơ chưa có phần cứng và {duplicate_count} hồ sơ bị trùng phần cứng.\n\n"
                "Hệ thống sẽ gán/sửa cấu hình phần cứng & thông số mở rộng (GPU, CPU, RAM, Màn hình, DPR, "
                "Taskbar, Storage Quota, Color Scheme, WebRTC Policy, Brand) không trùng lặp.\n"
                "Giữ nguyên tuyệt đối fingerprint_seed, cookie và phiên đăng nhập.",
                parent=self,
            ):
                return

        res = core.diversify_profiles(
            self.store,
            force_duplicates=True,
            force_all=force_all,
            include_params=True,
        )
        core.audit(
            "fingerprint.diversify",
            detail=f"updated={res['updated']} missing={res['filled_missing']} dupes={res['repaired_duplicates']} all={force_all}",
        )
        self._refresh()
        self._update_inspector()
        self.status_var.set(
            f"Đã đa dạng hóa {res['updated']} hồ sơ (mới: {res['filled_missing']}, sửa trùng: {res['repaired_duplicates']})."
        )

    def _clear_stale_errors_ui(self) -> None:
        if not self._require("profile.edit"):
            return
        cleared = core.clear_stale_errors(self.store)
        self._refresh()
        self.status_var.set(f"Đã xóa {cleared} lỗi cũ trên danh sách hồ sơ.")

    def _start_api_server(self, port: int = api_server.DEFAULT_PORT) -> int:
        if self.api_server and self.api_server.is_running():
            return self.api_server.port
        api_cfg = core.load_api_config()
        srv = api_server.LocalAPIServer(
            host=api_server.DEFAULT_HOST,
            port=int(port),
            on_list=self._api_list_profiles,
            on_start=self._api_start_profile,
            on_stop=self._api_stop_profile,
            on_status=self._api_profile_status,
            on_workflow=self._api_workflow,
            on_export_cookies=self._api_export_cookies,
            on_import_cookies=self._api_import_cookies,
            on_get_profile=self._api_get_profile,
            on_create_profile=self._api_create_profile,
            on_update_profile=self._api_update_profile,
            on_delete_profile=self._api_delete_profile,
            on_clone_profile=self._api_clone_profile,
            on_scan_accounts=self._api_scan_accounts,
            on_get_otp=self._api_get_otp,
            on_list_proxies=self._api_list_proxies,
            on_create_proxy=self._api_create_proxy,
            on_test_proxy=self._api_test_proxy,
            on_workflow_sync=self._api_workflow_sync,
            on_health_details=self._api_health_details,
            on_sync_platforms=self._api_sync_platforms,
            on_diversify_fingerprints=self._api_diversify_fingerprints,
            on_clean_caches=self._api_clean_caches,
            on_analytics_summary=self._api_analytics_summary,
            on_analytics_history=self._api_analytics_history,
            on_list_campaigns=self._api_list_campaigns,
            on_upsert_campaign=self._api_upsert_campaign,
            on_get_warmup_schedule=self._api_get_warmup_schedule,
            on_update_warmup_schedule=self._api_update_warmup_schedule,
            on_affiliate_clip=self._api_affiliate_clip,
            on_list_affiliate_links=self._api_list_affiliate_links,
            on_upsert_affiliate_link=self._api_upsert_affiliate_link,
            on_list_contents=self._api_list_contents,
            on_upsert_content=self._api_upsert_content,
            on_analytics_collect=self._api_analytics_collect,
            on_analytics_insights=self._api_analytics_insights,
            on_plan_campaign=self._api_plan_campaign,
            on_run_campaign=self._api_run_campaign,
            on_run_cookie_robot=self._api_run_cookie_robot,
            on_list_schedules=self._api_list_schedules,
            on_upsert_schedule=self._api_upsert_schedule,
            on_delete_schedule=self._api_delete_schedule,
            on_run_schedule=self._api_run_schedule,
            on_publish_profile=self._api_publish_profile,
            on_check_health=self._api_check_health,
            on_mcp_request=self._api_mcp_request,
            auth_token=api_cfg["token"],
        )
        bound_port = srv.start()
        self.api_server = srv
        if api_cfg.get("port") != bound_port:
            api_cfg["port"] = bound_port
            core.save_api_config(api_cfg)
        if hasattr(self, "sidebar"):
            self.sidebar.update_badge("local_api", "Bật")
        self.status_var.set(f"Local API đang chạy tại {srv.base_url}")
        core.audit("api_server.start", detail=srv.base_url)
        return bound_port

    def _stop_api_server(self) -> None:
        if self.api_server is not None:
            self.api_server.stop()
        if hasattr(self, "sidebar"):
            self.sidebar.update_badge("local_api", "Tắt")
        if not self.closing:
            self.status_var.set("Local API đã dừng")
            core.audit("api_server.stop", detail="stopped")

    def _open_api_dialog(self) -> None:
        LocalAPIDialog(
            self,
            get_server_fn=lambda: self.api_server,
            start_fn=self._start_api_server,
            stop_fn=self._stop_api_server,
        )

    @staticmethod
    def _strip_browser_title_suffix(title: str) -> str:
        t = str(title or "").strip()
        for suffix in (" - Chromium", " - Google Chrome", " - Microsoft Edge", " - Brave", " - Opera"):
            if t.endswith(suffix):
                return t[: -len(suffix)].strip()
        return t

    def _resolve_hwnd_debug_ports(
        self,
        windows: list[synchronizer.WindowInfo] | None = None,
    ) -> dict[int, int]:
        win_list = windows if windows is not None else synchronizer.enumerate_duzkbrowser_windows()
        alive_workers = [w for w in self.workers.values() if w.is_alive() and w.debug_port]
        if not win_list or not alive_workers:
            return {}

        mapping: dict[int, int] = {}
        matched_ports: set[int] = set()
        # Pass 1: exact root process PID match (standalone Chrome windows)
        pid_to_port = {int(w.process_pid): int(w.debug_port) for w in alive_workers if w.process_pid and w.debug_port}
        unmatched_wins: list[synchronizer.WindowInfo] = []
        for win in win_list:
            port = pid_to_port.get(int(win.pid))
            if port:
                mapping[int(win.hwnd)] = port
                matched_ports.add(port)
            else:
                unmatched_wins.append(win)

        # Pass 2: page title matching via /json/list for Playwright proxy workers or child windows
        remaining_ports = [int(w.debug_port) for w in alive_workers if w.debug_port and int(w.debug_port) not in matched_ports]
        if unmatched_wins and remaining_ports:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            port_titles: dict[int, list[str]] = {}
            for port in remaining_ports:
                try:
                    with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=0.4) as resp:
                        targets = json.loads(resp.read().decode("utf-8"))
                    if isinstance(targets, list):
                        port_titles[port] = [
                            str(item.get("title") or "").strip()
                            for item in targets
                            if isinstance(item, dict) and item.get("type") == "page"
                        ]
                except Exception:
                    continue

            still_unmatched_wins: list[synchronizer.WindowInfo] = []
            for win in unmatched_wins:
                clean_title = self._strip_browser_title_suffix(win.title)
                found_port = None
                for port in list(remaining_ports):
                    titles = port_titles.get(port, [])
                    if clean_title and any(t and (t == clean_title or t in clean_title or clean_title in t) for t in titles):
                        found_port = port
                        break
                if found_port is not None:
                    mapping[int(win.hwnd)] = found_port
                    remaining_ports.remove(found_port)
                else:
                    still_unmatched_wins.append(win)

            if len(still_unmatched_wins) == 1 and len(remaining_ports) == 1:
                mapping[int(still_unmatched_wins[0].hwnd)] = remaining_ports[0]

        return mapping

    def _open_synchronizer(self) -> None:
        def _broadcast_url(url: str, _slaves: list[int]) -> int:
            return self.window_synchronizer.broadcast_url_hotkey(url)

        SynchronizerDialog(
            self,
            self.window_synchronizer,
            broadcast_url_fn=_broadcast_url,
            debug_port_map_fn=self._resolve_hwnd_debug_ports,
        )

    def _open_extensions(self) -> None:
        ExtensionLibraryDialog(self, self.store, on_assigned=self._refresh)

    def _copy_2fa(self) -> None:
        if not self._require("profile.open"):
            return
        profile = self.store.get(self._selected_id() or "")
        if not profile:
            return
        if not self._authorize_profile(profile, "lấy mã 2FA"):
            return
        secrets = account_vault.read_account_secrets(profile, decrypt_fn=_safe_unprotect_secret)
        secret = secrets.get("account_2fa_secret", "").strip()
        if not secret:
            messagebox.showinfo("Chưa có 2FA", "Hồ sơ này chưa cấu hình secret 2FA.", parent=self)
            return
        try:
            otp, remaining = account_vault.generate_totp(secret)
        except ValueError as exc:
            messagebox.showerror("2FA Secret không hợp lệ", str(exc), parent=self)
            return
        self.clipboard_clear()
        self.clipboard_append(otp)
        self.update_idletasks()
        core.audit(
            "account.copy_2fa",
            profile_id=profile["id"],
            profile_name=profile.get("name", ""),
        )
        self.status_var.set(f"Đã copy OTP 2FA: {otp} (còn {remaining}s) — {profile.get('name', '')}")

    def _open_authenticator(self) -> None:
        dlg = AuthenticatorDialog(
            self,
            self.store,
            authorize_fn=self._authorize_profile,
            on_updated=lambda pid: self._refresh(pid),
        )
        sel = self._selected_id()
        if sel:
            dlg.select_profile_id(sel)

    def _open_notifications(self) -> None:
        import dialogs_ops

        dialogs_ops.NotificationSettingsDialog(self)

    def _open_ops_dashboard(self) -> None:
        import dialogs_ops

        dialogs_ops.OperationsDashboardDialog(
            self,
            self.store,
            self.proxy_store,
            on_open_warmup=self._open_warmup_queue,
            on_open_proxies=self._proxy_manager,
            on_open_content=self._open_content_hub,
            on_open_social=self._open_social_hub,
            on_open_2fa=self._open_authenticator,
            on_open_notify=self._open_notifications,
        )

    def _open_content_hub(self) -> None:
        if not self._require("profile.view"):
            return
        visible_profiles = [
            profile
            for profile in self.store.profiles
            if self.assigned_profile_ids is None or profile["id"] in self.assigned_profile_ids
        ]
        ContentAffiliateDialog(
            self,
            visible_profiles,
            selected_profile=self._selected_profile(),
            workers=self.workers,
            open_profile_fn=self._open_profile,
        )

    def _get_social_service(self) -> social_publish.SocialService:
        """One shared service, so the window and the scheduler never publish the same post twice."""
        if self.social_service is None:
            store = social_publish.SocialStore(
                core.DATA_ROOT / "social.json", core.protect_secret, core.unprotect_secret
            )
            self.social_service = social_publish.SocialService(store, upload=media_storage.uploader(store))
        return self.social_service

    def _get_video_service(self) -> video_studio.VideoService:
        """Shared for the same reason: one render queue, whatever window is open."""
        if self.video_service is None:
            social = self._get_social_service().store
            self.video_service = video_studio.VideoService(
                video_studio.VideoStore(core.DATA_ROOT / "videos.json"),
                core.DATA_ROOT / "videos",
                gemini_key=lambda: social.credential("gemini").get("api_key", ""),
                muse_key=lambda: social.muse()[0],
            )
        return self.video_service

    def _poll_social_queue(self) -> None:
        if self.closing or self._destroyed:
            return
        try:
            if (core.DATA_ROOT / "social.json").exists():
                self._get_social_service().kick()
        except Exception as exc:
            core.audit("social.queue_error", detail=str(exc), status="error")
        self.after(30000, self._poll_social_queue)

    def _open_social_hub(self) -> None:
        # Publishing under the business's accounts needs more than read access.
        if not self._require("profile.edit"):
            return
        try:
            service = self._get_social_service()
            videos = self._get_video_service()
            links = content_affiliate.AffiliateLinkStore(core.DATA_ROOT / "affiliate_links.json").list_items()
        except (OSError, ValueError, KeyError) as exc:
            messagebox.showerror("Không mở được", f"Không đọc được dữ liệu đã lưu: {exc}", parent=self)
            return

        def track_url(link: dict, source: str, sub_id: str) -> str:
            return content_affiliate.build_tracked_affiliate_url(
                link["base_url"],
                utm_source=source,
                utm_campaign=link.get("default_utm_campaign") or "",
                sub_id=sub_id,
            )

        SocialHubDialog(self, service, self.theme_manager, links=links, track_url=track_url, videos=videos)

    def _open_warmup_queue(self) -> None:
        if not self._require("profile.open"):
            return
        WarmupQueueDialog(
            self,
            self.store,
            self.proxy_store,
            selected_ids=list(self.tree.selection()),
            active_workers=self.workers,
            assigned_profile_ids=self.assigned_profile_ids,
            on_updated=self._refresh,
        )

    def _open_cloud_sync(self) -> None:
        CloudSyncDialog(self, self.store, self.proxy_store, on_synced=self._refresh)

    def _open_and_tile_selected(self) -> None:
        if not self._require("profile.open"):
            return
        selected_ids = list(self.tree.selection())
        if not selected_ids:
            messagebox.showinfo("Chưa chọn hồ sơ", "Hãy chọn ít nhất 1 hồ sơ để mở và xếp lưới.", parent=self)
            return
        opened = 0
        for pid in selected_ids:
            prof = self.store.get(pid)
            if prof and pid not in self.workers:
                if self._open_profile(prof):
                    opened += 1
        self.status_var.set(f"Đang mở {opened} hồ sơ và sẽ tự xếp lưới…")

        def _tile_when_ready(attempt: int = 0) -> None:
            if self.closing or self._destroyed:
                return
            try:
                if not self.winfo_exists():
                    return
            except tk.TclError:
                return
            res = self._tile_running_windows()
            if res.get("count", 0) >= max(1, opened) or attempt >= 8:
                self.status_var.set(f"Đã mở & xếp lưới {res.get('count', 0)} cửa sổ.")
                return
            if not self.closing and not self._destroyed:
                with contextlib.suppress(tk.TclError):
                    if self.winfo_exists():
                        self.after(900, lambda: _tile_when_ready(attempt + 1))

        self.after(1600, _tile_when_ready)

    def _open_disposable_session(self) -> None:
        if not self._require("profile.open"):
            return
        info = core.resolve_browser_binary()
        binary = Path(info.get("binary_path") or "")
        if not binary.is_file():
            messagebox.showerror("Chưa có Chromium", "Không tìm thấy binary Chromium để mở phiên tạm.", parent=self)
            return

        selected_prof = self._selected_profile()
        proxy_item = self._profile_proxy(selected_prof) if selected_prof else {}
        proxy = core.build_proxy(proxy_item) if proxy_item else None
        seed = core.new_seed()
        preset = fingerprint_pool.pick_smart_device_config(persona="windows", device_mode="desktop")
        temp_profile = {**core.default_profile(), **preset, "fingerprint_seed": seed}

        self.status_var.set("Đang mở phiên tạm dùng 1 lần (tự xóa khi đóng)…")
        core.audit("disposable.start", detail=f"seed={seed}; proxy={bool(proxy)}")

        def _run_temp() -> None:
            with tempfile.TemporaryDirectory(prefix="cbm-once-", dir=core.DATA_ROOT) as tmp_dir:
                try:
                    if proxy:
                        from duzk_engine import launch_persistent_context

                        ctx = launch_persistent_context(
                            tmp_dir,
                            **core.build_profile_launch_kwargs(temp_profile, proxy, headless=False),
                        )
                        try:
                            page = ctx.pages[0] if ctx.pages else ctx.new_page()
                            with contextlib.suppress(Exception):
                                page.goto(core.DEFAULT_HOME, wait_until="domcontentloaded", timeout=20_000)
                            while True:
                                try:
                                    if not ctx.pages:
                                        break
                                except Exception:
                                    break
                                time.sleep(0.6)
                        finally:
                            with contextlib.suppress(Exception):
                                ctx.close()
                    else:
                        cmd = [
                            str(binary),
                            f"--user-data-dir={tmp_dir}",
                            "--no-first-run",
                            "--no-default-browser-check",
                            "--ignore-gpu-blocklist",
                            "--new-window",
                            *core.secure_browser_args(seed, temp_profile),
                            core.DEFAULT_HOME,
                        ]
                        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                        proc = subprocess.Popen(cmd, creationflags=flags)
                        proc.wait()
                except Exception as exc:
                    with contextlib.suppress(tk.TclError, RuntimeError):
                        self.after(
                            0,
                            lambda e=exc: None
                            if (self.closing or self._destroyed)
                            else messagebox.showerror("Lỗi phiên 1 lần", str(e), parent=self),
                        )
                finally:
                    with contextlib.suppress(tk.TclError, RuntimeError):
                        self.after(
                            0,
                            lambda: None
                            if (self.closing or self._destroyed)
                            else self.status_var.set("Đã đóng phiên 1 lần và tự xóa sạch dữ liệu tạm."),
                        )

        threading.Thread(target=_run_temp, daemon=True).start()

    def _close_selected(self) -> None:
        if not self._require("profile.open"):
            return
        profile_id = self._selected_id()
        worker = self.workers.get(profile_id or "")
        if worker:
            self.runtime_state[profile_id] = "Đang đóng"
            worker.stop()
            self.status_var.set("Đang đóng và lưu hồ sơ…")
            self._refresh(profile_id)

    def _open_folder(self) -> None:
        if not self._require("profile.folder"):
            return
        profile = self.store.get(self._selected_id() or "")
        if profile and self._authorize_profile(profile, "mở thư mục dữ liệu"):
            folder = core.profile_folder(profile["id"])
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(folder)

    def _profile_pin(self) -> None:
        if not self._require("profile.pin"):
            return
        profile = self.store.get(self._selected_id() or "")
        if not profile:
            return
        current_hash = profile.get("pin_hash", "")
        if current_hash:
            current = simpledialog.askstring(
                "Xác nhận PIN hiện tại",
                f"Nhập PIN hiện tại của “{profile.get('name')}”:",
                show="•",
                parent=self,
            )
            if current is None:
                return
            if not core.verify_profile_pin(current, current_hash):
                messagebox.showerror("PIN không đúng", "Không thể thay đổi bảo vệ hồ sơ.", parent=self)
                return
        new_pin = simpledialog.askstring(
            "Bảo vệ hồ sơ",
            "Nhập PIN mới gồm 4–12 chữ số.\nĐể trống để gỡ PIN:",
            show="•",
            parent=self,
        )
        if new_pin is None:
            return
        if not new_pin:
            profile["pin_hash"] = ""
            self.unlocked_profiles.discard(profile["id"])
            action = "profile.pin_remove"
            detail = "Đã gỡ PIN"
        else:
            confirm = simpledialog.askstring(
                "Xác nhận PIN",
                "Nhập lại PIN mới:",
                show="•",
                parent=self,
            )
            if confirm != new_pin:
                messagebox.showerror("PIN không khớp", "Hai PIN không giống nhau.", parent=self)
                return
            try:
                profile["pin_hash"] = core.hash_profile_pin(new_pin)
            except ValueError as exc:
                messagebox.showerror("PIN không hợp lệ", str(exc), parent=self)
                return
            self.unlocked_profiles.add(profile["id"])
            action = "profile.pin_set"
            detail = "Đã bật bảo vệ PIN"
        self.store.save()
        core.audit(
            action,
            profile_id=profile["id"],
            profile_name=profile.get("name", ""),
            detail=detail,
        )
        self.status_var.set(detail)

    def _users(self) -> None:
        if self.personal_mode or self.team_store is None:
            return
        if not self._require("users.manage"):
            return
        dialog = UserManagerDialog(
            self,
            self.team_store,
            self.current_user,
            self.store.profiles,
        )
        self.wait_window(dialog)

    def _account(self) -> None:
        if self.personal_mode or self.team_store is None:
            return
        dialog = AccountDialog(self, self.team_store, self.current_user)
        self.wait_window(dialog)

    def _logout(self) -> None:
        if self.personal_mode:
            return
        active = [worker for worker in self.workers.values() if worker.is_alive()]
        if active:
            messagebox.showerror(
                "Chưa thể đăng xuất",
                "Hãy đóng toàn bộ trình duyệt đang chạy trước khi đăng xuất.",
                parent=self,
            )
            return
        if not messagebox.askyesno(
            "Đăng xuất",
            "Kết thúc phiên làm việc hiện tại?",
            parent=self,
        ):
            return
        core.audit("auth.logout", detail=self.current_user["username"])
        self.logout_requested = True
        self.destroy()

    def _activity(self) -> None:
        if not self._require("audit.view"):
            return
        ActivityDialog(self)

    def _trash(self) -> None:
        if not self._require("trash.manage"):
            return
        TrashDialog(self, self.store, lambda profile_id: self._refresh(profile_id))

    def _snapshots(self) -> None:
        if not self._require("snapshot.manage"):
            return
        SnapshotDialog(self)

    def _running_profiles(self) -> list[dict]:
        return [
            profile
            for profile in self.store.profiles
            if profile["id"] in self.workers and self.workers[profile["id"]].is_alive()
        ]

    def _running_manager(self) -> None:
        RunningDialog(
            self,
            self._running_profiles,
            lambda profile_id: self.runtime_state.get(profile_id, "Đang chạy"),
            self._close_profile_by_id,
            self._tile_running_windows,
        )

    def _tile_running_windows(self) -> dict:
        result = core.tile_browser_windows(max_windows=20)
        if result.get("error"):
            core.audit("windows.tile", detail=result["error"], status="warning")
        else:
            core.audit("windows.tile", detail=f"{result['count']} cửa sổ")
        return result

    def _fingerprint_report(self) -> None:
        visible_profiles = [
            profile
            for profile in self.store.profiles
            if self.assigned_profile_ids is None or profile["id"] in self.assigned_profile_ids
        ]
        report = core.fingerprint_consistency_report(visible_profiles, self.proxy_store.proxies)
        core.audit(
            "fingerprint.report",
            detail=f"{report['ok']}/{report['total']} đạt; {report['warnings']} cần xem",
            status="ok" if not report["warnings"] else "warning",
        )
        FingerprintReportDialog(self, report)

    def _offer_session_recovery(self) -> None:
        if self.closing or self._destroyed:
            return
        allowed = [
            profile
            for profile in self.store.profiles
            if profile.get("id") in self.interrupted_profile_ids
            and (
                self.assigned_profile_ids is None
                or profile.get("id") in self.assigned_profile_ids
            )
        ]
        self.interrupted_profile_ids = []
        if not allowed:
            return
        core.audit(
            "session.recovery_detected",
            detail=f"{len(allowed)} hồ sơ từ phiên bị gián đoạn",
            status="warning",
        )
        dialog = SessionRecoveryDialog(self, allowed, self.interrupted_at)
        self.wait_window(dialog)
        if not dialog.result:
            self.status_var.set("Đã bỏ qua khôi phục phiên cũ")
            core.audit("session.recovery_skipped", detail=f"{len(allowed)} hồ sơ")
            return
        selected_ids = set(dialog.result)
        selected = [
            profile for profile in allowed if profile.get("id") in selected_ids
        ]
        opened = 0
        for profile in selected:
            if self._open_profile(profile, recovery=True):
                opened += 1
        self.status_var.set(f"Đã yêu cầu khôi phục {opened}/{len(selected)} hồ sơ")
        core.audit(
            "session.recovery_requested",
            detail=f"{opened}/{len(selected)} hồ sơ",
        )

    def _close_profile_by_id(self, profile_id: str) -> None:
        if not self._can("profile.open"):
            return
        worker = self.workers.get(profile_id)
        if worker:
            self.runtime_state[profile_id] = "Đang đóng"
            worker.stop()
            self._refresh(profile_id)

    def _backup(self) -> None:
        if not self._require("profile.backup"):
            return
        profile = self.store.get(self._selected_id() or "")
        if not profile:
            return
        if not self._authorize_profile(profile, "sao lưu"):
            return
        password = simpledialog.askstring(
            "Mật khẩu backup",
            f"Đặt mật khẩu cho file backup (ít nhất {core.MIN_BACKUP_PASSWORD_LEN} ký tự):",
            show="•",
            parent=self,
        )
        if password is None:
            return
        confirm = simpledialog.askstring(
            "Xác nhận mật khẩu",
            "Nhập lại mật khẩu backup:",
            show="•",
            parent=self,
        )
        if password != confirm:
            messagebox.showerror("Mật khẩu không khớp", "Hai mật khẩu không giống nhau.", parent=self)
            return
        self.status_var.set("Đang sao lưu hồ sơ…")

        def work():
            try:
                path = core.backup_profile(profile, password)
                self.events.put(("backup_done", profile["id"], str(path)))
            except Exception as exc:
                self.events.put(("operation_error", profile["id"], str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _run_offline_account_scan(self, profile_ids: list[str] | None = None) -> None:
        if not self._require("profile.view"):
            return
        if profile_ids is None and self.assigned_profile_ids is not None:
            target_ids: list[str] | None = list(self.assigned_profile_ids)
        else:
            target_ids = list(profile_ids) if profile_ids else None
        count_label = f"{len(target_ids)} hồ sơ đã chọn" if target_ids else "tất cả hồ sơ"
        self.status_var.set(f"Đang quét tài khoản đã đăng nhập ({count_label})…")

        def work():
            try:
                stats = core.scan_all_profiles_accounts(self.store, profile_ids=target_ids)
                self.events.put(("accounts_scan_done", "", stats))
            except Exception as exc:
                self.events.put(("operation_error", "", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _scan_accounts_offline(self) -> None:
        self._run_offline_account_scan(None)

    def _scan_selected_accounts_offline(self) -> None:
        selected = list(self.tree.selection())
        self._run_offline_account_scan(selected or None)

    def _deep_scan_selected_accounts(self) -> None:
        if not self._require("profile.view"):
            return
        profile = self._selected_profile()
        if not profile:
            return
        pid = profile["id"]
        worker = self.workers.get(pid)
        running = bool(worker and worker.is_alive())
        live_port = worker.debug_port if running else None
        if running and not live_port:
            self._offer_control_reopen(profile, worker)
            return
        proxy_item = self._profile_proxy(profile)
        proxy_server = str(proxy_item.get("proxy_server") or "").strip() or None
        browser_version = str(core.resolve_browser_binary().get("version") or "").strip() or None
        launch_args = core.secure_browser_args(profile["fingerprint_seed"], profile) if not live_port else []
        self.status_var.set(f"Đang quét sâu tài khoản (CDP) cho “{profile['name']}”…")

        def work():
            try:
                result = account_discovery.deep_probe_profile_accounts(
                    profile,
                    profile_dir=core.profile_folder(pid),
                    debug_port=live_port,
                    proxy=proxy_server,
                    browser_version=browser_version,
                    args=launch_args,
                )
                self.events.put(("deep_scan_done", pid, result))
            except Exception as exc:
                self.events.put(("operation_error", pid, f"Quét sâu CDP thất bại: {exc}"))

        threading.Thread(target=work, daemon=True).start()

    def _rename_profiles_with_accounts(self) -> None:
        if not self._require("profile.edit"):
            return
        selected = list(self.tree.selection())
        if not selected:
            messagebox.showinfo("Chưa chọn hồ sơ", "Hãy chọn ít nhất 1 hồ sơ để gắn tên tài khoản.", parent=self)
            return
        candidates: list[tuple[dict, str]] = []
        for pid in selected:
            prof = self.store.get(pid)
            if not prof:
                continue
            new_name = account_discovery.format_profile_name_with_accounts(prof)
            if new_name and new_name != prof.get("name"):
                candidates.append((prof, new_name))
        if not candidates:
            messagebox.showinfo(
                "Không có thay đổi",
                "Các hồ sơ đã chọn chưa phát hiện định danh tài khoản (email/@handle/UID) hoặc tên đã gắn sẵn.",
                parent=self,
            )
            return
        preview = "\n".join(f"• {p.get('name')} → {n}" for p, n in candidates[:8])
        if len(candidates) > 8:
            preview += f"\n… và {len(candidates) - 8} hồ sơ khác"
        if not messagebox.askyesno(
            "Gắn tên tài khoản vào tên Profile",
            f"Cập nhật tên cho {len(candidates)} hồ sơ?\n\n{preview}",
            parent=self,
        ):
            return
        for prof, new_name in candidates:
            prof["name"] = new_name
        self.store.save()
        core.audit(
            "profile.rename_accounts",
            detail=f"updated={len(candidates)}",
        )
        self._refresh()
        self._update_inspector()
        self.status_var.set(f"Đã gắn tên tài khoản cho {len(candidates)} hồ sơ.")

    def _import_cookies(self) -> None:
        if not self._require("profile.edit"):
            return
        profile = self._selected_profile()
        if not profile:
            return
        if not self._authorize_profile(profile, "nhập cookie"):
            return
        worker = self.workers.get(profile["id"])
        live_port = worker.debug_port if (worker and worker.is_alive()) else None
        if worker and worker.is_alive() and not live_port:
            self._offer_control_reopen(profile, worker)
            return
        file_path = filedialog.askopenfilename(
            title="Chọn file Cookie (JSON hoặc Netscape .txt)",
            filetypes=[("Cookie files", "*.json *.txt"), ("All files", "*.*")],
            parent=self,
        )
        if not file_path:
            return
        raw_text = Path(file_path).read_text(encoding="utf-8", errors="replace")
        self.status_var.set(f"Đang nhập cookie cho “{profile['name']}”…")

        def work():
            try:
                result = (
                    core.import_profile_cookies_cdp(live_port, raw_text)
                    if live_port
                    else core.import_profile_cookies(profile, raw_text)
                )
                self.events.put(("cookies_import_done", profile["id"], result))
            except Exception as exc:
                self.events.put(("operation_error", profile["id"], str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _export_cookies(self) -> None:
        if not self._require("profile.view"):
            return
        profile = self._selected_profile()
        if not profile:
            return
        if not self._authorize_profile(profile, "xuất cookie"):
            return
        worker = self.workers.get(profile["id"])
        live_port = worker.debug_port if (worker and worker.is_alive()) else None
        if worker and worker.is_alive() and not live_port:
            self._offer_control_reopen(profile, worker)
            return
        safe_name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in profile.get("name", "profile"))
        save_path = filedialog.asksaveasfilename(
            title="Lưu Cookie hồ sơ",
            initialfile=f"{safe_name}-cookies.json",
            defaultextension=".json",
            filetypes=[("JSON cookies", "*.json"), ("Netscape cookies.txt", "*.txt")],
            parent=self,
        )
        if not save_path:
            return
        self.status_var.set(f"Đang xuất cookie cho “{profile['name']}”…")

        def work():
            try:
                cookies = (
                    core.export_profile_cookies_cdp(live_port)
                    if live_port
                    else core.export_profile_cookies(profile)
                )
                target = Path(save_path)
                if target.suffix.lower() == ".txt":
                    content = core.format_cookies_netscape(cookies)
                else:
                    content = core.format_cookies_json(cookies)
                target.write_text(content, encoding="utf-8")
                self.events.put(
                    ("cookies_export_done", profile["id"], {"count": len(cookies), "path": str(target)})
                )
            except Exception as exc:
                self.events.put(("operation_error", profile["id"], str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _ask_backup_password(self) -> str | None:
        password = simpledialog.askstring(
            "Mật khẩu backup",
            f"Đặt mật khẩu dùng chung cho các file backup (ít nhất {core.MIN_BACKUP_PASSWORD_LEN} ký tự):",
            show="•",
            parent=self,
        )
        if password is None:
            return None
        confirm = simpledialog.askstring(
            "Xác nhận mật khẩu",
            "Nhập lại mật khẩu backup:",
            show="•",
            parent=self,
        )
        if password != confirm:
            messagebox.showerror("Mật khẩu không khớp", "Hai mật khẩu không giống nhau.", parent=self)
            return None
        if len(password) < core.MIN_BACKUP_PASSWORD_LEN:
            messagebox.showerror(
                "Mật khẩu quá ngắn",
                f"Mật khẩu backup phải có ít nhất {core.MIN_BACKUP_PASSWORD_LEN} ký tự.",
                parent=self,
            )
            return None
        return password

    def _backup_center(self) -> None:
        if not self._require("profile.backup"):
            return
        dialog = BackupCenterDialog(
            self,
            self.store.profiles,
            core.backup_records(),
        )
        self.wait_window(dialog)
        if not dialog.result:
            return
        action = dialog.result["action"]
        if action == "backup_all":
            if not self.store.profiles:
                messagebox.showinfo("Chưa có hồ sơ", "Hãy tạo hồ sơ trước khi sao lưu.", parent=self)
                return
            if any(worker.is_alive() for worker in self.workers.values()):
                messagebox.showerror(
                    "Hồ sơ đang chạy",
                    "Hãy đóng toàn bộ hồ sơ trước khi sao lưu hàng loạt.",
                    parent=self,
                )
                return
            profiles = [
                profile
                for profile in self.store.profiles
                if self.assigned_profile_ids is None
                or profile["id"] in self.assigned_profile_ids
            ]
            authorized = [
                profile
                for profile in profiles
                if self._authorize_profile(profile, "sao lưu hàng loạt")
            ]
            if len(authorized) != len(profiles):
                messagebox.showwarning(
                    "Chưa mở khóa đủ hồ sơ",
                    "Sao lưu hàng loạt đã hủy vì có hồ sơ chưa được mở khóa bằng PIN.",
                    parent=self,
                )
                return
            password = self._ask_backup_password()
            if password is None:
                return
            self.status_var.set(f"Đang sao lưu {len(authorized)} hồ sơ…")

            def backup_all_work():
                result = core.backup_profiles_batch(authorized, password)
                self.events.put(("batch_backup_done", "", result))

            threading.Thread(target=backup_all_work, daemon=True).start()
        elif action == "verify":
            records = core.backup_records()
            if not records:
                messagebox.showinfo("Chưa có backup", "Không có file backup để kiểm tra.", parent=self)
                return
            self.status_var.set(f"Đang kiểm tra SHA-256 của {len(records)} file…")

            def verify_work():
                result = core.verify_backup_records(records)
                self.events.put(("backup_verify_done", "", result))

            threading.Thread(target=verify_work, daemon=True).start()
        elif action == "restore":
            record = dialog.result["record"]
            checked = core.verify_backup_record(record)
            if checked.get("status") in {"missing", "mismatch"}:
                messagebox.showerror(
                    "Backup không an toàn",
                    checked.get("error") or "File backup không hợp lệ.",
                    parent=self,
                )
                return
            if checked.get("status") == "unindexed" and not messagebox.askyesno(
                "Backup cũ chưa có SHA-256",
                "File này được tạo trước Backup Center nên chưa có hash trong chỉ mục. "
                "Mã hóa AES-GCM vẫn sẽ được kiểm tra khi nhập mật khẩu.\n\nTiếp tục?",
                parent=self,
            ):
                return
            self._restore(Path(record["path"]))

    def _restore(self, selected_path: Path | None = None) -> None:
        if not self._require("profile.backup"):
            return
        path = str(selected_path) if selected_path else filedialog.askopenfilename(
                parent=self,
                title="Chọn backup DuzkBrowser Manager",
                initialdir=core.BACKUP_ROOT,
                filetypes=[("DuzkBrowser backup", "*.cbm")],
            )
        if not path:
            return
        password = simpledialog.askstring(
            "Mật khẩu backup",
            "Nhập mật khẩu của file backup:",
            show="•",
            parent=self,
        )
        if password is None:
            return
        self.status_var.set("Đang kiểm tra và khôi phục backup…")

        def work():
            try:
                profile = core.restore_profile_backup(Path(path), password, self.store)
                self.events.put(("restore_done", profile["id"], profile["name"]))
            except Exception as exc:
                self.events.put(("operation_error", "", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _diagnostics(self) -> None:
        info = core.system_diagnostics()
        binary = info.get("binary", {})
        guard = core.resource_guard(
            sum(worker.is_alive() for worker in self.workers.values()),
            info.get("resources"),
        )
        detail = "\n".join(
            [
                f"✓ App: {info['app_version']}",
                f"{'✓' if info['source_exists'] else '✗'} Engine nội bộ duzk_engine",
                f"{'✓' if info['runtime_exists'] else '✗'} Python runtime",
                f"{'✓' if binary.get('installed') else '✗'} Chromium {binary.get('version', 'unknown')}",
                f"✓ Trống ổ D: {info['disk_free_gb']} GB",
                f"✓ RAM tổng: {guard['total_gb']} GB",
                f"{'✓' if guard['level'] == 'ready' else '!'} {guard['message']}",
                f"✓ CPU logic: {guard['cpu_count']}",
                "",
                f"Dữ liệu: {info['data_root']}",
                f"Cache: {info['cache_root']}",
            ]
        )
        messagebox.showinfo("Kiểm tra hệ thống", detail, parent=self)

    def _apply_telemetry_colors(self) -> None:
        if hasattr(self, "readiness_label"):
            status = self.readiness_report.get("status") if isinstance(self.readiness_report, dict) else None
            kind = status if status in ("ready", "warning", "critical") else "info"
            self.readiness_label.configure(foreground=_status_fg(kind, self))
        if hasattr(self, "resource_label"):
            level = self.last_resource_guard.get("level") if isinstance(self.last_resource_guard, dict) else None
            kind = {"ready": "ready", "warning": "warning", "blocked": "danger"}.get(level or "", "muted")
            self.resource_label.configure(foreground=_status_fg(kind, self))

    def _update_readiness(self) -> None:
        if self.closing or self._destroyed:
            return
        try:
            report = core.startup_readiness(self.store, self.proxy_store)
            self.readiness_report = report
            label = {
                "ready": "Sẵn sàng",
                "warning": "Cần chú ý",
                "critical": "Cần xử lý",
            }[report["status"]]
            self.readiness_var.set(f"{label} {report['ready']}/{report['total']}")
            self.readiness_label.configure(foreground=_status_fg(report["status"], self))
        except Exception as exc:
            self.readiness_var.set("Không thể kiểm tra sẵn sàng")
            self.readiness_label.configure(foreground=_status_fg("danger", self))
            core.audit("readiness.error", detail=str(exc), status="error")

    def _readiness_center(self) -> None:
        self._update_readiness()
        if self.readiness_report:
            ReliabilityCenterDialog(
                self,
                self.readiness_report,
                self._export_support_bundle,
            )

    def _export_support_bundle(self) -> Path:
        path = core.create_support_bundle(self.store, self.proxy_store)
        core.audit("support_bundle.create", detail=path.name)
        return path

    def _show_config_recovery(self) -> None:
        if self.closing or self._destroyed:
            return
        grabbed = self.grab_current()
        if grabbed and grabbed is not self:
            if not self.closing and not self._destroyed:
                with contextlib.suppress(tk.TclError):
                    if self.winfo_exists():
                        self.after(1000, self._show_config_recovery)
            return
        restored = [
            event for event in self.config_recovery_events if event.get("status") == "restored"
        ]
        failed = [
            event for event in self.config_recovery_events if event.get("status") == "empty"
        ]
        if failed:
            files = ", ".join(event.get("file", "") for event in failed)
            core.audit("config.recovery", detail=f"Không khôi phục được: {files}", status="error")
            messagebox.showerror(
                "Cấu hình cần phục hồi thủ công",
                f"Các file sau bị hỏng và không có bản dự phòng hợp lệ: {files}.\n\n"
                "Bản hỏng đã được giữ lại. Hãy dùng Snapshots hoặc Backup Center để phục hồi.",
                parent=self,
            )
        elif restored:
            files = ", ".join(event.get("file", "") for event in restored)
            core.audit("config.recovery", detail=f"Đã tự khôi phục: {files}", status="warning")
            messagebox.showwarning(
                "Đã tự phục hồi cấu hình",
                f"App phát hiện file cấu hình hỏng và đã khôi phục từ bản dự phòng: {files}.\n\n"
                "Bản hỏng được giữ lại để chẩn đoán; cookie và dữ liệu hồ sơ không bị đọc.",
                parent=self,
            )
        self._update_readiness()

    def _data_health(self) -> None:
        if not self._require("snapshot.manage"):
            return
        report = core.data_health_report(self.store, self.proxy_store)
        dialog = DataHealthDialog(self, report, self._diagnostics)
        self.wait_window(dialog)
        if dialog.result != "repair":
            return
        if any(worker.is_alive() for worker in self.workers.values()):
            messagebox.showerror(
                "Hồ sơ đang chạy",
                "Hãy đóng toàn bộ hồ sơ trước khi sửa dữ liệu.",
                parent=self,
            )
            return
        if not messagebox.askyesno(
            "Sửa lỗi dữ liệu an toàn",
            "App sẽ tạo snapshot trước, sau đó chỉ tạo thư mục bị thiếu và bỏ tham chiếu proxy không còn tồn tại.\n\n"
            "Fingerprint seed, cookie và dữ liệu phiên sẽ không bị thay đổi. Tiếp tục?",
            parent=self,
        ):
            return
        try:
            result = core.repair_data_health(report, self.store)
            core.audit(
                "data_health.repair",
                detail=f"{result['count']} lỗi; snapshot={result['snapshot']}",
            )
            self._refresh()
            self._update_readiness()
            refreshed = core.data_health_report(self.store, self.proxy_store)
            messagebox.showinfo(
                "Đã sửa dữ liệu",
                f"Đã xử lý {result['count']} mục an toàn.\n"
                f"Còn {refreshed['critical']} lỗi nghiêm trọng và {refreshed['warnings']} cảnh báo cần xem thủ công.",
                parent=self,
            )
        except Exception as exc:
            core.audit("data_health.repair", detail=str(exc), status="error")
            messagebox.showerror("Không thể sửa dữ liệu", str(exc), parent=self)

    def _poll_resources(self) -> None:
        if self.closing or self._destroyed:
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        guard = core.resource_guard(
            sum(worker.is_alive() for worker in self.workers.values())
        )
        self.last_resource_guard = guard
        self.resource_var.set(
            f"RAM trống {guard['available_gb']:.1f} GB · "
            f"≤ {guard['recommended_profiles']} hồ sơ"
        )
        level_kind = {"ready": "ready", "warning": "warning", "blocked": "danger"}.get(guard["level"], "muted")
        self.resource_label.configure(foreground=_status_fg(level_kind, self))
        if not self.closing and not self._destroyed:
            with contextlib.suppress(tk.TclError):
                if self.winfo_exists():
                    self.after(5000, self._poll_resources)

    def _poll_automation_schedules(self) -> list[threading.Thread]:
        started: list[threading.Thread] = []
        try:
            sched_store = automation_scheduler.AutomationScheduleStore(
                core.DATA_ROOT / "automation_schedules.json"
            )
            due_list = sched_store.evaluate_due()
            if not due_list:
                return started
            if not hasattr(self, "_schedule_lock"):
                self._schedule_lock = threading.Lock()
            if not hasattr(self, "_running_schedule_ids"):
                self._running_schedule_ids = set()
            store_ref = self.store
            proxy_ref = self.proxy_store

            for item in due_list:
                sid = str(item.get("id") or "").strip()
                if not sid:
                    continue
                with self._schedule_lock:
                    if sid in self._running_schedule_ids:
                        continue
                    self._running_schedule_ids.add(sid)

                def _run_due(sched_item: dict = item, schedule_id: str = sid) -> None:
                    try:
                        res = self._execute_automation_schedule(
                            sched_item,
                            sched_store,
                            store=store_ref,
                            proxy_store=proxy_ref,
                        )
                        core.audit(
                            "automation_schedule.run",
                            detail=f"{schedule_id}: {res.get('summary') or res.get('error') or 'done'}",
                            status="ok" if res.get("ok") else "warning",
                        )
                    except Exception as exc:
                        with contextlib.suppress(Exception):
                            sched_store.mark_ran(schedule_id, summary=str(exc), status="failed")
                        core.audit(
                            "automation_schedule.error",
                            detail=f"{schedule_id}: {exc}",
                            status="error",
                        )
                    finally:
                        with self._schedule_lock:
                            self._running_schedule_ids.discard(schedule_id)

                t = threading.Thread(
                    target=_run_due,
                    name=f"auto-sched-{sid[:12]}",
                    daemon=True,
                )
                t.start()
                started.append(t)
        except Exception as exc:
            core.audit("automation_schedule.poll_error", detail=str(exc), status="error")
        return started

    def _poll_warmup_schedule(self) -> None:
        if self.closing or self._destroyed:
            return
        try:
            sched = creator_ops.WarmupScheduleStore(core.DATA_ROOT / "warmup_schedule.json")
            if not self._auto_warmup_running and sched.is_due():
                cfg = sched.load()
                pf_filter = str(cfg.get("platform_filter") or "Tất cả nền tảng")
                max_p = int(cfg.get("max_profiles_per_run") or 6)
                queue_items = warmup_presets.build_warmup_queue(
                    self.store.profiles,
                    platform_filter="" if pf_filter == "Tất cả nền tảng" else pf_filter,
                    exclude_statuses=("Checkpoint", "Die"),
                )[:max_p]
                if queue_items:
                    self._auto_warmup_running = True
                    try:
                        sched.mark_ran(f"Đã khởi chạy tự động {len(queue_items)} hồ sơ")
                        self.status_var.set(f"Lịch nuôi tự động: đang mở hàng đợi cho {len(queue_items)} hồ sơ…")
                        dlg = WarmupQueueDialog(
                            self,
                            self.store,
                            self.proxy_store,
                            selected_ids=[p["id"] for p in queue_items],
                            active_workers=self.workers,
                            assigned_profile_ids=self.assigned_profile_ids,
                            on_updated=self._refresh,
                        )
                        dlg.only_selected_var.set(True)
                        dlg.concurrency_var.set(int(cfg.get("concurrency") or 2))
                        dlg.headless_var.set(bool(cfg.get("headless", False)))
                        dlg._refresh_queue()
                        dlg._start_queue()
                    except Exception:
                        self._auto_warmup_running = False
                        raise

                    done_evt = threading.Event()
                    if hasattr(dlg, "bind"):
                        with contextlib.suppress(Exception):
                            dlg.bind("<Destroy>", lambda _e: done_evt.set(), add="+")

                    def _warmup_worker_wait() -> None:
                        try:
                            while not self.closing and not done_evt.is_set():
                                running_flag = getattr(dlg, "_running", False)
                                if type(running_flag) is not bool or not running_flag:
                                    break
                                done_evt.wait(0.25)
                        finally:
                            self._auto_warmup_running = False

                    t = threading.Thread(target=_warmup_worker_wait, name="auto-warmup-wait", daemon=True)
                    self._auto_warmup_thread = t
                    t.start()
                else:
                    sched.mark_ran("Không có hồ sơ phù hợp để nuôi hôm nay")
        except Exception as exc:
            core.audit("warmup_schedule.poll_error", detail=str(exc), status="error")

        if self.closing or self._destroyed:
            return
        self._poll_automation_schedules()
        if not self.closing and not self._destroyed:
            with contextlib.suppress(tk.TclError):
                if self.winfo_exists():
                    self.after(60000, self._poll_warmup_schedule)

    def _update_browser(self) -> None:
        if not self._require("browser.update"):
            return
        if any(worker.is_alive() for worker in self.workers.values()):
            messagebox.showerror(
                "Trình duyệt đang chạy",
                "Hãy đóng toàn bộ hồ sơ trước khi cập nhật hoặc rollback Chromium.",
                parent=self,
            )
            return
        try:
            info = core.resolve_browser_binary()
        except Exception as exc:
            messagebox.showerror("Không đọc được engine", str(exc), parent=self)
            return
        dialog = BrowserUpdateDialog(self, info, core.browser_update_records())
        self.wait_window(dialog)
        if not dialog.result:
            return

        action = dialog.result["action"]
        if action == "update":
            if not messagebox.askyesno(
                "Cập nhật Chromium an toàn",
                "App sẽ tải engine mới, kiểm tra hash và mở thử ở chế độ tách biệt.\n\n"
                "Nếu kiểm tra thất bại, engine hiện tại sẽ được chọn lại tự động. "
                "Quá trình có thể tải vài trăm MB vào ổ D.\n\nTiếp tục?",
                parent=self,
            ):
                return
            with contextlib.suppress(Exception):
                core.create_config_snapshot(force=True)
            self.status_var.set("Đang tải và xác minh Chromium mới…")

            def work():
                try:
                    result = core.safe_browser_update()
                    self.events.put(("safe_update_done", "", result))
                except Exception as exc:
                    self.events.put(("operation_error", "", str(exc)))

            threading.Thread(target=work, daemon=True).start()
            return

        record = dialog.result.get("record")
        if not record:
            return
        previous = record.get("before", {}).get("version", "không rõ")
        if not messagebox.askyesno(
            "Rollback Chromium",
            f"Chuyển lại engine Chromium {previous}?\n\n"
            "App sẽ kiểm tra hash và mở thử engine cũ trước khi đổi. "
            "Cookie và dữ liệu hồ sơ không bị thay đổi.",
            parent=self,
        ):
            return
        self.status_var.set(f"Đang kiểm tra và rollback Chromium {previous}…")

        def rollback_work():
            try:
                result = core.rollback_browser_update(record)
                self.events.put(("rollback_done", "", result))
            except Exception as exc:
                self.events.put(("operation_error", "", str(exc)))

        threading.Thread(target=rollback_work, daemon=True).start()

    def _poll_events(self) -> None:
        if self._destroyed:
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        while True:
            if self._destroyed:
                return
            try:
                kind, profile_id, detail = self.events.get_nowait()
            except queue.Empty:
                break
            profile = self.store.get(profile_id) if profile_id else None
            proxy_item = self._profile_proxy(profile) if profile else None
            if kind == "state":
                self.runtime_state[profile_id] = detail["state"]
            elif kind == "started" and profile:
                profile["last_opened_at"] = detail["opened_at"]
                profile["last_error"] = ""
                self.runtime_state[profile_id] = "Đang chạy"
                self.store.save()
                core.audit(
                    "profile.started",
                    profile_id=profile_id,
                    profile_name=profile.get("name", ""),
                    detail=f"Seed {profile.get('fingerprint_seed')}",
                )
                self.status_var.set(f"“{profile['name']}” đang mở với seed cố định")
            elif kind == "health" and profile:
                if profile.get("proxy_id"):
                    proxy = self.proxy_store.get(profile["proxy_id"])
                    if proxy:
                        detail = core.apply_proxy_health(proxy, detail)
                        self.proxy_store.save()
                else:
                    detail = core.apply_proxy_health(profile, detail)
                profile["last_ip"] = detail.get("ip", "")
                profile["last_country"] = detail.get("country_code", "")
                if detail.get("ip_changed"):
                    profile["last_ip_change_at"] = detail.get("ip_changed_at", "")
                self.runtime_state.pop(profile_id, None)
                self.store.save()
                core.audit(
                    "proxy.test",
                    profile_id=profile_id,
                    profile_name=profile.get("name", ""),
                    detail=f"{detail.get('country_code')} {detail.get('latency_ms')} ms",
                    status="warning" if detail.get("ip_changed") else "ok",
                )
                self.status_var.set(
                    f"Proxy tốt: {detail.get('ip')} · {detail.get('country')} · {detail.get('latency_ms')} ms"
                )
                if detail.get("ip_changed"):
                    messagebox.showwarning(
                        "IP proxy đã thay đổi",
                        f"IP cũ: {detail.get('previous_ip')}\n"
                        f"IP mới: {detail.get('ip')}\n\n"
                        "Hãy xác nhận đây là thay đổi dự kiến trước khi đăng nhập.",
                        parent=self,
                    )
            elif kind == "warning":
                self.status_var.set(f"Cảnh báo cấu hình: {detail}")
            elif kind in {"error", "proxy_error"}:
                if profile:
                    profile["last_error"] = detail
                    if proxy_item is not None and kind == "proxy_error":
                        proxy_item["health"] = {
                            "ok": False,
                            "checked_at": datetime.now().isoformat(timespec="seconds"),
                            "error": detail,
                        }
                        if profile.get("proxy_id"):
                            self.proxy_store.save()
                        else:
                            profile["health"] = proxy_item["health"]
                    self.store.save()
                self.runtime_state.pop(profile_id, None)
                if self.session_journal and kind == "error":
                    self.session_journal.mark_inactive(profile_id)
                core.audit(
                    kind,
                    profile_id=profile_id,
                    profile_name=profile.get("name", "") if profile else "",
                    detail=str(detail),
                    status="error",
                )
                messagebox.showerror("Không thể hoàn tất", detail, parent=self)
                self.status_var.set("Có lỗi; hồ sơ và dữ liệu vẫn được giữ nguyên")
            elif kind == "log":
                self.status_var.set(detail)
            elif kind == "stopped":
                if profile:
                    profile["last_closed_at"] = detail["closed_at"]
                    with contextlib.suppress(Exception):
                        scanned = account_discovery.scan_profile_accounts(
                            core.profile_folder(profile_id),
                            profile=profile,
                        )
                        profile["detected_accounts"] = scanned.get("detected_accounts", {})
                        profile["detected_summary"] = scanned.get("detected_summary", "")
                        profile["detected_searchable"] = scanned.get("detected_searchable", "")
                        profile["detected_at"] = scanned.get("detected_at", "")
                    self.store.save()
                    core.audit(
                        "profile.stopped",
                        profile_id=profile_id,
                        profile_name=profile.get("name", ""),
                        detail="Đã đóng và lưu",
                    )
                    self.status_var.set(f"Đã đóng và lưu “{profile['name']}”")
                self.workers.pop(profile_id, None)
                self.runtime_state.pop(profile_id, None)
                if self.session_journal:
                    self.session_journal.mark_inactive(profile_id)
            elif kind == "backup_done":
                self.status_var.set("Sao lưu hoàn tất")
                core.audit(
                    "profile.backup",
                    profile_id=profile_id,
                    profile_name=profile.get("name", "") if profile else "",
                    detail=Path(detail).name,
                )
                messagebox.showinfo("Sao lưu hoàn tất", f"Đã lưu tại:\n{detail}", parent=self)
            elif kind == "cookies_import_done":
                self.status_var.set(f"Đã nhập {detail['imported']} cookie")
                core.audit(
                    "profile.cookies_import",
                    profile_id=profile_id,
                    profile_name=profile.get("name", "") if profile else "",
                    detail=f"imported={detail['imported']}; skipped={detail['skipped']}",
                )
                messagebox.showinfo(
                    "Nhập Cookie hoàn tất",
                    f"Đã nhập {detail['imported']} cookie"
                    + (f" (bỏ qua {detail['skipped']} dòng lỗi)." if detail["skipped"] else "."),
                    parent=self,
                )
            elif kind == "cookies_export_done":
                self.status_var.set(f"Đã xuất {detail['count']} cookie")
                core.audit(
                    "profile.cookies_export",
                    profile_id=profile_id,
                    profile_name=profile.get("name", "") if profile else "",
                    detail=f"count={detail['count']}; file={Path(detail['path']).name}",
                )
                messagebox.showinfo(
                    "Xuất Cookie hoàn tất",
                    f"Đã xuất {detail['count']} cookie ra:\n{detail['path']}",
                    parent=self,
                )
            elif kind == "batch_backup_done":
                self.status_var.set(
                    f"Đã sao lưu {detail['ok']}/{detail['total']} hồ sơ"
                )
                core.audit(
                    "profile.backup_batch",
                    detail=f"ok={detail['ok']}; failed={detail['failed']}",
                    status="ok" if not detail["failed"] else "warning",
                )
                messagebox.showinfo(
                    "Sao lưu hàng loạt hoàn tất",
                    f"Thành công: {detail['ok']}/{detail['total']}\n"
                    f"Lỗi: {detail['failed']}\n\n"
                    f"Thư mục: {core.BACKUP_ROOT}",
                    parent=self,
                )
            elif kind == "backup_verify_done":
                self.status_var.set(
                    f"Đã xác minh {detail['verified']}/{detail['total']} backup"
                )
                core.audit(
                    "backup.verify",
                    detail=(
                        f"verified={detail['verified']}; failed={detail['failed']}; "
                        f"unindexed={detail['unindexed']}"
                    ),
                    status="ok" if not detail["failed"] else "warning",
                )
                messagebox.showinfo(
                    "Kiểm tra backup hoàn tất",
                    f"Hợp lệ: {detail['verified']}\n"
                    f"Sai hash hoặc thiếu file: {detail['failed']}\n"
                    f"Backup cũ chưa có chỉ mục: {detail['unindexed']}",
                    parent=self,
                )
            elif kind == "restore_done":
                self.status_var.set(f"Đã khôi phục “{detail}”")
                core.audit(
                    "profile.restore",
                    profile_id=profile_id,
                    profile_name=detail,
                    detail="Khôi phục backup mã hóa",
                )
                messagebox.showinfo("Khôi phục hoàn tất", f"Đã khôi phục hồ sơ “{detail}”.", parent=self)
            elif kind == "safe_update_done":
                status = detail.get("status")
                before = detail.get("before", {}).get("version", "unknown")
                after = detail.get("after", {}).get("version", "")
                if status == "verified":
                    message = f"Đã cập nhật và xác minh Chromium {after}."
                    self.status_var.set(message)
                    core.audit(
                        "browser.safe_update",
                        detail=f"{before} -> {after}; hash verified; launch verified",
                    )
                    messagebox.showinfo("Cập nhật an toàn hoàn tất", message, parent=self)
                elif status == "up_to_date":
                    message = "Chromium hiện đã là bản mới nhất."
                    self.status_var.set(message)
                    core.audit("browser.safe_update", detail=message)
                    messagebox.showinfo("Không có bản mới", message, parent=self)
                else:
                    error = detail.get("error", "Kiểm tra engine mới thất bại.")
                    self.status_var.set("Engine mới lỗi; đã tự chọn lại engine trước")
                    core.audit(
                        "browser.safe_update",
                        detail=f"Tự rollback về {before}: {error}",
                        status="warning",
                    )
                    messagebox.showwarning(
                        "Đã tự rollback",
                        f"Engine mới không vượt kiểm tra:\n\n{error}\n\n"
                        f"App đã chọn lại Chromium {before}. Dữ liệu hồ sơ không thay đổi.",
                        parent=self,
                    )
            elif kind == "rollback_done":
                version = detail.get("before", {}).get("version", "unknown")
                message = f"Đã rollback và xác minh Chromium {version}."
                self.status_var.set(message)
                core.audit("browser.manual_rollback", detail=message)
                messagebox.showinfo("Rollback hoàn tất", message, parent=self)
            elif kind == "update_done":
                message = f"Đã cập nhật Chromium {detail}." if detail else "Chromium hiện đã là bản mới nhất."
                self.status_var.set(message)
                core.audit("browser.update", detail=message)
                messagebox.showinfo("Cập nhật Chromium", message, parent=self)
            elif kind == "accounts_scan_done":
                self._refresh()
                self._update_inspector()
                scanned = detail.get("scanned", 0)
                with_accounts = detail.get("with_accounts", 0)
                errs = detail.get("errors") or []
                self.status_var.set(
                    f"Đã quét {scanned} hồ sơ: phát hiện tài khoản ở {with_accounts} hồ sơ"
                    + (f" ({len(errs)} lỗi)." if errs else ".")
                )
                core.audit(
                    "profile.accounts_scan",
                    detail=f"scanned={scanned}; with_accounts={with_accounts}; errors={len(errs)}",
                )
            elif kind == "deep_scan_done" and profile:
                profile["detected_accounts"] = detail.get("detected_accounts", {})
                profile["detected_summary"] = detail.get("detected_summary", "")
                profile["detected_searchable"] = detail.get("detected_searchable", "")
                profile["detected_at"] = detail.get("detected_at", "")
                self.store.save()
                self._refresh(profile_id)
                self._update_inspector()
                summary = profile["detected_summary"] or "Chưa phát hiện tài khoản nào đang đăng nhập."
                self.status_var.set(f"Quét sâu xong “{profile['name']}”: {summary}")
                core.audit(
                    "profile.accounts_deep_scan",
                    profile_id=profile_id,
                    profile_name=profile.get("name", ""),
                    detail=summary,
                )
                messagebox.showinfo(
                    "Quét sâu tài khoản (CDP)",
                    f"Hồ sơ: {profile['name']}\nKết quả: {summary}",
                    parent=self,
                )
            elif kind == "operation_error":
                self.status_var.set("Thao tác thất bại")
                core.audit("operation.error", detail=str(detail), status="error")
                messagebox.showerror("Không thể hoàn tất", detail, parent=self)
            if kind in {
                "backup_done",
                "batch_backup_done",
                "restore_done",
                "safe_update_done",
                "rollback_done",
            }:
                self._update_readiness()
            self._refresh(profile_id if profile_id and self.tree.exists(profile_id) else None)

        if self._destroyed:
            return
        if self.closing:
            if not any(worker.is_alive() for worker in self.workers.values()):
                self.destroy()
                return
        with contextlib.suppress(tk.TclError):
            if not self._destroyed and self.winfo_exists():
                self.after(200, self._poll_events)

    def _cancel_pending_after_timers(self) -> None:
        # Cancel pending Tcl after timers without calling self.after_cancel(),
        # which deletes script commands globally while leaving child _tclCommands intact.
        with contextlib.suppress(Exception):
            for after_id in self.tk.splitlist(self.tk.call("after", "info")):
                with contextlib.suppress(Exception):
                    self.tk.call("after", "cancel", after_id)

    def destroy(self) -> None:
        if getattr(self, "_destroyed", False):
            return
        self.closing = True
        self._cancel_pending_after_timers()
        sync = getattr(self, "window_synchronizer", None)
        if sync is not None:
            with contextlib.suppress(Exception):
                sync.stop()
        srv = getattr(self, "api_server", None)
        if srv is not None:
            with contextlib.suppress(Exception):
                srv.stop()
        journal = getattr(self, "session_journal", None)
        workers = getattr(self, "workers", {})
        if journal and not any(worker.is_alive() for worker in workers.values()):
            journal.mark_clean()
        self._destroyed = True
        super().destroy()
        self._cancel_pending_after_timers()

    def _request_close(self) -> None:
        active = [worker for worker in self.workers.values() if worker.is_alive()]
        if active and not messagebox.askyesno(
            "Thoát ứng dụng",
            f"Đang có {len(active)} trình duyệt mở. Đóng tất cả, lưu hồ sơ và thoát?",
            parent=self,
        ):
            return
        self.closing = True
        if getattr(self, "window_synchronizer", None) is not None:
            with contextlib.suppress(Exception):
                self.window_synchronizer.stop()
        if getattr(self, "api_server", None) is not None:
            with contextlib.suppress(Exception):
                self.api_server.stop()
        core.audit("app.close", detail=f"Đóng {len(active)} hồ sơ đang chạy")
        for worker in active:
            worker.stop()
        if not active:
            self.destroy()


def get_internal_user(
    ui_smoke: bool = False,
    theme_manager: ui_theme.ThemeManager | None = None,
) -> tuple[dict | None, team.TeamStore]:
    if ui_smoke:
        temp_db = core.DATA_ROOT / ".ui-smoke-team.db"
        if temp_db.exists():
            temp_db.unlink()
        store = team.TeamStore(temp_db)
        secret = team.generate_totp_secret()
        recovery_codes = team.generate_recovery_codes()
        user = store.create_user(
            username="ui-smoke-admin",
            display_name="UI Smoke Admin",
            password="StrongPass123",
            role="admin",
            totp_secret=secret,
            totp_enabled=True,
            recovery_codes=recovery_codes,
        )
        return user, store

    ui_theme.enable_dpi_awareness()
    tm = theme_manager or _create_theme_manager()
    store = team.TeamStore()
    auth_root = tk.Tk()
    auth_root.withdraw()
    auth_root.theme_manager = tm
    tm.apply(auth_root)
    if not store.has_users():
        dialog = AdminSetupDialog(auth_root, store)
    else:
        dialog = LoginDialog(auth_root, store)
    auth_root.wait_window(dialog)
    user = dialog.result
    auth_root.destroy()
    return user, store


def run_recovery_ui_smoke_test() -> int:
    ui_theme.enable_dpi_awareness()
    tm = _create_theme_manager()
    root = tk.Tk()
    root.geometry("1x1+0+0")
    root.overrideredirect(True)
    root.theme_manager = tm
    tm.apply(root)
    codes = [
        "DEMO-0001-SAFE",
        "DEMO-0002-SAFE",
        "DEMO-0003-SAFE",
        "DEMO-0004-SAFE",
        "DEMO-0005-SAFE",
        "DEMO-0006-SAFE",
        "DEMO-0007-SAFE",
        "DEMO-0008-SAFE",
        "DEMO-0009-SAFE",
        "DEMO-0010-SAFE",
    ]
    dialog = RecoveryCodesDialog(root, codes, "ui-smoke-admin")
    dialog.wait_visibility()
    dialog.lift()
    root.after(30000, dialog.destroy)
    root.wait_window(dialog)
    root.destroy()
    return 0


def run_bulk_ui_smoke_test() -> int:
    ui_theme.enable_dpi_awareness()
    user = personal_user()
    core.set_audit_actor(user["username"])
    app = DuzkManager(user, personal_mode=True, enable_recovery=False, theme_manager=_create_theme_manager())
    valid_rows = [
        {
            "row": 2,
            "data": {
                "name": "Facebook - Shop A",
                "platform": "Facebook",
                "group": "Shop",
                "proxy_id": "proxy-demo",
                "home_url": "https://facebook.com",
            },
        },
        {
            "row": 3,
            "data": {
                "name": "Google - Email A",
                "platform": "Google",
                "group": "Email",
                "proxy_id": "",
                "home_url": "https://accounts.google.com",
            },
        },
    ]
    app.after(
        300,
        lambda: ProfileImportPreviewDialog(
            app,
            valid_rows,
            ["Dòng 4: không tìm thấy proxy “Proxy Missing” trong Proxy Manager"],
            [{"id": "proxy-demo", "name": "Proxy VN 01"}],
        ),
    )
    app.after(30000, app.destroy)
    app.mainloop()
    return 0


def run_proxy_ui_smoke_test() -> int:
    ui_theme.enable_dpi_awareness()
    with tempfile.TemporaryDirectory(prefix="cbm-proxy-ui-") as temp_name:
        proxy_store = core.ProxyStore(Path(temp_name) / "proxies.json")
        for index, country in enumerate(("VN", "US", "SG"), start=1):
            proxy_store.upsert(
                {
                    "name": f"Proxy Demo {index}",
                    "proxy_server": f"http://127.0.0.1:{8100 + index}",
                    "proxy_username": "",
                    "proxy_password": "",
                    "health": {
                        "ok": index != 3,
                        "ip": f"203.0.113.{index}",
                        "country_code": country,
                        "city": "Demo",
                        "latency_ms": 40 * index,
                        "error": "Timeout" if index == 3 else "",
                    },
                }
            )
        user = personal_user()
        core.set_audit_actor(user["username"])
        app = DuzkManager(user, personal_mode=True, enable_recovery=False)
        app.after(300, lambda: ProxyManagerDialog(app, proxy_store))
        app.after(30000, app.destroy)
        app.mainloop()
    return 0


def run_bulk_organizer_ui_smoke_test() -> int:
    ui_theme.enable_dpi_awareness()
    user = personal_user()
    core.set_audit_actor(user["username"])
    app = DuzkManager(user, personal_mode=True, enable_recovery=False)
    profiles = [
        {
            "id": f"demo-{index}",
            "name": f"Facebook - Shop {index}",
            "group": "Shop",
            "tags": ["facebook", "demo"],
        }
        for index in range(1, 6)
    ]
    proxies = [
        {
            "id": "proxy-demo",
            "name": "Proxy VN 01",
            "proxy_server": "http://127.0.0.1:8080",
        }
    ]
    app.after(300, lambda: BulkOrganizerDialog(app, profiles, proxies))
    app.after(30000, app.destroy)
    app.mainloop()
    return 0


def run_preflight_ui_smoke_test() -> int:
    ui_theme.enable_dpi_awareness()
    user = personal_user()
    core.set_audit_actor(user["username"])
    app = DuzkManager(user, personal_mode=True, enable_recovery=False)
    profiles = [
        {
            **core.default_profile(),
            "id": "demo-ready",
            "name": "Facebook — Shop sẵn sàng",
            "group": "Shop",
            "proxy_id": "proxy-ready",
        },
        {
            **core.default_profile(),
            "id": "demo-attention",
            "name": "Google — Cần kiểm tra",
            "group": "Email",
            "proxy_id": "proxy-untested",
        },
        {
            **core.default_profile(),
            "id": "demo-blocked",
            "name": "TikTok — Proxy đã xóa",
            "group": "Social",
            "proxy_id": "proxy-missing",
        },
    ]
    proxies = [
        {
            "id": "proxy-ready",
            "name": "Proxy VN",
            "proxy_server": "http://127.0.0.1:8101",
            "health": {
                "ok": True,
                "checked_at": datetime.now().isoformat(timespec="seconds"),
                "ip": "203.0.113.10",
                "country_code": "VN",
                "timezone": "Asia/Ho_Chi_Minh",
                "suggested_locale": "vi-VN",
                "error": "",
            },
        },
        {
            "id": "proxy-untested",
            "name": "Proxy chưa kiểm tra",
            "proxy_server": "http://127.0.0.1:8102",
            "health": {},
        },
    ]
    info = {"binary": {"installed": True}, "disk_free_gb": 20}
    app.after(300, lambda: PreflightDialog(app, profiles, proxies, info))
    app.after(30000, app.destroy)
    app.mainloop()
    return 0


def run_session_recovery_ui_smoke_test() -> int:
    ui_theme.enable_dpi_awareness()
    user = personal_user()
    core.set_audit_actor(user["username"])
    app = DuzkManager(user, personal_mode=True, enable_recovery=False)
    profiles = [
        {
            **core.default_profile(),
            "id": f"recovery-demo-{index}",
            "name": name,
            "group": group,
            "platform": platform,
        }
        for index, (name, group, platform) in enumerate(
            (
                ("Facebook — Shop A", "Shop", "Facebook"),
                ("Google — Email A", "Email", "Google"),
                ("TikTok — Kênh A", "Social", "TikTok"),
            ),
            start=1,
        )
    ]
    app.after(
        300,
        lambda: SessionRecoveryDialog(
            app,
            profiles,
            datetime.now().isoformat(timespec="seconds"),
        ),
    )
    app.after(30000, app.destroy)
    app.mainloop()
    return 0


def run_update_center_ui_smoke_test() -> int:
    ui_theme.enable_dpi_awareness()
    user = personal_user()
    core.set_audit_actor(user["username"])
    app = DuzkManager(user, personal_mode=True, enable_recovery=False)
    info = {
        "version": "146.0.7680.177.5",
        "tier": "free",
        "platform": "windows-x64",
        "binary_path": r"D:\DuzkBrowserData\cache\chromium-146.0.7680.177.5\chrome.exe",
        "installed": True,
    }
    records = [
        {
            "created_at": "2026-07-28T11:45:00",
            "status": "verified",
            "before": {"version": "145.0.0.0"},
            "after": {"version": "146.0.7680.177.5"},
        },
        {
            "created_at": "2026-07-27T20:10:00",
            "status": "rolled_back",
            "before": {"version": "144.0.0.0"},
            "after": {"version": "145.0.0.0"},
        },
    ]
    app.after(300, lambda: BrowserUpdateDialog(app, info, records))
    app.after(30000, app.destroy)
    app.mainloop()
    return 0


def run_data_health_ui_smoke_test() -> int:
    ui_theme.enable_dpi_awareness()
    user = personal_user()
    core.set_audit_actor(user["username"])
    app = DuzkManager(user, personal_mode=True, enable_recovery=False)
    report = {
        "status": "warning",
        "profiles": 12,
        "critical": 1,
        "warnings": 3,
        "repairable": 2,
        "disk_free_gb": 42.5,
        "latest_snapshot": r"D:\DuzkBrowserApp\data\backups\config-snapshots\config-demo.zip",
        "issues": [
            {
                "severity": "critical",
                "profile_name": "Facebook — Shop A",
                "message": "Hai hồ sơ đang dùng chung fingerprint seed; không tự đổi seed.",
                "repairable": False,
            },
            {
                "severity": "warning",
                "profile_name": "Google — Email A",
                "message": "Thiếu thư mục dữ liệu hồ sơ; có thể tạo lại thư mục trống an toàn.",
                "repairable": True,
            },
            {
                "severity": "warning",
                "profile_name": "TikTok — Kênh A",
                "message": "Hồ sơ đang tham chiếu một proxy không còn tồn tại.",
                "repairable": True,
            },
        ],
    }
    app.after(300, lambda: DataHealthDialog(app, report, app._diagnostics))
    app.after(30000, app.destroy)
    app.mainloop()
    return 0


def run_backup_center_ui_smoke_test() -> int:
    ui_theme.enable_dpi_awareness()
    user = personal_user()
    core.set_audit_actor(user["username"])
    app = DuzkManager(user, personal_mode=True, enable_recovery=False)
    profiles = [
        {
            **core.default_profile(),
            "id": str(uuid.uuid4()),
            "name": name,
            "group": "Cá nhân",
        }
        for name in ("Facebook — Shop A", "Google — Email A", "TikTok — Kênh A")
    ]
    now = datetime.now()
    records = [
        {
            "id": "backup-demo-1",
            "file": "Facebook-Shop-A-20260728.cbm",
            "profile_id": profiles[0]["id"],
            "profile_name": profiles[0]["name"],
            "created_at": now.isoformat(timespec="seconds"),
            "size": 12 * 1024 * 1024,
            "sha256": "A" * 64,
            "path": r"D:\DuzkBrowserApp\data\backups\Facebook-Shop-A-20260728.cbm",
            "exists": True,
            "status": "indexed",
        },
        {
            "id": "backup-demo-2",
            "file": "Google-Email-A-old.cbm",
            "profile_id": profiles[1]["id"],
            "profile_name": profiles[1]["name"],
            "created_at": "2026-07-10T10:00:00",
            "size": 8 * 1024 * 1024,
            "sha256": "B" * 64,
            "path": r"D:\DuzkBrowserApp\data\backups\Google-Email-A-old.cbm",
            "exists": True,
            "status": "indexed",
        },
    ]
    app.after(300, lambda: BackupCenterDialog(app, profiles, records))
    app.after(30000, app.destroy)
    app.mainloop()
    return 0


def run_reliability_ui_smoke_test() -> int:
    ui_theme.enable_dpi_awareness()
    user = personal_user()
    core.set_audit_actor(user["username"])
    app = DuzkManager(user, personal_mode=True, enable_recovery=False)
    report = {
        "status": "warning",
        "ready": 4,
        "warnings": 2,
        "critical": 0,
        "total": 6,
        "profiles": 8,
        "proxies": 6,
        "backup_files": 10,
        "checks": [
            {"label": "Chromium", "status": "ready", "detail": "Engine 146 đã sẵn sàng."},
            {"label": "Dữ liệu hồ sơ", "status": "ready", "detail": "0 lỗi nghiêm trọng · 0 cảnh báo."},
            {"label": "Snapshot cấu hình", "status": "ready", "detail": "Đã có snapshot hôm nay."},
            {"label": "Dung lượng ổ dữ liệu", "status": "ready", "detail": "Còn 120.0 GB."},
            {"label": "Backup hồ sơ", "status": "warning", "detail": "2 hồ sơ chưa từng backup."},
            {"label": "Độ bền cấu hình", "status": "warning", "detail": "App vừa tự khôi phục cấu hình từ bản dự phòng."},
        ],
    }
    app.after(
        300,
        lambda: ReliabilityCenterDialog(
            app,
            report,
            lambda: Path(r"D:\DuzkBrowserApp\data\exports\support-demo.zip"),
        ),
    )
    app.after(30000, app.destroy)
    app.mainloop()
    return 0


def run_interactive_app(*, team_mode: bool, ui_smoke: bool) -> int:
    ui_theme.enable_dpi_awareness()
    theme_manager = _create_theme_manager()
    if not team_mode:
        user = personal_user()
        core.set_audit_actor(user["username"])
        app = DuzkManager(
            user,
            personal_mode=True,
            enable_recovery=not ui_smoke,
            theme_manager=theme_manager,
        )
        if ui_smoke:
            app.after(30000, app.destroy)
        app.mainloop()
        return 0

    user, team_store = get_internal_user(ui_smoke=ui_smoke, theme_manager=theme_manager)
    while user:
        core.set_audit_actor(user["username"])
        app = DuzkManager(
            user,
            team_store,
            enable_recovery=not ui_smoke,
            theme_manager=theme_manager,
        )
        if ui_smoke:
            app.after(30000, app.destroy)
        app.mainloop()
        if ui_smoke or not app.logout_requested:
            break
        user, team_store = get_internal_user(theme_manager=theme_manager)
    if ui_smoke:
        with contextlib.suppress(OSError):
            team_store.path.unlink()
    return 0


def run_install_mcp_cli(
    client: str,
    *,
    http: bool = False,
    dry_run: bool = False,
    workspace: str = "",
) -> int:
    transport = "http" if http else "stdio"
    kwargs: dict[str, object] = {
        "transport": transport,
        "workspace_dir": workspace.strip() or None,
        "dry_run": bool(dry_run),
        "api_config_loader": core.load_api_config,
    }
    if getattr(sys, "frozen", False):
        kwargs["exe_path"] = sys.executable
    else:
        kwargs["python_exe"] = sys.executable
        kwargs["app_dir"] = str(core.APP_ROOT)
    try:
        result = mcp_config_writer.write_mcp_client_config(client, **kwargs)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    if os.name != "nt":
        print("DuzkBrowser Manager chỉ hỗ trợ Windows 10/11.", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--smoke-test", action="store_true")
    parser.add_argument("--backup-smoke-test", action="store_true")
    parser.add_argument("--safety-smoke-test", action="store_true")
    parser.add_argument("--browser-smoke-test", action="store_true")
    parser.add_argument("--team-smoke-test", action="store_true")
    parser.add_argument("--bulk-profile-smoke-test", action="store_true")
    parser.add_argument("--proxy-batch-smoke-test", action="store_true")
    parser.add_argument("--bulk-organizer-smoke-test", action="store_true")
    parser.add_argument("--preflight-smoke-test", action="store_true")
    parser.add_argument("--resource-guard-smoke-test", action="store_true")
    parser.add_argument("--data-health-smoke-test", action="store_true")
    parser.add_argument("--reliability-smoke-test", action="store_true")
    parser.add_argument("--safe-update-smoke-test", action="store_true")
    parser.add_argument("--session-recovery-smoke-test", action="store_true")
    parser.add_argument("--ui-smoke-test", action="store_true")
    parser.add_argument("--recovery-ui-smoke-test", action="store_true")
    parser.add_argument("--bulk-ui-smoke-test", action="store_true")
    parser.add_argument("--proxy-ui-smoke-test", action="store_true")
    parser.add_argument("--bulk-organizer-ui-smoke-test", action="store_true")
    parser.add_argument("--preflight-ui-smoke-test", action="store_true")
    parser.add_argument("--session-recovery-ui-smoke-test", action="store_true")
    parser.add_argument("--update-center-ui-smoke-test", action="store_true")
    parser.add_argument("--data-health-ui-smoke-test", action="store_true")
    parser.add_argument("--backup-center-ui-smoke-test", action="store_true")
    parser.add_argument("--reliability-ui-smoke-test", action="store_true")
    parser.add_argument("--v6-smoke-test", action="store_true")
    parser.add_argument(
        "--team-mode",
        action="store_true",
        help="Bật đăng nhập và phân quyền nội bộ; mặc định là chế độ cá nhân.",
    )
    parser.add_argument(
        "--mcp",
        action="store_true",
        help="Chạy MCP stdio server (Model Context Protocol) cho AI Agents.",
    )
    parser.add_argument(
        "--install-mcp",
        dest="install_mcp",
        metavar="CLIENT",
        help="Cài đặt cấu hình MCP vào client (antigravity, cursor, claude_desktop, claude_code).",
    )
    parser.add_argument(
        "--http",
        action="store_true",
        help="Dùng kèm --install-mcp để cài transport Streamable HTTP (/mcp) thay cho stdio.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Dùng kèm --install-mcp để xem trước JSON cấu hình mà không ghi file.",
    )
    parser.add_argument(
        "--workspace",
        default="",
        help="Thư mục workspace dùng kèm --install-mcp cho cursor hoặc claude_code.",
    )
    args = parser.parse_args()
    if args.mcp:
        return duzk_mcp_server.main()
    if args.install_mcp:
        return run_install_mcp_cli(
            args.install_mcp,
            http=bool(args.http),
            dry_run=bool(args.dry_run),
            workspace=str(args.workspace or ""),
        )
    if args.smoke_test:
        return run_smoke_test()
    if args.backup_smoke_test:
        return run_backup_smoke_test()
    if args.safety_smoke_test:
        return run_safety_smoke_test()
    if args.browser_smoke_test:
        return run_browser_smoke_test()
    if args.team_smoke_test:
        return run_team_smoke_test()
    if args.bulk_profile_smoke_test:
        return run_bulk_profile_smoke_test()
    if args.proxy_batch_smoke_test:
        return run_proxy_batch_smoke_test()
    if args.bulk_organizer_smoke_test:
        return run_bulk_organizer_smoke_test()
    if args.preflight_smoke_test:
        return run_preflight_smoke_test()
    if args.resource_guard_smoke_test:
        return run_resource_guard_smoke_test()
    if args.data_health_smoke_test:
        return run_data_health_smoke_test()
    if args.reliability_smoke_test:
        return run_reliability_smoke_test()
    if args.safe_update_smoke_test:
        return run_safe_update_smoke_test()
    if args.session_recovery_smoke_test:
        return run_session_recovery_smoke_test()
    if args.recovery_ui_smoke_test:
        return run_recovery_ui_smoke_test()
    if args.bulk_ui_smoke_test:
        return run_bulk_ui_smoke_test()
    if args.proxy_ui_smoke_test:
        return run_proxy_ui_smoke_test()
    if args.bulk_organizer_ui_smoke_test:
        return run_bulk_organizer_ui_smoke_test()
    if args.preflight_ui_smoke_test:
        return run_preflight_ui_smoke_test()
    if args.session_recovery_ui_smoke_test:
        return run_session_recovery_ui_smoke_test()
    if args.update_center_ui_smoke_test:
        return run_update_center_ui_smoke_test()
    if args.data_health_ui_smoke_test:
        return run_data_health_ui_smoke_test()
    if args.backup_center_ui_smoke_test:
        return run_backup_center_ui_smoke_test()
    if args.reliability_ui_smoke_test:
        return run_reliability_ui_smoke_test()
    if args.v6_smoke_test:
        return run_v6_smoke_test()
    instance_lock = core.AppInstanceLock()
    try:
        instance_lock.acquire()
    except RuntimeError as exc:
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(0, str(exc), APP_NAME, 0x30)
        return 2
    try:
        return run_interactive_app(team_mode=args.team_mode, ui_smoke=args.ui_smoke_test)
    finally:
        instance_lock.release()


if __name__ == "__main__":
    raise SystemExit(main())
