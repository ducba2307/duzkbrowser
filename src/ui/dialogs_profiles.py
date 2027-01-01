"""Dialogs that create, edit, import and organise profiles."""

from __future__ import annotations

import contextlib
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from ui_shared import _safe_unprotect_secret, _status_fg, _theme_dialog
import account_vault
import fingerprint_pool
import manager_core as core


class ProfileImportPreviewDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        valid_rows: list[dict],
        errors: list[str],
        proxies: list[dict],
    ):
        super().__init__(parent)
        self.valid_rows = valid_rows
        self.errors = errors
        self.result: list[dict] | None = None
        self.title("Xem trước nhập hồ sơ")
        self.geometry("920x620")
        self.minsize(760, 520)
        self.transient(parent)
        self.grab_set()
        proxy_names = {item.get("id"): item.get("name", "") for item in proxies}

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Xem trước nhập hàng loạt", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=f"Hợp lệ: {len(valid_rows)} hồ sơ · Lỗi: {len(errors)} dòng",
            foreground=_status_fg("info" if valid_rows else "danger", self),
        ).pack(anchor="w", pady=(4, 12))

        columns = ("row", "name", "platform", "group", "proxy", "home")
        tree = ttk.Treeview(shell, columns=columns, show="headings", height=7)
        for key, label, width in (
            ("row", "Dòng", 55),
            ("name", "Tên hồ sơ", 190),
            ("platform", "Nền tảng", 100),
            ("group", "Nhóm", 110),
            ("proxy", "Proxy", 130),
            ("home", "Trang bắt đầu", 260),
        ):
            tree.heading(key, text=label)
            tree.column(key, width=width, anchor="w")
        tree.pack(fill="both", expand=True)
        for index, entry in enumerate(valid_rows):
            data = entry["data"]
            tree.insert(
                "",
                "end",
                iid=f"import-{index}",
                values=(
                    entry["row"],
                    data["name"],
                    data["platform"],
                    data["group"],
                    proxy_names.get(data.get("proxy_id"), "Không dùng"),
                    data["home_url"],
                ),
            )

        ttk.Label(shell, text="Dòng cần sửa", style="Section.TLabel").pack(anchor="w", pady=(14, 5))
        error_box = tk.Text(shell, height=4, wrap="word", font=("Segoe UI", 9))
        error_box.pack(fill="x")
        error_box.insert(
            "1.0",
            "\n".join(errors) if errors else "Không có lỗi. Có thể tạo hồ sơ.",
        )
        error_box.configure(state="disabled")
        ttk.Label(
            shell,
            text="Mỗi hồ sơ mới được tạo với fingerprint seed riêng; CSV không nhập cookie hoặc mật khẩu.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(10, 10))
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Hủy", command=self.destroy).pack(side="right")
        import_button = ttk.Button(
            buttons,
            text=f"Tạo {len(valid_rows)} hồ sơ",
            style="Accent.TButton",
            command=self._confirm,
        )
        import_button.pack(side="right", padx=(0, 8))
        if not valid_rows:
            import_button.configure(state="disabled")
        _theme_dialog(self)

    def _confirm(self) -> None:
        self.result = [entry["data"] for entry in self.valid_rows]
        self.destroy()


class BulkOrganizerDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        profiles: list[dict],
        proxies: list[dict],
    ):
        super().__init__(parent)
        self.profiles = profiles
        self.result: dict | None = None
        self.title("Sắp xếp hồ sơ hàng loạt")
        self.geometry("780x650")
        self.minsize(700, 600)
        self.transient(parent)
        self.grab_set()

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Sắp xếp hồ sơ hàng loạt", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Chọn hồ sơ đang đóng. Thao tác này không thay fingerprint seed, cookie hoặc phiên đăng nhập.",
            wraplength=720,
        ).pack(anchor="w", pady=(3, 10))

        self.selected_var = tk.StringVar(value="Đã chọn: 0 hồ sơ")
        ttk.Label(shell, textvariable=self.selected_var, foreground=_status_fg("info", self)).pack(anchor="w")
        self.listbox = tk.Listbox(
            shell,
            selectmode="multiple",
            exportselection=False,
            height=9,
            font=("Segoe UI", 10),
        )
        self.listbox.pack(fill="both", expand=True, pady=(5, 6))
        for profile in profiles:
            tags = ", ".join(profile.get("tags", [])[:3])
            label = f"{profile.get('name')} — {profile.get('group', 'Cá nhân')}"
            if tags:
                label += f" — {tags}"
            self.listbox.insert("end", label)
        self.listbox.bind("<<ListboxSelect>>", lambda _event: self._update_count())
        selection_buttons = ttk.Frame(shell)
        selection_buttons.pack(fill="x", pady=(0, 12))
        ttk.Button(selection_buttons, text="Chọn tất cả", command=self._select_all).pack(side="left")
        ttk.Button(selection_buttons, text="Bỏ chọn", command=self._clear_all).pack(
            side="left", padx=(8, 0)
        )

        options = ttk.Frame(shell, style="Card.TFrame", padding=14)
        options.pack(fill="x")
        options.columnconfigure(1, weight=1)
        self.group_apply = tk.BooleanVar()
        self.group_var = tk.StringVar()
        self.tags_apply = tk.BooleanVar()
        self.tags_var = tk.StringVar()
        self.proxy_apply = tk.BooleanVar()
        self.pin_apply = tk.BooleanVar()

        proxy_choices = {"Không dùng proxy": ""}
        for proxy in proxies:
            label = f"{proxy.get('name')} — {core.mask_proxy(proxy.get('proxy_server', ''))}"
            proxy_choices[label] = proxy["id"]
        self.proxy_choices = proxy_choices
        self.proxy_var = tk.StringVar(value="Không dùng proxy")
        self.pin_var = tk.StringVar(value="Ghim")

        ttk.Checkbutton(options, text="Đổi nhóm", variable=self.group_apply).grid(
            row=0, column=0, sticky="w", padx=(0, 12), pady=5
        )
        ttk.Entry(options, textvariable=self.group_var).grid(row=0, column=1, sticky="ew", pady=5)
        ttk.Checkbutton(options, text="Thêm tags", variable=self.tags_apply).grid(
            row=1, column=0, sticky="w", padx=(0, 12), pady=5
        )
        ttk.Entry(options, textvariable=self.tags_var).grid(row=1, column=1, sticky="ew", pady=5)
        ttk.Checkbutton(options, text="Gán proxy", variable=self.proxy_apply).grid(
            row=2, column=0, sticky="w", padx=(0, 12), pady=5
        )
        ttk.Combobox(
            options,
            textvariable=self.proxy_var,
            values=list(proxy_choices),
            state="readonly",
        ).grid(row=2, column=1, sticky="ew", pady=5)
        ttk.Checkbutton(options, text="Trạng thái ghim", variable=self.pin_apply).grid(
            row=3, column=0, sticky="w", padx=(0, 12), pady=5
        )
        ttk.Combobox(
            options,
            textvariable=self.pin_var,
            values=["Ghim", "Bỏ ghim"],
            state="readonly",
        ).grid(row=3, column=1, sticky="ew", pady=5)
        ttk.Label(
            options,
            text="Tags mới được cộng thêm và tự loại trùng; tags hiện tại không bị xóa.",
            style="Card.TLabel",
            foreground=_status_fg("muted", self),
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(7, 0))

        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(14, 0))
        ttk.Button(buttons, text="Hủy", command=self.destroy).pack(side="right")
        ttk.Button(
            buttons,
            text="Áp dụng",
            style="Accent.TButton",
            command=self._apply,
        ).pack(side="right", padx=(0, 8))
        _theme_dialog(self)

    def _select_all(self) -> None:
        self.listbox.selection_set(0, "end")
        self._update_count()

    def _clear_all(self) -> None:
        self.listbox.selection_clear(0, "end")
        self._update_count()

    def _update_count(self) -> None:
        self.selected_var.set(f"Đã chọn: {len(self.listbox.curselection())} hồ sơ")

    def _apply(self) -> None:
        indexes = list(self.listbox.curselection())
        if not indexes:
            messagebox.showwarning("Chưa chọn hồ sơ", "Hãy chọn ít nhất một hồ sơ.", parent=self)
            return
        if not any(
            (
                self.group_apply.get(),
                self.tags_apply.get(),
                self.proxy_apply.get(),
                self.pin_apply.get(),
            )
        ):
            messagebox.showwarning(
                "Chưa chọn thay đổi",
                "Hãy bật ít nhất một tùy chọn cần áp dụng.",
                parent=self,
            )
            return
        if self.group_apply.get() and not self.group_var.get().strip():
            messagebox.showwarning("Thiếu nhóm", "Hãy nhập tên nhóm mới.", parent=self)
            return
        tags = [
            tag.strip()
            for tag in self.tags_var.get().replace(";", ",").split(",")
            if tag.strip()
        ]
        if self.tags_apply.get() and not tags:
            messagebox.showwarning("Thiếu tags", "Hãy nhập ít nhất một tag.", parent=self)
            return
        self.result = {
            "profile_ids": [self.profiles[index]["id"] for index in indexes],
            "group": self.group_var.get().strip() if self.group_apply.get() else None,
            "add_tags": tags if self.tags_apply.get() else None,
            "apply_proxy": self.proxy_apply.get(),
            "proxy_id": self.proxy_choices.get(self.proxy_var.get(), ""),
            "pinned": (
                self.pin_var.get() == "Ghim"
                if self.pin_apply.get()
                else None
            ),
        }
        self.destroy()


class ProfileDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        proxy_store: core.ProxyStore,
        profile: dict | None = None,
        preset: dict | None = None,
    ):
        super().__init__(parent)
        self.profile = profile or {}
        initial = core.default_profile()
        initial.update(preset or {})
        initial.update(self.profile)
        self.proxy_store = proxy_store
        self.result: dict | None = None
        self.title("Thêm hồ sơ" if profile is None else "Sửa hồ sơ")
        self.geometry("780x770")
        self.minsize(720, 660)
        self.transient(parent)
        self.grab_set()

        self.name_var = tk.StringVar(value=initial.get("name", ""))
        self.platform_var = tk.StringVar(value=initial.get("platform", "Khác"))
        self.group_var = tk.StringVar(value=initial.get("group", "Cá nhân"))
        self.tags_var = tk.StringVar(value=", ".join(initial.get("tags", [])))
        self.home_var = tk.StringVar(value=initial.get("home_url", core.DEFAULT_HOME))
        self.start_pages_var = tk.StringVar(value="; ".join(initial.get("start_pages", [])))
        self.extensions_var = tk.StringVar(value="; ".join(initial.get("extensions", [])))
        self.locale_var = tk.StringVar(value=initial.get("locale", "vi-VN"))
        self.timezone_var = tk.StringVar(value=initial.get("timezone", "Asia/Ho_Chi_Minh"))
        self.auto_geo_var = tk.BooleanVar(value=initial.get("auto_geo", True))
        self.notes_var = tk.StringVar(value=initial.get("notes", ""))
        self.persona_var = tk.StringVar(value=initial.get("persona", "windows"))
        self.portable_cookies_var = tk.BooleanVar(value=initial.get("portable_cookies", True))
        self.windows_font_metrics_var = tk.BooleanVar(value=initial.get("windows_font_metrics", True))
        self.transparent_proxy_var = tk.BooleanVar(value=initial.get("transparent_proxy", False))
        self.allow_3p_cookies_var = tk.BooleanVar(value=initial.get("allow_3p_cookies", False))
        self.fp_gpu_vendor_var = tk.StringVar(value=str(initial.get("fp_gpu_vendor") or ""))
        self.fp_gpu_renderer_var = tk.StringVar(value=str(initial.get("fp_gpu_renderer") or ""))
        self.fp_hw_conc_var = tk.StringVar(value=str(initial.get("fp_hardware_concurrency") or ""))
        self.fp_dev_mem_var = tk.StringVar(value=str(initial.get("fp_device_memory") or ""))
        self.fp_screen_w_var = tk.StringVar(value=str(initial.get("fp_screen_width") or ""))
        self.fp_screen_h_var = tk.StringVar(value=str(initial.get("fp_screen_height") or ""))
        self.fp_webrtc_ip_var = tk.StringVar(value=str(initial.get("fp_webrtc_ip") or ""))
        self.fp_location_var = tk.StringVar(value=str(initial.get("fp_location") or ""))
        self.fp_noise_var = tk.BooleanVar(value=bool(initial.get("fp_noise", False)))
        self.fp_brand_var = tk.StringVar(value=str(initial.get("fp_brand") or ""))
        self.fp_brand_version_var = tk.StringVar(value=str(initial.get("fp_brand_version") or ""))
        self.fp_platform_version_var = tk.StringVar(value=str(initial.get("fp_platform_version") or ""))
        self.fp_dpr_var = tk.StringVar(value=str(initial.get("fp_dpr") or ""))
        self.fp_taskbar_h_var = tk.StringVar(value=str(initial.get("fp_taskbar_height") or ""))
        self.fp_storage_quota_var = tk.StringVar(value=str(initial.get("fp_storage_quota") or ""))
        self.fp_color_scheme_var = tk.StringVar(value=str(initial.get("fp_color_scheme") or "auto"))
        self.fp_webrtc_policy_var = tk.StringVar(value=str(initial.get("fp_webrtc_policy") or "default"))
        self.fp_fonts_dir_var = tk.StringVar(value=str(initial.get("fp_fonts_dir") or initial.get("fonts_dir") or ""))
        self.fp_accept_lang_var = tk.StringVar(value=str(initial.get("fp_accept_lang") or ""))
        self.device_mode_var = tk.StringVar(value=str(initial.get("device_mode") or "desktop"))
        self.mobile_preset_var = tk.StringVar(value=str(initial.get("mobile_preset") or ""))
        self.preset_choice_var = tk.StringVar(value="")
        self.uniqueness_var = tk.StringVar(value="")
        self.humanize_mode_var = tk.StringVar(value=str(initial.get("humanize_mode") or "default"))

        decrypted_secrets = account_vault.read_account_secrets(
            initial,
            decrypt_fn=_safe_unprotect_secret,
        )
        self.account_username_var = tk.StringVar(value=str(initial.get("account_username") or ""))
        self.account_email_var = tk.StringVar(value=str(initial.get("account_email") or ""))
        self.account_password_var = tk.StringVar(value=decrypted_secrets.get("account_password", ""))
        self.account_2fa_secret_var = tk.StringVar(value=decrypted_secrets.get("account_2fa_secret", ""))
        self.account_recovery_email_var = tk.StringVar(value=str(initial.get("account_recovery_email") or ""))
        init_acc_status = str(initial.get("account_status") or "Đang nuôi").strip() or "Đang nuôi"
        self.account_status_var = tk.StringVar(value=init_acc_status)
        self.channel_url_var = tk.StringVar(value=str(initial.get("channel_url") or ""))
        self.show_account_secrets_var = tk.BooleanVar(value=False)
        self.quick_account_paste_var = tk.StringVar(value="")
        self.otp_preview_var = tk.StringVar(value="Nhập secret Base32 hoặc otpauth:// để lấy OTP tự động")
        self._otp_after_id: str | None = None

        self.proxy_choices = {"Không dùng proxy": ""}
        for item in proxy_store.proxies:
            label = f"{item.get('name') or 'Proxy'} — {core.mask_proxy(item.get('proxy_server', ''))}"
            self.proxy_choices[label] = item["id"]
        selected_proxy = initial.get("proxy_id", "")
        selected_label = next(
            (label for label, proxy_id in self.proxy_choices.items() if proxy_id == selected_proxy),
            "Không dùng proxy",
        )
        self.proxy_var = tk.StringVar(value=selected_label)

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)

        self.notebook = ttk.Notebook(shell)
        self.notebook.pack(fill="both", expand=True)

        # Tab 1: Thông tin chung
        tab_general = ttk.Frame(self.notebook, padding=16)
        tab_general.columnconfigure(1, weight=1)
        self.notebook.add(tab_general, text="Thông tin chung")

        ttk.Label(tab_general, text="Thông tin hồ sơ", style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10)
        )
        fields = [
            ("Tên hồ sơ *", self.name_var),
            ("Nền tảng", self.platform_var),
            ("Nhóm", self.group_var),
            ("Tags (cách nhau dấu phẩy)", self.tags_var),
            ("Trang bắt đầu", self.home_var),
            ("Trang mở thêm (;)", self.start_pages_var),
            ("Thư mục extension (;)", self.extensions_var),
            ("Ghi chú", self.notes_var),
        ]
        for row, (label, variable) in enumerate(fields, start=1):
            ttk.Label(tab_general, text=label).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=6)
            entry = ttk.Entry(tab_general, textvariable=variable)
            entry.grid(row=row, column=1, sticky="ew", pady=6)
            if row == 1:
                entry.focus_set()

        ttk.Label(
            tab_general,
            text=f"Danh tính thiết bị: cố định · Seed {initial.get('fingerprint_seed')}\n"
            "Seed được giữ nguyên sau lần tạo đầu tiên và không thể sửa.",
            style="Muted.TLabel",
            justify="left",
        ).grid(row=len(fields) + 1, column=0, columnspan=2, sticky="w", pady=(14, 0))

        # Tab 2: Proxy & Khu vực
        tab_proxy = ttk.Frame(self.notebook, padding=16)
        tab_proxy.columnconfigure(1, weight=1)
        self.notebook.add(tab_proxy, text="Proxy & Khu vực")

        ttk.Label(tab_proxy, text="Kết nối Proxy & Vị trí", style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 12)
        )
        ttk.Label(tab_proxy, text="Proxy").grid(row=1, column=0, sticky="w", padx=(0, 14), pady=6)
        proxy_box = ttk.Combobox(
            tab_proxy,
            textvariable=self.proxy_var,
            values=list(self.proxy_choices),
            state="readonly",
        )
        proxy_box.grid(row=1, column=1, sticky="ew", pady=6)

        ttk.Checkbutton(
            tab_proxy,
            text="Proxy trong suốt (Transparent Proxy — hỗ trợ vượt tường lửa/chặn proxy)",
            variable=self.transparent_proxy_var,
        ).grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 4))

        auto_geo = ttk.Checkbutton(
            tab_proxy,
            text="Tự khớp múi giờ, ngôn ngữ và WebRTC theo IP proxy",
            variable=self.auto_geo_var,
            command=self._toggle_geo,
        )
        auto_geo.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 10))

        self.locale_label = ttk.Label(tab_proxy, text="Ngôn ngữ")
        self.locale_label.grid(row=4, column=0, sticky="w", padx=(0, 14), pady=6)
        self.locale_entry = ttk.Entry(tab_proxy, textvariable=self.locale_var)
        self.locale_entry.grid(row=4, column=1, sticky="ew", pady=6)

        self.timezone_label = ttk.Label(tab_proxy, text="Múi giờ")
        self.timezone_label.grid(row=5, column=0, sticky="w", padx=(0, 14), pady=6)
        self.timezone_entry = ttk.Entry(tab_proxy, textvariable=self.timezone_var)
        self.timezone_entry.grid(row=5, column=1, sticky="ew", pady=6)

        ttk.Label(tab_proxy, text="WebRTC IP").grid(row=6, column=0, sticky="w", padx=(0, 14), pady=6)
        ttk.Entry(tab_proxy, textvariable=self.fp_webrtc_ip_var).grid(row=6, column=1, sticky="ew", pady=6)

        ttk.Label(tab_proxy, text="Location (lat,lon)").grid(row=7, column=0, sticky="w", padx=(0, 14), pady=6)
        ttk.Entry(tab_proxy, textvariable=self.fp_location_var).grid(row=7, column=1, sticky="ew", pady=6)

        # Tab 3: Vân tay & Phần cứng
        tab_fp = ttk.Frame(self.notebook, padding=16)
        tab_fp.columnconfigure(1, weight=1)
        self.notebook.add(tab_fp, text="Vân tay & Phần cứng")

        ttk.Label(tab_fp, text="Bảo mật vân tay & Cookie nâng cao", style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10)
        )
        ttk.Label(tab_fp, text="Hệ điều hành").grid(row=1, column=0, sticky="w", padx=(0, 14), pady=4)
        persona_frame = ttk.Frame(tab_fp)
        persona_frame.grid(row=1, column=1, sticky="w", pady=4)
        ttk.Radiobutton(persona_frame, text="Windows", value="windows", variable=self.persona_var, command=self._check_uniqueness).pack(side="left", padx=(0, 12))
        ttk.Radiobutton(persona_frame, text="macOS", value="macos", variable=self.persona_var, command=self._check_uniqueness).pack(side="left", padx=(0, 12))
        ttk.Radiobutton(persona_frame, text="Linux", value="linux", variable=self.persona_var, command=self._check_uniqueness).pack(side="left", padx=(0, 16))
        ttk.Label(persona_frame, text="Chế độ thiết bị:").pack(side="left", padx=(0, 6))
        mode_cb = ttk.Combobox(
            persona_frame,
            textvariable=self.device_mode_var,
            values=list(fingerprint_pool.DEVICE_MODES),
            state="readonly",
            width=15,
        )
        mode_cb.pack(side="left")
        mode_cb.bind("<<ComboboxSelected>>", lambda _e: self._check_uniqueness())

        # Config Pool + Smart Random bar
        pool_row = ttk.Frame(tab_fp)
        pool_row.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(4, 4))
        ttk.Label(pool_row, text="Config Pool:").pack(side="left", padx=(0, 6))
        self._preset_map = {cfg["label"]: cfg for cfg in fingerprint_pool.REAL_DEVICE_CONFIGS}
        self._preset_combo = ttk.Combobox(
            pool_row,
            textvariable=self.preset_choice_var,
            values=list(self._preset_map.keys()),
            state="readonly",
            width=42,
        )
        self._preset_combo.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self._preset_combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_selected_preset())
        ttk.Button(pool_row, text="Smart Random", style="Primary.TButton", command=self._smart_random_device).pack(side="left")

        ttk.Checkbutton(
            tab_fp,
            text="Cookie di động (mã hóa độc lập máy, giữ phiên đăng nhập khi backup/chuyển máy)",
            variable=self.portable_cookies_var,
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(
            tab_fp,
            text="Chuẩn hóa font metrics theo Windows (ngăn phát hiện fingerprinting nâng cao)",
            variable=self.windows_font_metrics_var,
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(
            tab_fp,
            text="Cho phép cookie bên thứ 3 (hỗ trợ luồng nhúng SSO / reCAPTCHA / thanh toán)",
            variable=self.allow_3p_cookies_var,
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Checkbutton(
            tab_fp,
            text="Bật nhiễu vân tay (--fingerprint-noise)",
            variable=self.fp_noise_var,
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=2)

        human_row = ttk.Frame(tab_fp)
        human_row.grid(row=7, column=0, columnspan=2, sticky="ew", pady=4)
        ttk.Label(human_row, text="Humanize:").pack(side="left", padx=(0, 6))
        ttk.Combobox(
            human_row,
            textvariable=self.humanize_mode_var,
            values=["off", "default", "careful"],
            state="readonly",
            width=11,
        ).pack(side="left", padx=(0, 14))
        ttk.Label(human_row, text="Brand:").pack(side="left", padx=(0, 6))
        brand_cb = ttk.Combobox(
            human_row,
            textvariable=self.fp_brand_var,
            values=list(fingerprint_pool.BRAND_CHOICES),
            state="readonly",
            width=10,
        )
        brand_cb.pack(side="left", padx=(0, 8))
        brand_cb.bind("<<ComboboxSelected>>", lambda _e: self._on_brand_changed())
        ttk.Label(human_row, text="Ver:").pack(side="left", padx=(0, 4))
        ttk.Entry(human_row, textvariable=self.fp_brand_version_var, width=14).pack(side="left", padx=(0, 8))
        ttk.Label(human_row, text="OS Ver:").pack(side="left", padx=(0, 4))
        ttk.Entry(human_row, textvariable=self.fp_platform_version_var, width=10).pack(side="left")

        hw_frame = ttk.LabelFrame(tab_fp, text="Thông số phần cứng & Antidetect (chrome.dll)", padding=10)
        hw_frame.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        hw_frame.columnconfigure(1, weight=1)
        hw_frame.columnconfigure(3, weight=1)

        ttk.Label(hw_frame, text="GPU Vendor:").grid(row=0, column=0, sticky="w", padx=(0, 6), pady=3)
        ttk.Entry(hw_frame, textvariable=self.fp_gpu_vendor_var).grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=3)
        ttk.Label(hw_frame, text="GPU Renderer:").grid(row=0, column=2, sticky="w", padx=(0, 6), pady=3)
        ttk.Entry(hw_frame, textvariable=self.fp_gpu_renderer_var).grid(row=0, column=3, sticky="ew", pady=3)

        ttk.Label(hw_frame, text="CPU Cores:").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=3)
        ttk.Entry(hw_frame, textvariable=self.fp_hw_conc_var, width=10).grid(row=1, column=1, sticky="w", padx=(0, 10), pady=3)
        ttk.Label(hw_frame, text="Device RAM (GB):").grid(row=1, column=2, sticky="w", padx=(0, 6), pady=3)
        ttk.Entry(hw_frame, textvariable=self.fp_dev_mem_var, width=10).grid(row=1, column=3, sticky="w", pady=3)

        ttk.Label(hw_frame, text="Screen Width:").grid(row=2, column=0, sticky="w", padx=(0, 6), pady=3)
        ttk.Entry(hw_frame, textvariable=self.fp_screen_w_var, width=10).grid(row=2, column=1, sticky="w", padx=(0, 10), pady=3)
        ttk.Label(hw_frame, text="Screen Height:").grid(row=2, column=2, sticky="w", padx=(0, 6), pady=3)
        ttk.Entry(hw_frame, textvariable=self.fp_screen_h_var, width=10).grid(row=2, column=3, sticky="w", pady=3)

        ttk.Label(hw_frame, text="DPR Scale:").grid(row=3, column=0, sticky="w", padx=(0, 6), pady=3)
        dpr_cb = ttk.Combobox(
            hw_frame,
            textvariable=self.fp_dpr_var,
            values=list(fingerprint_pool.DPR_CHOICES),
            width=8,
        )
        dpr_cb.grid(row=3, column=1, sticky="w", padx=(0, 10), pady=3)
        dpr_cb.bind("<<ComboboxSelected>>", lambda _e: self._check_uniqueness())
        ttk.Label(hw_frame, text="Color Scheme:").grid(row=3, column=2, sticky="w", padx=(0, 6), pady=3)
        ttk.Combobox(
            hw_frame,
            textvariable=self.fp_color_scheme_var,
            values=list(fingerprint_pool.COLOR_SCHEME_CHOICES),
            state="readonly",
            width=10,
        ).grid(row=3, column=3, sticky="w", pady=3)

        ttk.Label(hw_frame, text="Taskbar (px):").grid(row=4, column=0, sticky="w", padx=(0, 6), pady=3)
        ttk.Entry(hw_frame, textvariable=self.fp_taskbar_h_var, width=10).grid(row=4, column=1, sticky="w", padx=(0, 10), pady=3)
        ttk.Label(hw_frame, text="Storage Quota (MB):").grid(row=4, column=2, sticky="w", padx=(0, 6), pady=3)
        ttk.Entry(hw_frame, textvariable=self.fp_storage_quota_var, width=12).grid(row=4, column=3, sticky="w", pady=3)

        ttk.Label(hw_frame, text="WebRTC Policy:").grid(row=5, column=0, sticky="w", padx=(0, 6), pady=3)
        ttk.Combobox(
            hw_frame,
            textvariable=self.fp_webrtc_policy_var,
            values=list(fingerprint_pool.WEBRTC_POLICY_CHOICES),
            state="readonly",
            width=26,
        ).grid(row=5, column=1, sticky="w", padx=(0, 10), pady=3)
        ttk.Label(hw_frame, text="Accept-Lang:").grid(row=5, column=2, sticky="w", padx=(0, 6), pady=3)
        ttk.Entry(hw_frame, textvariable=self.fp_accept_lang_var, width=14).grid(row=5, column=3, sticky="w", pady=3)

        ttk.Label(hw_frame, text="Fonts Dir:").grid(row=6, column=0, sticky="w", padx=(0, 6), pady=3)
        fonts_row = ttk.Frame(hw_frame)
        fonts_row.grid(row=6, column=1, columnspan=3, sticky="ew", pady=3)
        fonts_row.columnconfigure(0, weight=1)
        ttk.Entry(fonts_row, textvariable=self.fp_fonts_dir_var).grid(row=0, column=0, sticky="ew", padx=(0, 6))
        ttk.Button(fonts_row, text="Chọn...", command=self._browse_fonts_dir).grid(row=0, column=1)

        uniq_row = ttk.Frame(tab_fp)
        uniq_row.grid(row=9, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Button(uniq_row, text="Kiểm tra Too Unique", command=self._check_uniqueness).pack(side="left", padx=(0, 8))
        self._uniqueness_label = ttk.Label(uniq_row, textvariable=self.uniqueness_var, style="Muted.TLabel")
        self._uniqueness_label.pack(side="left", fill="x", expand=True)

        # Tab 4: Tài khoản & 2FA
        tab_account = ttk.Frame(self.notebook, padding=16)
        tab_account.columnconfigure(1, weight=1)
        self.notebook.add(tab_account, text="Tài khoản & 2FA")

        ttk.Label(tab_account, text="Thông tin tài khoản & Bảo mật 2FA", style="Section.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 10)
        )
        ttk.Label(tab_account, text="Dán nhanh (UID|Pass|2FA)").grid(row=1, column=0, sticky="w", padx=(0, 14), pady=6)
        ttk.Entry(tab_account, textvariable=self.quick_account_paste_var).grid(row=1, column=1, sticky="ew", pady=6)
        ttk.Button(tab_account, text="Tách tự động", command=self._apply_quick_account_paste).grid(
            row=1, column=2, sticky="e", padx=(8, 0), pady=6
        )

        ttk.Label(tab_account, text="Tên đăng nhập (Username)").grid(row=2, column=0, sticky="w", padx=(0, 14), pady=6)
        ttk.Entry(tab_account, textvariable=self.account_username_var).grid(row=2, column=1, columnspan=2, sticky="ew", pady=6)

        ttk.Label(tab_account, text="Email tài khoản").grid(row=3, column=0, sticky="w", padx=(0, 14), pady=6)
        ttk.Entry(tab_account, textvariable=self.account_email_var).grid(row=3, column=1, columnspan=2, sticky="ew", pady=6)

        ttk.Label(tab_account, text="Mật khẩu").grid(row=4, column=0, sticky="w", padx=(0, 14), pady=6)
        self.account_password_entry = ttk.Entry(tab_account, textvariable=self.account_password_var, show="•")
        self.account_password_entry.grid(row=4, column=1, columnspan=2, sticky="ew", pady=6)

        ttk.Label(tab_account, text="2FA Secret / otpauth://").grid(row=5, column=0, sticky="w", padx=(0, 14), pady=6)
        self.account_2fa_entry = ttk.Entry(tab_account, textvariable=self.account_2fa_secret_var, show="•")
        self.account_2fa_entry.grid(row=5, column=1, sticky="ew", pady=6)
        otp_btn_row = ttk.Frame(tab_account)
        otp_btn_row.grid(row=5, column=2, sticky="e", padx=(8, 0), pady=6)
        ttk.Button(otp_btn_row, text="Xem thử OTP", command=self._preview_otp).pack(side="left")
        ttk.Button(otp_btn_row, text="Copy OTP", command=self._copy_preview_otp).pack(side="left", padx=(4, 0))

        self.otp_preview_label = ttk.Label(
            tab_account,
            textvariable=self.otp_preview_var,
            foreground=_status_fg("info", self),
            font=("Segoe UI Semibold", 10),
        )
        self.otp_preview_label.grid(row=6, column=1, columnspan=2, sticky="w", pady=(0, 4))

        ttk.Checkbutton(
            tab_account,
            text="Hiện mật khẩu và 2FA secret",
            variable=self.show_account_secrets_var,
            command=self._toggle_account_secrets,
        ).grid(row=7, column=1, columnspan=2, sticky="w", pady=(0, 6))

        ttk.Label(tab_account, text="Email khôi phục").grid(row=8, column=0, sticky="w", padx=(0, 14), pady=6)
        ttk.Entry(tab_account, textvariable=self.account_recovery_email_var).grid(row=8, column=1, columnspan=2, sticky="ew", pady=6)

        ttk.Label(tab_account, text="Tình trạng nick").grid(row=9, column=0, sticky="w", padx=(0, 14), pady=6)
        ttk.Combobox(
            tab_account,
            textvariable=self.account_status_var,
            values=list(account_vault.ACCOUNT_STATUSES),
            state="readonly",
            width=20,
        ).grid(row=9, column=1, sticky="w", pady=6)

        ttk.Label(tab_account, text="Link kênh / Trang").grid(row=10, column=0, sticky="w", padx=(0, 14), pady=6)
        ttk.Entry(tab_account, textvariable=self.channel_url_var).grid(row=10, column=1, columnspan=2, sticky="ew", pady=6)
        self.account_2fa_secret_var.trace_add("write", lambda *_args: self._refresh_otp_preview_silent())
        self.bind("<Destroy>", self._cancel_otp_ticker, add="+")

        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(14, 0))
        ttk.Button(buttons, text="Hủy", command=self.destroy).pack(side="right")
        ttk.Button(buttons, text="Lưu hồ sơ", style="Accent.TButton", command=self._save).pack(
            side="right", padx=(0, 8)
        )
        self.bind("<Escape>", lambda _event: self.destroy())
        self._toggle_geo()
        self._check_uniqueness()
        self._tick_otp_preview()
        _theme_dialog(self)
        self.wait_visibility()
        self._center(parent)

    def _browse_fonts_dir(self) -> None:
        chosen = filedialog.askdirectory(parent=self, title="Chọn thư mục Fonts cho hồ sơ")
        if chosen:
            self.fp_fonts_dir_var.set(chosen)

    def _apply_preset_dict(self, cfg: dict) -> None:
        self.persona_var.set(str(cfg.get("persona") or "windows"))
        self.device_mode_var.set(str(cfg.get("device_mode") or "desktop"))
        self.mobile_preset_var.set(str(cfg.get("id") or "") if cfg.get("device_mode") != "desktop" else "")
        self.fp_brand_var.set(str(cfg.get("fp_brand") or ""))
        self.fp_brand_version_var.set(str(cfg.get("fp_brand_version") or ""))
        self.fp_platform_version_var.set(str(cfg.get("fp_platform_version") or ""))
        self.fp_gpu_vendor_var.set(str(cfg.get("fp_gpu_vendor") or ""))
        self.fp_gpu_renderer_var.set(str(cfg.get("fp_gpu_renderer") or ""))
        self.fp_hw_conc_var.set(str(cfg.get("fp_hardware_concurrency") or ""))
        self.fp_dev_mem_var.set(str(cfg.get("fp_device_memory") or ""))
        self.fp_screen_w_var.set(str(cfg.get("fp_screen_width") or ""))
        self.fp_screen_h_var.set(str(cfg.get("fp_screen_height") or ""))
        self.fp_dpr_var.set(str(cfg.get("fp_dpr") or ""))
        self.fp_taskbar_h_var.set(str(cfg.get("fp_taskbar_height") or ""))
        self.fp_storage_quota_var.set(str(cfg.get("fp_storage_quota") or ""))
        self.fp_color_scheme_var.set(str(cfg.get("fp_color_scheme") or "auto"))
        self.fp_webrtc_policy_var.set(str(cfg.get("fp_webrtc_policy") or "default"))
        if "humanize_mode" in cfg:
            self.humanize_mode_var.set(str(cfg.get("humanize_mode") or "default"))
        if "fp_noise" in cfg:
            self.fp_noise_var.set(bool(cfg.get("fp_noise")))
        self.preset_choice_var.set(str(cfg.get("label") or ""))
        self._check_uniqueness()

    def _apply_selected_preset(self) -> None:
        cfg = self._preset_map.get(self.preset_choice_var.get())
        if cfg:
            self._apply_preset_dict(cfg)

    def _smart_random_device(self) -> None:
        cfg = fingerprint_pool.pick_smart_device_config(
            persona=self.persona_var.get() or "windows",
            device_mode=self.device_mode_var.get() or "desktop",
        )
        self._apply_preset_dict(cfg)

    def _on_brand_changed(self) -> None:
        brand = self.fp_brand_var.get().strip()
        if brand and not self.fp_brand_version_var.get().strip():
            self.fp_brand_version_var.set(fingerprint_pool.DEFAULT_BRAND_VERSIONS.get(brand, ""))
        self._check_uniqueness()

    def _check_uniqueness(self) -> None:
        probe = {
            "id": self.profile.get("id", ""),
            "persona": self.persona_var.get(),
            "device_mode": self.device_mode_var.get(),
            "fp_brand": self.fp_brand_var.get(),
            "fp_gpu_vendor": self.fp_gpu_vendor_var.get(),
            "fp_gpu_renderer": self.fp_gpu_renderer_var.get(),
            "fp_hardware_concurrency": self.fp_hw_conc_var.get(),
            "fp_device_memory": self.fp_dev_mem_var.get(),
            "fp_screen_width": self.fp_screen_w_var.get(),
            "fp_screen_height": self.fp_screen_h_var.get(),
            "fp_dpr": self.fp_dpr_var.get(),
            "fp_taskbar_height": self.fp_taskbar_h_var.get(),
            "fp_storage_quota": self.fp_storage_quota_var.get(),
        }
        res = fingerprint_pool.check_profile_uniqueness(probe)
        if res["status"] == "ok":
            self.uniqueness_var.set(f"Nhất quán: Đạt ({res['score']}/100)")
        else:
            self.uniqueness_var.set(f"Cảnh báo ({res['score']}/100): {res['warnings'][0]}")

    def _toggle_account_secrets(self) -> None:
        mask = "" if self.show_account_secrets_var.get() else "•"
        self.account_password_entry.configure(show=mask)
        self.account_2fa_entry.configure(show=mask)

    def _cancel_otp_ticker(self, _event=None) -> None:
        if self._otp_after_id:
            with contextlib.suppress(Exception):
                self.after_cancel(self._otp_after_id)
            self._otp_after_id = None

    def _apply_quick_account_paste(self) -> None:
        raw = self.quick_account_paste_var.get().strip()
        if not raw:
            messagebox.showwarning("Chưa có dữ liệu", "Hãy dán chuỗi dạng UID|Password|2FA hoặc link otpauth://.", parent=self)
            return
        try:
            parsed = account_vault.parse_account_bundle(raw)
        except ValueError as exc:
            messagebox.showerror("Định dạng không hợp lệ", str(exc), parent=self)
            return
        if parsed.get("account_username"):
            self.account_username_var.set(parsed["account_username"])
        if parsed.get("account_email"):
            self.account_email_var.set(parsed["account_email"])
        if parsed.get("account_password"):
            self.account_password_var.set(parsed["account_password"])
        if parsed.get("account_recovery_email"):
            self.account_recovery_email_var.set(parsed["account_recovery_email"])
        if parsed.get("account_2fa_secret"):
            self.account_2fa_secret_var.set(parsed["account_2fa_secret"])
        self._refresh_otp_preview_silent()

    def _refresh_otp_preview_silent(self) -> None:
        secret = self.account_2fa_secret_var.get().strip()
        if not secret:
            self.otp_preview_var.set("Chưa nhập secret 2FA.")
            return
        try:
            otp, remaining = account_vault.generate_totp(secret)
        except ValueError as exc:
            self.otp_preview_var.set(f"Secret chưa hợp lệ: {exc}")
            return
        spaced = f"{otp[:3]} {otp[3:]}" if len(otp) == 6 else otp
        self.otp_preview_var.set(f"OTP trực tiếp: {spaced}  (còn {remaining}s)")

    def _tick_otp_preview(self) -> None:
        with contextlib.suppress(Exception):
            if not self.winfo_exists():
                return
            self._refresh_otp_preview_silent()
            self._otp_after_id = self.after(1000, self._tick_otp_preview)

    def _copy_preview_otp(self) -> None:
        secret = self.account_2fa_secret_var.get().strip()
        if not secret:
            self._preview_otp()
            return
        try:
            otp, remaining = account_vault.generate_totp(secret)
        except ValueError as exc:
            messagebox.showerror("2FA Secret không hợp lệ", str(exc), parent=self)
            return
        self.clipboard_clear()
        self.clipboard_append(otp)
        self.update_idletasks()
        self.otp_preview_var.set(f"Đã copy OTP: {otp} (còn {remaining}s)")

    def _preview_otp(self) -> None:
        secret = self.account_2fa_secret_var.get().strip()
        if not secret:
            self.otp_preview_var.set("Chưa nhập secret 2FA.")
            messagebox.showwarning("Thiếu 2FA Secret", "Hãy nhập secret Base32 hoặc otpauth:// trước khi xem thử OTP.", parent=self)
            return
        try:
            otp, remaining = account_vault.generate_totp(secret)
        except ValueError as exc:
            self.otp_preview_var.set(f"Secret không hợp lệ: {exc}")
            messagebox.showerror("2FA Secret không hợp lệ", str(exc), parent=self)
            return
        spaced = f"{otp[:3]} {otp[3:]}" if len(otp) == 6 else otp
        self.otp_preview_var.set(f"OTP trực tiếp: {spaced}  (còn {remaining}s)")

    def _center(self, parent: tk.Misc) -> None:
        self.update_idletasks()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_width()) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_height()) // 2)
        self.geometry(f"+{x}+{y}")

    def _toggle_geo(self) -> None:
        state = "disabled" if self.auto_geo_var.get() else "normal"
        self.locale_entry.configure(state=state)
        self.timezone_entry.configure(state=state)

    def _save(self) -> None:
        name = self.name_var.get().strip()
        if not name:
            messagebox.showwarning("Thiếu thông tin", "Hãy đặt tên cho hồ sơ.", parent=self)
            return
        try:
            home_url = core.normalize_url(self.home_var.get())
            start_pages = [
                core.normalize_url(url)
                for url in self.start_pages_var.get().split(";")
                if url.strip()
            ]
        except ValueError as exc:
            messagebox.showerror("Thông tin chưa đúng", str(exc), parent=self)
            return
        tags = [tag.strip() for tag in self.tags_var.get().split(",") if tag.strip()]
        self.result = {
            "id": self.profile.get("id", ""),
            "name": name,
            "platform": self.platform_var.get().strip() or "Khác",
            "group": self.group_var.get().strip() or "Cá nhân",
            "tags": list(dict.fromkeys(tags)),
            "notes": self.notes_var.get().strip(),
            "home_url": home_url,
            "start_pages": start_pages,
            "extensions": [
                path.strip()
                for path in self.extensions_var.get().split(";")
                if path.strip()
            ],
            "proxy_id": self.proxy_choices.get(self.proxy_var.get(), ""),
            "auto_geo": self.auto_geo_var.get(),
            "locale": self.locale_var.get().strip() or "vi-VN",
            "timezone": self.timezone_var.get().strip() or "Asia/Ho_Chi_Minh",
            "persona": self.persona_var.get().strip().lower() or "windows",
            "portable_cookies": self.portable_cookies_var.get(),
            "windows_font_metrics": self.windows_font_metrics_var.get(),
            "transparent_proxy": self.transparent_proxy_var.get(),
            "allow_3p_cookies": self.allow_3p_cookies_var.get(),
            "fp_gpu_vendor": self.fp_gpu_vendor_var.get().strip(),
            "fp_gpu_renderer": self.fp_gpu_renderer_var.get().strip(),
            "fp_hardware_concurrency": self.fp_hw_conc_var.get().strip(),
            "fp_device_memory": self.fp_dev_mem_var.get().strip(),
            "fp_screen_width": self.fp_screen_w_var.get().strip(),
            "fp_screen_height": self.fp_screen_h_var.get().strip(),
            "fp_webrtc_ip": self.fp_webrtc_ip_var.get().strip(),
            "fp_location": self.fp_location_var.get().strip(),
            "fp_noise": self.fp_noise_var.get(),
            "fp_brand": self.fp_brand_var.get().strip(),
            "fp_brand_version": self.fp_brand_version_var.get().strip(),
            "fp_platform_version": self.fp_platform_version_var.get().strip(),
            "fp_dpr": self.fp_dpr_var.get().strip(),
            "fp_taskbar_height": self.fp_taskbar_h_var.get().strip(),
            "fp_storage_quota": self.fp_storage_quota_var.get().strip(),
            "fp_color_scheme": self.fp_color_scheme_var.get().strip() or "auto",
            "fp_webrtc_policy": self.fp_webrtc_policy_var.get().strip() or "default",
            "fp_fonts_dir": self.fp_fonts_dir_var.get().strip(),
            "fp_accept_lang": self.fp_accept_lang_var.get().strip(),
            "device_mode": self.device_mode_var.get().strip() or "desktop",
            "mobile_preset": self.mobile_preset_var.get().strip(),
            "humanize_mode": self.humanize_mode_var.get().strip() or "default",
        }
        raw_2fa = self.account_2fa_secret_var.get().strip()
        normalized_2fa = ""
        if raw_2fa:
            try:
                normalized_2fa = account_vault.normalize_totp_secret(raw_2fa)
            except ValueError as exc:
                messagebox.showerror("2FA Secret không hợp lệ", str(exc), parent=self)
                return
        account_vault.apply_account_fields(
            self.result,
            {
                "account_username": self.account_username_var.get(),
                "account_email": self.account_email_var.get(),
                "account_password": self.account_password_var.get(),
                "account_2fa_secret": normalized_2fa,
                "account_recovery_email": self.account_recovery_email_var.get(),
                "account_status": self.account_status_var.get(),
                "channel_url": self.channel_url_var.get(),
                "last_warmed_at": self.profile.get("last_warmed_at", ""),
            },
            encrypt_fn=core.protect_secret,
        )
        # A secret this machine cannot decrypt is shown blank; saving must not erase it.
        for field in ("account_password", "account_2fa_secret"):
            stored = str(self.profile.get(field) or "")
            if stored and not self.result.get(field) and not core.reveal_secret(stored):
                self.result[field] = stored
        self._cancel_otp_ticker()
        self.destroy()


class TemplateDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc):
        super().__init__(parent)
        self.title("Hồ sơ nhanh")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.result: dict | None = None
        self.name_var = tk.StringVar()
        self.template_labels = {item["name"]: item for item in core.BUILTIN_TEMPLATES}
        self.template_var = tk.StringVar(value=core.BUILTIN_TEMPLATES[0]["name"])

        shell = ttk.Frame(self, padding=22)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Tạo hồ sơ nhanh", style="Section.TLabel").pack(anchor="w")
        ttk.Label(shell, text="Chọn mẫu, đặt tên; fingerprint mới sẽ được tạo tự động.").pack(
            anchor="w", pady=(4, 14)
        )
        ttk.Label(shell, text="Mẫu").pack(anchor="w")
        ttk.Combobox(
            shell,
            textvariable=self.template_var,
            values=list(self.template_labels),
            state="readonly",
            width=42,
        ).pack(fill="x", pady=(4, 10))
        ttk.Label(shell, text="Tên hồ sơ *").pack(anchor="w")
        entry = ttk.Entry(shell, textvariable=self.name_var)
        entry.pack(fill="x", pady=(4, 16))
        entry.focus_set()
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Hủy", command=self.destroy).pack(side="right")
        ttk.Button(buttons, text="Tiếp tục", style="Accent.TButton", command=self._accept).pack(
            side="right", padx=(0, 8)
        )
        self.bind("<Return>", lambda _event: self._accept())
        self.bind("<Escape>", lambda _event: self.destroy())
        _theme_dialog(self)

    def _accept(self) -> None:
        name = self.name_var.get().strip()
        if not name:
            messagebox.showwarning("Thiếu tên", "Hãy đặt tên cho hồ sơ.", parent=self)
            return
        self.result = dict(self.template_labels[self.template_var.get()])
        self.result["name"] = name
        self.destroy()


class DefaultBookmarksDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, store: core.ProfileStore):
        super().__init__(parent)
        self.store = store
        self.title("Cấu hình Bookmark mặc định")
        self.geometry("760x600")
        self.minsize(700, 520)
        self.transient(parent)
        self.grab_set()

        self.bookmarks = core.load_default_bookmarks()

        self.name_var = tk.StringVar()
        self.url_var = tk.StringVar()

        shell = ttk.Frame(self, padding=20)
        shell.pack(fill="both", expand=True)

        header_frame = ttk.Frame(shell)
        header_frame.pack(fill="x", pady=(0, 10))
        ttk.Label(header_frame, text="Dấu trang (Bookmarks) mặc định", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            header_frame,
            text="Các trang web trong danh sách này sẽ tự động xuất hiện trên thanh dấu trang (Bookmarks bar)\n"
            "của mọi hồ sơ khi khởi chạy. Bạn có thể thêm, sửa, xóa hoặc khôi phục danh sách gợi ý.",
            style="Muted.TLabel",
            justify="left",
        ).pack(anchor="w", pady=(4, 0))

        columns = ("name", "url")
        tree_frame = ttk.Frame(shell)
        tree_frame.pack(fill="both", expand=True, pady=(0, 10))

        self.tree = ttk.Treeview(tree_frame, columns=columns, show="headings", height=8, selectmode="browse")
        self.tree.heading("name", text="Tên trang / Nhãn hiển thị")
        self.tree.heading("url", text="Địa chỉ trang web (URL)")
        self.tree.column("name", width=220, anchor="w")
        self.tree.column("url", width=460, anchor="w")

        tree_scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)

        self.tree.pack(side="left", fill="both", expand=True)
        tree_scroll.pack(side="right", fill="y")

        form = ttk.LabelFrame(shell, text="Thêm hoặc sửa dấu trang", padding=12)
        form.pack(fill="x", pady=(0, 12))
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Tên trang:").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=4)
        ttk.Entry(form, textvariable=self.name_var).grid(row=0, column=1, sticky="ew", padx=(0, 10), pady=4)

        ttk.Label(form, text="Địa chỉ URL:").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=4)
        ttk.Entry(form, textvariable=self.url_var).grid(row=1, column=1, sticky="ew", padx=(0, 10), pady=4)

        btn_box = ttk.Frame(form)
        btn_box.grid(row=0, column=2, rowspan=2, sticky="nsew", padx=(10, 0))
        ttk.Button(btn_box, text="＋ Thêm vào danh sách", style="Accent.TButton", command=self._add_item).pack(fill="x", pady=2)
        ttk.Button(btn_box, text="Xóa mục đã chọn", command=self._delete_selected).pack(fill="x", pady=2)

        preset_frame = ttk.Frame(shell)
        preset_frame.pack(fill="x", pady=(0, 12))
        ttk.Button(preset_frame, text="Khôi phục gợi ý ban đầu", command=self._reset_presets).pack(side="left")

        bottom = ttk.Frame(shell)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="Đóng", command=self.destroy).pack(side="right")
        ttk.Button(
            bottom,
            text="Lưu & Áp dụng cho tất cả hồ sơ ngay",
            style="Accent.TButton",
            command=self._save_and_apply,
        ).pack(side="right", padx=(0, 8))

        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self._refresh_tree()
        _theme_dialog(self)
        self.wait_visibility()
        self._center(parent)

    def _center(self, parent: tk.Misc) -> None:
        self.update_idletasks()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_width()) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_height()) // 2)
        self.geometry(f"+{x}+{y}")

    def _refresh_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for idx, item in enumerate(self.bookmarks):
            self.tree.insert("", "end", iid=str(idx), values=(item.get("name", ""), item.get("url", "")))

    def _on_select(self, _event: tk.Event) -> None:
        selected = self.tree.selection()
        if selected:
            idx = int(selected[0])
            if 0 <= idx < len(self.bookmarks):
                item = self.bookmarks[idx]
                self.name_var.set(item.get("name", ""))
                self.url_var.set(item.get("url", ""))

    def _add_item(self) -> None:
        name = self.name_var.get().strip()
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning("Thiếu thông tin", "Hãy nhập địa chỉ URL của trang web.", parent=self)
            return
        if not (url.startswith("http://") or url.startswith("https://")):
            url = "https://" + url
        clean_url = url.rstrip("/").lower()
        for idx, item in enumerate(self.bookmarks):
            if item.get("url", "").rstrip("/").lower() == clean_url:
                self.bookmarks[idx] = {"name": name or url, "url": url}
                self._refresh_tree()
                self.name_var.set("")
                self.url_var.set("")
                return
        self.bookmarks.append({"name": name or url, "url": url})
        self._refresh_tree()
        self.name_var.set("")
        self.url_var.set("")

    def _delete_selected(self) -> None:
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("Chưa chọn", "Hãy chọn một dòng trong bảng để xóa.", parent=self)
            return
        idx = int(selected[0])
        if 0 <= idx < len(self.bookmarks):
            del self.bookmarks[idx]
            self._refresh_tree()
            self.name_var.set("")
            self.url_var.set("")

    def _reset_presets(self) -> None:
        if messagebox.askyesno(
            "Khôi phục",
            "Bạn có chắc muốn khôi phục danh sách bookmark về danh sách kiểm tra mặc định ban đầu?",
            parent=self,
        ):
            self.bookmarks = [dict(item) for item in core.BUILTIN_DEFAULT_BOOKMARKS]
            self._refresh_tree()

    def _save_and_apply(self) -> None:
        core.save_default_bookmarks(self.bookmarks)
        count = core.sync_all_profiles_bookmarks(self.store, self.bookmarks)
        messagebox.showinfo(
            "Thành công",
            f"Đã lưu danh sách bookmark mặc định ({len(self.bookmarks)} trang)\n"
            f"và tự động đồng bộ vào {count} hồ sơ hiện có!",
            parent=self,
        )
        self.destroy()
