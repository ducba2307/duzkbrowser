"""Operations dialogs for DuzkBrowser: Bulk Proxy Assign, Notifications (Telegram/Webhook) & Operations Dashboard."""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

import analytics_core
import creator_ops
import manager_core as core
import notifier
import social_publish
import ui_components
import ui_theme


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


class BulkProxyAssignDialog(tk.Toplevel):
    """Paste proxy list and assign 1-1 or round-robin across profiles in 1 click."""

    def __init__(
        self,
        parent: tk.Misc,
        profile_store: core.ProfileStore,
        proxy_store: core.ProxyStore,
        *,
        selected_profile_ids: list[str] | None = None,
        on_done=None,
    ) -> None:
        super().__init__(parent)
        self.profile_store = profile_store
        self.proxy_store = proxy_store
        self.selected_profile_ids = list(selected_profile_ids or [])
        self.on_done = on_done
        self.result: dict[str, Any] | None = None

        self.title("Nhập & Gán nhanh Proxy (1-1)")
        self.geometry("680x480")
        self.minsize(600, 420)
        self.transient(parent)

        shell = ttk.Frame(self, padding=16)
        shell.pack(fill="both", expand=True)

        ttk.Label(shell, text="Nhập nhanh danh sách Proxy & Gán hàng loạt", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Mỗi dòng 1 proxy: host:port · host:port:user:pass · http://user:pass@host:port · socks5://user:pass@host:port (có thể bỏ trống để dùng proxy đã lưu).",
            style="Muted.TLabel",
            wraplength=630,
        ).pack(anchor="w", pady=(4, 8))

        self.text_box = tk.Text(shell, height=11, font=("Consolas", 9), wrap="none")
        self.text_box.pack(fill="both", expand=True, pady=(0, 8))

        opts = ttk.Frame(shell)
        opts.pack(fill="x", pady=(0, 8))
        self.strategy_var = tk.StringVar(value="one_to_one")
        ttk.Radiobutton(opts, text="Gán 1-1 (mỗi nick 1 proxy riêng — khuyên dùng)", variable=self.strategy_var, value="one_to_one").pack(anchor="w")
        ttk.Radiobutton(opts, text="Xoay vòng (round-robin khi ít proxy hơn nick)", variable=self.strategy_var, value="round_robin").pack(anchor="w")

        flags = ttk.Frame(shell)
        flags.pack(fill="x", pady=(0, 8))
        self.overwrite_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(flags, text="Ghi đè cả hồ sơ đã có proxy", variable=self.overwrite_var).pack(side="left")
        self.only_selected_var = tk.BooleanVar(value=bool(self.selected_profile_ids))
        sel_chk = ttk.Checkbutton(
            flags,
            text=f"Chỉ gán cho {len(self.selected_profile_ids)} hồ sơ đang chọn",
            variable=self.only_selected_var,
        )
        sel_chk.pack(side="left", padx=(16, 0))
        if not self.selected_profile_ids:
            sel_chk.configure(state="disabled")

        footer = ttk.Frame(shell)
        footer.pack(fill="x")
        self.status_var = tk.StringVar(value="")
        ttk.Label(footer, textvariable=self.status_var, style="Muted.TLabel").pack(side="left")
        ttk.Button(footer, text="Đóng", command=self.destroy).pack(side="right")
        ttk.Button(footer, text="Nhập & Gán ngay", style="Accent.TButton", command=self._apply).pack(
            side="right", padx=(0, 8)
        )

        self.bind("<Escape>", lambda _e: self.destroy())
        _theme_dialog(self)

    def _apply(self) -> dict[str, Any]:
        raw = self.text_box.get("1.0", "end").strip()
        pids = self.selected_profile_ids if (self.only_selected_var.get() and self.selected_profile_ids) else None
        res = core.bulk_assign_proxies(
            self.profile_store,
            self.proxy_store,
            raw,
            profile_ids=pids,
            strategy=self.strategy_var.get(),
            overwrite=bool(self.overwrite_var.get()),
        )
        self.result = res
        if not res.get("ok"):
            messagebox.showwarning("Chưa có Proxy", str(res.get("error") or "Không tìm thấy proxy hợp lệ."), parent=self)
            return res
        msg = (
            f"Đã nhập {res['imported']} proxy · Gán thành công {res['assigned']}/{res['total_targets']} hồ sơ"
            + (f" (còn {res['skipped']} hồ sơ chưa có proxy trống)." if res["skipped"] else ".")
        )
        self.status_var.set(msg)
        if callable(self.on_done):
            with suppress(Exception):
                self.on_done(res)
        messagebox.showinfo("Đã gán Proxy", msg, parent=self)
        return res


