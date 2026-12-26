"""Creator dialogs extracted from app.py: ContentAffiliateDialog & WarmupQueueDialog."""

from __future__ import annotations

import contextlib
from contextlib import suppress
from datetime import datetime
import json
from pathlib import Path
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import account_vault
import analytics_core
import api_server
import content_affiliate
import creator_ops
import manager_core as core
import ui_theme
import warmup_presets
import workflow_core


def _theme_dialog(dialog: tk.Toplevel) -> None:
    cur: tk.Misc | None = dialog
    tm = None
    while cur is not None:
        cand = getattr(cur, "theme_manager", None)
        if isinstance(cand, ui_theme.ThemeManager):
            tm = cand
            break
        cur = getattr(cur, "master", None)
    if tm is None:
        tm = ui_theme.ThemeManager(mode=ui_theme.DEFAULT_MODE, prefs_path=core.DATA_ROOT / "ui-prefs.json")
        tm.load_preference()
    dialog.theme_manager = tm
    tm.theme_widget_tree(dialog)


class ContentAffiliateDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        profiles: list[dict],
        selected_profile: dict | None = None,
        *,
        workers: dict | None = None,
        open_profile_fn=None,
    ):
        super().__init__(parent)
        self.profiles = list(profiles or [])
        self.workers = workers if workers is not None else {}
        self.open_profile_fn = open_profile_fn
        self.content_store = content_affiliate.ContentStore(core.DATA_ROOT / "contents.json")
        self.affiliate_store = content_affiliate.AffiliateLinkStore(core.DATA_ROOT / "affiliate_links.json")
        self.campaign_store = creator_ops.CampaignStore(core.DATA_ROOT / "campaigns.json")
        self.campaign_ledger = creator_ops.CampaignLedger(core.DATA_ROOT / "campaign_history.jsonl")
        self.metrics_store = analytics_core.ChannelMetricsStore(core.DATA_ROOT / "channel_metrics.json")
        self._camp_stop_event = threading.Event()
        self._camp_running = False
        self._analytics_collecting = False
        self._analytics_thread: threading.Thread | None = None
        self._ui_queue: queue.Queue = queue.Queue()
        self._ui_poll_after_id = None
        self._worker_open_lock = threading.Lock()
        self._profiles_by_id: dict[str, dict] = {
            str(p.get("id") or ""): p for p in self.profiles if p.get("id")
        }
        self._editing_content_id = ""
        self._editing_link_id = ""
        self._editing_campaign_id = ""
        self._planned_tasks: list[dict] = []
        self._store_mtimes: dict[str, int] = {}
        self._last_focus_reload_ts: float = 0.0
        self._picker_content_map: dict[str, dict] = {}
        self._picker_link_map: dict[str, dict] = {}
        self._camp_profile_vars: dict[str, tk.BooleanVar] = {}
        self._latest_insights: dict = {}

        self.title("Content, Đăng bài & Chiến dịch Affiliate")
        self.geometry("1080x780")
        self.minsize(900, 650)
        self.transient(parent)

        self._profile_map: dict[str, dict] = {}
        profile_labels: list[str] = []
        for prof in self.profiles:
            label = f"{prof.get('name') or 'Hồ sơ'} ({prof.get('platform') or 'Khác'}) [{str(prof.get('id') or '')[:8]}]"
            self._profile_map[label] = prof
            profile_labels.append(label)

        default_label = ""
        if selected_profile is not None:
            sel_id = selected_profile.get("id")
            default_label = next(
                (lbl for lbl, p in self._profile_map.items() if p.get("id") == sel_id),
                "",
            )
        if not default_label and profile_labels:
            default_label = profile_labels[0]

        self.profile_var = tk.StringVar(value=default_label)

        shell = ttk.Frame(self, padding=16)
        shell.pack(fill="both", expand=True)

        top_bar = ttk.Frame(shell)
        top_bar.pack(fill="x", pady=(0, 10))
        ttk.Label(top_bar, text="Content & Affiliate Hub", style="Section.TLabel").pack(side="left")
        prof_box_wrap = ttk.Frame(top_bar)
        prof_box_wrap.pack(side="right")
        self.refresh_all_btn = ttk.Button(
            prof_box_wrap,
            text="🔄 Làm mới",
            command=lambda: self._reload_all_stores(force=True),
        )
        self.refresh_all_btn.pack(side="left", padx=(0, 10))
        ttk.Label(prof_box_wrap, text="Hồ sơ áp dụng:").pack(side="left", padx=(0, 6))
        self.profile_box = ttk.Combobox(
            prof_box_wrap,
            textvariable=self.profile_var,
            values=profile_labels,
            state="readonly",
            width=36,
        )
        self.profile_box.pack(side="left")

        self.notebook = ttk.Notebook(shell)
        self.notebook.pack(fill="both", expand=True)

        # Tab 1: Kho Content & Spintax
        tab_content = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab_content, text="Kho Content & Spintax")
        self._build_content_tab(tab_content)

        # Tab 2: Link Affiliate & Sub-ID
        tab_affiliate = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab_affiliate, text="Link Affiliate & Sub-ID")
        self._build_affiliate_tab(tab_affiliate)

        # Tab 3: Đăng bài đa kênh (FB / TikTok Studio / YouTube Studio)
        tab_publish = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab_publish, text="Đăng bài đa kênh")
        self._build_publisher_tab(tab_publish)

        # Tab 4: Chiến dịch Seeding & Affiliate đa nick
        tab_campaigns = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab_campaigns, text="Chiến dịch Seeding")
        self._build_campaign_tab(tab_campaigns)

        # Tab 5: Báo cáo Kênh (Analytics)
        tab_analytics = ttk.Frame(self.notebook, padding=12)
        self.notebook.add(tab_analytics, text="Báo cáo Kênh (Analytics)")
        self._build_analytics_tab(tab_analytics)

        footer = ttk.Frame(shell)
        footer.pack(fill="x", pady=(10, 0))
        self.status_var = tk.StringVar(value="Sẵn sàng.")
        ttk.Label(footer, textvariable=self.status_var, style="Muted.TLabel").pack(side="left")
        ttk.Button(footer, text="Đóng", command=self._on_close).pack(side="right")

        self._refresh_contents()
        self._refresh_links()
        self._refresh_campaigns()
        self._refresh_analytics()
        self._refresh_pickers()
        self._store_mtimes = self._snapshot_store_mtimes()
        _theme_dialog(self)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda _e: self._on_close())
        self.bind("<FocusIn>", self._on_dialog_focus_in)
        self.notebook.bind("<<NotebookTabChanged>>", lambda _e: self._reload_all_stores(force=False))
        self._ui_poll_after_id = self.after(40, self._poll_ui_queue)

    def _poll_ui_queue(self) -> None:
        if not self.winfo_exists():
            return
        while True:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            with suppress(tk.TclError, RuntimeError):
                fn()
        with suppress(tk.TclError, RuntimeError):
            if self.winfo_exists():
                self._ui_poll_after_id = self.after(40, self._poll_ui_queue)

    def _on_close(self) -> None:
        self._camp_stop_event.set()
        if self._ui_poll_after_id is not None:
            with suppress(tk.TclError, RuntimeError):
                self.after_cancel(self._ui_poll_after_id)
            self._ui_poll_after_id = None
        while not self._ui_queue.empty():
            with suppress(queue.Empty):
                self._ui_queue.get_nowait()
        self.destroy()

    def _current_profile(self) -> dict:
        return self._profile_map.get(self.profile_var.get(), {})

    def _snapshot_store_mtimes(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for key, store_obj in (
            ("contents", self.content_store),
            ("links", self.affiliate_store),
            ("campaigns", self.campaign_store),
            ("metrics", self.metrics_store),
        ):
            p = getattr(store_obj, "path", None)
            try:
                out[key] = p.stat().st_mtime_ns if p and p.exists() else 0
            except OSError:
                out[key] = 0
        return out

    def _on_dialog_focus_in(self, event=None) -> None:
        if event is not None and getattr(event, "widget", None) is not self:
            return
        now = time.monotonic()
        if (now - self._last_focus_reload_ts) < 0.8:
            return
        self._last_focus_reload_ts = now
        self._reload_all_stores(force=False)

    def _reload_all_stores(self, *, force: bool = False) -> bool:
        current_mtimes = self._snapshot_store_mtimes()
        if not force and current_mtimes == self._store_mtimes:
            return False
        self._store_mtimes = current_mtimes
        with suppress(Exception):
            self.content_store.load()
        with suppress(Exception):
            self.affiliate_store.load()
        with suppress(Exception):
            self.campaign_store.load()
        self._refresh_contents(preserve_selection=True)
        self._refresh_links(preserve_selection=True)
        self._refresh_campaigns(preserve_selection=True)
        self._refresh_analytics()
        self._refresh_pickers()
        if force:
            self.status_var.set("Đã làm mới toàn bộ Kho Content, Link Affiliate, Chiến dịch & Analytics.")
        else:
            self.status_var.set("Đã tự động đồng bộ dữ liệu mới từ đĩa.")
        return True

    def _refresh_pickers(self) -> None:
        content_items = self.content_store.list_items()
        self._picker_content_map = {}
        content_labels: list[str] = []
        for item in content_items:
            cid = str(item.get("id") or "")
            lbl = f"{item.get('title') or 'Content'} [{item.get('platform') or 'Chung'}] ({cid[:6]})"
            self._picker_content_map[lbl] = item
            content_labels.append(lbl)

        link_items = self.affiliate_store.list_items()
        self._picker_link_map = {}
        link_labels: list[str] = []
        for link in link_items:
            lid = str(link.get("id") or "")
            lbl = f"{link.get('name') or 'Link'} [{link.get('network') or 'Khác'}] ({lid[:6]})"
            self._picker_link_map[lbl] = link
            link_labels.append(lbl)

        for attr_box, attr_var, labels in (
            ("pub_content_picker", "pub_content_picker_var", content_labels),
            ("camp_content_picker", "camp_content_picker_var", content_labels),
            ("pub_link_picker", "pub_link_picker_var", link_labels),
            ("camp_link_picker", "camp_link_picker_var", link_labels),
        ):
            box = getattr(self, attr_box, None)
            var = getattr(self, attr_var, None)
            if box is not None:
                box.configure(values=labels)
                if var is not None and var.get() and var.get() not in labels:
                    var.set("")

    def _build_content_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=2)
        parent.columnconfigure(1, weight=3)
        parent.rowconfigure(0, weight=1)

        left = ttk.Frame(parent)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        left.rowconfigure(1, weight=1)
        left.columnconfigure(0, weight=1)

        filter_row = ttk.Frame(left)
        filter_row.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(filter_row, text="Nền tảng:").pack(side="left")
        self.content_filter_var = tk.StringVar(value="Tất cả")
        filter_box = ttk.Combobox(
            filter_row,
            textvariable=self.content_filter_var,
            values=["Tất cả", *content_affiliate.CONTENT_PLATFORMS],
            state="readonly",
            width=14,
        )
        filter_box.pack(side="left", padx=(6, 0))
        filter_box.bind("<<ComboboxSelected>>", lambda _e: self._refresh_contents())
        ttk.Button(filter_row, text="+ Mới", command=self._new_content).pack(side="right")

        tree_wrap = ttk.Frame(left)
        tree_wrap.grid(row=1, column=0, sticky="nsew")
        self.content_tree = ttk.Treeview(
            tree_wrap,
            columns=("title", "platform", "hashtags"),
            show="headings",
            selectmode="browse",
            height=12,
        )
        self.content_tree.heading("title", text="Tiêu đề")
        self.content_tree.heading("platform", text="Nền tảng")
        self.content_tree.heading("hashtags", text="Hashtags")
        self.content_tree.column("title", width=155, anchor="w")
        self.content_tree.column("platform", width=80, anchor="w")
        self.content_tree.column("hashtags", width=110, anchor="w")
        c_sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.content_tree.yview)
        self.content_tree.configure(yscrollcommand=c_sb.set)
        self.content_tree.pack(side="left", fill="both", expand=True)
        c_sb.pack(side="right", fill="y")
        self.content_tree.bind("<<TreeviewSelect>>", self._on_select_content)

        left_btns = ttk.Frame(left)
        left_btns.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(left_btns, text="Xóa mục chọn", command=self._delete_content).pack(side="left")

        right = ttk.Frame(parent)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(1, weight=1)

        self.c_title_var = tk.StringVar()
        self.c_platform_var = tk.StringVar(value="Chung")
        self.c_hashtags_var = tk.StringVar()
        self.c_media_var = tk.StringVar()
        self.c_notes_var = tk.StringVar()

        ttk.Label(right, text="Tiêu đề *").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(right, textvariable=self.c_title_var).grid(row=0, column=1, columnspan=2, sticky="ew", pady=4)

        ttk.Label(right, text="Nền tảng").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Combobox(
            right,
            textvariable=self.c_platform_var,
            values=list(content_affiliate.CONTENT_PLATFORMS),
            state="readonly",
            width=16,
        ).grid(row=1, column=1, sticky="w", pady=4)

        ttk.Label(right, text="Caption / Spintax").grid(row=2, column=0, sticky="nw", padx=(0, 8), pady=4)
        self.c_caption_text = tk.Text(right, height=5, wrap="word", font=("Segoe UI", 9))
        self.c_caption_text.grid(row=2, column=1, columnspan=2, sticky="ew", pady=4)
        ttk.Label(
            right,
            text="Hỗ trợ {Lựa chọn 1|Lựa chọn 2} và {{profile_name}}, {{channel_url}}, {{account_username}}, {{platform}}",
            style="Muted.TLabel",
        ).grid(row=3, column=1, columnspan=2, sticky="w", pady=(0, 4))

        ttk.Label(right, text="Hashtags").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(right, textvariable=self.c_hashtags_var).grid(row=4, column=1, columnspan=2, sticky="ew", pady=4)

        ttk.Label(right, text="Thư mục media").grid(row=5, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(right, textvariable=self.c_media_var).grid(row=5, column=1, sticky="ew", pady=4)
        ttk.Button(right, text="Chọn…", command=self._browse_media_folder).grid(row=5, column=2, padx=(6, 0), pady=4)

        ttk.Label(right, text="Ghi chú").grid(row=6, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(right, textvariable=self.c_notes_var).grid(row=6, column=1, columnspan=2, sticky="ew", pady=4)

        form_actions = ttk.Frame(right)
        form_actions.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(6, 8))
        ttk.Button(form_actions, text="Lưu mẫu Content", style="Accent.TButton", command=self._save_content).pack(side="left")
        ttk.Button(form_actions, text="⚡ Spin & Xem trước", command=self._spin_content_preview).pack(side="left", padx=(8, 0))
        ttk.Button(form_actions, text="📋 Copy nội dung", command=self._copy_spun_content).pack(side="right")

        ttk.Label(right, text="Kết quả Spin theo hồ sơ:", style="Muted.TLabel").grid(
            row=8, column=0, columnspan=3, sticky="w"
        )
        self.c_preview_text = tk.Text(right, height=5, wrap="word", font=("Segoe UI", 9))
        self.c_preview_text.grid(row=9, column=0, columnspan=3, sticky="nsew", pady=(4, 0))
        right.rowconfigure(9, weight=1)

    def _browse_media_folder(self) -> None:
        folder = filedialog.askdirectory(title="Chọn thư mục media", parent=self)
        if folder:
            self.c_media_var.set(folder)

    def _refresh_contents(self, *, preserve_selection: bool = False) -> None:
        selected_id = ""
        if preserve_selection:
            sel = self.content_tree.selection()
            if sel:
                selected_id = sel[0]
        for iid in self.content_tree.get_children():
            self.content_tree.delete(iid)
        pf = self.content_filter_var.get()
        items = self.content_store.list_items("" if pf == "Tất cả" else pf)
        for item in items:
            self.content_tree.insert(
                "",
                "end",
                iid=item["id"],
                values=(item["title"], item["platform"], item["hashtags"]),
            )
        if preserve_selection and selected_id and self.content_tree.exists(selected_id):
            self.content_tree.selection_set(selected_id)
        self._refresh_pickers()
        self._store_mtimes = self._snapshot_store_mtimes()

    def _new_content(self) -> None:
        self._editing_content_id = ""
        self.c_title_var.set("")
        self.c_platform_var.set("Chung")
        self.c_caption_text.delete("1.0", "end")
        self.c_hashtags_var.set("")
        self.c_media_var.set("")
        self.c_notes_var.set("")
        self.c_preview_text.delete("1.0", "end")
        self.content_tree.selection_remove(self.content_tree.selection())

    def _on_select_content(self, _event=None) -> None:
        sel = self.content_tree.selection()
        if not sel:
            return
        item = self.content_store.get(sel[0])
        if not item:
            return
        self._editing_content_id = item["id"]
        self.c_title_var.set(item.get("title", ""))
        self.c_platform_var.set(item.get("platform", "Chung"))
        self.c_caption_text.delete("1.0", "end")
        self.c_caption_text.insert("1.0", item.get("caption_template", ""))
        self.c_hashtags_var.set(item.get("hashtags", ""))
        self.c_media_var.set(item.get("media_folder", ""))
        self.c_notes_var.set(item.get("notes", ""))

    def _save_content(self) -> None:
        try:
            saved = self.content_store.upsert(
                {
                    "id": self._editing_content_id,
                    "title": self.c_title_var.get(),
                    "platform": self.c_platform_var.get(),
                    "caption_template": self.c_caption_text.get("1.0", "end-1c"),
                    "hashtags": self.c_hashtags_var.get(),
                    "media_folder": self.c_media_var.get(),
                    "notes": self.c_notes_var.get(),
                }
            )
        except Exception as exc:
            messagebox.showerror("Không thể lưu content", str(exc), parent=self)
            return
        self._editing_content_id = saved["id"]
        self._refresh_contents()
        if self.content_tree.exists(saved["id"]):
            self.content_tree.selection_set(saved["id"])
        self.status_var.set(f"Đã lưu mẫu content “{saved['title']}”.")

    def _delete_content(self) -> None:
        sel = self.content_tree.selection()
        if not sel:
            return
        if not messagebox.askyesno("Xóa content", "Xóa mẫu content đang chọn?", parent=self):
            return
        if self.content_store.remove(sel[0]):
            self._new_content()
            self._refresh_contents()
            self.status_var.set("Đã xóa mẫu content.")

    def _spin_content_preview(self) -> None:
        raw_caption = self.c_caption_text.get("1.0", "end-1c")
        hashtags = self.c_hashtags_var.get().strip()
        template = f"{raw_caption}\n\n{hashtags}" if (raw_caption.strip() and hashtags) else (raw_caption or hashtags)
        prof = self._current_profile()
        variables = {
            "profile_name": str(prof.get("name") or ""),
            "name": str(prof.get("name") or ""),
            "platform": str(prof.get("platform") or ""),
            "channel_url": str(prof.get("channel_url") or ""),
            "account_username": str(prof.get("account_username") or ""),
            "account_email": str(prof.get("account_email") or ""),
        }
        rendered = content_affiliate.render_spintax(template, variables=variables)
        self.c_preview_text.delete("1.0", "end")
        self.c_preview_text.insert("1.0", rendered)
        self.status_var.set(f"Đã spin nội dung cho hồ sơ “{prof.get('name') or 'mặc định'}”.")

    def _copy_spun_content(self) -> None:
        text = self.c_preview_text.get("1.0", "end-1c").strip()
        if not text:
            self._spin_content_preview()
            text = self.c_preview_text.get("1.0", "end-1c").strip()
        if not text:
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update_idletasks()
        self.status_var.set("Đã copy nội dung đã spin vào clipboard.")

    def _build_affiliate_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=2)
        parent.columnconfigure(1, weight=3)
        parent.rowconfigure(0, weight=1)

        left = ttk.Frame(parent)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        left.rowconfigure(1, weight=1)
        left.columnconfigure(0, weight=1)

        filter_row = ttk.Frame(left)
        filter_row.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(filter_row, text="Mạng:").pack(side="left")
        self.aff_filter_var = tk.StringVar(value="Tất cả")
        net_box = ttk.Combobox(
            filter_row,
            textvariable=self.aff_filter_var,
            values=["Tất cả", *content_affiliate.AFFILIATE_NETWORKS],
            state="readonly",
            width=15,
        )
        net_box.pack(side="left", padx=(6, 0))
        net_box.bind("<<ComboboxSelected>>", lambda _e: self._refresh_links())
        ttk.Button(filter_row, text="+ Mới", command=self._new_link).pack(side="right")

        tree_wrap = ttk.Frame(left)
        tree_wrap.grid(row=1, column=0, sticky="nsew")
        self.aff_tree = ttk.Treeview(
            tree_wrap,
            columns=("name", "network", "campaign"),
            show="headings",
            selectmode="browse",
            height=12,
        )
        self.aff_tree.heading("name", text="Tên Offer / Link")
        self.aff_tree.heading("network", text="Mạng")
        self.aff_tree.heading("campaign", text="Campaign")
        self.aff_tree.column("name", width=155, anchor="w")
        self.aff_tree.column("network", width=95, anchor="w")
        self.aff_tree.column("campaign", width=105, anchor="w")
        a_sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.aff_tree.yview)
        self.aff_tree.configure(yscrollcommand=a_sb.set)
        self.aff_tree.pack(side="left", fill="both", expand=True)
        a_sb.pack(side="right", fill="y")
        self.aff_tree.bind("<<TreeviewSelect>>", self._on_select_link)

        left_btns = ttk.Frame(left)
        left_btns.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(left_btns, text="Xóa mục chọn", command=self._delete_link).pack(side="left")

        right = ttk.Frame(parent)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(1, weight=1)

        self.a_name_var = tk.StringVar()
        self.a_network_var = tk.StringVar(value="Shopee")
        self.a_base_url_var = tk.StringVar()
        self.a_campaign_var = tk.StringVar()
        self.a_commission_var = tk.StringVar()
        self.a_utm_source_var = tk.StringVar()
        self.a_utm_medium_var = tk.StringVar(value="affiliate")
        self.a_sub_id_var = tk.StringVar()
        self.a_tracked_url_var = tk.StringVar()

        ttk.Label(right, text="Tên chiến dịch *").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=5)
        ttk.Entry(right, textvariable=self.a_name_var).grid(row=0, column=1, sticky="ew", pady=5)

        ttk.Label(right, text="Mạng Affiliate").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=5)
        ttk.Combobox(
            right,
            textvariable=self.a_network_var,
            values=list(content_affiliate.AFFILIATE_NETWORKS),
            state="readonly",
            width=18,
        ).grid(row=1, column=1, sticky="w", pady=5)

        ttk.Label(right, text="URL gốc (https://...) *").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=5)
        ttk.Entry(right, textvariable=self.a_base_url_var).grid(row=2, column=1, sticky="ew", pady=5)

        ttk.Label(right, text="UTM Campaign").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=5)
        ttk.Entry(right, textvariable=self.a_campaign_var).grid(row=3, column=1, sticky="ew", pady=5)

        ttk.Label(right, text="Ghi chú hoa hồng").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=5)
        ttk.Entry(right, textvariable=self.a_commission_var).grid(row=4, column=1, sticky="ew", pady=5)

        ttk.Button(right, text="Lưu Link Affiliate", style="Accent.TButton", command=self._save_link).grid(
            row=5, column=1, sticky="w", pady=(6, 12)
        )

        builder = ttk.LabelFrame(right, text="Tạo Link Tracking & Sub-ID theo hồ sơ", padding=12)
        builder.grid(row=6, column=0, columnspan=2, sticky="ew")
        builder.columnconfigure(1, weight=1)

        ttk.Label(builder, text="UTM Source (trống = slug hồ sơ)").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(builder, textvariable=self.a_utm_source_var).grid(row=0, column=1, sticky="ew", pady=4)

        ttk.Label(builder, text="UTM Medium").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(builder, textvariable=self.a_utm_medium_var).grid(row=1, column=1, sticky="ew", pady=4)

        ttk.Label(builder, text="Sub-ID (trống = slug hồ sơ)").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(builder, textvariable=self.a_sub_id_var).grid(row=2, column=1, sticky="ew", pady=4)

        btn_row = ttk.Frame(builder)
        btn_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 6))
        ttk.Button(btn_row, text="🔗 Tạo Link Tracking", style="Accent.TButton", command=self._build_tracked_url).pack(side="left")
        ttk.Button(btn_row, text="⚡ Đẩy sang Đăng bài (1-chạm)", command=self._push_affiliate_to_publisher).pack(side="left", padx=(8, 0))
        ttk.Button(btn_row, text="📋 Copy Link", command=self._copy_tracked_url).pack(side="right")

        ttk.Entry(builder, textvariable=self.a_tracked_url_var, state="readonly").grid(
            row=4, column=0, columnspan=2, sticky="ew", pady=(4, 0)
        )

    def _refresh_links(self, *, preserve_selection: bool = False) -> None:
        selected_id = ""
        if preserve_selection:
            sel = self.aff_tree.selection()
            if sel:
                selected_id = sel[0]
        for iid in self.aff_tree.get_children():
            self.aff_tree.delete(iid)
        nf = self.aff_filter_var.get()
        items = self.affiliate_store.list_items("" if nf == "Tất cả" else nf)
        for item in items:
            self.aff_tree.insert(
                "",
                "end",
                iid=item["id"],
                values=(item["name"], item["network"], item["default_utm_campaign"]),
            )
        if preserve_selection and selected_id and self.aff_tree.exists(selected_id):
            self.aff_tree.selection_set(selected_id)
        self._refresh_pickers()
        self._store_mtimes = self._snapshot_store_mtimes()

    def _new_link(self) -> None:
        self._editing_link_id = ""
        self.a_name_var.set("")
        self.a_network_var.set("Shopee")
        self.a_base_url_var.set("")
        self.a_campaign_var.set("")
        self.a_commission_var.set("")
        self.a_tracked_url_var.set("")
        self.aff_tree.selection_remove(self.aff_tree.selection())

    def _on_select_link(self, _event=None) -> None:
        sel = self.aff_tree.selection()
        if not sel:
            return
        item = self.affiliate_store.get(sel[0])
        if not item:
            return
        self._editing_link_id = item["id"]
        self.a_name_var.set(item.get("name", ""))
        self.a_network_var.set(item.get("network", "Khác"))
        self.a_base_url_var.set(item.get("base_url", ""))
        self.a_campaign_var.set(item.get("default_utm_campaign", ""))
        self.a_commission_var.set(item.get("commission_note", ""))
        self._build_tracked_url(silent=True)

    def _save_link(self) -> None:
        try:
            saved = self.affiliate_store.upsert(
                {
                    "id": self._editing_link_id,
                    "name": self.a_name_var.get(),
                    "network": self.a_network_var.get(),
                    "base_url": self.a_base_url_var.get(),
                    "default_utm_campaign": self.a_campaign_var.get(),
                    "commission_note": self.a_commission_var.get(),
                }
            )
        except Exception as exc:
            messagebox.showerror("Không thể lưu link affiliate", str(exc), parent=self)
            return
        self._editing_link_id = saved["id"]
        self._refresh_links()
        if self.aff_tree.exists(saved["id"]):
            self.aff_tree.selection_set(saved["id"])
        self._build_tracked_url(silent=True)
        self.status_var.set(f"Đã lưu link affiliate “{saved['name']}”.")

    def _delete_link(self) -> None:
        sel = self.aff_tree.selection()
        if not sel:
            return
        if not messagebox.askyesno("Xóa link affiliate", "Xóa link affiliate đang chọn?", parent=self):
            return
        if self.affiliate_store.remove(sel[0]):
            self._new_link()
            self._refresh_links()
            self.status_var.set("Đã xóa link affiliate.")

    def _build_tracked_url(self, *, silent: bool = False) -> None:
        base_url = self.a_base_url_var.get().strip()
        if not base_url:
            if not silent:
                messagebox.showwarning("Thiếu URL gốc", "Hãy nhập hoặc chọn một link affiliate.", parent=self)
            return
        prof = self._current_profile()
        profile_name = str(prof.get("name") or "")
        try:
            url = content_affiliate.build_tracked_affiliate_url(
                base_url,
                profile_name=profile_name,
                utm_source=self.a_utm_source_var.get().strip(),
                utm_medium=self.a_utm_medium_var.get().strip() or "affiliate",
                utm_campaign=self.a_campaign_var.get().strip(),
                sub_id=self.a_sub_id_var.get().strip(),
            )
        except Exception as exc:
            if not silent:
                messagebox.showerror("URL không hợp lệ", str(exc), parent=self)
            return
        self.a_tracked_url_var.set(url)
        if not silent:
            self.status_var.set(f"Đã tạo tracking link cho “{profile_name or 'chung'}”.")

    def _copy_tracked_url(self) -> None:
        if not self.a_tracked_url_var.get().strip():
            self._build_tracked_url()
        url = self.a_tracked_url_var.get().strip()
        if not url:
            return
        self.clipboard_clear()
        self.clipboard_append(url)
        self.update_idletasks()
        self.status_var.set("Đã copy link tracking affiliate vào clipboard.")

    # ---- Tab 3: Multi-Channel Content Publisher ----
    def _build_publisher_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(1, weight=1)
        self.pub_platform_var = tk.StringVar(value="TikTok Studio")
        self.pub_title_var = tk.StringVar()
        self.pub_aff_url_var = tk.StringVar()
        self.pub_hashtags_var = tk.StringVar()
        self.pub_media_var = tk.StringVar()
        self.pub_content_picker_var = tk.StringVar()
        self.pub_link_picker_var = tk.StringVar()
        self.pub_aff_in_comment_var = tk.BooleanVar(value=True)
        self.pub_auto_publish_var = tk.BooleanVar(value=False)

        picker_bar = ttk.LabelFrame(parent, text="Nạp nhanh từ Kho Content & Link Affiliate", padding=6)
        picker_bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        picker_bar.columnconfigure(1, weight=1)
        picker_bar.columnconfigure(4, weight=1)

        ttk.Label(picker_bar, text="Mẫu Content:").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.pub_content_picker = ttk.Combobox(
            picker_bar,
            textvariable=self.pub_content_picker_var,
            values=[],
            state="readonly",
            width=26,
        )
        self.pub_content_picker.grid(row=0, column=1, sticky="ew", padx=(0, 4))
        self.pub_content_picker.bind("<<ComboboxSelected>>", lambda _e: self._apply_pub_content_picker())
        ttk.Button(picker_bar, text="Nạp", width=5, command=self._apply_pub_content_picker).grid(
            row=0, column=2, padx=(0, 12)
        )

        ttk.Label(picker_bar, text="Link Affiliate:").grid(row=0, column=3, sticky="w", padx=(0, 6))
        self.pub_link_picker = ttk.Combobox(
            picker_bar,
            textvariable=self.pub_link_picker_var,
            values=[],
            state="readonly",
            width=26,
        )
        self.pub_link_picker.grid(row=0, column=4, sticky="ew", padx=(0, 4))
        self.pub_link_picker.bind("<<ComboboxSelected>>", lambda _e: self._apply_pub_link_picker())
        ttk.Button(picker_bar, text="Nạp", width=5, command=self._apply_pub_link_picker).grid(row=0, column=5)

        ttk.Label(parent, text="Kênh đăng bài:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Combobox(
            parent,
            textvariable=self.pub_platform_var,
            values=list(creator_ops.PUBLISHER_DESTINATIONS.keys()),
            state="readonly",
            width=26,
        ).grid(row=1, column=1, sticky="w", pady=4)

        ttk.Label(parent, text="File Video / Ảnh:").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=4)
        media_row = ttk.Frame(parent)
        media_row.grid(row=2, column=1, sticky="ew", pady=4)
        ttk.Entry(media_row, textvariable=self.pub_media_var).pack(side="left", fill="x", expand=True)
        ttk.Button(media_row, text="Chọn file…", command=self._pick_publish_media).pack(side="left", padx=(6, 0))
        ttk.Button(media_row, text="⬇ Tải yt-dlp (Proxy)", command=self._download_ytdlp_media).pack(side="left", padx=(6, 0))

        ttk.Label(parent, text="Tiêu đề (YouTube):").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(parent, textvariable=self.pub_title_var).grid(row=3, column=1, sticky="ew", pady=4)

        ttk.Label(parent, text="Link Affiliate gốc:").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(parent, textvariable=self.pub_aff_url_var).grid(row=4, column=1, sticky="ew", pady=4)

        ttk.Label(parent, text="Hashtags:").grid(row=5, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(parent, textvariable=self.pub_hashtags_var).grid(row=5, column=1, sticky="ew", pady=4)

        ttk.Label(parent, text="Mẫu Caption (Spintax):").grid(row=6, column=0, sticky="nw", padx=(0, 8), pady=4)
        self.pub_caption_text = tk.Text(parent, height=5, wrap="word")
        self.pub_caption_text.grid(row=6, column=1, sticky="ew", pady=4)

        pub_opts = ttk.Frame(parent)
        pub_opts.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(2, 4))
        ttk.Checkbutton(
            pub_opts,
            text="Đưa link Affiliate xuống Comment đầu (chống bóp reach)",
            variable=self.pub_aff_in_comment_var,
        ).pack(side="left")
        ttk.Checkbutton(
            pub_opts,
            text="Tự bấm Đăng (Auto-Publish)",
            variable=self.pub_auto_publish_var,
        ).pack(side="left", padx=(16, 0))

        btn_row = ttk.Frame(parent)
        btn_row.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(4, 6))
        ttk.Button(btn_row, text="Xem trước (Render Spintax + Sub-ID)", command=self._preview_publish_pkg).pack(side="left")
        ttk.Button(btn_row, text="Copy Caption", command=self._copy_publish_caption).pack(side="left", padx=(8, 0))
        ttk.Button(
            btn_row,
            text="Mở Studio & Nạp sẵn bài đăng (CDP)",
            style="Accent.TButton",
            command=self._launch_publish_cdp,
        ).pack(side="right")

        ttk.Label(parent, text="Bản xem trước sau khi render:").grid(row=9, column=0, columnspan=2, sticky="w")
        self.pub_preview_text = tk.Text(parent, height=6, wrap="word", state="disabled")
        self.pub_preview_text.grid(row=10, column=0, columnspan=2, sticky="nsew", pady=(4, 0))
        parent.rowconfigure(10, weight=1)

    def _apply_pub_content_picker(self, item_id: str | None = None) -> dict | None:
        item = (
            self.content_store.get(item_id)
            if item_id
            else self._picker_content_map.get(self.pub_content_picker_var.get())
        )
        if not item:
            return None
        self.pub_title_var.set(str(item.get("title") or ""))
        self.pub_caption_text.delete("1.0", "end")
        self.pub_caption_text.insert("1.0", str(item.get("caption_template") or ""))
        self.pub_hashtags_var.set(str(item.get("hashtags") or ""))
        plat_map = {
            "tiktok": "TikTok Studio",
            "youtube": "YouTube Studio",
            "facebook": "Facebook",
        }
        mapped_plat = plat_map.get(str(item.get("platform") or "").strip().lower())
        if mapped_plat and mapped_plat in creator_ops.PUBLISHER_DESTINATIONS:
            self.pub_platform_var.set(mapped_plat)
        media_folder = str(item.get("media_folder") or "").strip()
        if media_folder and Path(media_folder).is_file() and not self.pub_media_var.get().strip():
            self.pub_media_var.set(media_folder)
        self.status_var.set(f"Đã nạp mẫu content “{item.get('title') or ''}” vào Đăng bài đa kênh.")
        return item

    def _apply_pub_link_picker(self, item_id: str | None = None) -> dict | None:
        link = (
            self.affiliate_store.get(item_id)
            if item_id
            else self._picker_link_map.get(self.pub_link_picker_var.get())
        )
        if not link:
            return None
        self.pub_aff_url_var.set(str(link.get("base_url") or ""))
        if not self.pub_title_var.get().strip():
            self.pub_title_var.set(str(link.get("name") or ""))
        self.status_var.set(f"Đã nạp link affiliate “{link.get('name') or ''}” vào Đăng bài đa kênh.")
        return link

    def _pick_publish_media(self) -> None:
        paths = filedialog.askopenfilenames(
            title="Chọn Video hoặc Ảnh để đăng",
            filetypes=[("Media", "*.mp4 *.mov *.webm *.jpg *.jpeg *.png *.webp"), ("All files", "*.*")],
            parent=self,
        )
        if paths:
            self.pub_media_var.set("; ".join(paths))

    def _download_ytdlp_media(self) -> None:
        url = simpledialog.askstring(
            "Tải video yt-dlp (qua Proxy hồ sơ)",
            "Nhập URL TikTok / YouTube / Facebook / Shopee cần tải về làm nguồn đăng:",
            parent=self,
        )
        if not url or not url.strip():
            return
        prof = self._current_profile() or {}
        proxy_url = ""
        proxy_id = str(prof.get("proxy_id") or "").strip()
        if proxy_id:
            with suppress(Exception):
                pstore = core.ProxyStore(core.DATA_ROOT / "proxies.json")
                p_item = pstore.get(proxy_id)
                if p_item and p_item.get("proxy_server"):
                    proxy_url = str(p_item["proxy_server"]).strip()
                    p_user = str(p_item.get("proxy_username") or "").strip()
                    p_pass = core.unprotect_secret(str(p_item.get("proxy_password") or ""))
                    if p_user and "://" in proxy_url and "@" not in proxy_url:
                        scheme, rest = proxy_url.split("://", 1)
                        creds = f"{p_user}:{p_pass}" if p_pass else p_user
                        proxy_url = f"{scheme}://{creds}@{rest}"

        self.status_var.set("Đang tải video bằng yt-dlp…")

        def _work() -> None:
            try:
                from duzk_engine import session_tools

                res = session_tools.download_media_ytdlp(
                    url.strip(),
                    output_dir=core.DATA_ROOT / "media_intake",
                    proxy_url=proxy_url,
                )

                def _done() -> None:
                    if not res.get("ok"):
                        self.status_var.set("Tải video yt-dlp thất bại.")
                        messagebox.showerror("Tải yt-dlp thất bại", str(res.get("error") or "Không tải được video."), parent=self)
                        return
                    dl_path = str(res["path"])
                    existing = [p.strip() for p in self.pub_media_var.get().split(";") if p.strip()]
                    if dl_path not in existing:
                        existing.append(dl_path)
                    self.pub_media_var.set("; ".join(existing))
                    size_mb = round(int(res.get("bytes") or 0) / (1024 * 1024), 2)
                    self.status_var.set(f"Đã tải {Path(dl_path).name} ({size_mb} MB) sẵn sàng nạp.")

                self._safe_ui_call(_done)
            except Exception as exc:
                self._safe_ui_call(
                    lambda err=str(exc): (
                        self.status_var.set("Lỗi tải yt-dlp"),
                        messagebox.showerror("Lỗi yt-dlp", err, parent=self),
                    )
                )

        t = threading.Thread(target=_work, daemon=True)
        self._analytics_thread = t
        t.start()

    def _push_affiliate_to_publisher(self) -> None:
        base_url = self.a_base_url_var.get().strip()
        if not base_url:
            messagebox.showwarning("Thiếu Link Affiliate", "Hãy chọn hoặc nhập URL gốc trước khi đẩy sang Đăng bài.", parent=self)
            return
        name = self.a_name_var.get().strip() or "Sản phẩm hot"
        prof = self._current_profile() or {"id": "", "name": "Profile"}
        batch = creator_ops.build_affiliate_campaign_batch(
            {"name": name, "base_url": base_url},
            [prof],
            platform=self.pub_platform_var.get() or "Facebook",
            affiliate_in_comment=bool(self.pub_aff_in_comment_var.get()),
        )
        self.pub_title_var.set(name[:95])
        self.pub_aff_url_var.set(base_url)
        self.pub_hashtags_var.set("#affiliate #review #dealhot")
        self.pub_caption_text.delete("1.0", "end")
        if batch:
            self.pub_caption_text.insert(
                "1.0",
                f"{{Deal hời hôm nay|Review nhanh|Gợi ý cực ngon}} cho anh em đang tìm {name}! "
                + ("{Link mua mình để ở bình luận đầu nhé 👇|Xem ưu đãi dưới comment 👇}" if self.pub_aff_in_comment_var.get() else ""),
            )
        self.notebook.select(2)
        self._preview_publish_pkg()
        self.status_var.set(f"Đã đẩy nhanh “{name}” sang tab Đăng bài đa kênh.")

    def _build_current_publish_pkg(self) -> dict:
        prof = self._current_profile() or {"id": "", "name": "Profile"}
        media = [p.strip() for p in self.pub_media_var.get().split(";") if p.strip()]
        return creator_ops.build_publish_package(
            prof,
            platform=self.pub_platform_var.get(),
            caption_template=self.pub_caption_text.get("1.0", "end").strip(),
            title_template=self.pub_title_var.get().strip(),
            affiliate_base_url=self.pub_aff_url_var.get().strip(),
            hashtags=self.pub_hashtags_var.get().strip(),
            media_paths=media,
            affiliate_in_comment=bool(self.pub_aff_in_comment_var.get()),
        )

    def _preview_publish_pkg(self) -> dict | None:
        try:
            pkg = self._build_current_publish_pkg()
        except Exception as exc:
            messagebox.showerror("Lỗi tạo nội dung", str(exc), parent=self)
            return None
        lines = []
        if pkg.get("title"):
            lines.append(f"Tiêu đề: {pkg['title']}")
        lines.append(pkg.get("caption") or "")
        if pkg.get("first_comment"):
            lines.append(f"\n💬 Comment đầu (Affiliate):\n{pkg['first_comment']}")
        if pkg.get("media_paths"):
            lines.append(f"\nMedia ({len(pkg['media_paths'])}): {', '.join(Path(m).name for m in pkg['media_paths'])}")
        lines.append(f"\nGhi chú: {pkg.get('notes')}")
        self.pub_preview_text.configure(state="normal")
        self.pub_preview_text.delete("1.0", "end")
        self.pub_preview_text.insert("1.0", "\n".join(lines))
        self.pub_preview_text.configure(state="disabled")
        self.status_var.set(f"Đã render bài đăng cho “{pkg['profile_name']}” ({pkg['platform']}).")
        return pkg

    def _copy_publish_caption(self) -> None:
        pkg = self._preview_publish_pkg()
        if not pkg:
            return
        self.clipboard_clear()
        self.clipboard_append(pkg.get("caption") or "")
        self.update_idletasks()
        self.status_var.set("Đã copy caption hoàn chỉnh vào clipboard.")

    def _launch_publish_cdp(self) -> None:
        prof = self._current_profile()
        if not prof or not prof.get("id"):
            messagebox.showwarning("Chưa chọn hồ sơ", "Hãy chọn một hồ sơ ở góc trên bên phải.", parent=self)
            return
        pkg = self._preview_publish_pkg()
        if not pkg:
            return
        self.clipboard_clear()
        self.clipboard_append(pkg.get("caption") or "")
        pid = prof["id"]
        worker = self.workers.get(pid)
        if not (worker and worker.is_alive() and worker.debug_port):
            if callable(self.open_profile_fn):
                port = api_server.find_free_port()
                started = self.open_profile_fn(prof, debug_port=port, via_api=True)
                if not started:
                    messagebox.showerror("Không mở được hồ sơ", "Hồ sơ bị chặn hoặc chưa sẵn sàng.", parent=self)
                    return
                worker = self.workers.get(pid)
            else:
                messagebox.showwarning("Hồ sơ chưa mở", "Hãy mở hồ sơ có debug_port trước khi nạp bài đăng.", parent=self)
                return

        self.status_var.set(f"Đang mở {pkg['platform']} và nạp bài đăng cho “{prof.get('name')}”…")

        auto_pub = bool(self.pub_auto_publish_var.get())
        auto_cmt = bool(self.pub_aff_in_comment_var.get()) and auto_pub

        def _work() -> None:
            try:
                if worker is not None:
                    worker.ready_event.wait(timeout=25.0)
                port = worker.debug_port if worker else None
                ws = worker.ws_endpoint if worker else None
                res = creator_ops.prepare_publish_via_cdp(
                    debug_port=port,
                    ws_endpoint=ws,
                    package=pkg,
                    auto_publish=auto_pub,
                    auto_comment_affiliate=auto_cmt,
                )
                health_st = (res.get("health") or {}).get("status", "Live")
                msg = (
                    f"Đã mở {res['platform']} ({health_st}) · "
                    f"File: {'OK' if res['file_uploaded'] else 'Chọn tay'} · "
                    f"Caption: {'Đã điền' if res['caption_filled'] else 'Đã copy clipboard'}"
                    + (" · Đã bấm Đăng" if res.get("published") else "")
                    + (" · Đã Comment Aff" if res.get("comment_posted") else "")
                )
                self._safe_ui_call(lambda msg=msg: self.status_var.set(msg))
            except Exception as exc:
                self._safe_ui_call(
                    lambda err=str(exc): messagebox.showerror("Lỗi nạp bài đăng", err, parent=self)
                )

        t = threading.Thread(target=_work, daemon=True)
        self._analytics_thread = t
        t.start()

    # ---- Tab 4: Multi-Account Seeding & Affiliate Campaigns ----
    def _build_campaign_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=2)
        parent.columnconfigure(1, weight=3)
        parent.rowconfigure(0, weight=1)

        left = ttk.Frame(parent)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)

        self.campaign_tree = ttk.Treeview(
            left,
            columns=("name", "platform", "targets"),
            show="headings",
            selectmode="browse",
            height=12,
        )
        for col, lbl, w in (("name", "Chiến dịch", 180), ("platform", "Kênh", 85), ("targets", "URLs", 55)):
            self.campaign_tree.heading(col, text=lbl)
            self.campaign_tree.column(col, width=w, anchor="w")
        self.campaign_tree.grid(row=0, column=0, sticky="nsew")
        self.campaign_tree.bind("<<TreeviewSelect>>", lambda _e: self._on_campaign_select())

        lbtns = ttk.Frame(left)
        lbtns.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(lbtns, text="+ Mới", command=self._new_campaign).pack(side="left")
        ttk.Button(lbtns, text="Xóa", command=self._delete_campaign).pack(side="left", padx=(6, 0))
        ttk.Button(lbtns, text="Xuất CSV", command=lambda: self._export_campaign_report("csv")).pack(side="right")
        ttk.Button(lbtns, text="Xuất Excel", command=lambda: self._export_campaign_report("xlsx")).pack(side="right", padx=(0, 6))

        right = ttk.Frame(parent)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(1, weight=1)

        self.camp_name_var = tk.StringVar()
        self.camp_platform_var = tk.StringVar(value="Facebook")
        self.camp_cooldown_var = tk.StringVar(value="0")
        self.camp_daily_limit_var = tk.StringVar(value="0")
        self.camp_aff_var = tk.StringVar()
        self.camp_tags_var = tk.StringVar()
        self.camp_content_picker_var = tk.StringVar()
        self.camp_link_picker_var = tk.StringVar()
        self.camp_profiles_count_var = tk.StringVar(value="0 hồ sơ (trống = tất cả hợp lệ)")

        picker_bar = ttk.LabelFrame(right, text="Nạp nhanh từ Kho Content & Link Affiliate", padding=5)
        picker_bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        picker_bar.columnconfigure(1, weight=1)
        picker_bar.columnconfigure(4, weight=1)
        ttk.Label(picker_bar, text="Content:").grid(row=0, column=0, sticky="w", padx=(0, 4))
        self.camp_content_picker = ttk.Combobox(
            picker_bar,
            textvariable=self.camp_content_picker_var,
            values=[],
            state="readonly",
            width=20,
        )
        self.camp_content_picker.grid(row=0, column=1, sticky="ew", padx=(0, 4))
        self.camp_content_picker.bind("<<ComboboxSelected>>", lambda _e: self._apply_camp_content_picker())
        ttk.Button(picker_bar, text="Nạp", width=4, command=self._apply_camp_content_picker).grid(
            row=0, column=2, padx=(0, 10)
        )
        ttk.Label(picker_bar, text="Link:").grid(row=0, column=3, sticky="w", padx=(0, 4))
        self.camp_link_picker = ttk.Combobox(
            picker_bar,
            textvariable=self.camp_link_picker_var,
            values=[],
            state="readonly",
            width=20,
        )
        self.camp_link_picker.grid(row=0, column=4, sticky="ew", padx=(0, 4))
        self.camp_link_picker.bind("<<ComboboxSelected>>", lambda _e: self._apply_camp_link_picker())
        ttk.Button(picker_bar, text="Nạp", width=4, command=self._apply_camp_link_picker).grid(row=0, column=5)

        ttk.Label(right, text="Tên chiến dịch:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(right, textvariable=self.camp_name_var).grid(row=1, column=1, sticky="ew", pady=3)

        ttk.Label(right, text="Nền tảng / An toàn:").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=3)
        plat_row = ttk.Frame(right)
        plat_row.grid(row=2, column=1, sticky="ew", pady=3)
        ttk.Combobox(
            plat_row,
            textvariable=self.camp_platform_var,
            values=["Facebook", "TikTok", "YouTube", "Shopee"],
            state="readonly",
            width=16,
        ).pack(side="left")
        ttk.Label(plat_row, text="Cooldown (s):").pack(side="left", padx=(12, 4))
        ttk.Entry(plat_row, textvariable=self.camp_cooldown_var, width=7).pack(side="left")
        ttk.Label(plat_row, text="Tối đa/ngày:").pack(side="left", padx=(12, 4))
        ttk.Entry(plat_row, textvariable=self.camp_daily_limit_var, width=7).pack(side="left")

        ttk.Label(right, text="Link Affiliate gốc:").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(right, textvariable=self.camp_aff_var).grid(row=3, column=1, sticky="ew", pady=3)

        prof_box = ttk.LabelFrame(right, text="Hồ sơ chạy chiến dịch (multi-select)", padding=5)
        prof_box.grid(row=4, column=0, columnspan=2, sticky="ew", pady=3)
        prof_hdr = ttk.Frame(prof_box)
        prof_hdr.pack(fill="x", pady=(0, 3))
        ttk.Button(
            prof_hdr,
            text="Chọn tất cả",
            command=lambda: self._set_campaign_profile_ids([str(p.get("id") or "") for p in self.profiles if p.get("id")]),
        ).pack(side="left")
        ttk.Button(
            prof_hdr,
            text="Bỏ chọn",
            command=lambda: self._set_campaign_profile_ids([]),
        ).pack(side="left", padx=(6, 0))
        ttk.Label(prof_hdr, textvariable=self.camp_profiles_count_var, style="Muted.TLabel").pack(side="right")

        chk_wrap = ttk.Frame(prof_box)
        chk_wrap.pack(fill="x")
        self.camp_profiles_canvas = tk.Canvas(chk_wrap, height=64, highlightthickness=0)
        chk_sb = ttk.Scrollbar(chk_wrap, orient="vertical", command=self.camp_profiles_canvas.yview)
        self.camp_profiles_inner = ttk.Frame(self.camp_profiles_canvas)
        self.camp_profiles_inner.bind(
            "<Configure>",
            lambda _e: self.camp_profiles_canvas.configure(scrollregion=self.camp_profiles_canvas.bbox("all")),
        )
        self.camp_profiles_canvas.create_window((0, 0), window=self.camp_profiles_inner, anchor="nw")
        self.camp_profiles_canvas.configure(yscrollcommand=chk_sb.set)
        self.camp_profiles_canvas.pack(side="left", fill="x", expand=True)
        chk_sb.pack(side="right", fill="y")

        self._camp_profile_vars = {}
        for idx, prof in enumerate(self.profiles):
            pid = str(prof.get("id") or "").strip()
            if not pid:
                continue
            var = tk.BooleanVar(value=False)
            self._camp_profile_vars[pid] = var
            pname = str(prof.get("name") or pid[:8])
            pplat = str(prof.get("platform") or "Khác")
            pstat = str(prof.get("account_status") or "Đang nuôi")
            cb = ttk.Checkbutton(
                self.camp_profiles_inner,
                text=f"{pname} ({pplat} · {pstat})",
                variable=var,
                command=self._update_camp_profiles_count,
            )
            cb.grid(row=idx // 2, column=idx % 2, sticky="w", padx=(0, 14), pady=1)

        ttk.Label(right, text="Danh sách URL mục tiêu\n(mỗi dòng 1 link):").grid(row=5, column=0, sticky="nw", padx=(0, 8), pady=3)
        self.camp_urls_text = tk.Text(right, height=3, wrap="none")
        self.camp_urls_text.grid(row=5, column=1, sticky="ew", pady=3)

        ttk.Label(right, text="Nội dung Seeding\n(Spintax):").grid(row=6, column=0, sticky="nw", padx=(0, 8), pady=3)
        self.camp_caption_text = tk.Text(right, height=3, wrap="word")
        self.camp_caption_text.grid(row=6, column=1, sticky="ew", pady=3)

        cbtns = ttk.Frame(right)
        cbtns.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(5, 3))
        ttk.Button(cbtns, text="Lưu chiến dịch", command=self._save_campaign).pack(side="left")
        ttk.Button(cbtns, text="Lập kế hoạch chống trùng", command=self._plan_campaign).pack(side="left", padx=(6, 0))
        ttk.Button(cbtns, text="Ghi nhận hoàn tất (Ledger)", command=self._mark_plan_recorded).pack(side="right")

        auto_row = ttk.Frame(right)
        auto_row.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(2, 4))
        self.camp_auto_submit_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            auto_row,
            text="Tự động nhấn Gửi (Enter)",
            variable=self.camp_auto_submit_var,
        ).pack(side="left")
        self.camp_stop_btn = ttk.Button(
            auto_row,
            text="Dừng",
            command=self._stop_campaign_auto,
            state="disabled",
        )
        self.camp_stop_btn.pack(side="right", padx=(6, 0))
        self.camp_run_btn = ttk.Button(
            auto_row,
            text="Chạy chiến dịch tự động",
            style="Accent.TButton",
            command=self._run_campaign_auto,
        )
        self.camp_run_btn.pack(side="right")

        prog_row = ttk.Frame(right)
        prog_row.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        self.camp_progress = ttk.Progressbar(prog_row, mode="determinate", maximum=100, value=0)
        self.camp_progress.pack(side="left", fill="x", expand=True)
        self.camp_progress_var = tk.StringVar(value="Sẵn sàng")
        ttk.Label(prog_row, textvariable=self.camp_progress_var, style="Muted.TLabel").pack(
            side="right", padx=(8, 0)
        )

        self.camp_plan_text = tk.Text(right, height=5, wrap="word", state="disabled")
        self.camp_plan_text.grid(row=10, column=0, columnspan=2, sticky="nsew")
        right.rowconfigure(10, weight=1)
        self._update_camp_profiles_count()

    def _selected_campaign_profile_ids(self) -> list[str]:
        return [pid for pid, var in self._camp_profile_vars.items() if var.get()]

    def _set_campaign_profile_ids(self, profile_ids: list[str] | tuple[str, ...] | set[str]) -> None:
        wanted = {str(pid).strip() for pid in (profile_ids or []) if str(pid).strip()}
        for pid, var in self._camp_profile_vars.items():
            var.set(pid in wanted)
        self._update_camp_profiles_count()

    def _update_camp_profiles_count(self) -> None:
        total = len(self._camp_profile_vars)
        chosen = len(self._selected_campaign_profile_ids())
        if chosen == 0:
            self.camp_profiles_count_var.set(f"0/{total} đã chọn (trống = tất cả hồ sơ hợp lệ)")
        else:
            self.camp_profiles_count_var.set(f"{chosen}/{total} hồ sơ đã chọn")

    def _apply_camp_content_picker(self, item_id: str | None = None) -> dict | None:
        item = (
            self.content_store.get(item_id)
            if item_id
            else self._picker_content_map.get(self.camp_content_picker_var.get())
        )
        if not item:
            return None
        if not self.camp_name_var.get().strip():
            self.camp_name_var.set(str(item.get("title") or ""))
        plat = str(item.get("platform") or "").strip()
        if plat in ("Facebook", "TikTok", "YouTube", "Shopee"):
            self.camp_platform_var.set(plat)
        self.camp_caption_text.delete("1.0", "end")
        self.camp_caption_text.insert("1.0", str(item.get("caption_template") or ""))
        self.camp_tags_var.set(str(item.get("hashtags") or ""))
        self.status_var.set(f"Đã nạp mẫu content “{item.get('title') or ''}” vào Chiến dịch Seeding.")
        return item

    def _apply_camp_link_picker(self, item_id: str | None = None) -> dict | None:
        link = (
            self.affiliate_store.get(item_id)
            if item_id
            else self._picker_link_map.get(self.camp_link_picker_var.get())
        )
        if not link:
            return None
        self.camp_aff_var.set(str(link.get("base_url") or ""))
        if not self.camp_name_var.get().strip():
            self.camp_name_var.set(str(link.get("name") or ""))
        self.status_var.set(f"Đã nạp link affiliate “{link.get('name') or ''}” vào Chiến dịch Seeding.")
        return link

    def _safe_ui_call(self, fn) -> None:
        if threading.current_thread() is threading.main_thread():
            with suppress(tk.TclError, RuntimeError):
                if self.winfo_exists():
                    fn()
            return
        self._ui_queue.put(fn)

    def _append_campaign_log(self, line: str) -> None:
        if not self.winfo_exists():
            return
        self.camp_plan_text.configure(state="normal")
        self.camp_plan_text.insert("end", f"{line}\n")
        self.camp_plan_text.see("end")
        self.camp_plan_text.configure(state="disabled")

    def _ensure_profile_cdp(self, profile: dict) -> tuple[int | None, str | None]:
        pid = str(profile.get("id") or "").strip()
        if not pid:
            raise ValueError("Hồ sơ không hợp lệ (thiếu ID).")

        with self._worker_open_lock:
            worker = self.workers.get(pid)
            if not (worker and worker.is_alive() and (worker.debug_port or worker.ws_endpoint)):
                if not callable(self.open_profile_fn):
                    raise RuntimeError(f"Hồ sơ '{profile.get('name') or pid}' chưa mở với debug_port.")
                port = api_server.find_free_port()
                if threading.current_thread() is threading.main_thread():
                    started = self.open_profile_fn(profile, debug_port=port, via_api=True)
                else:
                    done = threading.Event()
                    holder: dict[str, object] = {}

                    def _open_on_main() -> None:
                        try:
                            holder["started"] = self.open_profile_fn(profile, debug_port=port, via_api=True)
                        except Exception as exc:
                            holder["error"] = exc
                        finally:
                            done.set()

                    self._safe_ui_call(_open_on_main)
                    if not done.wait(timeout=15.0):
                        raise TimeoutError(f"Hết thời gian chờ mở hồ sơ '{profile.get('name') or pid}'.")
                    if "error" in holder:
                        raise holder["error"]  # type: ignore[misc]
                    started = bool(holder.get("started"))

                if not started:
                    raise RuntimeError(f"Không mở được hồ sơ '{profile.get('name') or pid}' (có thể bị chặn preflight).")
                worker = self.workers.get(pid)

        if worker is None:
            raise RuntimeError(f"Không tìm thấy worker trình duyệt cho '{profile.get('name') or pid}'.")
        worker.ready_event.wait(timeout=25.0)
        debug_port = worker.debug_port
        ws_endpoint = worker.ws_endpoint
        if not debug_port and not ws_endpoint:
            raise RuntimeError(f"Hồ sơ '{profile.get('name') or pid}' chưa sẵn sàng kết nối CDP.")
        return debug_port, ws_endpoint

    def _run_campaign_auto(self) -> None:
        if self._camp_running:
            return
        camp = self._save_campaign()
        if not camp:
            return
        if not self.profiles:
            messagebox.showwarning("Chưa có hồ sơ", "Không có hồ sơ nào khả dụng để chạy chiến dịch.", parent=self)
            return

        # Warn before multi-account seeding on shared / direct IP
        try:
            px_store = core.ProxyStore()
            target_pids = set(camp.get("profile_ids") or [])
            batch_profs = [p for p in self.profiles if not target_pids or p.get("id") in target_pids]
            ip_audit = creator_ops.audit_ip_isolation(batch_profs, px_store.proxies)
            if ip_audit.get("risk_level") == "high" and len(batch_profs) >= 2:
                proceed = messagebox.askyesno(
                    "Cảnh báo chung IP khi Seeding",
                    f"{ip_audit['summary']}\n\n"
                    "Chạy seeding nhiều nick trên cùng 1 IP dễ bị khóa hàng loạt/checkpoint.\n"
                    "Bạn vẫn muốn tiếp tục chạy chiến dịch?",
                    parent=self,
                )
                if not proceed:
                    return
        except Exception:
            pass

        auto_submit = bool(self.camp_auto_submit_var.get())
        self._camp_stop_event.clear()
        self._camp_running = True
        self.camp_run_btn.configure(state="disabled")
        self.camp_stop_btn.configure(state="normal")
        self.camp_progress.configure(maximum=100, value=0)
        self.camp_progress_var.set("Đang khởi chạy…")
        self.status_var.set(f"Đang chạy chiến dịch tự động “{camp['name']}”…")

        self.camp_plan_text.configure(state="normal")
        self.camp_plan_text.delete("1.0", "end")
        self.camp_plan_text.insert(
            "end",
            f"Bắt đầu chiến dịch: {camp['name']} ({camp.get('platform') or 'Facebook'})"
            f" · Tự động gửi: {'Bật' if auto_submit else 'Tắt'}\n",
        )
        self.camp_plan_text.configure(state="disabled")

        def _runner(task: dict) -> dict:
            pid = str(task.get("profile_id") or "").strip()
            prof = self._profiles_by_id.get(pid)
            if prof is None:
                return {"ok": False, "error": f"Không tìm thấy hồ sơ ID {pid}."}
            port, ws = self._ensure_profile_cdp(prof)
            return creator_ops.execute_seeding_task_cdp(
                task=task,
                debug_port=port,
                ws_endpoint=ws,
                auto_submit=auto_submit,
            )

        def _on_progress(payload: dict) -> None:
            completed = int(payload.get("completed") or 0)
            total = max(1, int(payload.get("total") or 1))
            ok_cnt = int(payload.get("ok") or 0)
            fail_cnt = int(payload.get("failed") or 0)
            skip_cnt = int(payload.get("skipped") or 0)
            task = payload.get("task") or {}
            res = payload.get("result") or {}
            pname = task.get("profile_name") or task.get("profile_id") or "Hồ sơ"
            url = task.get("target_url") or ""
            if res.get("skipped"):
                tag = "BỎ QUA"
                detail = str(res.get("error") or "Đã dừng")
            elif res.get("ok"):
                tag = "OK"
                if res.get("submitted"):
                    detail = "Đã điền & gửi"
                elif res.get("comment_filled"):
                    detail = "Đã điền (chưa gửi)"
                else:
                    detail = "Đã mở trang (chưa thấy ô bình luận)"
            else:
                tag = "LỖI"
                detail = str(res.get("error") or "Thất bại")

            line = f"[{completed}/{total}] [{tag}] {pname} -> {url} · {detail}"

            def _ui_step() -> None:
                self.camp_progress.configure(maximum=total, value=completed)
                self.camp_progress_var.set(f"{completed}/{total} (OK {ok_cnt} · Lỗi {fail_cnt} · Bỏ qua {skip_cnt})")
                self._append_campaign_log(line)

            self._safe_ui_call(_ui_step)

        def _worker() -> None:
            try:
                summary = creator_ops.run_campaign_tasks(
                    camp,
                    self.profiles,
                    ledger=self.campaign_ledger,
                    runner_fn=_runner,
                    max_concurrent=2,
                    min_interval_seconds=float(camp.get("min_interval_seconds") or 0),
                    max_daily_posts=int(camp.get("max_daily_posts") or 0),
                    stop_event=self._camp_stop_event,
                    on_progress=_on_progress,
                )

                def _ui_done() -> None:
                    self._camp_running = False
                    self.camp_run_btn.configure(state="normal")
                    self.camp_stop_btn.configure(state="disabled")
                    total = int(summary.get("total") or 0)
                    ok_cnt = int(summary.get("ok_count") or 0)
                    fail_cnt = int(summary.get("failed_count") or 0)
                    skip_cnt = int(summary.get("skipped_count") or 0)
                    dup_cnt = int(summary.get("skipped_duplicates") or 0)
                    self.camp_progress.configure(maximum=max(1, total), value=max(1, total) if total == 0 else ok_cnt + fail_cnt + skip_cnt)
                    self.camp_progress_var.set(
                        f"Xong: OK {ok_cnt}/{total} · Lỗi {fail_cnt} · Trùng {dup_cnt}"
                    )
                    self._append_campaign_log(
                        f"\nHoàn tất chiến dịch: tổng {total}, OK {ok_cnt}, lỗi {fail_cnt}, "
                        f"dừng/bỏ qua {skip_cnt}, bỏ qua trùng lịch sử {dup_cnt}."
                    )
                    self.status_var.set(
                        f"Chiến dịch “{camp['name']}” xong: OK {ok_cnt}/{total}, lỗi {fail_cnt}, trùng {dup_cnt}."
                    )

                self._safe_ui_call(_ui_done)
            except Exception as exc:
                err_msg = str(exc)

                def _ui_err() -> None:
                    self._camp_running = False
                    self.camp_run_btn.configure(state="normal")
                    self.camp_stop_btn.configure(state="disabled")
                    self.camp_progress_var.set("Lỗi khi chạy")
                    self._append_campaign_log(f"[LỖI] {err_msg}")
                    self.status_var.set(f"Lỗi chạy chiến dịch: {err_msg}")

                self._safe_ui_call(_ui_err)

        threading.Thread(target=_worker, daemon=True).start()

    def _stop_campaign_auto(self) -> None:
        if not self._camp_running:
            return
        self._camp_stop_event.set()
        self.camp_stop_btn.configure(state="disabled")
        self.camp_progress_var.set("Đang dừng…")
        self.status_var.set("Đang yêu cầu dừng chiến dịch seeding…")

    def _refresh_campaigns(self, *, preserve_selection: bool = False) -> None:
        if not hasattr(self, "campaign_tree"):
            return
        selected_id = ""
        if preserve_selection:
            sel = self.campaign_tree.selection()
            if sel:
                selected_id = sel[0]
        for iid in self.campaign_tree.get_children():
            self.campaign_tree.delete(iid)
        for camp in self.campaign_store.load():
            self.campaign_tree.insert(
                "",
                "end",
                iid=camp["id"],
                values=(camp.get("name", ""), camp.get("platform", ""), len(camp.get("target_urls") or [])),
            )
        if preserve_selection and selected_id and self.campaign_tree.exists(selected_id):
            self.campaign_tree.selection_set(selected_id)
        self._store_mtimes = self._snapshot_store_mtimes()

    def _new_campaign(self) -> None:
        self._editing_campaign_id = ""
        self.camp_name_var.set("")
        self.camp_platform_var.set("Facebook")
        self.camp_cooldown_var.set("0")
        self.camp_daily_limit_var.set("0")
        self.camp_aff_var.set("")
        self.camp_tags_var.set("")
        self.camp_urls_text.delete("1.0", "end")
        self.camp_caption_text.delete("1.0", "end")
        self._set_campaign_profile_ids([])

    def _on_campaign_select(self) -> None:
        sel = self.campaign_tree.selection()
        if not sel:
            return
        camp = self.campaign_store.get(sel[0])
        if not camp:
            return
        self._editing_campaign_id = camp["id"]
        self.camp_name_var.set(camp.get("name", ""))
        self.camp_platform_var.set(camp.get("platform", "Facebook"))
        self.camp_cooldown_var.set(str(int(camp.get("min_interval_seconds") or 0)))
        self.camp_daily_limit_var.set(str(int(camp.get("max_daily_posts") or 0)))
        self.camp_aff_var.set(camp.get("affiliate_base_url", ""))
        self.camp_tags_var.set(camp.get("hashtags", ""))
        self.camp_urls_text.delete("1.0", "end")
        self.camp_urls_text.insert("1.0", "\n".join(camp.get("target_urls") or []))
        self.camp_caption_text.delete("1.0", "end")
        self.camp_caption_text.insert("1.0", camp.get("caption_template", ""))
        self._set_campaign_profile_ids(camp.get("profile_ids") or [])

    def _save_campaign(self) -> dict | None:
        try:
            cooldown_val = max(0, int(float((self.camp_cooldown_var.get() or "0").strip())))
            daily_val = max(0, int(float((self.camp_daily_limit_var.get() or "0").strip())))
            selected_profile_ids = self._selected_campaign_profile_ids()
            saved = self.campaign_store.upsert(
                {
                    "id": self._editing_campaign_id,
                    "name": self.camp_name_var.get().strip(),
                    "platform": self.camp_platform_var.get().strip(),
                    "min_interval_seconds": cooldown_val,
                    "max_daily_posts": daily_val,
                    "affiliate_base_url": self.camp_aff_var.get().strip(),
                    "hashtags": self.camp_tags_var.get().strip(),
                    "profile_ids": selected_profile_ids,
                    "target_urls": self.camp_urls_text.get("1.0", "end").strip(),
                    "caption_template": self.camp_caption_text.get("1.0", "end").strip(),
                }
            )
        except Exception as exc:
            messagebox.showerror("Không thể lưu chiến dịch", str(exc), parent=self)
            return None
        self._editing_campaign_id = saved["id"]
        self._refresh_campaigns(preserve_selection=True)
        if self.campaign_tree.exists(saved["id"]):
            self.campaign_tree.selection_set(saved["id"])
        self.status_var.set(f"Đã lưu chiến dịch “{saved['name']}”.")
        return saved

    def _delete_campaign(self) -> None:
        sel = self.campaign_tree.selection()
        if not sel:
            return
        if self.campaign_store.remove(sel[0]):
            self._new_campaign()
            self._refresh_campaigns()
            self.status_var.set("Đã xóa chiến dịch.")

    def _plan_campaign(self) -> None:
        camp = self._save_campaign() if not self._editing_campaign_id else self.campaign_store.get(self._editing_campaign_id)
        if not camp:
            return
        camp = {**camp, "profile_ids": self._selected_campaign_profile_ids()}
        plan = self.campaign_ledger.plan_tasks(camp, self.profiles)
        self._planned_tasks = list(plan.get("tasks") or [])
        lines = [
            f"Chiến dịch: {camp['name']} — Cần chạy: {plan['planned_count']} tác vụ (đã bỏ qua {plan['skipped_duplicates']} trùng lặp).",
            "",
        ]
        for idx, t in enumerate(self._planned_tasks[:30], start=1):
            lines.append(f"{idx}. [{t['profile_name']}] -> {t['target_url']}")
            if t.get("tracked_url"):
                lines.append(f"   Link: {t['tracked_url']}")
        self.camp_plan_text.configure(state="normal")
        self.camp_plan_text.delete("1.0", "end")
        self.camp_plan_text.insert("1.0", "\n".join(lines))
        self.camp_plan_text.configure(state="disabled")
        self.status_var.set(f"Kế hoạch chiến dịch: {plan['planned_count']} tác vụ mới, bỏ qua {plan['skipped_duplicates']} trùng.")

    def _mark_plan_recorded(self) -> None:
        if not self._planned_tasks:
            messagebox.showinfo("Chưa có kế hoạch", "Hãy bấm 'Lập kế hoạch chống trùng' trước.", parent=self)
            return
        for t in self._planned_tasks:
            self.campaign_ledger.record_action(
                campaign_id=t["campaign_id"],
                campaign_name=t["campaign_name"],
                profile_id=t["profile_id"],
                profile_name=t["profile_name"],
                platform=t["platform"],
                target_url=t["target_url"],
                rendered_text=t["rendered_text"],
                tracked_url=t.get("tracked_url", ""),
                status="ok",
            )
        count = len(self._planned_tasks)
        self._planned_tasks = []
        self.status_var.set(f"Đã ghi nhận {count} tác vụ vào lịch sử chống trùng (campaign_history.jsonl).")

    def _export_campaign_report(self, fmt: str) -> None:
        ext = ".xlsx" if fmt == "xlsx" else ".csv"
        save_path = filedialog.asksaveasfilename(
            title="Xuất báo cáo chiến dịch Affiliate / Seeding",
            initialfile=f"campaign-report-{datetime.now():%Y%m%d}{ext}",
            defaultextension=ext,
            filetypes=[("Excel Workbook", "*.xlsx"), ("CSV", "*.csv")],
            parent=self,
        )
        if not save_path:
            return
        res = self.campaign_ledger.export_report(save_path, campaign_id=self._editing_campaign_id)
        self.status_var.set(f"Đã xuất {res['rows']} dòng báo cáo ra {Path(res['path']).name}.")
        messagebox.showinfo("Xuất báo cáo thành công", f"Đã xuất {res['rows']} dòng tại:\n{res['path']}", parent=self)

    # ---- Tab 5: Channel Analytics & KPI Dashboard ----
    @staticmethod
    def _format_metric_with_delta(value: int | None, delta: int | None = None) -> str:
        if value is None:
            return "—"
        base = f"{int(value):,}"
        if delta is not None and int(delta) != 0:
            sign = "+" if int(delta) > 0 else ""
            return f"{base} ({sign}{int(delta):,})"
        return base

    def _build_analytics_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1)

        toolbar = ttk.Frame(parent)
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 8))

        ttk.Label(toolbar, text="Nền tảng:").pack(side="left", padx=(0, 6))
        self.analytics_platform_var = tk.StringVar(value="TikTok Studio")
        ttk.Combobox(
            toolbar,
            textvariable=self.analytics_platform_var,
            values=["TikTok Studio", "YouTube Studio", "Facebook"],
            state="readonly",
            width=16,
        ).pack(side="left")

        self.analytics_collect_btn = ttk.Button(
            toolbar,
            text="Thu thập hồ sơ đang chọn (CDP)",
            style="Accent.TButton",
            command=self._collect_selected_channel_metrics,
        )
        self.analytics_collect_btn.pack(side="left", padx=(8, 0))

        self.analytics_batch_btn = ttk.Button(
            toolbar,
            text="⚡ Thu thập hàng loạt",
            command=self._collect_batch_channel_metrics,
        )
        self.analytics_batch_btn.pack(side="left", padx=(6, 0))

        ttk.Button(
            toolbar,
            text="Xuất Excel",
            command=lambda: self._export_analytics_report("xlsx"),
        ).pack(side="right")
        ttk.Button(
            toolbar,
            text="Xuất CSV",
            command=lambda: self._export_analytics_report("csv"),
        ).pack(side="right", padx=(0, 6))
        ttk.Button(
            toolbar,
            text="Làm mới",
            command=self._refresh_analytics,
        ).pack(side="right", padx=(0, 6))

        insights_bar = ttk.LabelFrame(parent, text="Insights & Cảnh báo Portfolio", padding=8)
        insights_bar.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.analytics_insights_var = tk.StringVar(value="Tổng quan: Chưa có dữ liệu kênh.")
        self.analytics_alerts_var = tk.StringVar(value="Cảnh báo: Không có.")
        self.analytics_alerts_detail_var = tk.StringVar(value="")
        ttk.Label(insights_bar, textvariable=self.analytics_insights_var, font=("Segoe UI Semibold", 9)).pack(
            anchor="w"
        )
        ttk.Label(insights_bar, textvariable=self.analytics_alerts_var, style="Muted.TLabel").pack(
            anchor="w", pady=(2, 0)
        )
        ttk.Label(insights_bar, textvariable=self.analytics_alerts_detail_var, style="Muted.TLabel").pack(
            anchor="w", pady=(2, 0)
        )

        tree_wrap = ttk.Frame(parent)
        tree_wrap.grid(row=2, column=0, sticky="nsew")
        tree_wrap.columnconfigure(0, weight=1)
        tree_wrap.rowconfigure(0, weight=1)

        cols = ("profile", "platform", "followers", "views", "likes", "videos", "health", "updated")
        self.analytics_tree = ttk.Treeview(
            tree_wrap,
            columns=cols,
            show="headings",
            selectmode="browse",
            height=12,
        )
        col_specs = (
            ("profile", "Hồ sơ", 170, "w"),
            ("platform", "Nền tảng", 95, "w"),
            ("followers", "Followers / Subs", 135, "e"),
            ("views", "Views", 135, "e"),
            ("likes", "Likes", 125, "e"),
            ("videos", "Videos", 80, "e"),
            ("health", "Sức khỏe", 95, "center"),
            ("updated", "Cập nhật", 140, "w"),
        )
        for col, heading, width, anchor in col_specs:
            self.analytics_tree.heading(col, text=heading)
            self.analytics_tree.column(col, width=width, anchor=anchor)

        y_sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.analytics_tree.yview)
        x_sb = ttk.Scrollbar(tree_wrap, orient="horizontal", command=self.analytics_tree.xview)
        self.analytics_tree.configure(yscrollcommand=y_sb.set, xscrollcommand=x_sb.set)
        self.analytics_tree.grid(row=0, column=0, sticky="nsew")
        y_sb.grid(row=0, column=1, sticky="ns")
        x_sb.grid(row=1, column=0, sticky="ew")

        self.analytics_summary_var = tk.StringVar(value="Chưa có dữ liệu kênh.")
        ttk.Label(parent, textvariable=self.analytics_summary_var, style="Muted.TLabel").grid(
            row=3, column=0, sticky="w", pady=(8, 0)
        )

    def _refresh_analytics(self) -> None:
        if not hasattr(self, "analytics_tree"):
            return
        self.metrics_store.load()
        for iid in self.analytics_tree.get_children():
            self.analytics_tree.delete(iid)
        rows = self.metrics_store.summarize_channels()
        for row in rows:
            self.analytics_tree.insert(
                "",
                "end",
                values=(
                    row.get("profile_name") or row.get("profile_id") or "",
                    row.get("platform") or "",
                    self._format_metric_with_delta(row.get("followers"), row.get("delta_followers")),
                    self._format_metric_with_delta(row.get("views"), row.get("delta_views")),
                    self._format_metric_with_delta(row.get("likes"), row.get("delta_likes")),
                    self._format_metric_with_delta(row.get("videos")),
                    row.get("health_status") or "Live",
                    str(row.get("timestamp") or "").replace("T", " "),
                ),
            )
        insights = analytics_core.compute_channel_insights(self.metrics_store, profiles=self.profiles)
        self._latest_insights = insights
        totals = insights.get("totals") or {}
        counts = insights.get("alert_counts") or {}
        alerts = insights.get("alerts") or []
        movers = insights.get("movers") or {}
        top_views = (movers.get("views_up") or [None])[0]
        top_mover_txt = (
            f" · Top Mover: {top_views.get('profile_name')} (+{int(top_views.get('delta_views') or 0):,} views)"
            if isinstance(top_views, dict)
            else ""
        )
        self.analytics_insights_var.set(
            f"Portfolio: {totals.get('channels_count', 0)} kênh · "
            f"Followers: {int(totals.get('followers') or 0):,} · "
            f"Views: {int(totals.get('views') or 0):,} · "
            f"Likes: {int(totals.get('likes') or 0):,} · "
            f"Engagement: {float(totals.get('engagement_rate') or 0.0):.2f}%{top_mover_txt}"
        )
        if counts.get("total", 0) > 0:
            self.analytics_alerts_var.set(
                f"Cảnh báo ({counts.get('total', 0)}): "
                f"Checkpoint/Die={counts.get('checkpoint_or_die', 0)} · "
                f"Tụt Follower={counts.get('follower_drop', 0)} · "
                f"Dữ liệu cũ={counts.get('stale_metrics', 0)} · "
                f"View Spike={counts.get('view_spike', 0)}"
            )
            self.analytics_alerts_detail_var.set(" | ".join(str(a.get("message") or "") for a in alerts[:2]))
        else:
            self.analytics_alerts_var.set("Cảnh báo: Tất cả kênh ổn định, không có cảnh báo bất thường.")
            self.analytics_alerts_detail_var.set("")

        self.analytics_summary_var.set(
            f"Hiển thị {len(rows)} kênh (tổng {len(self.metrics_store.snapshots)} bản ghi lịch sử)."
            if rows
            else "Chưa có dữ liệu kênh. Chọn hồ sơ ở góc trên bên phải và bấm Thu thập số liệu (CDP)."
        )
        self._store_mtimes = self._snapshot_store_mtimes()

    def _build_batch_analytics_targets(self) -> list[dict]:
        targets: list[dict] = []
        fallback_plat = self.analytics_platform_var.get().strip() or "TikTok Studio"
        for prof in self.profiles:
            pid = str(prof.get("id") or "").strip()
            if not pid:
                continue
            acc_status = str(prof.get("account_status") or "").strip().lower()
            if acc_status in ("checkpoint", "die"):
                continue
            norm_plat = analytics_core.normalize_platform_name(str(prof.get("platform") or ""))
            if norm_plat in analytics_core.CHANNEL_STUDIO_URLS:
                targets.append({"profile": prof, "platform": norm_plat})
        if not targets:
            for prof in self.profiles:
                pid = str(prof.get("id") or "").strip()
                worker = self.workers.get(pid) if pid else None
                if worker and worker.is_alive():
                    targets.append({"profile": prof, "platform": fallback_plat})
        if not targets:
            cur = self._current_profile()
            if cur and cur.get("id"):
                targets.append({"profile": cur, "platform": fallback_plat})
        return targets

    def _collect_batch_channel_metrics(self) -> None:
        if self._analytics_collecting:
            return
        targets = self._build_batch_analytics_targets()
        if not targets:
            messagebox.showwarning(
                "Không có kênh hợp lệ",
                "Không tìm thấy hồ sơ TikTok / YouTube / Facebook nào đang hoạt động để thu thập hàng loạt.",
                parent=self,
            )
            return

        self._analytics_collecting = True
        self.analytics_collect_btn.configure(state="disabled")
        self.analytics_batch_btn.configure(state="disabled")
        self.status_var.set(f"Đang thu thập hàng loạt cho {len(targets)} kênh…")

        def _on_progress(info: dict) -> None:
            comp = int(info.get("completed") or 0)
            tot = max(1, int(info.get("total") or 1))
            pname = str(info.get("profile_name") or info.get("profile_id") or "")
            plat = str(info.get("platform") or "")
            self._safe_ui_call(
                lambda: self.status_var.set(f"Batch Analytics [{comp}/{tot}]: {pname} ({plat})")
            )

        def _work() -> None:
            try:
                summary = analytics_core.collect_batch_channel_metrics(
                    targets,
                    store=self.metrics_store,
                    endpoint_resolver=self._ensure_profile_cdp,
                    max_concurrent=2,
                    on_progress=_on_progress,
                )

                def _ui_done() -> None:
                    self._analytics_collecting = False
                    self.analytics_collect_btn.configure(state="normal")
                    self.analytics_batch_btn.configure(state="normal")
                    self._refresh_analytics()
                    self.status_var.set(
                        f"Batch Analytics hoàn tất: OK {summary['ok_count']}/{summary['total']} · "
                        f"Lỗi {summary['failed_count']} · Bỏ qua {summary['skipped_count']}."
                    )

                self._safe_ui_call(_ui_done)
            except Exception as exc:
                err_msg = str(exc)

                def _ui_err() -> None:
                    self._analytics_collecting = False
                    self.analytics_collect_btn.configure(state="normal")
                    self.analytics_batch_btn.configure(state="normal")
                    self.status_var.set(f"Lỗi thu thập hàng loạt: {err_msg}")
                    messagebox.showerror("Lỗi Batch Analytics", err_msg, parent=self)

                self._safe_ui_call(_ui_err)

        t = threading.Thread(target=_work, daemon=True)
        self._analytics_thread = t
        t.start()

    def _collect_selected_channel_metrics(self) -> None:
        if self._analytics_collecting:
            return
        prof = self._current_profile()
        if not prof or not prof.get("id"):
            messagebox.showwarning("Chưa chọn hồ sơ", "Hãy chọn một hồ sơ ở góc trên bên phải.", parent=self)
            return

        platform = self.analytics_platform_var.get().strip() or "TikTok Studio"
        self._analytics_collecting = True
        self.analytics_collect_btn.configure(state="disabled")
        self.analytics_batch_btn.configure(state="disabled")
        self.status_var.set(f"Đang thu thập số liệu {platform} cho “{prof.get('name')}”…")

        def _work() -> None:
            try:
                port, ws = self._ensure_profile_cdp(prof)
                res = analytics_core.collect_channel_metrics_via_cdp(
                    profile=prof,
                    platform=platform,
                    debug_port=port,
                    ws_endpoint=ws,
                )
                saved = self.metrics_store.record_snapshot(
                    profile_id=res.get("profile_id") or str(prof.get("id") or ""),
                    profile_name=res.get("profile_name") or str(prof.get("name") or ""),
                    platform=res.get("platform") or platform,
                    url=res.get("url") or "",
                    followers=res.get("followers"),
                    views=res.get("views"),
                    likes=res.get("likes"),
                    videos=res.get("videos"),
                    health_status=res.get("health_status") or "Live",
                    raw_metrics=res.get("raw_metrics"),
                    timestamp=res.get("timestamp"),
                )

                def _ui_done() -> None:
                    self._analytics_collecting = False
                    self.analytics_collect_btn.configure(state="normal")
                    self.analytics_batch_btn.configure(state="normal")
                    self._refresh_analytics()
                    self.status_var.set(
                        f"Đã thu thập {saved['platform']} cho “{saved['profile_name']}” "
                        f"({saved['health_status']}): "
                        f"Followers={self._format_metric_with_delta(saved.get('followers'))}, "
                        f"Views={self._format_metric_with_delta(saved.get('views'))}."
                    )

                self._safe_ui_call(_ui_done)
            except Exception as exc:
                err_msg = str(exc)

                def _ui_err() -> None:
                    self._analytics_collecting = False
                    self.analytics_collect_btn.configure(state="normal")
                    self.analytics_batch_btn.configure(state="normal")
                    self.status_var.set(f"Lỗi thu thập số liệu: {err_msg}")
                    messagebox.showerror("Lỗi thu thập số liệu kênh", err_msg, parent=self)

                self._safe_ui_call(_ui_err)

        t = threading.Thread(target=_work, daemon=True)
        self._analytics_thread = t
        t.start()

    def _export_analytics_report(self, fmt: str) -> None:
        ext = ".xlsx" if fmt == "xlsx" else ".csv"
        save_path = filedialog.asksaveasfilename(
            title="Xuất báo cáo số liệu kênh (Analytics)",
            initialfile=f"channel-analytics-{datetime.now():%Y%m%d}{ext}",
            defaultextension=ext,
            filetypes=[("Excel Workbook", "*.xlsx"), ("CSV", "*.csv")],
            parent=self,
        )
        if not save_path:
            return
        try:
            res = self.metrics_store.export_report(save_path)
        except Exception as exc:
            messagebox.showerror("Lỗi xuất báo cáo", str(exc), parent=self)
            return
        self.status_var.set(f"Đã xuất {res['rows']} dòng báo cáo kênh ra {Path(res['path']).name}.")
        messagebox.showinfo("Xuất báo cáo thành công", f"Đã xuất {res['rows']} dòng tại:\n{res['path']}", parent=self)


class WarmupQueueDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        store: core.ProfileStore,
        proxy_store: core.ProxyStore,
        *,
        selected_ids: list[str] | None = None,
        active_workers: dict | None = None,
        assigned_profile_ids: set[str] | None = None,
        on_updated=None,
    ):
        super().__init__(parent)
        self.store = store
        self.proxy_store = proxy_store
        self.selected_ids = list(selected_ids or [])
        self.active_workers = active_workers if active_workers is not None else {}
        self.assigned_profile_ids = assigned_profile_ids
        self.on_updated = on_updated

        self.social_presets = warmup_presets.social_warmup_presets()
        self.cookie_robot_presets = [
            p
            for p in workflow_core.builtin_presets()
            if "cookie-robot-" in str(p.get("id") or "").lower()
        ]
        self.presets = self.social_presets + self.cookie_robot_presets
        self._preset_map = {p["name"]: p for p in self.presets}
        self._ui_queue: queue.Queue = queue.Queue()
        self._stop_event = threading.Event()
        self._running = False
        self._queued_profiles: list[dict] = []

        self.title("Hàng đợi Nuôi nick tự động (Warm-up Queue)")
        self.geometry("940x680")
        self.minsize(820, 580)
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        shell = ttk.Frame(self, padding=16)
        shell.pack(fill="both", expand=True)

        ttk.Label(shell, text="Hàng đợi Nuôi nick & Kiểm tra kênh", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Ưu tiên hồ sơ chưa từng nuôi hoặc nuôi lâu nhất. Tự động bỏ qua nick Checkpoint / Die khi chạy hàng đợi.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 10))

        cfg = ttk.LabelFrame(shell, text="Cấu hình chạy hàng đợi", padding=10)
        cfg.pack(fill="x", pady=(0, 10))
        cfg.columnconfigure(1, weight=1)
        cfg.columnconfigure(3, weight=1)

        self._auto_match_label = "✨ Tự động theo nền tảng hồ sơ"
        self.preset_var = tk.StringVar(value=self._auto_match_label)
        self.platform_var = tk.StringVar(value="Tất cả nền tảng")
        self.acc_status_var = tk.StringVar(value="Tất cả nick (trừ Checkpoint/Die)")
        self.only_selected_var = tk.BooleanVar(value=False)
        self.concurrency_var = tk.IntVar(value=2)
        self.headless_var = tk.BooleanVar(value=False)
        self.preset_desc_var = tk.StringVar()

        ttk.Label(cfg, text="Kịch bản Warm-up:").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=4)
        self.preset_box = ttk.Combobox(
            cfg,
            textvariable=self.preset_var,
            values=[self._auto_match_label, *[p["name"] for p in self.presets]],
            state="readonly",
            width=36,
        )
        self.preset_box.grid(row=0, column=1, sticky="ew", padx=(0, 14), pady=4)
        self.preset_box.bind("<<ComboboxSelected>>", lambda _e: self._on_preset_changed())

        ttk.Label(cfg, text="Số luồng song song:").grid(row=0, column=2, sticky="w", padx=(0, 8), pady=4)
        ttk.Spinbox(cfg, from_=1, to=4, textvariable=self.concurrency_var, width=6, state="readonly").grid(
            row=0, column=3, sticky="w", pady=4
        )

        ttk.Label(cfg, text="Lọc nền tảng:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        pf_box = ttk.Combobox(
            cfg,
            textvariable=self.platform_var,
            values=["Tất cả nền tảng", "Facebook", "TikTok", "YouTube", "Shopee", "Google", "Khác"],
            state="readonly",
            width=22,
        )
        pf_box.grid(row=1, column=1, sticky="ew", padx=(0, 14), pady=4)
        pf_box.bind("<<ComboboxSelected>>", lambda _e: self._refresh_queue())

        ttk.Label(cfg, text="Tình trạng nick:").grid(row=1, column=2, sticky="w", padx=(0, 8), pady=4)
        st_box = ttk.Combobox(
            cfg,
            textvariable=self.acc_status_var,
            values=["Tất cả nick (trừ Checkpoint/Die)", *account_vault.ACCOUNT_STATUSES],
            state="readonly",
            width=28,
        )
        st_box.grid(row=1, column=3, sticky="ew", pady=4)
        st_box.bind("<<ComboboxSelected>>", lambda _e: self._refresh_queue())

        opts_row = ttk.Frame(cfg)
        opts_row.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(6, 2))
        sel_chk = ttk.Checkbutton(
            opts_row,
            text=f"Chỉ chạy các hồ sơ đang chọn ({len(self.selected_ids)})",
            variable=self.only_selected_var,
            command=self._refresh_queue,
        )
        sel_chk.pack(side="left")
        if not self.selected_ids:
            sel_chk.configure(state="disabled")

        ttk.Checkbutton(
            opts_row,
            text="Chạy ẩn trình duyệt (Headless)",
            variable=self.headless_var,
        ).pack(side="left", padx=(18, 0))

        ttk.Button(
            opts_row,
            text="Đồng bộ Platform & Tags từ tài khoản đã quét",
            command=self._sync_platforms_from_detected,
        ).pack(side="right")

        self.cookie_robot_btn = ttk.Button(
            opts_row,
            text="🍪 Cookie Robot (Pre-Login)",
            command=self._select_cookie_robot_preset,
        )
        self.cookie_robot_btn.pack(side="right", padx=(0, 8))
        if not self.cookie_robot_presets:
            self.cookie_robot_btn.configure(state="disabled")

        ttk.Label(cfg, textvariable=self.preset_desc_var, style="Muted.TLabel").grid(
            row=3, column=0, columnspan=4, sticky="w", pady=(4, 0)
        )

        # Daily Auto-Scheduler bar
        self.schedule_store = creator_ops.WarmupScheduleStore()
        self.warmup_log_store = creator_ops.WarmupLogStore()
        sched_cfg = self.schedule_store.load()
        today_stats = self.warmup_log_store.daily_summary()

        sched_bar = ttk.LabelFrame(shell, text="Lịch nuôi nick tự động hằng ngày & Chống Checkpoint", padding=8)
        sched_bar.pack(fill="x", pady=(0, 8))
        self.sched_enabled_var = tk.BooleanVar(value=bool(sched_cfg.get("enabled", False)))
        self.sched_time_var = tk.StringVar(value=str(sched_cfg.get("daily_time") or "09:00"))
        self.sched_max_var = tk.IntVar(value=int(sched_cfg.get("max_profiles_per_run") or 6))
        self.sched_info_var = tk.StringVar(
            value=(
                f"Hôm nay ({today_stats['date']}): {today_stats['total_runs']} lượt · "
                f"OK {today_stats['ok']} · Checkpoint/Cảnh báo {today_stats['checkpoints']}"
            )
        )
        ttk.Checkbutton(sched_bar, text="Tự chạy mỗi ngày lúc", variable=self.sched_enabled_var).pack(side="left")
        ttk.Entry(sched_bar, textvariable=self.sched_time_var, width=7).pack(side="left", padx=(6, 12))
        ttk.Label(sched_bar, text="Tối đa:").pack(side="left")
        ttk.Spinbox(sched_bar, from_=1, to=32, textvariable=self.sched_max_var, width=4, state="readonly").pack(side="left", padx=(4, 4))
        ttk.Label(sched_bar, text="hồ sơ/ngày").pack(side="left", padx=(0, 12))
        ttk.Button(sched_bar, text="Lưu lịch", command=self._save_warmup_schedule).pack(side="left")
        ttk.Button(sched_bar, text="🔔 Thông báo", command=self._open_notify_settings).pack(side="left", padx=(6, 0))
        ttk.Label(sched_bar, textvariable=self.sched_info_var, style="Muted.TLabel").pack(side="right")

        # Queue table
        tree_wrap = ttk.Frame(shell)
        tree_wrap.pack(fill="both", expand=True, pady=(0, 8))
        self.queue_tree = ttk.Treeview(
            tree_wrap,
            columns=("name", "platform", "acc_status", "last_warmed", "run_status"),
            show="headings",
            selectmode="browse",
            height=9,
        )
        for col, title, width in (
            ("name", "Hồ sơ", 220),
            ("platform", "Nền tảng", 95),
            ("acc_status", "Tình trạng nick", 120),
            ("last_warmed", "Lần nuôi cuối", 160),
            ("run_status", "Trạng thái chạy", 240),
        ):
            self.queue_tree.heading(col, text=title)
            self.queue_tree.column(col, width=width, anchor="w")
        q_sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.queue_tree.yview)
        self.queue_tree.configure(yscrollcommand=q_sb.set)
        self.queue_tree.pack(side="left", fill="both", expand=True)
        q_sb.pack(side="right", fill="y")

        prog_row = ttk.Frame(shell)
        prog_row.pack(fill="x", pady=(0, 6))
        self.progress_var = tk.DoubleVar(value=0.0)
        self.progressbar = ttk.Progressbar(prog_row, variable=self.progress_var, maximum=100)
        self.progressbar.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.summary_var = tk.StringVar(value="Chưa bắt đầu.")
        ttk.Label(prog_row, textvariable=self.summary_var, style="Muted.TLabel").pack(side="right")

        self.log_text = tk.Text(shell, height=6, wrap="word", font=("Consolas", 9))
        self.log_text.pack(fill="x", pady=(0, 10))

        footer = ttk.Frame(shell)
        footer.pack(fill="x")
        self.start_btn = ttk.Button(footer, text="▶ Bắt đầu nuôi", style="Accent.TButton", command=self._start_queue)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(footer, text="⏹ Dừng", command=self._stop_queue, state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0))
        ttk.Button(footer, text="Làm mới danh sách", command=self._refresh_queue).pack(side="left", padx=(8, 0))
        ttk.Button(footer, text="Đóng", command=self._on_close).pack(side="right")

        self._on_preset_changed()
        self._refresh_queue()
        _theme_dialog(self)
        self._poll_after_id = self.after(150, self._poll_queue)

    def _append_log(self, line: str) -> None:
        self.log_text.insert("end", line + "\n")
        self.log_text.see("end")

    def _select_cookie_robot_preset(self) -> None:
        if not self.cookie_robot_presets:
            return
        names = [p["name"] for p in self.cookie_robot_presets]
        cur = self.preset_var.get()
        if cur in names:
            next_idx = (names.index(cur) + 1) % len(names)
            chosen_name = names[next_idx]
        else:
            chosen_name = names[0]
        self.preset_var.set(chosen_name)
        self._on_preset_changed()
        self.summary_var.set(f"Đã chọn chế độ {chosen_name} ({len(self._queued_profiles)} hồ sơ).")

    def _on_preset_changed(self) -> None:
        choice = self.preset_var.get()
        if choice == self._auto_match_label:
            self.preset_desc_var.set(
                "Tự động chọn kịch bản phù hợp với nền tảng của từng hồ sơ (Facebook / TikTok / YouTube / Google / Shopee / Chung)."
            )
            return
        preset = self._preset_map.get(choice)
        if preset:
            self.preset_desc_var.set(f"{preset.get('description', '')} ({len(preset.get('steps', []))} bước)")
        else:
            self.preset_desc_var.set("")

    def _refresh_queue(self) -> None:
        if self._running:
            return
        candidates = [
            p
            for p in self.store.profiles
            if self.assigned_profile_ids is None or p.get("id") in self.assigned_profile_ids
        ]
        if self.only_selected_var.get() and self.selected_ids:
            sel_set = set(self.selected_ids)
            candidates = [p for p in candidates if p.get("id") in sel_set]

        pf = self.platform_var.get()
        platform_filter = "" if pf == "Tất cả nền tảng" else pf
        sf = self.acc_status_var.get()
        if sf == "Tất cả nick (trừ Checkpoint/Die)":
            status_filter = ""
            exclude_statuses: tuple[str, ...] = ("Checkpoint", "Die")
        else:
            status_filter = sf
            exclude_statuses = ()

        self._queued_profiles = warmup_presets.build_warmup_queue(
            candidates,
            platform_filter=platform_filter,
            status_filter=status_filter,
            exclude_statuses=exclude_statuses,
        )
        for iid in self.queue_tree.get_children():
            self.queue_tree.delete(iid)
        for prof in self._queued_profiles:
            self.queue_tree.insert(
                "",
                "end",
                iid=prof["id"],
                values=(
                    prof.get("name", ""),
                    prof.get("platform", "Khác"),
                    prof.get("account_status", "Đang nuôi"),
                    prof.get("last_warmed_at") or "Chưa nuôi",
                    "Chờ chạy",
                ),
            )
        self.summary_var.set(f"Hàng đợi: {len(self._queued_profiles)} hồ sơ.")

    def _start_queue(self) -> None:
        if self._running:
            return
        selected_choice = self.preset_var.get()
        auto_match = selected_choice == self._auto_match_label
        preset = None if auto_match else self._preset_map.get(selected_choice)
        if not auto_match and not preset:
            messagebox.showwarning("Chưa chọn kịch bản", "Hãy chọn một kịch bản warm-up.", parent=self)
            return
        self._refresh_queue()
        if not self._queued_profiles:
            messagebox.showinfo("Hàng đợi trống", "Không có hồ sơ nào phù hợp để nuôi.", parent=self)
            return

        queue_snapshot = [json.loads(json.dumps(p)) for p in self._queued_profiles]
        fixed_steps = json.loads(json.dumps(preset["steps"])) if preset else None
        max_conc = max(1, min(4, int(self.concurrency_var.get() or 2)))
        headless = bool(self.headless_var.get())

        self._stop_event.clear()
        self._running = True
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.progress_var.set(0.0)
        self.log_text.delete("1.0", "end")
        self._append_log(f"Bắt đầu '{selected_choice}' cho {len(queue_snapshot)} hồ sơ (max_concurrent={max_conc}, headless={headless})...")

        for prof in queue_snapshot:
            if self.queue_tree.exists(prof["id"]):
                self.queue_tree.set(prof["id"], "run_status", "Đang chờ...")

        def _runner(profile: dict) -> dict:
            pid = str(profile.get("id") or "")
            pname = str(profile.get("name") or pid)
            worker = self.active_workers.get(pid)
            if worker and worker.is_alive():
                return {"ok": False, "skipped": True, "error": "Hồ sơ đang mở thủ công"}

            self._ui_queue.put(("row_status", pid, "Đang mở trình duyệt..."))
            folder = core.profile_folder(pid)
            folder.mkdir(parents=True, exist_ok=True)
            lock = core.ProfileLock(folder)
            context = None
            try:
                lock.acquire()
            except Exception as exc:
                return {"ok": False, "skipped": True, "error": str(exc)}

            try:
                from duzk_engine import launch_persistent_context

                core.sync_profile_bookmarks(folder, profile.get("bookmarks") or None)
                proxy_item = core.resolve_profile_proxy(profile, self.proxy_store)
                proxy = core.build_proxy(proxy_item)
                auto_geo = bool(proxy and profile.get("auto_geo", True))
                locale = None if auto_geo else profile.get("locale") or "vi-VN"
                timezone = None if auto_geo else profile.get("timezone") or "Asia/Ho_Chi_Minh"
                extension_paths = [
                    path
                    for path in profile.get("extensions", [])
                    if Path(path).is_dir()
                ]
                extra_args = list(core.secure_browser_args(profile["fingerprint_seed"], profile))
                h_mode = str(profile.get("humanize_mode") or "default").strip().lower()
                use_humanize = h_mode in ("default", "careful")
                context = launch_persistent_context(
                    folder,
                    headless=headless,
                    proxy=proxy,
                    geoip=auto_geo,
                    stealth_args=False,
                    chromium_sandbox=True,
                    locale=locale,
                    timezone=timezone,
                    viewport=None,
                    humanize=use_humanize,
                    human_preset=h_mode if use_humanize else "default",
                    extension_paths=extension_paths or None,
                    args=extra_args,
                )
                page = context.pages[0] if context.pages else context.new_page()
                chosen_preset = (
                    warmup_presets.pick_preset_for_profile(profile, self.social_presets)
                    if auto_match
                    else preset
                )
                profile_steps = fixed_steps if fixed_steps is not None else chosen_preset["steps"]
                self._ui_queue.put(("row_status", pid, f"Chạy: {chosen_preset['name']}"))
                wf_vars = {
                    "profile_name": pname,
                    "account_username": str(profile.get("account_username") or ""),
                    "channel_url": str(profile.get("channel_url") or ""),
                }
                res = workflow_core.execute_playwright_workflow(
                    page,
                    profile_steps,
                    on_log=lambda msg: self._ui_queue.put(("log", pid, f"[{pname}] {msg}")),
                    stop_event=self._stop_event,
                    screenshot_dir=core.DATA_ROOT / "screenshots" / pid,
                    variables=wf_vars,
                )
                health_verdict = creator_ops.check_page_health_playwright(
                    page, platform=str(profile.get("platform") or "")
                )
                res["health_verdict"] = health_verdict
                self.warmup_log_store.append(
                    profile_id=pid,
                    profile_name=pname,
                    platform=str(profile.get("platform") or "Khác"),
                    preset_name=str(chosen_preset.get("name") or ""),
                    status="ok" if res.get("ok") else "failed",
                    health_status=str(health_verdict.get("status") or "Live"),
                    detail=str(health_verdict.get("reason") or res.get("error") or ""),
                )
                if health_verdict.get("status") != "Live":
                    self._ui_queue.put(("health_alert", pid, health_verdict))
                    with contextlib.suppress(Exception):
                        import notifier

                        notifier.notify_event(
                            "checkpoint",
                            f"Cảnh báo nick {health_verdict.get('status')} — {pname}",
                            f"Nền tảng: {profile.get('platform') or 'Khác'}\nLý do: {health_verdict.get('reason') or ''}",
                            level="error",
                            details={"profile_id": pid, "health": health_verdict},
                        )
                elif res.get("ok"):
                    warmed_at = datetime.now().isoformat(timespec="seconds")
                    self._ui_queue.put(("warmed", pid, warmed_at))
                return res
            finally:
                if context is not None:
                    with contextlib.suppress(Exception):
                        context.close()
                with contextlib.suppress(Exception):
                    lock.release()

        def _on_progress(info: dict) -> None:
            self._ui_queue.put(("progress", "", info))

        def _worker_thread() -> None:
            try:
                summary = warmup_presets.run_warmup_queue(
                    queue_snapshot,
                    _runner,
                    max_concurrent=max_conc,
                    stop_event=self._stop_event,
                    on_progress=_on_progress,
                )
                with contextlib.suppress(Exception):
                    import notifier

                    notifier.notify_event(
                        "warmup",
                        "Hoàn tất hàng đợi nuôi nick",
                        f"Tổng: {summary.get('total', 0)} · Thành công: {summary.get('ok', 0)} · Lỗi: {summary.get('failed', 0)}",
                        level="success" if not summary.get("failed") else "warning",
                        details=summary,
                    )
                self._ui_queue.put(("done", "", summary))
            except Exception as exc:
                self._ui_queue.put(("error", "", str(exc)))

        threading.Thread(target=_worker_thread, daemon=True).start()

    def _stop_queue(self) -> None:
        self._stop_event.set()
        self.stop_btn.configure(state="disabled")
        self._append_log("Đang dừng hàng đợi sau các bước hiện tại...")

    def _refresh_today_summary(self) -> None:
        if not hasattr(self, "warmup_log_store"):
            return
        st = self.warmup_log_store.daily_summary()
        self.sched_info_var.set(
            f"Hôm nay ({st['date']}): {st['total_runs']} lượt · OK {st['ok']} · Checkpoint/Cảnh báo {st['checkpoints']}"
        )

    def _save_warmup_schedule(self) -> None:
        saved = self.schedule_store.save(
            {
                "enabled": bool(self.sched_enabled_var.get()),
                "daily_time": self.sched_time_var.get().strip(),
                "max_profiles_per_run": int(self.sched_max_var.get()),
                "concurrency": int(self.concurrency_var.get()),
                "headless": bool(self.headless_var.get()),
                "platform_filter": self.platform_var.get(),
            }
        )
        self.sched_time_var.set(saved["daily_time"])
        self._append_log(
            f"Đã lưu lịch nuôi tự động: {'BẬT' if saved['enabled'] else 'TẮT'} lúc {saved['daily_time']} "
            f"(tối đa {saved['max_profiles_per_run']} hồ sơ/ngày)."
        )

    def _open_notify_settings(self) -> None:
        import dialogs_ops

        dialogs_ops.NotificationSettingsDialog(self)

    def _sync_platforms_from_detected(self) -> None:
        res = creator_ops.sync_platforms_from_detected_accounts(self.store)
        self._refresh_queue()
        if callable(self.on_updated):
            self.on_updated()
        self._append_log(f"Đã tự động gắn Platform & Tags cho {res['updated']} hồ sơ từ tài khoản đã quét.")
        messagebox.showinfo(
            "Đồng bộ Platform & Tags",
            f"Đã cập nhật Platform và Tags cho {res['updated']} hồ sơ dựa trên tài khoản đã đăng nhập.",
            parent=self,
        )

    def _poll_queue(self) -> None:
        if not self.winfo_exists():
            return
        while True:
            try:
                kind, pid, payload = self._ui_queue.get_nowait()
            except queue.Empty:
                break

            if kind == "log":
                self._append_log(str(payload))
            elif kind == "row_status":
                if self.queue_tree.exists(pid):
                    self.queue_tree.set(pid, "run_status", str(payload))
            elif kind == "warmed":
                warmed_at = str(payload)
                prof = self.store.get(pid)
                if prof is not None:
                    prof["last_warmed_at"] = warmed_at
                    if str(prof.get("account_status") or "").strip() in ("", "Đang nuôi"):
                        prof["account_status"] = "Live"
                    self.store.save()
                    core.audit("warmup.completed", profile_id=pid, profile_name=prof.get("name", ""))
                if self.queue_tree.exists(pid):
                    self.queue_tree.set(pid, "last_warmed", warmed_at)
                self._refresh_today_summary()
                if callable(self.on_updated):
                    self.on_updated()
            elif kind == "health_alert":
                verdict = payload if isinstance(payload, dict) else {}
                new_status = str(verdict.get("suggested_account_status") or "Checkpoint")
                reason = str(verdict.get("reason") or "Phát hiện bất thường")
                prof = self.store.get(pid)
                if prof is not None:
                    prof["account_status"] = new_status
                    self.store.save()
                    core.audit(
                        "warmup.checkpoint_detected",
                        profile_id=pid,
                        profile_name=prof.get("name", ""),
                        detail=f"{new_status}: {reason}",
                        status="warning",
                    )
                if self.queue_tree.exists(pid):
                    self.queue_tree.set(pid, "acc_status", new_status)
                    self.queue_tree.set(pid, "run_status", f"⚠ {new_status}: {reason}")
                self._append_log(f"⚠ CẢNH BÁO [{prof.get('name') if prof else pid}]: {new_status} — {reason}")
                self._refresh_today_summary()
                if callable(self.on_updated):
                    self.on_updated()
            elif kind == "progress":
                info = payload
                total = max(1, int(info.get("total") or 1))
                completed = int(info.get("completed") or 0)
                self.progress_var.set((completed / total) * 100.0)
                item = info.get("item") or {}
                item_pid = str(item.get("profile_id") or "")
                status = item.get("status")
                if status == "ok":
                    txt = "Hoàn tất"
                elif status == "skipped":
                    txt = f"Bỏ qua ({item.get('error') or 'đã dừng'})"
                else:
                    txt = f"Lỗi: {item.get('error') or 'thất bại'}"
                if item_pid and self.queue_tree.exists(item_pid):
                    self.queue_tree.set(item_pid, "run_status", txt)
                self.summary_var.set(
                    f"Tiến độ: {completed}/{total} · OK {info.get('ok', 0)} · Lỗi {info.get('failed', 0)} · Bỏ qua {info.get('skipped', 0)}"
                )
            elif kind == "done":
                summary = payload
                self._running = False
                self.start_btn.configure(state="normal")
                self.stop_btn.configure(state="disabled")
                self.progress_var.set(100.0 if summary.get("total") else 0.0)
                msg = (
                    f"Hoàn tất hàng đợi: OK {summary.get('ok', 0)}/{summary.get('total', 0)} · "
                    f"Lỗi {summary.get('failed', 0)} · Bỏ qua {summary.get('skipped', 0)}"
                )
                self.summary_var.set(msg)
                self._append_log(msg)
            elif kind == "error":
                self._running = False
                self.start_btn.configure(state="normal")
                self.stop_btn.configure(state="disabled")
                self._append_log(f"Lỗi hàng đợi: {payload}")
                messagebox.showerror("Lỗi Warm-up Queue", str(payload), parent=self)

        self._poll_after_id = self.after(150, self._poll_queue)

    def _on_close(self) -> None:
        if self._running:
            if not messagebox.askyesno(
                "Đang chạy hàng đợi",
                "Hàng đợi nuôi nick đang chạy. Dừng và đóng cửa sổ?",
                parent=self,
            ):
                return
            self._stop_event.set()
        if getattr(self, "_poll_after_id", None) is not None:
            with contextlib.suppress(tk.TclError, RuntimeError):
                self.after_cancel(self._poll_after_id)
            self._poll_after_id = None
        self.destroy()