class NotificationSettingsDialog(tk.Toplevel):
    """Configure Telegram Bot & Webhook alerts for Warmup, Checkpoints, Campaigns & Schedules."""

    def __init__(self, parent: tk.Misc, config_store: notifier.NotificationConfigStore | None = None) -> None:
        super().__init__(parent)
        self.config_store = config_store or notifier.NotificationConfigStore()
        cfg = self.config_store.load(decrypt=True)

        self.title("Thông báo Telegram & Webhook")
        self.geometry("620x470")
        self.minsize(560, 420)
        self.transient(parent)

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Cài đặt Thông báo Tự động (Telegram / Webhook)", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Nhận cảnh báo tức thì khi nuôi nick xong, phát hiện Checkpoint/Die hoặc chiến dịch hoàn tất.",
            style="Muted.TLabel",
            wraplength=580,
        ).pack(anchor="w", pady=(4, 12))

        self.enabled_var = tk.BooleanVar(value=bool(cfg.get("enabled", False)))
        ttk.Checkbutton(shell, text="Bật gửi thông báo tự động", variable=self.enabled_var).pack(anchor="w", pady=(0, 8))

        tg_box = ttk.LabelFrame(shell, text="Telegram Bot", padding=10)
        tg_box.pack(fill="x", pady=(0, 8))
        tg_box.columnconfigure(1, weight=1)
        self.tg_enabled_var = tk.BooleanVar(value=bool(cfg.get("telegram_enabled", False)))
        self.tg_token_var = tk.StringVar(value=str(cfg.get("telegram_bot_token") or ""))
        self.tg_chat_var = tk.StringVar(value=str(cfg.get("telegram_chat_id") or ""))
        ttk.Checkbutton(tg_box, text="Gửi qua Telegram Bot", variable=self.tg_enabled_var).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        ttk.Label(tg_box, text="Bot Token:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(tg_box, textvariable=self.tg_token_var, show="•").grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Label(tg_box, text="Chat ID:").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(tg_box, textvariable=self.tg_chat_var).grid(row=2, column=1, sticky="ew", pady=4)

        wh_box = ttk.LabelFrame(shell, text="Webhook (Discord / Slack / n8n / Custom JSON)", padding=10)
        wh_box.pack(fill="x", pady=(0, 8))
        wh_box.columnconfigure(1, weight=1)
        self.wh_enabled_var = tk.BooleanVar(value=bool(cfg.get("webhook_enabled", False)))
        self.wh_url_var = tk.StringVar(value=str(cfg.get("webhook_url") or ""))
        ttk.Checkbutton(wh_box, text="Gửi qua Webhook POST JSON", variable=self.wh_enabled_var).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        ttk.Label(wh_box, text="Webhook URL:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(wh_box, textvariable=self.wh_url_var).grid(row=1, column=1, sticky="ew", pady=4)

        ev_box = ttk.LabelFrame(shell, text="Sự kiện nhận thông báo", padding=8)
        ev_box.pack(fill="x", pady=(0, 10))
        self.ev_warmup_var = tk.BooleanVar(value=bool(cfg.get("notify_on_warmup", True)))
        self.ev_checkpoint_var = tk.BooleanVar(value=bool(cfg.get("notify_on_checkpoint", True)))
        self.ev_schedule_var = tk.BooleanVar(value=bool(cfg.get("notify_on_schedule", True)))
        self.ev_campaign_var = tk.BooleanVar(value=bool(cfg.get("notify_on_campaign", True)))
        self.ev_publish_var = tk.BooleanVar(value=bool(cfg.get("notify_on_publish", True)))
        for idx, (lbl, var) in enumerate(
            (
                ("Hoàn tất nuôi nick", self.ev_warmup_var),
                ("Phát hiện Checkpoint/Die", self.ev_checkpoint_var),
                ("Lịch tự động", self.ev_schedule_var),
                ("Chiến dịch Seeding", self.ev_campaign_var),
                ("Đăng bài tự động", self.ev_publish_var),
            )
        ):
            ttk.Checkbutton(ev_box, text=lbl, variable=var).grid(row=idx // 3, column=idx % 3, sticky="w", padx=(0, 14), pady=2)

        footer = ttk.Frame(shell)
        footer.pack(fill="x")
        self.status_var = tk.StringVar(value="Token & URL được mã hóa DPAPI cục bộ.")
        ttk.Label(footer, textvariable=self.status_var, style="Muted.TLabel").pack(side="left")
        ttk.Button(footer, text="Đóng", command=self.destroy).pack(side="right")
        ttk.Button(footer, text="Lưu cài đặt", style="Accent.TButton", command=self._save).pack(side="right", padx=(0, 8))
        ttk.Button(footer, text="Gửi thử", command=self._send_test).pack(side="right", padx=(0, 8))

        self.bind("<Escape>", lambda _e: self.destroy())
        _theme_dialog(self)

    def _collect(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.enabled_var.get()),
            "telegram_enabled": bool(self.tg_enabled_var.get()),
            "telegram_bot_token": self.tg_token_var.get().strip(),
            "telegram_chat_id": self.tg_chat_var.get().strip(),
            "webhook_enabled": bool(self.wh_enabled_var.get()),
            "webhook_url": self.wh_url_var.get().strip(),
            "notify_on_warmup": bool(self.ev_warmup_var.get()),
            "notify_on_checkpoint": bool(self.ev_checkpoint_var.get()),
            "notify_on_schedule": bool(self.ev_schedule_var.get()),
            "notify_on_campaign": bool(self.ev_campaign_var.get()),
            "notify_on_publish": bool(self.ev_publish_var.get()),
        }

    def _save(self) -> dict[str, Any]:
        saved = self.config_store.save(self._collect())
        self.status_var.set("Đã lưu cấu hình thông báo.")
        return saved

    def _send_test(self) -> None:
        self._save()
        self.status_var.set("Đang gửi thông báo thử...")

        def _work() -> None:
            res = notifier.notify_event(
                "test",
                "Kiểm tra kết nối",
                f"DuzkBrowser kết nối thông báo thành công lúc {datetime.now().strftime('%H:%M:%S')}.",
                level="success",
                config_store=self.config_store,
                force=True,
            )

            def _done() -> None:
                if not self.winfo_exists():
                    return
                if res.get("ok"):
                    self.status_var.set("Gửi thử thành công!")
                    messagebox.showinfo("Thành công", "Đã gửi thông báo thử thành công.", parent=self)
                else:
                    detail = res.get("reason") or str(res.get("channels") or "")
                    self.status_var.set(f"Gửi thử thất bại: {detail}")
                    messagebox.showwarning("Chưa gửi được", f"Không gửi được thông báo thử:\n{detail}", parent=self)

            with suppress(Exception):
                self.after(0, _done)

        threading.Thread(target=_work, daemon=True).start()


def build_operations_overview(
    profiles: list[dict[str, Any]],
    proxies: list[dict[str, Any]],
    *,
    data_root=None,
) -> dict[str, Any]:
    """Compute consolidated daily operations metrics across profiles, IP isolation, warmup, posts & analytics."""
    root = core.DATA_ROOT if data_root is None else data_root
    live_cnt = sum(1 for p in profiles if str(p.get("account_status") or "") == "Live")
    cp_cnt = sum(1 for p in profiles if str(p.get("account_status") or "") in ("Checkpoint", "Die", "Hạn chế"))
    twofa_cnt = sum(1 for p in profiles if str(p.get("account_2fa_secret") or "").strip())
    detected_cnt = sum(1 for p in profiles if p.get("detected_accounts"))

    ip_audit = creator_ops.audit_ip_isolation(profiles, proxies)
    warmup_today = creator_ops.WarmupLogStore(root / "warmup_logs.jsonl").daily_summary()
    warmup_sched = creator_ops.WarmupScheduleStore(root / "warmup_schedule.json").load()

    all_posts: list[dict[str, Any]] = []
    social_path = root / "social.json"
    if social_path.is_file():
        with suppress(Exception):
            post_store = social_publish.SocialStore(social_path, core.protect_secret, core.unprotect_secret)
            all_posts = post_store.posts()
    scheduled_posts = [p for p in all_posts if p.get("status") == "scheduled"]
    published_today = [
        p for p in all_posts
        if p.get("status") == "published" and str(p.get("published_at") or "").startswith(datetime.now().strftime("%Y-%m-%d"))
    ]

    metrics_summary = analytics_core.ChannelMetricsStore(root / "channel_metrics.json").summarize_channels()
    return {
        "total_profiles": len(profiles),
        "live_accounts": live_cnt,
        "checkpoint_accounts": cp_cnt,
        "with_2fa": twofa_cnt,
        "detected_profiles": detected_cnt,
        "ip_audit": ip_audit,
        "warmup_today": warmup_today,
        "warmup_schedule": warmup_sched,
        "scheduled_posts_count": len(scheduled_posts),
        "published_today_count": len(published_today),
        "channel_metrics": metrics_summary,
    }


class OperationsDashboardDialog(tk.Toplevel):
    """Consolidated daily operations cockpit for multi-account farming, publishing & affiliate growth."""

    def __init__(
        self,
        parent: tk.Misc,
        profile_store: core.ProfileStore,
        proxy_store: core.ProxyStore,
        *,
        on_open_warmup=None,
        on_open_proxies=None,
        on_open_content=None,
        on_open_social=None,
        on_open_2fa=None,
        on_open_notify=None,
    ) -> None:
        super().__init__(parent)
        self.profile_store = profile_store
        self.proxy_store = proxy_store
        self.title("Tổng quan Vận hành — DuzkBrowser Operations Cockpit")
        self.geometry("880x620")
        self.minsize(780, 520)
        self.transient(parent)

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)

        head = ttk.Frame(shell)
        head.pack(fill="x", pady=(0, 10))
        ttk.Label(head, text="Tổng quan Vận hành hằng ngày", style="Section.TLabel").pack(side="left")
        ttk.Button(head, text="Làm mới", command=self.refresh).pack(side="right")

        self.cards_frame = ttk.Frame(shell)
        self.cards_frame.pack(fill="x", pady=(0, 10))
        self._kpi_vars: dict[str, tk.StringVar] = {}
        card_specs = (
            ("accounts", "Tài khoản Live / Tổng"),
            ("security", "Có 2FA · Có Proxy"),
            ("warmup", "Nuôi nick hôm nay"),
            ("publish", "Đăng bài · Chờ lịch"),
        )
        for idx, (key, label) in enumerate(card_specs):
            card = ttk.Frame(self.cards_frame, style="Card.TFrame", padding=12)
            card.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else 8, 0))
            self.cards_frame.columnconfigure(idx, weight=1)
            ttk.Label(card, text=label, style="CardMuted.TLabel").pack(anchor="w")
            v = tk.StringVar(value="—")
            self._kpi_vars[key] = v
            ttk.Label(card, textvariable=v, style="Card.TLabel", font=("Segoe UI Semibold", 13)).pack(anchor="w", pady=(4, 0))

        self.ip_alert_var = tk.StringVar(value="")
        alert_card = ttk.Frame(shell, style="Card.TFrame", padding=10)
        alert_card.pack(fill="x", pady=(0, 10))
        ttk.Label(alert_card, textvariable=self.ip_alert_var, style="Card.TLabel", wraplength=820).pack(anchor="w")

        quick = ttk.Frame(shell)
        quick.pack(fill="x", pady=(0, 10))
        for icon_name, text, cb in (
            ("clock", "Nuôi nick", on_open_warmup),
            ("shield", "Proxy 1-1", on_open_proxies),
            ("document", "Content & Affiliate", on_open_content),
            ("video", "Video & đăng bài", on_open_social),
            ("lock", "Mã 2FA", on_open_2fa),
            ("code", "Telegram / Webhook", on_open_notify),
        ):
            if callable(cb):
                button = ttk.Button(quick, text=text, command=cb, width=-1)
                ui_components.set_button_icon(button, icon_name, 14)
                button.pack(side="left", padx=(0, 6))

        ttk.Label(shell, text="Hiệu suất kênh gần nhất (Analytics)", style="Section.TLabel").pack(anchor="w", pady=(2, 4))
        tree_wrap = ttk.Frame(shell)
        tree_wrap.pack(fill="both", expand=True, pady=(0, 8))
        cols = ("profile", "platform", "followers", "views", "delta", "health")
        self.tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", height=10)
        for cid, label, width in (
            ("profile", "Hồ sơ", 180),
            ("platform", "Nền tảng", 100),
            ("followers", "Followers", 110),
            ("views", "Views", 110),
            ("delta", "Tăng trưởng", 140),
            ("health", "Sức khỏe", 110),
        ):
            self.tree.heading(cid, text=label)
            self.tree.column(cid, width=width, anchor="w")
        sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        footer = ttk.Frame(shell)
        footer.pack(fill="x")
        self.sched_var = tk.StringVar(value="")
        ttk.Label(footer, textvariable=self.sched_var, style="Muted.TLabel").pack(side="left")
        ttk.Button(footer, text="Đóng", command=self.destroy).pack(side="right")

        self.bind("<Escape>", lambda _e: self.destroy())
        self.refresh()
        _theme_dialog(self)

    def refresh(self) -> dict[str, Any]:
        ov = build_operations_overview(self.profile_store.profiles, self.proxy_store.proxies)
        ip = ov["ip_audit"]
        wt = ov["warmup_today"]
        ws = ov["warmup_schedule"]

        self._kpi_vars["accounts"].set(f"{ov['live_accounts']} Live / {ov['total_profiles']} (CP: {ov['checkpoint_accounts']})")
        self._kpi_vars["security"].set(f"2FA: {ov['with_2fa']} · Proxy: {ip['proxied_count']}/{ip['total']}")
        self._kpi_vars["warmup"].set(f"{wt['ok']}/{wt['total_runs']} OK (CP: {wt['checkpoints']})")
        self._kpi_vars["publish"].set(f"Hôm nay: {ov['published_today_count']} · Chờ: {ov['scheduled_posts_count']}")

        prefix = {"high": "⚠ ", "medium": "ℹ ", "ok": "✓ "}.get(ip["risk_level"], "")
        self.ip_alert_var.set(f"{prefix}An toàn IP: {ip['summary']}")
        sched_state = f"Bật lúc {ws.get('daily_time', '09:00')}" if ws.get("enabled") else "Đang tắt"
        self.sched_var.set(f"Lịch nuôi nick tự động: {sched_state} · Đã nhận diện tài khoản: {ov['detected_profiles']}/{ov['total_profiles']} hồ sơ")

        for iid in self.tree.get_children():
            self.tree.delete(iid)
        for item in ov["channel_metrics"]:
            f_delta = item.get("followers_delta")
            v_delta = item.get("views_delta")
            delta_parts = []
            if f_delta is not None:
                delta_parts.append(f"F {f_delta:+d}")
            if v_delta is not None:
                delta_parts.append(f"V {v_delta:+d}")
            self.tree.insert(
                "",
                "end",
                values=(
                    item.get("profile_name") or item.get("profile_id"),
                    item.get("platform") or "",
                    item.get("followers") if item.get("followers") is not None else "—",
                    item.get("views") if item.get("views") is not None else "—",
                    " · ".join(delta_parts) if delta_parts else "—",
                    item.get("health_status") or "Live",
                ),
            )
        return ov
