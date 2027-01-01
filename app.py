from __future__ import annotations

import argparse
import contextlib
from contextlib import suppress
import ctypes
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import urllib.parse
import urllib.request
import zipfile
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
import extensions_core
import fingerprint_pool
import manager_core as core
import mcp_config_writer
import media_storage
import sync_core
import social_publish
import synchronizer
import team_core as team
import video_studio
import ui_components
import ui_icons
import ui_theme
import warmup_presets
import workflow_core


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


class RecoveryCodesDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, codes: list[str], username: str):
        super().__init__(parent)
        self.title("Mã khôi phục 2FA")
        self.geometry("560x540")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", lambda: None)
        self.codes = codes

        shell = ttk.Frame(self, padding=24)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Lưu mã khôi phục ngay", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=f"Tài khoản: {username}\n"
            "Mỗi mã chỉ dùng được một lần khi mất điện thoại hoặc không lấy được mã 2FA.",
            justify="left",
        ).pack(anchor="w", pady=(5, 14))
        text = tk.Text(shell, height=13, width=34, font=("Consolas", 12), padx=14, pady=10)
        text.pack(fill="both", expand=True)
        text.insert("1.0", "\n".join(codes))
        text.configure(state="disabled")
        ttk.Label(
            shell,
            text="Cất bản sao ngoại tuyến. Không gửi qua nhóm chat và không lưu chung với mật khẩu.",
            foreground=_status_fg("danger", self),
            wraplength=500,
        ).pack(anchor="w", pady=(12, 10))
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Sao chép tất cả", command=self._copy).pack(side="left")
        ttk.Button(
            buttons,
            text="Tôi đã lưu mã",
            style="Accent.TButton",
            command=self.destroy,
        ).pack(side="right")
        _theme_dialog(self)

    def _copy(self) -> None:
        self.clipboard_clear()
        self.clipboard_append("\n".join(self.codes))


class ChangePasswordDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        store: team.TeamStore,
        user: dict,
        mandatory: bool = False,
    ):
        super().__init__(parent)
        self.store = store
        self.user = user
        self.result = False
        self.title("Đổi mật khẩu")
        self.geometry("500x390")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.current_var = tk.StringVar()
        self.new_var = tk.StringVar()
        self.confirm_var = tk.StringVar()

        shell = ttk.Frame(self, padding=24)
        shell.pack(fill="both", expand=True)
        ttk.Label(
            shell,
            text="Bắt buộc đổi mật khẩu tạm thời" if mandatory else "Đổi mật khẩu",
            style="Section.TLabel",
        ).pack(anchor="w")
        if mandatory:
            ttk.Label(
                shell,
                text="Đây là lần đăng nhập đầu tiên hoặc quản trị viên vừa đặt lại mật khẩu.",
                wraplength=440,
            ).pack(anchor="w", pady=(4, 14))
        for label, variable in (
            ("Mật khẩu hiện tại", self.current_var),
            ("Mật khẩu mới", self.new_var),
            ("Nhập lại mật khẩu mới", self.confirm_var),
        ):
            ttk.Label(shell, text=label).pack(anchor="w")
            ttk.Entry(shell, textvariable=variable, show="•").pack(fill="x", pady=(4, 10))
        ttk.Label(
            shell,
            text="Ít nhất 10 ký tự, gồm chữ hoa, chữ thường và số.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(0, 14))
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Hủy", command=self.destroy).pack(side="right")
        ttk.Button(
            buttons,
            text="Đổi mật khẩu",
            style="Accent.TButton",
            command=self._change,
        ).pack(side="right", padx=(0, 8))
        _theme_dialog(self)

    def _change(self) -> None:
        if self.new_var.get() != self.confirm_var.get():
            messagebox.showerror("Không khớp", "Hai mật khẩu mới không giống nhau.", parent=self)
            return
        if self.current_var.get() == self.new_var.get():
            messagebox.showerror(
                "Chưa thay đổi",
                "Mật khẩu mới phải khác mật khẩu hiện tại.",
                parent=self,
            )
            return
        try:
            self.store.change_password(
                self.user["id"],
                self.current_var.get(),
                self.new_var.get(),
            )
        except ValueError as exc:
            messagebox.showerror("Không thể đổi mật khẩu", str(exc), parent=self)
            return
        core.audit("team.password_change", detail=self.user["username"])
        self.result = True
        self.destroy()


class AdminSetupDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, store: team.TeamStore):
        super().__init__(parent)
        self.store = store
        self.result: dict | None = None
        self.secret = team.generate_totp_secret()
        self.title("Thiết lập quản trị viên nội bộ")
        self.geometry("650x600")
        self.resizable(False, False)
        self.grab_set()
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        shell = ttk.Frame(self, padding=24)
        shell.pack(fill="both", expand=True)
        shell.columnconfigure(1, weight=1)
        ttk.Label(shell, text="Thiết lập chế độ nội bộ", style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(
            shell,
            text="Tạo quản trị viên đầu tiên. Dữ liệu ở ổ D, không gửi lên cloud.",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 18))

        self.display_var = tk.StringVar()
        self.username_var = tk.StringVar(value="admin")
        self.password_var = tk.StringVar()
        self.confirm_var = tk.StringVar()
        self.code_var = tk.StringVar()
        fields = [
            ("Tên hiển thị *", self.display_var, False),
            ("Tên đăng nhập *", self.username_var, False),
            ("Mật khẩu *", self.password_var, True),
            ("Nhập lại mật khẩu *", self.confirm_var, True),
        ]
        for row, (label, variable, secret) in enumerate(fields, start=2):
            ttk.Label(shell, text=label).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=7)
            ttk.Entry(shell, textvariable=variable, show="•" if secret else "").grid(
                row=row, column=1, sticky="ew", pady=7
            )

        ttk.Separator(shell).grid(row=6, column=0, columnspan=2, sticky="ew", pady=15)
        ttk.Label(shell, text="Bảo mật hai lớp bắt buộc", style="Section.TLabel").grid(
            row=7, column=0, columnspan=2, sticky="w"
        )
        ttk.Label(
            shell,
            text="Trong Microsoft Authenticator hoặc Google Authenticator, chọn\n"
            "“Nhập khóa thiết lập”, dùng tài khoản bên dưới và khóa bí mật này:",
            justify="left",
        ).grid(row=8, column=0, columnspan=2, sticky="w", pady=(6, 8))

        secret_frame = ttk.Frame(shell, style="Card.TFrame", padding=10)
        secret_frame.grid(row=9, column=0, columnspan=2, sticky="ew")
        ttk.Label(
            secret_frame,
            text=self.secret,
            style="Card.TLabel",
            font=("Consolas", 12, "bold"),
        ).pack(side="left")
        ttk.Button(secret_frame, text="Sao chép khóa", command=self._copy_secret).pack(side="right")

        ttk.Label(shell, text="Mã 6 số xác nhận *").grid(
            row=10, column=0, sticky="w", padx=(0, 14), pady=(14, 7)
        )
        ttk.Entry(shell, textvariable=self.code_var, width=16).grid(
            row=10, column=1, sticky="w", pady=(14, 7)
        )
        ttk.Label(
            shell,
            text="Mật khẩu: ít nhất 10 ký tự, có chữ hoa, chữ thường và số.",
            style="Muted.TLabel",
        ).grid(row=11, column=0, columnspan=2, sticky="w", pady=(8, 16))

        buttons = ttk.Frame(shell)
        buttons.grid(row=12, column=0, columnspan=2, sticky="e")
        ttk.Button(buttons, text="Tạo quản trị viên", style="Accent.TButton", command=self._create).pack(
            side="right"
        )
        _theme_dialog(self)
        self.wait_visibility()
        self._center_screen()

    def _center_screen(self) -> None:
        self.update_idletasks()
        x = max(0, (self.winfo_screenwidth() - self.winfo_width()) // 2)
        y = max(0, (self.winfo_screenheight() - self.winfo_height()) // 2)
        self.geometry(f"+{x}+{y}")

    def _copy_secret(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.secret)

    def _create(self) -> None:
        if self.password_var.get() != self.confirm_var.get():
            messagebox.showerror("Mật khẩu không khớp", "Hai mật khẩu không giống nhau.", parent=self)
            return
        if not team.verify_totp(self.secret, self.code_var.get().strip()):
            messagebox.showerror(
                "Mã 2FA chưa đúng",
                "Hãy thêm khóa vào ứng dụng Authenticator rồi nhập mã 6 số hiện tại.",
                parent=self,
            )
            return
        recovery_codes = team.generate_recovery_codes()
        try:
            self.result = self.store.create_user(
                username=self.username_var.get(),
                display_name=self.display_var.get(),
                password=self.password_var.get(),
                role="admin",
                totp_secret=self.secret,
                totp_enabled=True,
                recovery_codes=recovery_codes,
            )
        except ValueError as exc:
            messagebox.showerror("Không thể tạo tài khoản", str(exc), parent=self)
            return
        core.set_audit_actor(self.result["username"])
        core.audit("team.bootstrap", detail="Tạo quản trị viên nội bộ đầu tiên")
        recovery_dialog = RecoveryCodesDialog(
            self,
            recovery_codes,
            self.result["username"],
        )
        self.wait_window(recovery_dialog)
        self.destroy()


class LoginDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, store: team.TeamStore):
        super().__init__(parent)
        self.store = store
        self.result: dict | None = None
        self.title("Đăng nhập nội bộ")
        self.geometry("470x430")
        self.resizable(False, False)
        self.grab_set()
        self.username_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.code_var = tk.StringVar()

        shell = ttk.Frame(self, padding=28)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="DuzkBrowser Manager", style="Title.TLabel").pack(anchor="w")
        ttk.Label(shell, text="Chế độ nội bộ · Dữ liệu không rời máy chủ Windows").pack(
            anchor="w", pady=(4, 22)
        )
        ttk.Label(shell, text="Tên đăng nhập").pack(anchor="w")
        username = ttk.Entry(shell, textvariable=self.username_var)
        username.pack(fill="x", pady=(4, 12))
        username.focus_set()
        ttk.Label(shell, text="Mật khẩu").pack(anchor="w")
        ttk.Entry(shell, textvariable=self.password_var, show="•").pack(fill="x", pady=(4, 12))
        ttk.Label(shell, text="Mã 2FA hoặc mã khôi phục").pack(anchor="w")
        ttk.Entry(shell, textvariable=self.code_var).pack(fill="x", pady=(4, 18))
        ttk.Button(shell, text="Đăng nhập", style="Accent.TButton", command=self._login).pack(fill="x")
        ttk.Label(
            shell,
            text=f"Sai {team.MAX_FAILED_ATTEMPTS} lần sẽ tạm khóa {team.LOCK_MINUTES} phút.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(14, 0))
        self.bind("<Return>", lambda _event: self._login())
        _theme_dialog(self)
        self.wait_visibility()
        self._center_screen()

    def _center_screen(self) -> None:
        self.update_idletasks()
        x = max(0, (self.winfo_screenwidth() - self.winfo_width()) // 2)
        y = max(0, (self.winfo_screenheight() - self.winfo_height()) // 2)
        self.geometry(f"+{x}+{y}")

    def _login(self) -> None:
        try:
            authenticated = self.store.authenticate(
                self.username_var.get(),
                self.password_var.get(),
                self.code_var.get().strip(),
            )
        except team.NeedsTOTP:
            messagebox.showinfo(
                "Cần mã 2FA",
                "Tài khoản này đã bật 2FA. Hãy nhập mã 6 số từ Authenticator.",
                parent=self,
            )
            return
        except team.AuthError as exc:
            core.audit(
                "auth.failed",
                detail=self.username_var.get().strip().lower(),
                status="denied",
                actor=self.username_var.get().strip().lower(),
            )
            messagebox.showerror("Đăng nhập thất bại", str(exc), parent=self)
            return
        core.set_audit_actor(authenticated["username"])
        if authenticated.get("used_recovery_code"):
            core.audit("auth.recovery_code", detail="Đã dùng một mã khôi phục")
            messagebox.showwarning(
                "Đã dùng mã khôi phục",
                f"Mã này đã bị vô hiệu hóa. Còn "
                f"{self.store.recovery_code_count(authenticated['id'])} mã.",
                parent=self,
            )
        if authenticated.get("must_change_password"):
            dialog = ChangePasswordDialog(self, self.store, authenticated, mandatory=True)
            self.wait_window(dialog)
            if not dialog.result:
                return
            authenticated = self.store.get_user(authenticated["id"])
        self.result = authenticated
        core.audit(
            "auth.login",
            detail=team.ROLE_LABELS.get(self.result["role"], self.result["role"]),
        )
        self.destroy()


class AddTeamUserDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, store: team.TeamStore):
        super().__init__(parent)
        self.store = store
        self.result: dict | None = None
        self.title("Thêm người dùng nội bộ")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.display_var = tk.StringVar()
        self.username_var = tk.StringVar()
        self.password_var = tk.StringVar()
        self.confirm_var = tk.StringVar()
        self.role_labels = {
            label: role
            for role, label in team.ROLE_LABELS.items()
            if role in {"manager", "operator", "viewer"}
        }
        self.role_var = tk.StringVar(value=team.ROLE_LABELS["operator"])

        shell = ttk.Frame(self, padding=22)
        shell.pack(fill="both", expand=True)
        shell.columnconfigure(1, weight=1)
        fields = [
            ("Tên hiển thị *", self.display_var, False),
            ("Tên đăng nhập *", self.username_var, False),
            ("Mật khẩu tạm thời *", self.password_var, True),
            ("Nhập lại mật khẩu *", self.confirm_var, True),
        ]
        for row, (label, variable, secret) in enumerate(fields):
            ttk.Label(shell, text=label).grid(row=row, column=0, sticky="w", padx=(0, 14), pady=7)
            ttk.Entry(shell, textvariable=variable, show="•" if secret else "", width=38).grid(
                row=row, column=1, sticky="ew", pady=7
            )
        ttk.Label(shell, text="Vai trò").grid(row=4, column=0, sticky="w", padx=(0, 14), pady=7)
        ttk.Combobox(
            shell,
            textvariable=self.role_var,
            values=list(self.role_labels),
            state="readonly",
        ).grid(row=4, column=1, sticky="ew", pady=7)
        ttk.Label(
            shell,
            text="Quản trị viên đầu tiên sẽ thiết lập 2FA cho người dùng sau khi tạo.",
            style="Muted.TLabel",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 16))
        buttons = ttk.Frame(shell)
        buttons.grid(row=6, column=0, columnspan=2, sticky="e")
        ttk.Button(buttons, text="Hủy", command=self.destroy).pack(side="right")
        ttk.Button(buttons, text="Tạo người dùng", style="Accent.TButton", command=self._create).pack(
            side="right", padx=(0, 8)
        )
        _theme_dialog(self)

    def _create(self) -> None:
        if self.password_var.get() != self.confirm_var.get():
            messagebox.showerror("Mật khẩu không khớp", "Hai mật khẩu không giống nhau.", parent=self)
            return
        try:
            self.result = self.store.create_user(
                username=self.username_var.get(),
                display_name=self.display_var.get(),
                password=self.password_var.get(),
                role=self.role_labels[self.role_var.get()],
                must_change_password=True,
            )
        except ValueError as exc:
            messagebox.showerror("Không thể tạo người dùng", str(exc), parent=self)
            return
        core.audit(
            "team.user_create",
            detail=f"{self.result['username']} · {self.result['role']}",
        )
        self.destroy()


class TOTPEnrollDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, store: team.TeamStore, user: dict):
        super().__init__(parent)
        self.store = store
        self.user = user
        self.secret = team.generate_totp_secret()
        self.result = False
        self.title(f"Thiết lập 2FA — {user['display_name']}")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.code_var = tk.StringVar()
        shell = ttk.Frame(self, padding=22)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Thiết lập Authenticator", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Trên điện thoại của người dùng, chọn “Nhập khóa thiết lập”\nvà nhập khóa sau:",
            justify="left",
        ).pack(anchor="w", pady=(6, 10))
        frame = ttk.Frame(shell, style="Card.TFrame", padding=10)
        frame.pack(fill="x")
        ttk.Label(frame, text=self.secret, style="Card.TLabel", font=("Consolas", 11, "bold")).pack(
            side="left"
        )
        ttk.Button(frame, text="Sao chép", command=self._copy).pack(side="right")
        ttk.Label(shell, text="Mã 6 số xác nhận").pack(anchor="w", pady=(16, 4))
        ttk.Entry(shell, textvariable=self.code_var).pack(fill="x")
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(18, 0))
        ttk.Button(buttons, text="Hủy", command=self.destroy).pack(side="right")
        ttk.Button(buttons, text="Bật 2FA", style="Accent.TButton", command=self._enable).pack(
            side="right", padx=(0, 8)
        )
        _theme_dialog(self)

    def _copy(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.secret)

    def _enable(self) -> None:
        if not team.verify_totp(self.secret, self.code_var.get().strip()):
            messagebox.showerror("Mã chưa đúng", "Hãy nhập mã 6 số hiện tại.", parent=self)
            return
        recovery_codes = team.generate_recovery_codes()
        self.store.enable_totp(self.user["id"], self.secret, recovery_codes)
        core.audit("team.2fa_enable", detail=self.user["username"])
        recovery_dialog = RecoveryCodesDialog(
            self,
            recovery_codes,
            self.user["username"],
        )
        self.wait_window(recovery_dialog)
        self.result = True
        self.destroy()


class AssignmentDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        store: team.TeamStore,
        user: dict,
        profiles: list[dict],
    ):
        super().__init__(parent)
        self.store = store
        self.user = user
        self.profiles = profiles
        self.title(f"Phân hồ sơ — {user['display_name']}")
        self.geometry("520x500")
        self.transient(parent)
        self.grab_set()
        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Phân hồ sơ được phép truy cập", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Operator có thể mở/đóng; Viewer chỉ xem danh sách.",
        ).pack(anchor="w", pady=(3, 12))
        self.listbox = tk.Listbox(shell, selectmode="multiple", font=("Segoe UI", 10))
        self.listbox.pack(fill="both", expand=True)
        assigned = store.assignments_for(user["id"])
        for index, profile in enumerate(profiles):
            self.listbox.insert("end", f"{profile.get('name')} — {profile.get('platform')}")
            if profile["id"] in assigned:
                self.listbox.selection_set(index)
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="Hủy", command=self.destroy).pack(side="right")
        ttk.Button(buttons, text="Lưu phân công", style="Accent.TButton", command=self._save).pack(
            side="right", padx=(0, 8)
        )
        _theme_dialog(self)

    def _save(self) -> None:
        profile_ids = [self.profiles[index]["id"] for index in self.listbox.curselection()]
        self.store.set_assignments(self.user["id"], profile_ids)
        core.audit(
            "team.assignments",
            detail=f"{self.user['username']}: {len(profile_ids)} hồ sơ",
        )
        self.destroy()


class UserManagerDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        store: team.TeamStore,
        current_user: dict,
        profiles: list[dict],
    ):
        super().__init__(parent)
        self.store = store
        self.current_user = current_user
        self.profiles = profiles
        self.title("Quản lý người dùng nội bộ")
        self.geometry("900x530")
        self.transient(parent)
        self.grab_set()
        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Người dùng nội bộ", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Tài khoản chỉ dùng trên máy chủ Windows này; không có dữ liệu cloud.",
        ).pack(anchor="w", pady=(3, 12))
        columns = ("name", "username", "role", "2fa", "active", "last")
        self.tree = ttk.Treeview(shell, columns=columns, show="headings", height=11)
        for column, label, width in (
            ("name", "Tên", 180),
            ("username", "Đăng nhập", 140),
            ("role", "Vai trò", 150),
            ("2fa", "2FA / Khôi phục", 120),
            ("active", "Trạng thái", 90),
            ("last", "Đăng nhập cuối", 160),
        ):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width)
        self.tree.pack(fill="both", expand=True)
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="＋ Thêm", style="Accent.TButton", command=self._add).pack(side="left")
        ttk.Button(buttons, text="Phân hồ sơ", command=self._assign).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Thiết lập 2FA", command=self._totp).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Đổi vai trò", command=self._change_role).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Đặt lại mật khẩu", command=self._reset_password).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(buttons, text="Bật/Tạm khóa", command=self._toggle_active).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(buttons, text="Đóng", command=self.destroy).pack(side="right")
        _theme_dialog(self)
        self._refresh()

    def _selected(self) -> dict | None:
        selection = self.tree.selection()
        return self.store.get_user(selection[0]) if selection else None

    def _refresh(self, keep: str | None = None) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        for user in self.store.list_users():
            self.tree.insert(
                "",
                "end",
                iid=user["id"],
                values=(
                    user["display_name"],
                    user["username"],
                    team.ROLE_LABELS.get(user["role"], user["role"]),
                    (
                        f"Bật · {self.store.recovery_code_count(user['id'])} mã"
                        if user["totp_enabled"]
                        else "Tắt"
                    ),
                    "Hoạt động" if user["active"] else "Tạm khóa",
                    user.get("last_login", "").replace("T", " ") or "Chưa đăng nhập",
                ),
            )
        if keep and self.tree.exists(keep):
            self.tree.selection_set(keep)

    def _add(self) -> None:
        dialog = AddTeamUserDialog(self, self.store)
        self.wait_window(dialog)
        if dialog.result:
            self._refresh(dialog.result["id"])

    def _assign(self) -> None:
        user = self._selected()
        if not user:
            return
        if user["role"] in {"admin", "manager"}:
            messagebox.showinfo(
                "Không cần phân hồ sơ",
                "Quản trị viên và Quản lý được xem toàn bộ hồ sơ.",
                parent=self,
            )
            return
        dialog = AssignmentDialog(self, self.store, user, self.profiles)
        self.wait_window(dialog)

    def _totp(self) -> None:
        user = self._selected()
        if not user:
            return
        if user["totp_enabled"]:
            if user["role"] == "admin":
                messagebox.showinfo("2FA bắt buộc", "Không thể tắt 2FA của quản trị viên.", parent=self)
                return
            if messagebox.askyesno("Tắt 2FA", f"Tắt 2FA của “{user['display_name']}”?", parent=self):
                self.store.disable_totp(user["id"])
                core.audit("team.2fa_disable", detail=user["username"])
                self._refresh(user["id"])
            return
        dialog = TOTPEnrollDialog(self, self.store, user)
        self.wait_window(dialog)
        if dialog.result:
            self._refresh(user["id"])

    def _reset_password(self) -> None:
        user = self._selected()
        if not user:
            return
        if user["id"] == self.current_user["id"]:
            messagebox.showinfo(
                "Tài khoản đang dùng",
                "Hãy dùng mục “Tài khoản” trên dashboard để tự đổi mật khẩu.",
                parent=self,
            )
            return
        password = simpledialog.askstring(
            "Mật khẩu tạm thời",
            f"Đặt mật khẩu mới cho “{user['display_name']}”:",
            show="•",
            parent=self,
        )
        if password is None:
            return
        confirm = simpledialog.askstring(
            "Xác nhận mật khẩu",
            "Nhập lại mật khẩu mới:",
            show="•",
            parent=self,
        )
        if password != confirm:
            messagebox.showerror("Không khớp", "Hai mật khẩu không giống nhau.", parent=self)
            return
        try:
            self.store.reset_password(user["id"], password)
        except ValueError as exc:
            messagebox.showerror("Mật khẩu không hợp lệ", str(exc), parent=self)
            return
        core.audit("team.password_reset", detail=user["username"])
        messagebox.showinfo("Đã đặt lại", "Mật khẩu đã được thay đổi.", parent=self)

    def _change_role(self) -> None:
        user = self._selected()
        if not user:
            return
        if (
            user["role"] == "admin"
            and user["active"]
            and self.store.admin_count() <= 1
        ):
            messagebox.showerror(
                "Cần quản trị viên",
                "Không thể đổi vai trò của quản trị viên hoạt động cuối cùng.",
                parent=self,
            )
            return
        role = simpledialog.askstring(
            "Đổi vai trò",
            "Nhập một vai trò: admin, manager, operator hoặc viewer",
            initialvalue=user["role"],
            parent=self,
        )
        if role is None:
            return
        role = role.strip().lower()
        try:
            self.store.update_role(user["id"], role)
        except ValueError as exc:
            messagebox.showerror("Không thể đổi vai trò", str(exc), parent=self)
            return
        core.audit("team.role_change", detail=f"{user['username']}: {role}")
        self._refresh(user["id"])

    def _toggle_active(self) -> None:
        user = self._selected()
        if not user:
            return
        if user["id"] == self.current_user["id"]:
            messagebox.showerror("Không thể thực hiện", "Không thể tạm khóa chính tài khoản đang dùng.", parent=self)
            return
        if user["role"] == "admin" and user["active"] and self.store.admin_count() <= 1:
            messagebox.showerror("Cần quản trị viên", "Không thể khóa quản trị viên hoạt động cuối cùng.", parent=self)
            return
        self.store.set_active(user["id"], not bool(user["active"]))
        core.audit(
            "team.user_active",
            detail=f"{user['username']}: {'bật' if not user['active'] else 'tạm khóa'}",
        )
        self._refresh(user["id"])


class AccountDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        store: team.TeamStore,
        current_user: dict,
    ):
        super().__init__(parent)
        self.store = store
        self.current_user = current_user
        self.title("Tài khoản của tôi")
        self.geometry("520x350")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        shell = ttk.Frame(self, padding=24)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Tài khoản của tôi", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=f"{current_user['display_name']} · @{current_user['username']}",
        ).pack(anchor="w", pady=(5, 2))
        ttk.Label(
            shell,
            text=team.ROLE_LABELS.get(current_user["role"], current_user["role"]),
            foreground=_status_fg("info", self),
        ).pack(anchor="w")
        ttk.Separator(shell).pack(fill="x", pady=18)
        self.security_var = tk.StringVar()
        ttk.Label(shell, textvariable=self.security_var, justify="left").pack(anchor="w")
        ttk.Button(shell, text="Đổi mật khẩu", command=self._change_password).pack(
            fill="x", pady=(18, 8)
        )
        self.recovery_button = ttk.Button(
            shell,
            text="Tạo bộ mã khôi phục mới",
            command=self._replace_recovery_codes,
        )
        self.recovery_button.pack(fill="x")
        ttk.Button(shell, text="Đóng", command=self.destroy).pack(anchor="e", pady=(18, 0))
        _theme_dialog(self)
        self._refresh()

    def _refresh(self) -> None:
        user = self.store.get_user(self.current_user["id"]) or self.current_user
        count = self.store.recovery_code_count(user["id"])
        if user.get("totp_enabled"):
            self.security_var.set(f"2FA: Đang bật\nMã khôi phục còn lại: {count}")
            self.recovery_button.configure(state="normal")
        else:
            self.security_var.set("2FA: Chưa bật\nQuản trị viên có thể thiết lập trong mục Người dùng.")
            self.recovery_button.configure(state="disabled")

    def _change_password(self) -> None:
        user = self.store.get_user(self.current_user["id"]) or self.current_user
        dialog = ChangePasswordDialog(self, self.store, user)
        self.wait_window(dialog)
        if dialog.result:
            messagebox.showinfo("Đã đổi mật khẩu", "Mật khẩu mới đã có hiệu lực.", parent=self)

    def _replace_recovery_codes(self) -> None:
        password = simpledialog.askstring(
            "Xác nhận mật khẩu",
            "Nhập mật khẩu hiện tại trước khi tạo mã khôi phục mới:",
            show="•",
            parent=self,
        )
        if password is None:
            return
        user = self.store.get_user(self.current_user["id"])
        if not user or not team.verify_password(password, user["password_hash"]):
            messagebox.showerror("Không đúng", "Mật khẩu hiện tại không đúng.", parent=self)
            return
        if not messagebox.askyesno(
            "Thay mã khôi phục",
            "Toàn bộ mã khôi phục cũ sẽ hết hiệu lực. Tiếp tục?",
            parent=self,
        ):
            return
        codes = team.generate_recovery_codes()
        self.store.replace_recovery_codes(user["id"], codes)
        core.audit("team.recovery_codes_replace", detail=user["username"])
        recovery_dialog = RecoveryCodesDialog(self, codes, user["username"])
        self.wait_window(recovery_dialog)
        self._refresh()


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


class PreflightDialog(tk.Toplevel):
    def __init__(
        self,
        parent: tk.Misc,
        profiles: list[dict],
        proxies: list[dict],
        system_info: dict,
    ):
        super().__init__(parent)
        self.title("Preflight Center — Kiểm tra trước khi mở")
        self.geometry("920x620")
        self.minsize(800, 560)
        self.transient(parent)
        self.grab_set()
        self.reports = core.preflight_profiles(
            profiles,
            proxies,
            system_info=system_info,
        )

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Preflight Center", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=(
                "Kiểm tra cục bộ fingerprint, Chromium, proxy, IP và cấu hình vùng. "
                "Không đăng nhập website và không đọc cookie."
            ),
            wraplength=860,
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(3, 12))

        totals = ttk.Frame(shell)
        totals.pack(fill="x", pady=(0, 10))
        cards = [
            ("Sẵn sàng", self.reports["ready"], _status_fg("ready", self)),
            ("Cần chú ý", self.reports["attention"], _status_fg("warning", self)),
            ("Không nên mở", self.reports["blocked"], _status_fg("danger", self)),
        ]
        for index, (label, value, color) in enumerate(cards):
            card = ttk.Frame(totals, style="Card.TFrame", padding=(14, 9))
            card.pack(side="left", fill="x", expand=True, padx=(0 if index == 0 else 6, 0))
            ttk.Label(
                card,
                text=str(value),
                style="KpiValue.TLabel",
                foreground=color,
            ).pack(anchor="w")
            ttk.Label(card, text=label, style="KpiLabel.TLabel").pack(anchor="w")

        columns = ("name", "score", "status", "summary")
        self.tree = ttk.Treeview(
            shell,
            columns=columns,
            show="headings",
            selectmode="browse",
            height=5,
        )
        for column, label, width in (
            ("name", "Hồ sơ", 210),
            ("score", "Điểm", 65),
            ("status", "Kết luận", 120),
            ("summary", "Tóm tắt", 480),
        ):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, anchor="w")
        self.tree.tag_configure("ready", foreground=_status_fg("ready", self))
        self.tree.tag_configure("attention", foreground=_status_fg("warning", self))
        self.tree.tag_configure("blocked", foreground=_status_fg("danger", self))
        self.tree.pack(fill="both", expand=True)
        for report in self.reports["reports"]:
            tag = {
                "Sẵn sàng": "ready",
                "Cần chú ý": "attention",
                "Không nên mở": "blocked",
            }[report["status"]]
            self.tree.insert(
                "",
                "end",
                iid=report["profile_id"],
                values=(
                    report["profile_name"],
                    f"{report['score']}/100",
                    report["status"],
                    report["summary"],
                ),
                tags=(tag,),
            )
        self.tree.bind("<<TreeviewSelect>>", lambda _event: self._show_detail())

        ttk.Label(shell, text="Chi tiết", style="Section.TLabel").pack(anchor="w", pady=(12, 4))
        self.detail = tk.Text(
            shell,
            height=4,
            wrap="word",
            font=("Segoe UI", 10),
            relief="solid",
            borderwidth=1,
            padx=10,
            pady=8,
        )
        self.detail.pack(fill="x")
        self.detail.configure(state="disabled")
        if self.reports["reports"]:
            first_id = self.reports["reports"][0]["profile_id"]
            self.tree.selection_set(first_id)
            self.tree.focus(first_id)
            self._show_detail()

        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Label(
            buttons,
            text="Điểm số là kiểm tra kỹ thuật cục bộ, không bảo đảm tài khoản không bị nền tảng đánh dấu.",
            style="Muted.TLabel",
        ).pack(side="left")
        ttk.Button(buttons, text="Đóng", command=self.destroy).pack(side="right")
        _theme_dialog(self)
        self.tree.tag_configure("blocked", foreground=_status_fg("danger", self))

    def _show_detail(self) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        report = next(
            (item for item in self.reports["reports"] if item["profile_id"] == selection[0]),
            None,
        )
        if not report:
            return
        labels = {"critical": "NGHIÊM TRỌNG", "warning": "CẢNH BÁO", "info": "THÔNG TIN"}
        lines = [
            f"{report['profile_name']} — {report['status']} — {report['score']}/100",
            "",
        ]
        if report["issues"]:
            lines.extend(
                f"• {labels.get(issue['level'], issue['level'])}: {issue['message']}"
                for issue in report["issues"]
            )
        else:
            lines.append("✓ Không phát hiện vấn đề trong các kiểm tra hiện có.")
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", "\n".join(lines))
        self.detail.configure(state="disabled")


class SessionRecoveryDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, profiles: list[dict], interrupted_at: str = ""):
        super().__init__(parent)
        self.profiles = profiles
        self.result: list[str] | None = None
        self.title("Khôi phục phiên sau sự cố")
        self.geometry("700x520")
        self.minsize(620, 470)
        self.transient(parent)
        self.grab_set()

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Phát hiện phiên bị gián đoạn", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=(
                "Ứng dụng có thể đã bị tắt đột ngột hoặc máy mất điện. "
                "Chọn những hồ sơ cần mở lại; cookie và dữ liệu phiên vẫn nằm trong thư mục riêng."
            ),
            wraplength=650,
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 8))
        if interrupted_at:
            ttk.Label(
                shell,
                text=f"Nhật ký cuối: {friendly_time(interrupted_at)}",
                foreground=_status_fg("warning", self),
            ).pack(anchor="w", pady=(0, 8))

        self.count_var = tk.StringVar()
        ttk.Label(shell, textvariable=self.count_var, foreground=_status_fg("info", self)).pack(anchor="w")
        self.listbox = tk.Listbox(
            shell,
            selectmode="multiple",
            exportselection=False,
            height=11,
            font=("Segoe UI", 10),
        )
        self.listbox.pack(fill="both", expand=True, pady=(5, 8))
        for profile in profiles:
            self.listbox.insert(
                "end",
                f"{profile.get('name', 'Chưa đặt tên')} — "
                f"{profile.get('group', 'Cá nhân')} — {profile.get('platform', 'Khác')}",
            )
        self.listbox.bind("<<ListboxSelect>>", lambda _event: self._update_count())
        if profiles:
            self.listbox.selection_set(0, "end")
        self._update_count()

        select_buttons = ttk.Frame(shell)
        select_buttons.pack(fill="x")
        ttk.Button(select_buttons, text="Chọn tất cả", command=self._select_all).pack(side="left")
        ttk.Button(select_buttons, text="Bỏ chọn", command=self._clear_all).pack(
            side="left", padx=(8, 0)
        )
        ttk.Label(
            shell,
            text=(
                "Ứng dụng sẽ chạy Preflight trước từng hồ sơ. Hồ sơ lỗi nghiêm trọng sẽ không được mở."
            ),
            wraplength=650,
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(12, 0))

        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(14, 0))
        ttk.Button(buttons, text="Bỏ qua", command=self.destroy).pack(side="right")
        ttk.Button(
            buttons,
            text="Mở lại hồ sơ đã chọn",
            style="Accent.TButton",
            command=self._recover,
        ).pack(side="right", padx=(0, 8))
        _theme_dialog(self)

    def _select_all(self) -> None:
        self.listbox.selection_set(0, "end")
        self._update_count()

    def _clear_all(self) -> None:
        self.listbox.selection_clear(0, "end")
        self._update_count()

    def _update_count(self) -> None:
        self.count_var.set(f"Đã chọn: {len(self.listbox.curselection())} hồ sơ")

    def _recover(self) -> None:
        indexes = list(self.listbox.curselection())
        if not indexes:
            messagebox.showwarning(
                "Chưa chọn hồ sơ",
                "Hãy chọn ít nhất một hồ sơ cần mở lại.",
                parent=self,
            )
            return
        self.result = [self.profiles[index]["id"] for index in indexes]
        self.destroy()


class BrowserUpdateDialog(tk.Toplevel):
    STATUS_LABELS = {
        "verified": "Đã xác minh",
        "rolled_back": "Tự rollback",
        "manual_rollback": "Đã rollback",
        "up_to_date": "Đã mới nhất",
        "preparing": "Đang chuẩn bị",
    }

    def __init__(self, parent: tk.Misc, info: dict, records: list[dict]):
        super().__init__(parent)
        self.records = records
        self.result: dict | None = None
        self.title("Safe Update & Rollback")
        self.geometry("880x590")
        self.minsize(780, 540)
        self.transient(parent)
        self.grab_set()

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Safe Update & Rollback", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=(
                "Cập nhật engine trong vùng cache riêng, chạy kiểm tra Chromium mới rồi mới giữ lại. "
                "Nếu kiểm tra thất bại, app tự khôi phục lựa chọn engine trước."
            ),
            wraplength=830,
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 12))

        current = ttk.Frame(shell, style="Card.TFrame", padding=14)
        current.pack(fill="x")
        binary_path = str(info.get("binary_path", ""))
        ttk.Label(
            current,
            text=f"Engine hiện tại: {info.get('label') or ('Chromium ' + str(info.get('version', 'unknown')))}",
            style="Card.TLabel",
            font=("Segoe UI Semibold", 11),
        ).pack(anchor="w")
        eng_kind = str(info.get("kind") or "")
        cap_note = (
            "Đầy đủ 19 cờ C++ Anti-Detect (GPU/Quota/Taskbar/Fonts/WebRTC/Canvas)"
            if eng_kind == "chromium_legacy"
            else "DuzkEngine v2 Hybrid: C++ Audio/Rects/Brand/Cores/TZ + Runtime Bridge (GPU/Screen/Taskbar/Quota/Canvas không crash)"
        )
        ttk.Label(
            current,
            text=(
                f"Trạng thái: {'Đã cài' if info.get('installed') else 'Thiếu binary'} · "
                f"Chế độ: Độc lập (Không cần Key) · Nền tảng: {info.get('platform', 'unknown')}\n"
                f"Anti-Detect: {cap_note}"
            ),
            style="Card.TLabel",
        ).pack(anchor="w", pady=(4, 0))
        ttk.Label(
            current,
            text=f"Đường dẫn: {binary_path}",
            style="Card.TLabel",
            foreground=_status_fg("muted", self),
            wraplength=810,
        ).pack(anchor="w", pady=(4, 0))

        ttk.Label(shell, text="Lịch sử cập nhật", style="Section.TLabel").pack(
            anchor="w", pady=(14, 6)
        )
        columns = ("time", "before", "after", "status")
        self.tree = ttk.Treeview(
            shell,
            columns=columns,
            show="headings",
            selectmode="browse",
            height=5,
        )
        for column, label, width in (
            ("time", "Thời gian", 155),
            ("before", "Từ phiên bản", 190),
            ("after", "Sang phiên bản", 190),
            ("status", "Kết quả", 150),
        ):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, anchor="w")
        self.tree.pack(fill="both", expand=True)
        for index, record in enumerate(records):
            before = record.get("before", {}).get("version", "—")
            after = record.get("after", {}).get("version", "—")
            created = str(record.get("created_at", "")).replace("T", " ")[:19] or "—"
            self.tree.insert(
                "",
                "end",
                iid=str(index),
                values=(
                    created,
                    before,
                    after,
                    self.STATUS_LABELS.get(record.get("status"), record.get("status", "—")),
                ),
            )
        if records:
            self.tree.selection_set("0")
            self.tree.focus("0")

        ttk.Label(
            shell,
            text=(
                "Rollback chỉ đổi engine đang được chọn; cookie, fingerprint seed và dữ liệu hồ sơ "
                "không bị thay đổi. Engine cũ phải vẫn còn nguyên trong cache."
            ),
            wraplength=830,
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(10, 0))

        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(14, 0))
        ttk.Button(buttons, text="Đóng", command=self.destroy).pack(side="right")
        ttk.Button(
            buttons,
            text="Cập nhật từ GitHub (Keyless)",
            style="Accent.TButton",
            command=lambda: self._choose({"action": "update"}),
        ).pack(side="right", padx=(0, 8))
        ttk.Button(
            buttons,
            text="Đổi Engine cài sẵn",
            command=self._switch_installed_engine,
        ).pack(side="right", padx=(0, 8))
        self.rollback_button = ttk.Button(
            buttons,
            text="Rollback bản đã chọn",
            command=self._rollback,
        )
        self.rollback_button.pack(side="right", padx=(0, 8))
        if not records:
            self.rollback_button.configure(state="disabled")
        _theme_dialog(self)

    def _switch_installed_engine(self) -> None:
        import duzk_engine

        engines = duzk_engine.list_installed_engines([core.CACHE_ROOT, *duzk_engine.default_cache_roots(core.APP_ROOT)])
        if not engines:
            messagebox.showwarning("Chưa có engine", "Không tìm thấy lõi trình duyệt nào trong thư mục cache.", parent=self)
            return
        if len(engines) == 1:
            eng = engines[0]
            duzk_engine.save_engine_config({"preferred_kind": eng.kind, "preferred_version": eng.version}, core.DATA_ROOT)
            messagebox.showinfo(
                "Engine Độc Lập",
                f"Đang sử dụng engine duy nhất: {eng.label}\nĐường dẫn: {eng.binary_path}",
                parent=self,
            )
            return
        cfg = duzk_engine.load_engine_config(core.DATA_ROOT)
        cur_pair = (cfg.get("preferred_kind"), cfg.get("preferred_version"))
        idx = next((i for i, e in enumerate(engines) if (e.kind, e.version) == cur_pair), 0)
        nxt = engines[(idx + 1) % len(engines)]
        duzk_engine.save_engine_config({"preferred_kind": nxt.kind, "preferred_version": nxt.version}, core.DATA_ROOT)
        messagebox.showinfo(
            "Đã chuyển Engine",
            f"Đã đặt engine mặc định mới: {nxt.label}\nMở lại hồ sơ để áp dụng.",
            parent=self,
        )
        self._choose({"action": "switched"})

    def _choose(self, result: dict) -> None:
        self.result = result
        self.destroy()

    def _rollback(self) -> None:
        selection = self.tree.selection()
        if not selection:
            messagebox.showwarning(
                "Chưa chọn lịch sử",
                "Hãy chọn một lần cập nhật có engine trước đó.",
                parent=self,
            )
            return
        record = self.records[int(selection[0])]
        self._choose({"action": "rollback", "record": record})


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


class ProxyDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, item: dict | None = None):
        super().__init__(parent)
        self.item = item or {}
        self.result: dict | None = None
        self.title("Thêm proxy" if item is None else "Sửa proxy")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.name_var = tk.StringVar(value=self.item.get("name", ""))
        self.server_var = tk.StringVar(value=self.item.get("proxy_server", ""))
        self.user_var = tk.StringVar(value=self.item.get("proxy_username", ""))
        try:
            password = core.unprotect_secret(self.item.get("proxy_password", ""))
        except Exception:
            password = ""
        self.pass_var = tk.StringVar(value=password)

        shell = ttk.Frame(self, padding=20)
        shell.pack(fill="both", expand=True)
        shell.columnconfigure(1, weight=1)
        fields = [
            ("Tên proxy *", self.name_var, False),
            ("Máy chủ *", self.server_var, False),
            ("Tài khoản", self.user_var, False),
            ("Mật khẩu", self.pass_var, True),
        ]
        for row, (label, variable, secret) in enumerate(fields):
            ttk.Label(shell, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=7)
            ttk.Entry(shell, textvariable=variable, show="•" if secret else "", width=42).grid(
                row=row, column=1, sticky="ew", pady=7
            )
        ttk.Label(shell, text="Ví dụ: 127.0.0.1:8080 hoặc socks5://host:port").grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(4, 14)
        )
        buttons = ttk.Frame(shell)
        buttons.grid(row=5, column=0, columnspan=2, sticky="e")
        ttk.Button(buttons, text="Hủy", command=self.destroy).pack(side="right")
        ttk.Button(buttons, text="Lưu", style="Accent.TButton", command=self._save).pack(
            side="right", padx=(0, 8)
        )
        _theme_dialog(self)

    def _save(self) -> None:
        if not self.name_var.get().strip():
            messagebox.showwarning("Thiếu tên", "Hãy đặt tên cho proxy.", parent=self)
            return
        try:
            server = core.normalize_proxy_server(self.server_var.get())
            if not server:
                raise ValueError("Hãy nhập máy chủ proxy.")
        except ValueError as exc:
            messagebox.showerror("Proxy không hợp lệ", str(exc), parent=self)
            return
        self.result = {
            "id": self.item.get("id", ""),
            "name": self.name_var.get().strip(),
            "proxy_server": server,
            "proxy_username": self.user_var.get().strip(),
            "proxy_password": core.protect_secret(self.pass_var.get()),
        }
        self.destroy()


class StickyProxyDialog(tk.Toplevel):
    """Builder dialog for residential backconnect sticky proxies (Decodo, Oxylabs, BrightData, Generic)."""

    def __init__(self, parent: tk.Misc):
        super().__init__(parent)
        self.result: dict | None = None
        self.title("Tạo Sticky Backconnect Proxy")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        from duzk_engine import session_tools

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Tạo Sticky Session Proxy", style="Section.TLabel").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))

        self.name_var = tk.StringVar()
        self.provider_var = tk.StringVar(value="decodo")
        self.protocol_var = tk.StringVar(value="http")
        self.host_var = tk.StringVar()
        self.port_var = tk.StringVar(value="10001")
        self.base_user_var = tk.StringVar()
        self.pass_var = tk.StringVar()
        self.country_var = tk.StringVar(value="vn")
        self.city_var = tk.StringVar()
        self.session_var = tk.StringVar()
        self.ttl_var = tk.StringVar(value="30")

        ttk.Label(shell, text="Nhà cung cấp").grid(row=1, column=0, sticky="w", padx=(0, 12), pady=5)
        ttk.Combobox(shell, textvariable=self.provider_var, values=list(session_tools.BACKCONNECT_PROVIDERS), state="readonly", width=38).grid(row=1, column=1, sticky="ew", pady=5)

        ttk.Label(shell, text="Giao thức").grid(row=2, column=0, sticky="w", padx=(0, 12), pady=5)
        ttk.Combobox(shell, textvariable=self.protocol_var, values=["http", "https", "socks5"], state="readonly", width=38).grid(row=2, column=1, sticky="ew", pady=5)

        rows = [
            ("Tên hiển thị (tuỳ chọn)", self.name_var, False),
            ("Gateway Host *", self.host_var, False),
            ("Port *", self.port_var, False),
            ("Base Username *", self.base_user_var, False),
            ("Password *", self.pass_var, True),
            ("Quốc gia (vd: vn, us)", self.country_var, False),
            ("Thành phố (vd: hanoi)", self.city_var, False),
            ("Session ID (trống = ngẫu nhiên)", self.session_var, False),
            ("Thời lượng Sticky (phút)", self.ttl_var, False),
        ]
        for idx, (lbl, var, secret) in enumerate(rows, start=3):
            ttk.Label(shell, text=lbl).grid(row=idx, column=0, sticky="w", padx=(0, 12), pady=5)
            ttk.Entry(shell, textvariable=var, show="•" if secret else "", width=40).grid(row=idx, column=1, sticky="ew", pady=5)

        btns = ttk.Frame(shell)
        btns.grid(row=12, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(btns, text="Hủy", command=self.destroy).pack(side="right")
        ttk.Button(btns, text="Tạo & Lưu", style="Accent.TButton", command=self._build_and_save).pack(side="right", padx=(0, 8))
        _theme_dialog(self)

    def _build_and_save(self) -> None:
        from duzk_engine import session_tools

        try:
            port_val = int((self.port_var.get() or "0").strip())
            ttl_raw = (self.ttl_var.get() or "").strip()
            ttl_val = int(ttl_raw) if ttl_raw else None
            built = session_tools.build_sticky_proxy(
                provider=self.provider_var.get().strip(),
                host=self.host_var.get().strip(),
                port=port_val,
                base_username=self.base_user_var.get().strip(),
                password=self.pass_var.get(),
                protocol=self.protocol_var.get().strip(),
                country=self.country_var.get().strip(),
                city=self.city_var.get().strip(),
                session_id=self.session_var.get().strip(),
                session_duration_minutes=ttl_val,
            )
            server = core.normalize_proxy_server(built["server"])
        except Exception as exc:
            messagebox.showerror("Cấu hình Sticky Proxy không hợp lệ", str(exc), parent=self)
            return

        display_name = self.name_var.get().strip() or f"{built['provider']}-{built['country'] or 'sticky'}-{built['session_id'][:8]}"
        self.result = {
            "name": display_name,
            "proxy_server": server,
            "proxy_username": built["username"],
            "proxy_password": core.protect_secret(built["password"]),
        }
        self.destroy()


class ProxyManagerDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, store: core.ProxyStore):
        super().__init__(parent)
        self.store = store
        self.title("Proxy Manager")
        self.geometry("820x580")
        self.minsize(760, 520)
        self.transient(parent)
        self.grab_set()
        self.events: queue.Queue = queue.Queue()
        self.batch_running = False
        self.batch_ip_changes = 0
        self.closing = False
        self._destroyed = False
        self._poll_after_id: str | None = None

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Proxy Manager", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Quản lý tập trung, kiểm tra IP và vị trí trước khi gán cho hồ sơ.",
        ).pack(anchor="w", pady=(3, 12))

        columns = ("name", "server", "ip", "geo", "latency", "status")
        self.tree = ttk.Treeview(shell, columns=columns, show="headings", height=7)
        headings = {
            "name": "Tên",
            "server": "Máy chủ",
            "ip": "IP ra",
            "geo": "Vị trí",
            "latency": "Độ trễ",
            "status": "Trạng thái",
        }
        widths = {"name": 140, "server": 170, "ip": 120, "geo": 125, "latency": 75, "status": 90}
        for column in columns:
            self.tree.heading(column, text=headings[column])
            self.tree.column(column, width=widths[column], anchor="w")
        self.tree.pack(fill="both", expand=True)

        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="＋ Thêm", style="Accent.TButton", command=self._add).pack(side="left")
        ttk.Button(buttons, text="＋ Sticky Proxy", command=self._add_sticky).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Sửa", command=self._edit).pack(side="left", padx=(8, 0))
        self.test_button = ttk.Button(buttons, text="Kiểm tra", command=self._test)
        self.test_button.pack(side="left", padx=(8, 0))
        self.test_all_button = ttk.Button(
            buttons,
            text="Kiểm tra tất cả",
            command=self._test_all,
        )
        self.test_all_button.pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Nhập CSV", command=self._import_csv).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Nhập & Gán (1-1)", command=self._bulk_assign_1to1).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Xóa", command=self._delete).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Đóng", command=self.destroy).pack(side="right", padx=(8, 0))
        self.status_var = tk.StringVar(value="Sẵn sàng")
        ttk.Label(shell, textvariable=self.status_var).pack(anchor="w", pady=(10, 0))
        self.progress = ttk.Progressbar(shell, mode="determinate", maximum=1, value=0)
        self.progress.pack(fill="x", pady=(6, 0))
        _theme_dialog(self)
        self._refresh()
        self._poll_after_id = self.after(200, self._poll)

    def _selected(self) -> dict | None:
        selection = self.tree.selection()
        return self.store.get(selection[0]) if selection else None

    def _refresh(self, keep: str | None = None) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        for proxy in self.store.proxies:
            health = proxy.get("health", {})
            geo = " / ".join(value for value in (health.get("city"), health.get("country_code")) if value)
            self.tree.insert(
                "",
                "end",
                iid=proxy["id"],
                values=(
                    proxy.get("name", ""),
                    core.mask_proxy(proxy.get("proxy_server", "")),
                    health.get("ip", "—"),
                    geo or "—",
                    f"{health.get('latency_ms')} ms" if health.get("latency_ms") else "—",
                    "Tốt" if health.get("ok") else ("Lỗi" if health.get("error") else "Chưa kiểm tra"),
                ),
            )
        if keep and self.tree.exists(keep):
            self.tree.selection_set(keep)

    def _add(self) -> None:
        dialog = ProxyDialog(self)
        self.wait_window(dialog)
        if dialog.result:
            item = self.store.upsert(dialog.result)
            core.audit("proxy.create", detail=item.get("name", ""))
            self._refresh(item["id"])

    def _add_sticky(self) -> None:
        dialog = StickyProxyDialog(self)
        self.wait_window(dialog)
        if dialog.result:
            item = self.store.upsert(dialog.result)
            core.audit("proxy.create_sticky", detail=item.get("name", ""))
            self._refresh(item["id"])

    def _bulk_assign_1to1(self) -> None:
        import dialogs_ops

        profile_store = getattr(self.master, "store", None)
        if profile_store is None:
            profile_store = core.ProfileStore()
        selected_ids: list[str] = []
        if hasattr(self.master, "tree"):
            with suppress(Exception):
                selected_ids = list(self.master.tree.selection())

        def _after(_res) -> None:
            self._refresh()
            if hasattr(self.master, "_refresh"):
                with suppress(Exception):
                    self.master._refresh()

        dialogs_ops.BulkProxyAssignDialog(
            self,
            profile_store,
            self.store,
            selected_profile_ids=selected_ids,
            on_done=_after,
        )

    def _edit(self) -> None:
        item = self._selected()
        if not item:
            return
        dialog = ProxyDialog(self, item)
        self.wait_window(dialog)
        if dialog.result:
            self.store.upsert(dialog.result)
            core.audit("proxy.edit", detail=item.get("name", ""))
            self._refresh(item["id"])

    def _delete(self) -> None:
        item = self._selected()
        if not item:
            return
        if messagebox.askyesno("Xóa proxy", f"Xóa “{item.get('name')}” khỏi danh sách?", parent=self):
            self.store.remove(item["id"])
            core.audit("proxy.delete", detail=item.get("name", ""))
            self._refresh()

    def _test(self) -> None:
        if self.batch_running:
            return
        item = self._selected()
        if not item:
            messagebox.showinfo("Chọn proxy", "Hãy chọn một proxy để kiểm tra.", parent=self)
            return
        self.status_var.set(f"Đang kiểm tra {item.get('name')}…")

        def work():
            try:
                result = core.test_proxy(item)
                self.events.put(("tested", item["id"], result))
            except Exception as exc:
                self.events.put(("failed", item["id"], str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _test_all(self) -> None:
        if self.batch_running:
            return
        if not self.store.proxies:
            messagebox.showinfo(
                "Chưa có proxy",
                "Hãy thêm hoặc nhập proxy trước khi kiểm tra.",
                parent=self,
            )
            return
        self.batch_running = True
        self.batch_ip_changes = 0
        total = len(self.store.proxies)
        self.progress.configure(maximum=total, value=0)
        self.status_var.set(f"Đang kiểm tra 0/{total} proxy · tối đa 4 kết nối cùng lúc")
        self.test_button.configure(state="disabled")
        self.test_all_button.configure(state="disabled")
        items = [dict(item) for item in self.store.proxies]

        def report(item_id: str, result: dict, summary: dict) -> None:
            self.events.put(("batch_result", item_id, (result, summary)))

        def work():
            summary = core.test_proxies_batch(
                items,
                max_workers=4,
                on_result=report,
            )
            self.events.put(("batch_done", "", summary))

        threading.Thread(target=work, daemon=True).start()

    def _import_csv(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Chọn file CSV",
            filetypes=[("CSV", "*.csv"), ("Tất cả file", "*.*")],
        )
        if not path:
            return
        count, errors = self.store.import_csv(Path(path))
        core.audit(
            "proxy.import_csv",
            detail=f"{count} proxy, {len(errors)} lỗi",
            status="warning" if errors else "ok",
        )
        self._refresh()
        messagebox.showinfo(
            "Nhập proxy",
            f"Đã nhập {count} proxy." + (f"\nCó {len(errors)} dòng lỗi." if errors else ""),
            parent=self,
        )

    def _poll(self) -> None:
        self._poll_after_id = None
        if self.closing or getattr(self.master, "closing", False):
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        while True:
            if self.closing or getattr(self.master, "closing", False):
                return
            try:
                kind, item_id, detail = self.events.get_nowait()
            except queue.Empty:
                break
            item = self.store.get(item_id)
            if kind == "batch_done":
                self.batch_running = False
                self.test_button.configure(state="normal")
                self.test_all_button.configure(state="normal")
                total = int(detail.get("total", 0))
                ok = int(detail.get("ok", 0))
                failed = int(detail.get("failed", 0))
                self.status_var.set(
                    f"Hoàn tất: {ok}/{total} tốt · {failed} lỗi · "
                    f"{self.batch_ip_changes} IP thay đổi"
                )
                core.audit(
                    "proxy.test_all",
                    detail=(
                        f"{ok}/{total} tốt · {failed} lỗi · "
                        f"{self.batch_ip_changes} IP thay đổi"
                    ),
                    status="warning" if failed or self.batch_ip_changes else "ok",
                )
                messagebox.showinfo(
                    "Kiểm tra proxy hoàn tất",
                    f"Tốt: {ok}/{total}\n"
                    f"Lỗi: {failed}\n"
                    f"IP thay đổi: {self.batch_ip_changes}",
                    parent=self,
                )
            elif item:
                if kind == "tested":
                    detail = core.apply_proxy_health(item, detail)
                    self.status_var.set(
                        f"IP {detail.get('ip')} · {detail.get('country')} · {detail.get('latency_ms')} ms"
                    )
                    core.audit(
                        "proxy.test",
                        detail=f"{item.get('name')}: {detail.get('country_code')} {detail.get('latency_ms')} ms",
                    )
                elif kind == "batch_result":
                    result, summary = detail
                    if result.get("ok"):
                        result = core.apply_proxy_health(item, result)
                        if result.get("ip_changed"):
                            self.batch_ip_changes += 1
                    else:
                        item["health"] = result
                    completed = int(summary.get("ok", 0)) + int(summary.get("failed", 0))
                    total = int(summary.get("total", 0))
                    self.progress.configure(value=completed)
                    self.status_var.set(
                        f"Đang kiểm tra {completed}/{total} · "
                        f"{summary.get('ok', 0)} tốt · {summary.get('failed', 0)} lỗi"
                    )
                else:
                    item["health"] = {
                        "ok": False,
                        "checked_at": datetime.now().isoformat(timespec="seconds"),
                        "error": detail,
                    }
                    self.status_var.set("Proxy lỗi")
                    core.audit(
                        "proxy.test",
                        detail=f"{item.get('name')}: kết nối thất bại",
                        status="error",
                    )
                    messagebox.showerror("Proxy không hoạt động", detail, parent=self)
                self.store.save()
                self._refresh(item_id if kind != "batch_result" else None)
        if self.closing or getattr(self.master, "closing", False):
            return
        try:
            if self.winfo_exists():
                self._poll_after_id = self.after(200, self._poll)
        except tk.TclError:
            pass

    def destroy(self) -> None:
        if getattr(self, "_destroyed", False):
            return
        self.closing = True
        if getattr(self, "_poll_after_id", None) is not None:
            with contextlib.suppress(tk.TclError, RuntimeError):
                self.after_cancel(self._poll_after_id)
            self._poll_after_id = None
        self._destroyed = True
        super().destroy()


class ActivityDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc):
        super().__init__(parent)
        self.title("Nhật ký hoạt động")
        self.geometry("900x520")
        self.transient(parent)
        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Nhật ký hoạt động local", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Không ghi mật khẩu, cookie, nội dung trang hoặc thông tin đăng nhập website.",
        ).pack(anchor="w", pady=(3, 12))
        columns = ("time", "actor", "action", "profile", "detail", "status")
        tree = ttk.Treeview(shell, columns=columns, show="headings", height=12)
        labels = {
            "time": "Thời gian",
            "actor": "Người dùng",
            "action": "Hoạt động",
            "profile": "Hồ sơ",
            "detail": "Chi tiết",
            "status": "Kết quả",
        }
        widths = {
            "time": 135,
            "actor": 110,
            "action": 120,
            "profile": 145,
            "detail": 280,
            "status": 70,
        }
        for column in columns:
            tree.heading(column, text=labels[column])
            tree.column(column, width=widths[column], anchor="w")
        tree.pack(fill="both", expand=True)
        for index, event in enumerate(core.read_audit()):
            tree.insert(
                "",
                "end",
                iid=f"event-{index}",
                values=(
                    event.get("time", "").replace("T", " "),
                    event.get("actor", ""),
                    event.get("action", ""),
                    event.get("profile_name", ""),
                    event.get("detail", ""),
                    event.get("status", ""),
                ),
            )
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="Mở thư mục log", command=lambda: os.startfile(core.DATA_ROOT)).pack(
            side="left"
        )
        ttk.Button(buttons, text="Đóng", command=self.destroy).pack(side="right")
        _theme_dialog(self)


class TrashDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, store: core.ProfileStore, on_change):
        super().__init__(parent)
        self.store = store
        self.on_change = on_change
        self.title("Thùng rác hồ sơ")
        self.geometry("760x460")
        self.transient(parent)
        self.grab_set()
        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Thùng rác hồ sơ", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Khôi phục nguyên fingerprint seed, cookie và dữ liệu phiên đăng nhập.",
        ).pack(anchor="w", pady=(3, 12))
        columns = ("name", "platform", "deleted", "id")
        self.tree = ttk.Treeview(shell, columns=columns, show="headings", height=10)
        labels = {"name": "Hồ sơ", "platform": "Nền tảng", "deleted": "Đã xóa", "id": "Mã hồ sơ"}
        widths = {"name": 220, "platform": 120, "deleted": 150, "id": 230}
        for column in columns:
            self.tree.heading(column, text=labels[column])
            self.tree.column(column, width=widths[column], anchor="w")
        self.tree.pack(fill="both", expand=True)
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="Khôi phục", style="Accent.TButton", command=self._restore).pack(
            side="left"
        )
        ttk.Button(buttons, text="Xóa vĩnh viễn", style="Danger.TButton", command=self._purge).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(buttons, text="Đóng", command=self.destroy).pack(side="right")
        self.items: dict[str, dict] = {}
        _theme_dialog(self)
        self._refresh()

    def _refresh(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.items = {}
        for index, item in enumerate(core.list_trash()):
            key = f"trash-{index}"
            self.items[key] = item
            profile = item["profile"]
            self.tree.insert(
                "",
                "end",
                iid=key,
                values=(
                    profile.get("name", ""),
                    profile.get("platform", ""),
                    item.get("deleted_at", "").replace("T", " "),
                    profile.get("id", ""),
                ),
            )

    def _selected(self) -> dict | None:
        selection = self.tree.selection()
        return self.items.get(selection[0]) if selection else None

    def _restore(self) -> None:
        item = self._selected()
        if not item:
            return
        try:
            profile = core.restore_from_trash(item["folder"], self.store)
            core.audit(
                "trash.restore",
                profile_id=profile["id"],
                profile_name=profile.get("name", ""),
                detail="Khôi phục hồ sơ từ thùng rác",
            )
            self.on_change(profile["id"])
            self._refresh()
            messagebox.showinfo(
                "Đã khôi phục",
                f"Đã khôi phục “{profile.get('name')}” cùng dữ liệu hồ sơ.",
                parent=self,
            )
        except Exception as exc:
            messagebox.showerror("Không thể khôi phục", str(exc), parent=self)

    def _purge(self) -> None:
        item = self._selected()
        if not item:
            return
        profile = item["profile"]
        if not messagebox.askyesno(
            "Xóa vĩnh viễn",
            f"Xóa vĩnh viễn “{profile.get('name')}”?\n\n"
            "Cookie và dữ liệu hồ sơ sẽ không thể khôi phục.",
            parent=self,
        ):
            return
        try:
            core.purge_trash_item(item["folder"])
            core.audit(
                "trash.purge",
                profile_id=profile.get("id", ""),
                profile_name=profile.get("name", ""),
                detail="Xóa vĩnh viễn khỏi thùng rác",
            )
            self._refresh()
        except Exception as exc:
            messagebox.showerror("Không thể xóa", str(exc), parent=self)


class SnapshotDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc):
        super().__init__(parent)
        self.title("Snapshot cấu hình")
        self.geometry("650x430")
        self.transient(parent)
        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Snapshot cấu hình tự động", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Mỗi ngày app lưu profiles.json và proxies.json. Cookie cần dùng Sao lưu hồ sơ.",
        ).pack(anchor="w", pady=(3, 12))
        self.tree = ttk.Treeview(shell, columns=("name", "size", "date"), show="headings", height=10)
        self.tree.heading("name", text="File")
        self.tree.heading("size", text="Dung lượng")
        self.tree.heading("date", text="Ngày tạo")
        self.tree.column("name", width=330)
        self.tree.column("size", width=100)
        self.tree.column("date", width=160)
        self.tree.pack(fill="both", expand=True)
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="Tạo snapshot ngay", command=self._create).pack(side="left")
        ttk.Button(
            buttons,
            text="Mở thư mục",
            command=lambda: os.startfile(core.AUTO_BACKUP_ROOT),
        ).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Đóng", command=self.destroy).pack(side="right")
        _theme_dialog(self)
        self._refresh()

    def _refresh(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        for index, path in enumerate(core.list_config_snapshots()):
            stat = path.stat()
            self.tree.insert(
                "",
                "end",
                iid=f"snapshot-{index}",
                values=(
                    path.name,
                    f"{stat.st_size / 1024:.1f} KB",
                    datetime.fromtimestamp(stat.st_mtime).strftime("%d/%m/%Y %H:%M"),
                ),
            )

    def _create(self) -> None:
        try:
            path = core.create_config_snapshot(force=True)
            core.audit("snapshot.create", detail=path.name if path else "Không thay đổi")
            self._refresh()
        except Exception as exc:
            messagebox.showerror("Không thể tạo snapshot", str(exc), parent=self)


class BackupCenterDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, profiles: list[dict], records: list[dict]):
        super().__init__(parent)
        self.records = records
        self.result: dict | None = None
        self.title("Backup Center")
        self.geometry("950x720")
        self.minsize(840, 650)
        self.transient(parent)
        self.grab_set()

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Backup Center", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=(
                "Theo dõi mức độ bảo vệ của từng hồ sơ, tạo backup mã hóa hàng loạt "
                "và kiểm tra SHA-256 mà không đọc cookie."
            ),
            style="Muted.TLabel",
            wraplength=900,
        ).pack(anchor="w", pady=(3, 12))

        coverage = core.backup_coverage(profiles, records)
        protected = sum(item["status"] == "Đã sao lưu" for item in coverage)
        stale = sum(item["status"] == "Cũ" for item in coverage)
        missing = sum(item["status"] == "Chưa sao lưu" for item in coverage)
        cards = ttk.Frame(shell)
        cards.pack(fill="x", pady=(0, 10))
        p_colors = _theme_palette(self)
        for index, (label, value, color) in enumerate(
            (
                ("Được bảo vệ", protected, _status_fg("ready", self)),
                ("Backup quá 7 ngày", stale, _status_fg("warning", self)),
                ("Chưa backup", missing, _status_fg("danger", self)),
                ("Tổng file backup", len(records), p_colors["fg"]),
            )
        ):
            card = ttk.Frame(cards, style="Card.TFrame", padding=(12, 8))
            card.pack(side="left", fill="x", expand=True, padx=(0 if index == 0 else 6, 0))
            ttk.Label(card, text=str(value), style="KpiValue.TLabel", foreground=color).pack(anchor="w")
            ttk.Label(card, text=label, style="KpiLabel.TLabel").pack(anchor="w")

        ttk.Label(shell, text="Mức độ bảo vệ hồ sơ", style="Section.TLabel").pack(anchor="w")
        coverage_columns = ("profile", "status", "latest", "count")
        coverage_tree = ttk.Treeview(
            shell,
            columns=coverage_columns,
            show="headings",
            height=3,
        )
        for column, label, width in (
            ("profile", "Hồ sơ", 310),
            ("status", "Trạng thái", 150),
            ("latest", "Backup gần nhất", 260),
            ("count", "Số bản", 80),
        ):
            coverage_tree.heading(column, text=label)
            coverage_tree.column(column, width=width, anchor="w")
        coverage_tree.tag_configure("protected", foreground=_status_fg("ready", self))
        coverage_tree.tag_configure("stale", foreground=_status_fg("warning", self))
        coverage_tree.tag_configure("missing", foreground=_status_fg("danger", self))
        coverage_tree.pack(fill="x", pady=(5, 12))
        for index, item in enumerate(coverage):
            latest = item.get("latest")
            latest_text = (
                friendly_time(str(latest.get("created_at", "")))
                if latest
                else "Chưa có"
            )
            tag = {
                "Đã sao lưu": "protected",
                "Cũ": "stale",
                "Chưa sao lưu": "missing",
            }[item["status"]]
            coverage_tree.insert(
                "",
                "end",
                iid=f"coverage-{index}",
                values=(item["profile_name"], item["status"], latest_text, item["count"]),
                tags=(tag,),
            )

        ttk.Label(shell, text="File backup", style="Section.TLabel").pack(anchor="w")
        backup_columns = ("profile", "file", "date", "size", "status")
        self.backup_tree = ttk.Treeview(
            shell,
            columns=backup_columns,
            show="headings",
            selectmode="browse",
            height=4,
        )
        for column, label, width in (
            ("profile", "Hồ sơ", 190),
            ("file", "File", 310),
            ("date", "Ngày tạo", 150),
            ("size", "Dung lượng", 90),
            ("status", "SHA-256", 120),
        ):
            self.backup_tree.heading(column, text=label)
            self.backup_tree.column(column, width=width, anchor="w")
        self.backup_tree.pack(fill="both", expand=True, pady=(5, 0))
        for index, record in enumerate(records):
            status = {
                "indexed": "Đã ghi hash",
                "unindexed": "Backup cũ",
                "missing": "Thiếu file",
                "verified": "Hợp lệ",
                "mismatch": "Sai hash",
            }.get(record.get("status"), record.get("status", ""))
            self.backup_tree.insert(
                "",
                "end",
                iid=f"backup-{index}",
                values=(
                    record.get("profile_name") or "Không rõ",
                    record.get("file", ""),
                    friendly_time(str(record.get("created_at", ""))),
                    f"{int(record.get('size', 0)) / (1024**2):.1f} MB",
                    status,
                ),
            )
        self.backup_tree.bind("<<TreeviewSelect>>", lambda _event: self._update_restore())

        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="Sao lưu tất cả", command=self._backup_all).pack(side="left")
        ttk.Button(buttons, text="Kiểm tra SHA-256", command=self._verify).pack(side="left", padx=(8, 0))
        ttk.Button(
            buttons,
            text="Mở thư mục",
            command=lambda: os.startfile(core.BACKUP_ROOT),
        ).pack(side="left", padx=(8, 0))
        self.restore_selected_button = ttk.Button(
            buttons,
            text="Khôi phục đã chọn",
            command=self._restore,
            state="disabled",
        )
        self.restore_selected_button.pack(side="right", padx=(8, 0))
        ttk.Button(buttons, text="Đóng", command=self.destroy).pack(side="right")
        _theme_dialog(self)

    def _selected_record(self) -> dict | None:
        selection = self.backup_tree.selection()
        if not selection:
            return None
        return self.records[int(selection[0].split("-")[1])]

    def _update_restore(self) -> None:
        record = self._selected_record()
        enabled = bool(record and record.get("exists"))
        self.restore_selected_button.configure(state="normal" if enabled else "disabled")

    def _finish(self, action: str, **values) -> None:
        self.result = {"action": action, **values}
        self.destroy()

    def _backup_all(self) -> None:
        self._finish("backup_all")

    def _verify(self) -> None:
        self._finish("verify")

    def _restore(self) -> None:
        record = self._selected_record()
        if record:
            self._finish("restore", record=record)


class ReliabilityCenterDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, report: dict, export_callback):
        super().__init__(parent)
        self.title("Trung tâm sẵn sàng")
        self.geometry("760x590")
        self.minsize(680, 520)
        self.transient(parent)
        self.grab_set()
        self.export_callback = export_callback

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Trung tâm sẵn sàng", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=(
                "Tổng hợp Chromium, dữ liệu, snapshot, dung lượng, backup và khả năng phục hồi cấu hình. "
                "Không đăng nhập website và không đọc cookie."
            ),
            style="Muted.TLabel",
            wraplength=710,
        ).pack(anchor="w", pady=(3, 12))

        status_text = {
            "ready": "Sẵn sàng",
            "warning": "Cần chú ý",
            "critical": "Cần xử lý",
        }[report["status"]]
        status_color = _status_fg(report["status"], self)
        ttk.Label(
            shell,
            text=(
                f"{status_text} · {report['ready']}/{report['total']} kiểm tra đạt · "
                f"{report['warnings']} cảnh báo · {report['critical']} lỗi nghiêm trọng"
            ),
            foreground=status_color,
            font=("Segoe UI Semibold", 11),
        ).pack(anchor="w", pady=(0, 10))

        columns = ("check", "status", "detail")
        tree = ttk.Treeview(shell, columns=columns, show="headings", height=7)
        for column, label, width in (
            ("check", "Hạng mục", 180),
            ("status", "Trạng thái", 110),
            ("detail", "Chi tiết", 410),
        ):
            tree.heading(column, text=label)
            tree.column(column, width=width, anchor="w")
        tree.tag_configure("ready", foreground=_status_fg("ready", self))
        tree.tag_configure("warning", foreground=_status_fg("warning", self))
        tree.tag_configure("critical", foreground=_status_fg("danger", self))
        tree.pack(fill="both", expand=True)
        for index, check in enumerate(report["checks"]):
            label = {
                "ready": "Đạt",
                "warning": "Cần chú ý",
                "critical": "Lỗi",
            }[check["status"]]
            tree.insert(
                "",
                "end",
                iid=f"readiness-{index}",
                values=(check["label"], label, check["detail"]),
                tags=(check["status"],),
            )

        ttk.Label(
            shell,
            text=(
                f"{report['profiles']} hồ sơ · {report['proxies']} proxy · "
                f"{report['backup_files']} file backup"
            ),
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(10, 0))
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="Xuất gói chẩn đoán", command=self._export).pack(side="left")
        ttk.Button(buttons, text="Đóng", command=self.destroy).pack(side="right")
        _theme_dialog(self)

    def _export(self) -> None:
        try:
            path = self.export_callback()
            messagebox.showinfo(
                "Đã xuất gói chẩn đoán",
                f"Đã tạo file:\n{path}\n\nGói không chứa cookie, mật khẩu, proxy hoặc tên hồ sơ.",
                parent=self,
            )
        except Exception as exc:
            messagebox.showerror("Không thể xuất chẩn đoán", str(exc), parent=self)


class DataHealthDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, report: dict, diagnostics_callback):
        super().__init__(parent)
        self.report = report
        self.result: str | None = None
        self.title("Data Health & Repair Center")
        self.geometry("900x640")
        self.minsize(780, 570)
        self.transient(parent)
        self.grab_set()

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Sức khỏe dữ liệu", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=(
                "Kiểm tra metadata, thư mục hồ sơ, fingerprint seed, proxy tham chiếu, "
                "snapshot và dung lượng ổ đĩa. Không đọc cookie hay nội dung website."
            ),
            wraplength=850,
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(3, 12))

        cards = ttk.Frame(shell)
        cards.pack(fill="x", pady=(0, 10))
        p_colors = _theme_palette(self)
        values = (
            ("Hồ sơ", report["profiles"], p_colors["fg"]),
            ("Nghiêm trọng", report["critical"], _status_fg("danger", self)),
            ("Cảnh báo", report["warnings"], _status_fg("warning", self)),
            ("Có thể sửa an toàn", report["repairable"], _status_fg("ready", self)),
        )
        for index, (label, value, color) in enumerate(values):
            card = ttk.Frame(cards, style="Card.TFrame", padding=(12, 8))
            card.pack(side="left", fill="x", expand=True, padx=(0 if index == 0 else 6, 0))
            ttk.Label(card, text=str(value), style="KpiValue.TLabel", foreground=color).pack(anchor="w")
            ttk.Label(card, text=label, style="KpiLabel.TLabel").pack(anchor="w")

        columns = ("level", "profile", "message", "repair")
        self.tree = ttk.Treeview(shell, columns=columns, show="headings", height=7)
        for column, label, width in (
            ("level", "Mức", 100),
            ("profile", "Hồ sơ", 180),
            ("message", "Phát hiện", 460),
            ("repair", "Sửa tự động", 100),
        ):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, anchor="w")
        self.tree.tag_configure("critical", foreground=_status_fg("danger", self))
        self.tree.tag_configure("warning", foreground=_status_fg("warning", self))
        self.tree.pack(fill="both", expand=True)

        issues = report.get("issues", [])
        if issues:
            for index, issue in enumerate(issues):
                level = "Nghiêm trọng" if issue["severity"] == "critical" else "Cảnh báo"
                self.tree.insert(
                    "",
                    "end",
                    iid=f"issue-{index}",
                    values=(
                        level,
                        issue.get("profile_name") or "Toàn hệ thống",
                        issue["message"],
                        "Có" if issue.get("repairable") else "Không",
                    ),
                    tags=(issue["severity"],),
                )
        else:
            self.tree.insert(
                "",
                "end",
                values=("Tốt", "Toàn hệ thống", "Không phát hiện lỗi dữ liệu.", "—"),
                tags=("healthy",),
            )

        summary = (
            f"Ổ dữ liệu còn {report['disk_free_gb']} GB · "
            + (
                f"Snapshot mới nhất: {Path(report['latest_snapshot']).name}"
                if report.get("latest_snapshot")
                else "Chưa có snapshot"
            )
        )
        ttk.Label(shell, text=summary, style="Muted.TLabel").pack(anchor="w", pady=(10, 0))

        caps = core.binary_capabilities()
        tier_label = "Pro" if caps["is_pro"] else "Free"
        tier_color = _status_fg("ready" if caps["is_pro"] else "warning", self)
        ttk.Label(
            shell,
            text=f"Binary Tier: {tier_label} (v{caps['binary_version']}) — {caps['summary']}",
            foreground=tier_color,
            wraplength=850,
        ).pack(anchor="w", pady=(4, 0))

        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="Thông tin hệ thống", command=diagnostics_callback).pack(side="left")
        repair_button = ttk.Button(
            buttons,
            text="Sửa lỗi an toàn",
            style="Accent.TButton",
            command=self._repair,
        )
        repair_button.pack(side="right", padx=(8, 0))
        if not report.get("repairable"):
            repair_button.configure(state="disabled")
        ttk.Button(buttons, text="Đóng", command=self.destroy).pack(side="right")
        _theme_dialog(self)

    def _repair(self) -> None:
        self.result = "repair"
        self.destroy()


class SafeWorkflowDialog(tk.Toplevel):
    _ACTION_HINTS = {
        "goto": ("url", "", "URL (ví dụ: https://example.com, hỗ trợ {{var}})"),
        "wait": ("seconds", "", "Số giây chờ (ví dụ: 2)"),
        "click": ("selector", "", "CSS selector (ví dụ: button.submit)"),
        "type": ("selector", "text", "Tham số 1: CSS selector | Tham số 2: Nội dung (hỗ trợ {{var}})"),
        "scroll": ("delta_y", "", "Số pixel cuộn dọc (ví dụ: 500 hoặc -300)"),
        "press": ("key", "", "Tên phím (ví dụ: Enter, Tab, Escape)"),
        "screenshot": ("filename", "", "Tên file ảnh (ví dụ: capture.png)"),
        "eval_js": ("script", "", "Mã JavaScript (ví dụ: document.title)"),
        "wait_for_selector": ("selector", "timeout_ms", "Tham số 1: CSS selector | Tham số 2: Timeout ms (mặc định 10000)"),
        "click_human": ("selector", "", "CSS selector click tự nhiên (humanize)"),
        "type_human": ("selector", "text", "Tham số 1: CSS selector | Tham số 2: Nội dung gõ từng ký tự"),
        "if_exists": ("selector", "steps", "Tham số 1: CSS selector | Tham số 2: JSON mảng bước con"),
        "loop": ("count", "steps", "Tham số 1: Số lần lặp (1..1000) | Tham số 2: JSON mảng bước con"),
        "random_wait": ("min_seconds", "max_seconds", "Tham số 1: Chờ tối thiểu (s) | Tham số 2: Chờ tối đa (s)"),
        "random_scroll": ("min_y", "max_y", "Tham số 1: Cuộn min (px) | Tham số 2: Cuộn max (px)"),
        "random_goto": ("urls", "", "Danh sách URL ngăn cách bởi dấu phẩy hoặc JSON mảng"),
        "select_option": ("selector", "value", "Tham số 1: CSS selector <select> | Tham số 2: Giá trị value"),
        "upload_file": ("selector", "file_paths", "Tham số 1: Selector input[type=file] | Tham số 2: Đường dẫn file"),
        "wait_for_network_idle": ("timeout_ms", "idle_ms", "Tham số 1: Timeout ms (10000) | Tham số 2: Idle ms (500)"),
        "switch_tab": ("tab_index", "url_contains", "Tham số 1: Số thứ tự tab | Tham số 2: Hoặc từ khóa URL"),
        "extract_schema": ("schema", "save_as", "Tham số 1: JSON Schema có x-ref | Tham số 2: Tên khóa kết quả"),
        "assert_health": ("platform", "", "Tham số 1: Nền tảng (Facebook, TikTok, YouTube hoặc trống)"),
        "if_url_contains": ("substring", "steps", "Tham số 1: Từ khóa URL | Tham số 2: JSON mảng bước con"),
        "retry": ("attempts", "steps", "Tham số 1: Số lần thử lại (1..10) | Tham số 2: JSON mảng bước con"),
        "fill_2fa": ("selector", "secret", "Tham số 1: Selector ô OTP (để trống = tự nhận) | Tham số 2: Secret 2FA (để trống = lấy của hồ sơ)"),
    }

    def __init__(
        self,
        parent,
        profile_name: str,
        *,
        batch_count: int = 1,
        target_profile: dict | None = None,
        debug_port: int | None = None,
        ws_endpoint: str | None = None,
    ):
        super().__init__(parent)
        self.result: list[dict] | None = None
        self.profile_name = profile_name
        self.batch_count = batch_count
        self.target_profile = dict(target_profile) if isinstance(target_profile, dict) else None
        self.debug_port: int | None = int(debug_port) if debug_port else None
        self.ws_endpoint: str | None = str(ws_endpoint).strip() if ws_endpoint else None
        self.variables_rows: list[dict[str, str]] = []
        self.workflow_store = workflow_core.WorkflowStore(core.DATA_ROOT / "workflows.json")
        self.presets = workflow_core.builtin_presets()
        self._template_map: dict[str, dict] = {}
        self.steps: list[dict] = []
        self._raw_visible = False
        self._recorder: Any = None
        self._recorder_thread: threading.Thread | None = None
        self._recorder_stop_event: threading.Event | None = None
        self._recorder_ready_event: threading.Event | None = None
        self._recorder_state: dict = {}
        self._recorder_poll_id: str | None = None

        self.title("Workflow Builder v2" if batch_count <= 1 else f"Batch Workflow Runner ({batch_count} hồ sơ)")
        self.geometry("900x770")
        self.minsize(780, 650)
        self.transient(parent)
        self.grab_set()

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        header_txt = f"Quy trình cho: {profile_name}" if batch_count <= 1 else f"Chạy quy trình hàng loạt cho {batch_count} hồ sơ đã chọn"
        ttk.Label(shell, text=header_txt, style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=(
                "Chỉnh sửa trực quan danh sách bước (không cần sửa JSON thô). "
                "Hỗ trợ humanize, điều kiện if_exists, vòng lặp và biến {{var}} từ CSV/JSON."
            ),
            style="Muted.TLabel",
            wraplength=850,
        ).pack(anchor="w", pady=(4, 10))

        # Template bar
        tpl_bar = ttk.Frame(shell)
        tpl_bar.pack(fill="x", pady=(0, 6))
        ttk.Label(tpl_bar, text="Mẫu / Đã lưu:").pack(side="left")
        self.template_var = tk.StringVar()
        self.template_box = ttk.Combobox(tpl_bar, textvariable=self.template_var, state="readonly", width=34)
        self.template_box.pack(side="left", padx=(6, 6))
        ttk.Button(tpl_bar, text="Tải mẫu", command=self._load_selected_template).pack(side="left")
        ttk.Button(tpl_bar, text="Lưu thành mẫu", command=self._save_template).pack(side="left", padx=(6, 0))
        ttk.Button(tpl_bar, text="Xóa mẫu", command=self._delete_template).pack(side="left", padx=(6, 0))
        ttk.Button(tpl_bar, text="Macro Tìm kiếm", command=self._insert_search_macro).pack(side="left", padx=(6, 0))
        ttk.Button(tpl_bar, text="Nạp biến CSV/JSON", command=self._load_variables_file).pack(side="right")

        # Live CDP Recorder & Automation Scheduler bar
        rec_bar = ttk.Frame(shell)
        rec_bar.pack(fill="x", pady=(0, 6))
        self.record_start_btn = ttk.Button(
            rec_bar,
            text="Ghi thao tác CDP",
            command=self._start_cdp_recording,
        )
        self.record_start_btn.pack(side="left")
        self.record_stop_btn = ttk.Button(
            rec_bar,
            text="Dừng & Nạp bước",
            command=self._stop_cdp_recording,
            state="disabled",
        )
        self.record_stop_btn.pack(side="left", padx=(6, 0))
        self.schedule_btn = ttk.Button(
            rec_bar,
            text="Lên lịch chạy",
            command=self._open_schedule_dialog,
        )
        self.schedule_btn.pack(side="left", padx=(10, 0))
        has_cdp = self._has_cdp_target()
        if not has_cdp:
            self.record_start_btn.configure(state="disabled")
        self.recording_var = tk.StringVar(
            value=(
                f"Ghi CDP: Sẵn sàng ({self._cdp_endpoint()})"
                if has_cdp
                else "Ghi CDP: Chưa có debug_port/ws_endpoint (mở hồ sơ qua CDP để ghi)."
            )
        )
        ttk.Label(rec_bar, textvariable=self.recording_var, style="Muted.TLabel").pack(side="left", padx=(10, 0))

        self.vars_status_var = tk.StringVar(value="Biến dữ liệu: Chưa nạp")
        ttk.Label(shell, textvariable=self.vars_status_var, foreground=_status_fg("info", self)).pack(anchor="w", pady=(0, 6))

        # Step builder bar
        builder = ttk.LabelFrame(shell, text="Thêm / Sửa bước", padding=10)
        builder.pack(fill="x", pady=(0, 8))
        row1 = ttk.Frame(builder)
        row1.pack(fill="x")
        ttk.Label(row1, text="Hành động:").pack(side="left")
        self.action_var = tk.StringVar(value="goto")
        action_box = ttk.Combobox(
            row1,
            textvariable=self.action_var,
            values=list(workflow_core.SUPPORTED_ACTIONS),
            state="readonly",
            width=18,
        )
        action_box.pack(side="left", padx=(6, 10))
        action_box.bind("<<ComboboxSelected>>", lambda _e: self._update_action_hint())

        self.field1_var = tk.StringVar(value="https://example.com")
        self.field2_var = tk.StringVar(value="")
        ttk.Label(row1, text="Tham số 1:").pack(side="left")
        ttk.Entry(row1, textvariable=self.field1_var, width=26).pack(side="left", padx=(4, 8))
        ttk.Label(row1, text="Tham số 2:").pack(side="left")
        self.field2_entry = ttk.Entry(row1, textvariable=self.field2_var, width=22)
        self.field2_entry.pack(side="left", padx=(4, 8))
        ttk.Button(row1, text="＋ Thêm", command=self._add_builder_step).pack(side="left")
        ttk.Button(row1, text="Cập nhật bước chọn", command=self._update_selected_step).pack(side="left", padx=(6, 0))

        self.hint_var = tk.StringVar()
        ttk.Label(builder, textvariable=self.hint_var, style="Muted.TLabel").pack(anchor="w", pady=(6, 0))
        self._update_action_hint()

        # Visual step list
        list_frame = ttk.Frame(shell)
        list_frame.pack(fill="both", expand=True, pady=(0, 8))
        self.step_tree = ttk.Treeview(
            list_frame,
            columns=("idx", "action", "params"),
            show="headings",
            selectmode="browse",
            height=10,
        )
        self.step_tree.heading("idx", text="#")
        self.step_tree.column("idx", width=45, anchor="center")
        self.step_tree.heading("action", text="Hành động")
        self.step_tree.column("action", width=150, anchor="w")
        self.step_tree.heading("params", text="Tham số")
        self.step_tree.column("params", width=620, anchor="w")
        sb = ttk.Scrollbar(list_frame, orient="vertical", command=self.step_tree.yview)
        self.step_tree.configure(yscrollcommand=sb.set)
        self.step_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.step_tree.bind("<<TreeviewSelect>>", self._on_select_step)

        btn_row = ttk.Frame(shell)
        btn_row.pack(fill="x", pady=(0, 6))
        ttk.Button(btn_row, text="↑ Lên", command=lambda: self._move_selected(-1)).pack(side="left")
        ttk.Button(btn_row, text="↓ Xuống", command=lambda: self._move_selected(1)).pack(side="left", padx=(6, 0))
        ttk.Button(btn_row, text="⧉ Nhân bản", command=self._duplicate_selected).pack(side="left", padx=(6, 0))
        ttk.Button(btn_row, text="Xóa bước", command=self._delete_selected).pack(side="left", padx=(6, 0))
        ttk.Button(btn_row, text="Xóa hết", command=self._clear_steps).pack(side="left", padx=(6, 0))
        self.raw_toggle_btn = ttk.Button(btn_row, text="Hiện JSON thô", command=self._toggle_raw_json)
        self.raw_toggle_btn.pack(side="right")

        self.raw_frame = ttk.Frame(shell)
        self.input = tk.Text(self.raw_frame, height=6, wrap="word", font=("Consolas", 9))
        self.input.pack(fill="both", expand=True)
        ttk.Button(self.raw_frame, text="Áp dụng JSON thô", command=self._apply_raw_json).pack(anchor="e", pady=(4, 0))

        self.preview_var = tk.StringVar(value="Chưa có bước nào.")
        ttk.Label(shell, textvariable=self.preview_var, style="Muted.TLabel").pack(anchor="w")

        footer = ttk.Frame(shell)
        footer.pack(fill="x", pady=(10, 0))
        self.confirm_button = ttk.Button(footer, text="Xác nhận chạy", style="Accent.TButton", command=self._confirm)
        self.confirm_button.pack(side="right")
        self.confirm_button.configure(state="disabled")
        ttk.Button(footer, text="Hủy", command=self.destroy).pack(side="right", padx=(0, 8))

        self._refresh_templates()
        if self.presets:
            self._set_steps(self.presets[0]["steps"])
        _theme_dialog(self)

    def _update_action_hint(self) -> None:
        action = self.action_var.get()
        _f1, f2, hint = self._ACTION_HINTS.get(action, ("", "", ""))
        self.hint_var.set(hint)
        self.field2_entry.configure(state="normal" if f2 else "disabled")
        if not f2:
            self.field2_var.set("")

    def _refresh_templates(self) -> None:
        self._template_map.clear()
        labels: list[str] = []
        for preset in self.presets:
            label = f"[Mẫu] {preset['name']}"
            self._template_map[label] = preset
            labels.append(label)
        for wf in self.workflow_store.list():
            label = f"[Đã lưu] {wf['name']}"
            self._template_map[label] = wf
            labels.append(label)
        self.template_box.configure(values=labels)
        if labels and self.template_var.get() not in self._template_map:
            self.template_var.set(labels[0])

    def _set_steps(self, steps: list[dict]) -> None:
        self.steps = workflow_core.validate_workflow_steps(steps) if steps else []
        self._refresh_step_tree()
        self.input.delete("1.0", "end")
        self.input.insert("1.0", json.dumps(self.steps, ensure_ascii=False, indent=2))

    def _refresh_step_tree(self, select_idx: int | None = None) -> None:
        for iid in self.step_tree.get_children():
            self.step_tree.delete(iid)
        for idx, step in enumerate(self.steps, start=1):
            detail = ", ".join(f"{k}={v}" for k, v in step.items() if k != "action")
            self.step_tree.insert("", "end", iid=str(idx - 1), values=(idx, step["action"], detail))
        if select_idx is not None and 0 <= select_idx < len(self.steps):
            self.step_tree.selection_set(str(select_idx))
        self.preview_var.set(f"Tổng cộng {len(self.steps)} bước hợp lệ." if self.steps else "Chưa có bước nào.")
        self.confirm_button.configure(state="normal" if self.steps else "disabled")

    def _selected_step_index(self) -> int | None:
        sel = self.step_tree.selection()
        if not sel:
            return None
        try:
            return int(sel[0])
        except ValueError:
            return None

    def _on_select_step(self, _event=None) -> None:
        idx = self._selected_step_index()
        if idx is None or not (0 <= idx < len(self.steps)):
            return
        step = self.steps[idx]
        action = step["action"]
        self.action_var.set(action)
        self._update_action_hint()
        f1_name, f2_name, _ = self._ACTION_HINTS.get(action, ("", "", ""))
        self.field1_var.set(str(step.get(f1_name, "")) if f1_name else "")
        if f2_name:
            val2 = step.get(f2_name, "")
            self.field2_var.set(json.dumps(val2, ensure_ascii=False) if isinstance(val2, (list, dict)) else str(val2))
        if action == "random_goto":
            self.field1_var.set(json.dumps(step.get("urls", []), ensure_ascii=False))

    def _build_step_from_inputs(self) -> dict | None:
        action = self.action_var.get().strip().lower()
        f1_name, f2_name, _ = self._ACTION_HINTS.get(action, ("", "", ""))
        step: dict = {"action": action}
        v1 = self.field1_var.get().strip()
        v2 = self.field2_var.get()
        if action in ("wait", "scroll", "loop", "random_wait", "random_scroll", "retry"):
            try:
                num = float(v1)
                step[f1_name] = int(num) if num.is_integer() else num
            except ValueError:
                messagebox.showerror("Giá trị không hợp lệ", f"{f1_name} phải là số.", parent=self)
                return None
        elif action == "wait_for_network_idle":
            if v1:
                try:
                    step["timeout_ms"] = int(float(v1))
                except ValueError:
                    messagebox.showerror("Giá trị không hợp lệ", "timeout_ms phải là số.", parent=self)
                    return None
        elif action == "switch_tab":
            if v1:
                try:
                    step["tab_index"] = int(float(v1))
                except ValueError:
                    messagebox.showerror("Giá trị không hợp lệ", "tab_index phải là số.", parent=self)
                    return None
        elif action == "extract_schema":
            try:
                step["schema"] = json.loads(v1 or "{}")
            except json.JSONDecodeError as exc:
                messagebox.showerror("JSON Schema không hợp lệ", str(exc), parent=self)
                return None
        elif action == "random_goto":
            if v1.startswith("["):
                try:
                    step["urls"] = json.loads(v1)
                except json.JSONDecodeError as exc:
                    messagebox.showerror("JSON URL không hợp lệ", str(exc), parent=self)
                    return None
            else:
                step["urls"] = [u.strip() for u in v1.split(",") if u.strip()]
        elif f1_name:
            step[f1_name] = v1
        if f2_name:
            if f2_name == "steps":
                try:
                    step["steps"] = json.loads(v2.strip() or "[]")
                except json.JSONDecodeError as exc:
                    messagebox.showerror("JSON bước con không hợp lệ", str(exc), parent=self)
                    return None
            elif f2_name == "file_paths":
                raw_f2 = v2.strip()
                if raw_f2.startswith("["):
                    try:
                        step["file_paths"] = json.loads(raw_f2)
                    except json.JSONDecodeError as exc:
                        messagebox.showerror("JSON file_paths không hợp lệ", str(exc), parent=self)
                        return None
                else:
                    step["file_paths"] = [p.strip() for p in raw_f2.split(",") if p.strip()]
            elif f2_name in ("timeout_ms", "idle_ms", "delay_ms", "max_seconds", "max_y") and v2.strip():
                try:
                    num2 = float(v2.strip())
                    step[f2_name] = int(num2) if num2.is_integer() else num2
                except ValueError:
                    messagebox.showerror("Giá trị không hợp lệ", f"{f2_name} phải là số.", parent=self)
                    return None
            elif f2_name not in ("timeout_ms", "idle_ms", "delay_ms", "max_seconds", "max_y"):
                step[f2_name] = v2
        try:
            return workflow_core.validate_workflow_steps([step])[0]
        except Exception as exc:
            messagebox.showerror("Bước không hợp lệ", str(exc), parent=self)
            return None

    def _add_builder_step(self) -> None:
        validated = self._build_step_from_inputs()
        if not validated:
            return
        updated = list(self.steps) + [validated]
        self._set_steps(updated)
        self._refresh_step_tree(len(updated) - 1)

    def _insert_search_macro(self) -> None:
        from duzk_engine import session_tools

        macros = session_tools.get_supported_macros()
        picker = tk.Toplevel(self)
        picker.title("Chèn Macro Tìm kiếm")
        picker.resizable(False, False)
        picker.transient(self)
        picker.grab_set()
        frame = ttk.Frame(picker, padding=16)
        frame.pack(fill="both", expand=True)

        macro_var = tk.StringVar(value=macros[0] if macros else "@tiktok_search")
        query_var = tk.StringVar()
        ttk.Label(frame, text="Nền tảng Macro:").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=5)
        ttk.Combobox(frame, textvariable=macro_var, values=macros, state="readonly", width=26).grid(row=0, column=1, sticky="ew", pady=5)
        ttk.Label(frame, text="Từ khóa tìm kiếm:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=5)
        ttk.Entry(frame, textvariable=query_var, width=28).grid(row=1, column=1, sticky="ew", pady=5)

        def _apply() -> None:
            url = session_tools.expand_macro(macro_var.get().strip(), query_var.get().strip())
            if not url:
                messagebox.showerror("Macro không hợp lệ", "Không tìm thấy macro đã chọn.", parent=picker)
                return
            step = {"action": "goto", "url": url}
            updated = list(self.steps) + [step]
            self._set_steps(updated)
            self._refresh_step_tree(len(updated) - 1)
            picker.destroy()

        btns = ttk.Frame(frame)
        btns.grid(row=2, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="Hủy", command=picker.destroy).pack(side="right")
        ttk.Button(btns, text="Chèn bước", style="Accent.TButton", command=_apply).pack(side="right", padx=(0, 6))
        _theme_dialog(picker)

    def _update_selected_step(self) -> None:
        idx = self._selected_step_index()
        if idx is None:
            messagebox.showinfo("Chưa chọn bước", "Hãy chọn 1 bước trong danh sách để cập nhật.", parent=self)
            return
        validated = self._build_step_from_inputs()
        if not validated:
            return
        updated = list(self.steps)
        updated[idx] = validated
        self._set_steps(updated)
        self._refresh_step_tree(idx)

    def _duplicate_selected(self) -> None:
        idx = self._selected_step_index()
        if idx is None:
            return
        updated = list(self.steps)
        updated.insert(idx + 1, json.loads(json.dumps(updated[idx])))
        self._set_steps(updated)
        self._refresh_step_tree(idx + 1)

    def _move_selected(self, delta: int) -> None:
        idx = self._selected_step_index()
        if idx is None:
            return
        new_idx = idx + delta
        if not (0 <= new_idx < len(self.steps)):
            return
        updated = list(self.steps)
        updated[idx], updated[new_idx] = updated[new_idx], updated[idx]
        self._set_steps(updated)
        self._refresh_step_tree(new_idx)

    def _delete_selected(self) -> None:
        idx = self._selected_step_index()
        if idx is None:
            return
        updated = list(self.steps)
        updated.pop(idx)
        self._set_steps(updated)
        if updated:
            self._refresh_step_tree(min(idx, len(updated) - 1))

    def _toggle_raw_json(self) -> None:
        self._raw_visible = not self._raw_visible
        if self._raw_visible:
            self.input.delete("1.0", "end")
            self.input.insert("1.0", json.dumps(self.steps, ensure_ascii=False, indent=2))
            self.raw_frame.pack(fill="x", pady=(0, 6))
            self.raw_toggle_btn.configure(text="Ẩn JSON thô")
        else:
            self.raw_frame.pack_forget()
            self.raw_toggle_btn.configure(text="Hiện JSON thô")

    def _apply_raw_json(self) -> None:
        try:
            raw = self.input.get("1.0", "end").strip()
            data = json.loads(raw) if raw else []
            self._set_steps(data)
        except Exception as exc:
            messagebox.showerror("JSON không hợp lệ", str(exc), parent=self)

    def _load_variables_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Chọn file biến dữ liệu (CSV hoặc JSON)",
            filetypes=[("Data files", "*.csv *.json"), ("All files", "*.*")],
            parent=self,
        )
        if not path:
            return
        try:
            rows = workflow_core.load_variables_file(path)
            self.variables_rows = rows
            keys = ", ".join(list(rows[0].keys())[:6]) if rows else ""
            self.vars_status_var.set(f"Biến dữ liệu: Đã nạp {len(rows)} dòng ({keys})")
        except Exception as exc:
            messagebox.showerror("Không thể đọc file biến", str(exc), parent=self)

    def _load_selected_template(self) -> None:
        tpl = self._template_map.get(self.template_var.get())
        if not tpl:
            return
        self._set_steps(tpl.get("steps", []))

    def _save_template(self) -> None:
        if not self.steps:
            messagebox.showwarning("Chưa có bước", "Hãy thêm ít nhất 1 bước trước khi lưu.", parent=self)
            return
        name = simpledialog.askstring("Lưu mẫu quy trình", "Tên mẫu quy trình:", parent=self)
        if not name or not name.strip():
            return
        try:
            saved = self.workflow_store.create(name.strip(), self.steps)
            self._refresh_templates()
            self.template_var.set(f"[Đã lưu] {saved['name']}")
        except Exception as exc:
            messagebox.showerror("Không thể lưu", str(exc), parent=self)

    def _delete_template(self) -> None:
        tpl = self._template_map.get(self.template_var.get())
        if not tpl:
            return
        if tpl.get("builtin"):
            messagebox.showinfo("Mẫu mặc định", "Không thể xóa mẫu tích hợp sẵn.", parent=self)
            return
        if self.workflow_store.delete(tpl["id"]):
            self._refresh_templates()

    def _clear_steps(self) -> None:
        self._set_steps([])

    def _has_cdp_target(self) -> bool:
        return bool(self.ws_endpoint or self.debug_port)

    def _cdp_endpoint(self) -> str:
        if self.ws_endpoint:
            return self.ws_endpoint
        if self.debug_port:
            return f"http://127.0.0.1:{int(self.debug_port)}"
        return ""

    def _start_cdp_recording(self) -> None:
        endpoint = self._cdp_endpoint()
        if not endpoint:
            messagebox.showinfo(
                "Chưa có CDP endpoint",
                "Hồ sơ chưa có debug_port hoặc ws_endpoint để gắn Live Recorder.",
                parent=self,
            )
            return
        if self._recorder_thread and self._recorder_thread.is_alive():
            return

        from duzk_engine import session_tools

        rec_dir = core.DATA_ROOT / "recordings" / f"ui_{uuid.uuid4().hex[:10]}"
        stop_evt = threading.Event()
        ready_evt = threading.Event()
        state: dict = {"events_count": 0, "error": None, "exported": None, "attached": False}

        def _on_event(_ev: dict) -> None:
            state["events_count"] = int(state.get("events_count") or 0) + 1

        recorder = session_tools.LiveCdpActionRecorder(
            rec_dir,
            name=self.profile_name,
            title=self.profile_name,
            on_event=_on_event,
        )
        self._recorder = recorder
        self._recorder_stop_event = stop_evt
        self._recorder_ready_event = ready_evt
        self._recorder_state = state

        def _record_worker() -> None:
            try:
                from playwright.sync_api import sync_playwright

                with sync_playwright() as pw:
                    browser = pw.chromium.connect_over_cdp(endpoint)
                    ctx = browser.contexts[0] if browser.contexts else browser.new_context()
                    pages = getattr(ctx, "pages", None) or []
                    page = pages[-1] if pages else ctx.new_page()
                    recorder.attach(page)
                    state["attached"] = True
                    ready_evt.set()
                    while not stop_evt.is_set():
                        t0 = time.monotonic()
                        with contextlib.suppress(Exception):
                            if hasattr(page, "wait_for_timeout"):
                                page.wait_for_timeout(120)
                        if (time.monotonic() - t0) < 0.05:
                            stop_evt.wait(0.12)
            except Exception as exc:
                state["error"] = str(exc) or exc.__class__.__name__
                ready_evt.set()
            finally:
                with contextlib.suppress(Exception):
                    state["exported"] = recorder.stop_and_export()

        self.record_start_btn.configure(state="disabled")
        self.record_stop_btn.configure(state="normal")
        self.recording_var.set("Đang kết nối CDP và ghi thao tác trên trình duyệt…")

        worker = threading.Thread(target=_record_worker, name="ui-cdp-recorder", daemon=True)
        self._recorder_thread = worker
        worker.start()
        self._recorder_poll_id = self.after(150, self._poll_recording_status)

    def _poll_recording_status(self) -> None:
        self._recorder_poll_id = None
        if getattr(self.master, "closing", False):
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        state = self._recorder_state or {}
        if state.get("error"):
            err = str(state["error"])
            self.record_start_btn.configure(state="normal" if self._has_cdp_target() else "disabled")
            self.record_stop_btn.configure(state="disabled")
            self.recording_var.set(f"Lỗi ghi CDP: {err}")
            return
        if not getattr(self.master, "closing", False) and self._recorder_thread and self._recorder_thread.is_alive():
            cnt = int(state.get("events_count") or 0)
            if state.get("attached"):
                self.recording_var.set(f"Đang ghi CDP: đã bắt {cnt} thao tác…")
            try:
                if self.winfo_exists():
                    self._recorder_poll_id = self.after(200, self._poll_recording_status)
            except tk.TclError:
                pass

    def _stop_cdp_recording(self) -> None:
        if self._recorder_poll_id is not None:
            with contextlib.suppress(tk.TclError, RuntimeError):
                self.after_cancel(self._recorder_poll_id)
            self._recorder_poll_id = None

        stop_evt = self._recorder_stop_event
        if stop_evt is not None:
            stop_evt.set()
        worker = self._recorder_thread
        if worker is not None and worker.is_alive():
            worker.join(timeout=5.0)
        self._recorder_thread = None

        exported = (self._recorder_state or {}).get("exported")
        if not isinstance(exported, dict) and self._recorder is not None:
            with contextlib.suppress(Exception):
                exported = self._recorder.stop_and_export()

        err = (self._recorder_state or {}).get("error")
        self.record_start_btn.configure(state="normal" if self._has_cdp_target() else "disabled")
        self.record_stop_btn.configure(state="disabled")

        if err and not (isinstance(exported, dict) and exported.get("steps")):
            self.recording_var.set(f"Ghi CDP lỗi: {err}")
            messagebox.showerror("Không thể ghi thao tác CDP", str(err), parent=self)
            return

        recorded_steps = list((exported or {}).get("steps") or [])
        if recorded_steps:
            self._set_steps(recorded_steps)
            self._refresh_step_tree(0)
            self.recording_var.set(f"Đã nạp {len(recorded_steps)} bước ghi từ CDP.")
        else:
            self.recording_var.set("Đã dừng ghi: chưa bắt được thao tác nào.")

    def _save_automation_schedule(
        self,
        *,
        name: str,
        trigger_type: str = "daily",
        daily_time: str = "09:00",
        interval_minutes: int = 60,
        weekdays: list[int] | str | None = None,
        cron: str = "",
        headless: bool = True,
        enabled: bool = True,
        store_path: Path | None = None,
    ) -> dict:
        if not self.steps:
            raise ValueError("Chưa có bước quy trình nào để lên lịch.")
        sched_store = automation_scheduler.AutomationScheduleStore(
            store_path or (core.DATA_ROOT / "automation_schedules.json")
        )
        profile_ids: list[str] = []
        if isinstance(self.target_profile, dict) and str(self.target_profile.get("id") or "").strip():
            profile_ids = [str(self.target_profile["id"]).strip()]
        return sched_store.upsert(
            {
                "name": name,
                "enabled": bool(enabled),
                "trigger_type": trigger_type,
                "daily_time": daily_time,
                "interval_minutes": int(interval_minutes),
                "weekdays": weekdays if weekdays is not None else [0, 1, 2, 3, 4],
                "cron": cron,
                "target_type": "workflow",
                "profile_ids": profile_ids,
                "params": {
                    "steps": json.loads(json.dumps(self.steps)),
                    "headless": bool(headless),
                },
            }
        )

    def _open_schedule_dialog(self) -> None:
        if not self.steps:
            messagebox.showwarning("Chưa có bước", "Hãy thêm ít nhất 1 bước trước khi lên lịch.", parent=self)
            return

        modal = tk.Toplevel(self)
        modal.title("Lên lịch chạy tự động")
        modal.resizable(False, False)
        modal.transient(self)
        modal.grab_set()
        frame = ttk.Frame(modal, padding=16)
        frame.pack(fill="both", expand=True)

        name_var = tk.StringVar(value=f"Quy trình: {self.profile_name}")
        trigger_var = tk.StringVar(value="daily")
        time_var = tk.StringVar(value="09:00")
        interval_var = tk.StringVar(value="60")
        weekdays_var = tk.StringVar(value="0,1,2,3,4")
        cron_var = tk.StringVar(value="0 9 * * *")
        headless_var = tk.BooleanVar(value=True)
        enabled_var = tk.BooleanVar(value=True)

        ttk.Label(frame, text="Tên lịch:").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(frame, textvariable=name_var, width=30).grid(row=0, column=1, sticky="ew", pady=4)

        ttk.Label(frame, text="Kiểu lịch:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Combobox(
            frame,
            textvariable=trigger_var,
            values=list(automation_scheduler.TRIGGER_TYPES),
            state="readonly",
            width=28,
        ).grid(row=1, column=1, sticky="ew", pady=4)

        ttk.Label(frame, text="Giờ chạy (HH:MM):").grid(row=2, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(frame, textvariable=time_var, width=30).grid(row=2, column=1, sticky="ew", pady=4)

        ttk.Label(frame, text="Chu kỳ (phút):").grid(row=3, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(frame, textvariable=interval_var, width=30).grid(row=3, column=1, sticky="ew", pady=4)

        ttk.Label(frame, text="Ngày (0=T2..6=CN):").grid(row=4, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(frame, textvariable=weekdays_var, width=30).grid(row=4, column=1, sticky="ew", pady=4)

        ttk.Label(frame, text="Cron (5 trường):").grid(row=5, column=0, sticky="w", padx=(0, 8), pady=4)
        ttk.Entry(frame, textvariable=cron_var, width=30).grid(row=5, column=1, sticky="ew", pady=4)

        ttk.Checkbutton(frame, text="Chạy ẩn trình duyệt (Headless)", variable=headless_var).grid(
            row=6, column=0, columnspan=2, sticky="w", pady=(6, 2)
        )
        ttk.Checkbutton(frame, text="Kích hoạt lịch ngay", variable=enabled_var).grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(0, 8)
        )

        def _save() -> None:
            try:
                saved = self._save_automation_schedule(
                    name=name_var.get().strip(),
                    trigger_type=trigger_var.get().strip(),
                    daily_time=time_var.get().strip(),
                    interval_minutes=int(float(interval_var.get().strip() or "60")),
                    weekdays=weekdays_var.get().strip(),
                    cron=cron_var.get().strip(),
                    headless=bool(headless_var.get()),
                    enabled=bool(enabled_var.get()),
                )
            except Exception as exc:
                messagebox.showerror("Lịch không hợp lệ", str(exc), parent=modal)
                return
            self.recording_var.set(f"Đã lưu lịch “{saved['name']}” ({saved['trigger_type']})")
            modal.destroy()
            messagebox.showinfo(
                "Đã lưu lịch tự động",
                f"Lịch “{saved['name']}” đã được lưu vào AutomationScheduleStore.",
                parent=self,
            )

        btns = ttk.Frame(frame)
        btns.grid(row=8, column=0, columnspan=2, sticky="e", pady=(6, 0))
        ttk.Button(btns, text="Hủy", command=modal.destroy).pack(side="right")
        ttk.Button(btns, text="Lưu lịch", style="Accent.TButton", command=_save).pack(side="right", padx=(0, 6))
        _theme_dialog(modal)

    def destroy(self) -> None:
        if getattr(self, "_destroyed", False):
            return
        if self._recorder_poll_id is not None:
            with contextlib.suppress(tk.TclError, RuntimeError):
                self.after_cancel(self._recorder_poll_id)
            self._recorder_poll_id = None
        if self._recorder_stop_event is not None:
            self._recorder_stop_event.set()
        if self._recorder is not None:
            with contextlib.suppress(Exception):
                self._recorder.detach()
        self._destroyed = True
        super().destroy()

    def _confirm(self) -> None:
        if self.steps:
            self.result = self.steps
            self.destroy()


from dialogs_integrations import LocalAPIDialog


class SynchronizerDialog(tk.Toplevel):
    def __init__(
        self,
        parent,
        sync_instance: synchronizer.WindowSynchronizer,
        broadcast_url_fn=None,
        debug_port_map_fn=None,
    ):
        super().__init__(parent)
        self.sync = sync_instance
        self.broadcast_url_fn = broadcast_url_fn
        self.debug_port_map_fn = debug_port_map_fn
        self.windows: list[synchronizer.WindowInfo] = []
        self._label_to_hwnd: dict[str, int] = {}
        self._hwnd_to_port: dict[int, int] = {}
        self.title("Đồng bộ cửa sổ (Window Synchronizer · CDP + Win32)")
        self.geometry("760x640")
        self.minsize(680, 540)
        self.transient(parent)

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Đồng bộ thao tác Master → Slaves", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Chọn 1 cửa sổ Master và nhiều cửa sổ Slave. Hỗ trợ CDP trực tiếp (click/cuộn/gõ nền chuẩn) + Win32 fallback. Nhấn F9 để Tạm dừng / Tiếp tục.",
            style="Muted.TLabel",
            wraplength=710,
        ).pack(anchor="w", pady=(4, 10))

        top_bar = ttk.Frame(shell)
        top_bar.pack(fill="x", pady=(0, 8))
        ttk.Button(top_bar, text="Làm mới danh sách", command=self._refresh_windows).pack(side="left")
        ttk.Button(top_bar, text="Xếp lưới tất cả cửa sổ", command=self._tile_all).pack(side="left", padx=(8, 0))
        self.jitter_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            top_bar,
            text="Jitter tự nhiên (20–120ms, ±2px)",
            variable=self.jitter_var,
            command=self._apply_jitter,
        ).pack(side="left", padx=(12, 0))
        self.status_var = tk.StringVar()
        ttk.Label(top_bar, textvariable=self.status_var, foreground=_status_fg("info", self)).pack(side="right")

        master_row = ttk.Frame(shell)
        master_row.pack(fill="x", pady=(0, 8))
        ttk.Label(master_row, text="Cửa sổ Master:").pack(side="left")
        self.master_var = tk.StringVar()
        self.master_box = ttk.Combobox(master_row, textvariable=self.master_var, state="readonly")
        self.master_box.pack(side="left", fill="x", expand=True, padx=(8, 0))

        ttk.Label(shell, text="Các cửa sổ Slave (giữ Ctrl/Shift để chọn nhiều):").pack(anchor="w")
        slave_frame = ttk.Frame(shell)
        slave_frame.pack(fill="both", expand=True, pady=(4, 8))
        self.slave_list = tk.Listbox(slave_frame, selectmode="extended", font=("Segoe UI", 10))
        sb = ttk.Scrollbar(slave_frame, orient="vertical", command=self.slave_list.yview)
        self.slave_list.configure(yscrollcommand=sb.set)
        self.slave_list.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        # Broadcast URL bar
        url_frame = ttk.LabelFrame(shell, text="Phát URL & Văn bản tới các Slave", padding=8)
        url_frame.pack(fill="x", pady=(0, 8))
        url_row = ttk.Frame(url_frame)
        url_row.pack(fill="x", pady=(0, 6))
        ttk.Label(url_row, text="Broadcast URL:").pack(side="left")
        self.broadcast_url_var = tk.StringVar(value="https://")
        ttk.Entry(url_row, textvariable=self.broadcast_url_var).pack(side="left", fill="x", expand=True, padx=(8, 8))
        ttk.Button(url_row, text="Mở URL trên Slave", command=self._broadcast_url).pack(side="left")

        text_row = ttk.Frame(url_frame)
        text_row.pack(fill="x")
        self.broadcast_text_box = tk.Text(text_row, height=3, font=("Segoe UI", 9), wrap="word")
        self.broadcast_text_box.pack(side="left", fill="x", expand=True, padx=(0, 8))
        text_btns = ttk.Frame(text_row)
        text_btns.pack(side="left", fill="y")
        self.per_line_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(text_btns, text="Chia mỗi dòng 1 Slave", variable=self.per_line_var).pack(anchor="w")
        ttk.Button(text_btns, text="Gửi Text tới Slave", command=self._broadcast_text).pack(fill="x", pady=(4, 0))

        footer = ttk.Frame(shell)
        footer.pack(fill="x")
        self.toggle_btn = ttk.Button(footer, text="Bắt đầu đồng bộ", style="Accent.TButton", command=self._toggle_sync)
        self.toggle_btn.pack(side="left")
        self.pause_btn = ttk.Button(footer, text="Tạm dừng (F9)", command=self._toggle_pause)
        self.pause_btn.pack(side="left", padx=(8, 0))
        ttk.Button(footer, text="Chọn tất cả Slave", command=self._select_all_slaves).pack(side="left", padx=(8, 0))
        ttk.Button(footer, text="Đóng", command=self._on_close).pack(side="right")

        def _schedule_status_update(_p) -> None:
            with contextlib.suppress(tk.TclError, RuntimeError):
                if not getattr(self.master, "closing", False) and self.winfo_exists():
                    self.after(0, self._update_status)

        self.sync.on_pause_changed = _schedule_status_update
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._apply_jitter()
        self._refresh_windows()
        self._update_status()
        _theme_dialog(self)

    def destroy(self) -> None:
        if getattr(self, "_destroyed", False):
            return
        self.sync.on_pause_changed = None
        self._destroyed = True
        super().destroy()

    def _on_close(self) -> None:
        self.destroy()

    def _win_label(self, win: synchronizer.WindowInfo) -> str:
        title = win.title or "(Không tiêu đề)"
        port = self._hwnd_to_port.get(win.hwnd) or self.sync.get_debug_port(win.hwnd)
        transport = f"CDP :{port}" if port else "Win32"
        return f"[{win.hwnd}] [{transport}] PID {win.pid} — {title[:64]}"

    def _sync_debug_ports(self) -> None:
        if callable(self.debug_port_map_fn):
            try:
                mapping = self.debug_port_map_fn(self.windows) or {}
            except Exception:
                mapping = {}
            self._hwnd_to_port = {int(k): int(v) for k, v in mapping.items() if int(k) > 0 and int(v) > 0}
            self.sync.set_debug_ports(self._hwnd_to_port)

    def _refresh_windows(self) -> None:
        self.windows = synchronizer.enumerate_duzkbrowser_windows()
        self._sync_debug_ports()
        self._label_to_hwnd.clear()
        labels: list[str] = []
        for w in self.windows:
            lbl = self._win_label(w)
            self._label_to_hwnd[lbl] = w.hwnd
            labels.append(lbl)

        self.master_box.configure(values=labels)
        cur_master = self.sync.get_master()
        if cur_master is not None:
            for lbl, hwnd in self._label_to_hwnd.items():
                if hwnd == cur_master:
                    self.master_var.set(lbl)
                    break
        elif labels:
            self.master_var.set(labels[0])
        else:
            self.master_var.set("")

        self.slave_list.delete(0, "end")
        cur_slaves = set(self.sync.get_slaves())
        for idx, lbl in enumerate(labels):
            self.slave_list.insert("end", lbl)
            if self._label_to_hwnd[lbl] in cur_slaves:
                self.slave_list.selection_set(idx)

    def _select_all_slaves(self) -> None:
        master_hwnd = self._label_to_hwnd.get(self.master_var.get())
        self.slave_list.selection_clear(0, "end")
        for idx in range(self.slave_list.size()):
            lbl = self.slave_list.get(idx)
            if self._label_to_hwnd.get(lbl) != master_hwnd:
                self.slave_list.selection_set(idx)

    def _tile_all(self) -> None:
        hwnds = [w.hwnd for w in self.windows]
        if not hwnds:
            messagebox.showinfo("Chưa có cửa sổ", "Không tìm thấy cửa sổ DuzkBrowser đang mở.", parent=self)
            return
        placed = synchronizer.tile_windows(hwnds)
        messagebox.showinfo("Đã xếp lưới", f"Đã xếp {len(placed)} cửa sổ.", parent=self)

    def _apply_jitter(self) -> None:
        self.sync.set_jitter(
            enabled=bool(self.jitter_var.get()),
            min_delay_ms=20,
            max_delay_ms=120,
            coord_offset_px=2,
        )

    def _toggle_pause(self) -> None:
        if not self.sync.is_running():
            return
        self.sync.toggle_pause()
        self._update_status()

    def _selected_slave_hwnds(self) -> list[int]:
        master_hwnd = self._label_to_hwnd.get(self.master_var.get())
        selected = [
            self._label_to_hwnd[self.slave_list.get(i)]
            for i in self.slave_list.curselection()
            if self._label_to_hwnd.get(self.slave_list.get(i)) not in (None, master_hwnd)
        ]
        return selected or self.sync.get_slaves()

    def _broadcast_url(self) -> None:
        url = self.broadcast_url_var.get().strip()
        if not url or url in ("http://", "https://"):
            messagebox.showwarning("Thiếu URL", "Hãy nhập URL hợp lệ.", parent=self)
            return
        slaves = self._selected_slave_hwnds()
        if not slaves:
            messagebox.showwarning("Thiếu Slave", "Hãy chọn ít nhất 1 cửa sổ Slave.", parent=self)
            return
        self._sync_debug_ports()
        self.sync.set_slaves(slaves)
        if self.broadcast_url_fn is not None:
            sent = self.broadcast_url_fn(url, slaves)
        else:
            sent = self.sync.broadcast_url_hotkey(url)
        self.status_var.set(f"Đã gửi URL tới {sent} Slave")

    def _broadcast_text(self) -> None:
        txt = self.broadcast_text_box.get("1.0", "end").rstrip("\n")
        if not txt:
            messagebox.showwarning("Thiếu nội dung", "Hãy nhập text cần gửi.", parent=self)
            return
        slaves = self._selected_slave_hwnds()
        if not slaves:
            messagebox.showwarning("Thiếu Slave", "Hãy chọn ít nhất 1 cửa sổ Slave.", parent=self)
            return
        self._sync_debug_ports()
        self.sync.set_slaves(slaves)
        sent = self.sync.broadcast_text(txt, per_slave_lines=bool(self.per_line_var.get()))
        self.status_var.set(f"Đã gửi text tới {sent} Slave")

    def _update_status(self) -> None:
        if self.sync.is_running():
            slaves = self.sync.get_slaves()
            cdp_count = sum(1 for h in slaves if self.sync.get_debug_port(h))
            mode_txt = f"CDP {cdp_count}/{len(slaves)}" if slaves else "CDP 0/0"
            if self.sync.is_paused():
                self.status_var.set(f"ĐANG TẠM DỪNG (F9 để tiếp tục) · {mode_txt}")
                self.pause_btn.configure(text="Tiếp tục (F9)")
            else:
                self.status_var.set(f"Đang đồng bộ (Master={self.sync.get_master()}, {mode_txt})")
                self.pause_btn.configure(text="Tạm dừng (F9)")
            self.toggle_btn.configure(text="Dừng đồng bộ")
            self.pause_btn.configure(state="normal")
        else:
            self.status_var.set("Đã dừng")
            self.toggle_btn.configure(text="Bắt đầu đồng bộ")
            self.pause_btn.configure(text="Tạm dừng (F9)", state="disabled")

    def _toggle_sync(self) -> None:
        if self.sync.is_running():
            self.sync.stop()
            self._update_status()
            return
        master_hwnd = self._label_to_hwnd.get(self.master_var.get())
        if not master_hwnd:
            messagebox.showwarning("Thiếu Master", "Hãy chọn 1 cửa sổ Master.", parent=self)
            return
        slave_hwnds = [
            self._label_to_hwnd[self.slave_list.get(i)]
            for i in self.slave_list.curselection()
            if self._label_to_hwnd.get(self.slave_list.get(i)) not in (None, master_hwnd)
        ]
        if not slave_hwnds:
            messagebox.showwarning("Thiếu Slave", "Hãy chọn ít nhất 1 cửa sổ Slave khác Master.", parent=self)
            return
        self._sync_debug_ports()
        self.sync.set_master(master_hwnd)
        self.sync.set_slaves(slave_hwnds)
        self.sync.start()
        self._update_status()


class AuthenticatorDialog(tk.Toplevel):
    """Live 2FA TOTP Authenticator dashboard + quick secret/otpauth:// lookup and profile binder."""

    def __init__(
        self,
        parent: tk.Misc,
        store: core.ProfileStore,
        authorize_fn=None,
        on_updated=None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.authorize_fn = authorize_fn
        self.on_updated = on_updated
        self._after_id: str | None = None
        self._last_copied_otp = ""
        self._profile_choices: dict[str, str] = {}
        self.title("2FA Authenticator — Quản lý & Lấy mã OTP trực tiếp")
        self.geometry("780x580")
        self.minsize(680, 500)
        self.transient(parent)

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)

        ttk.Label(shell, text="2FA Authenticator (TOTP RFC 6238)", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Dán secret Base32, link otpauth://totp/... hoặc UID|Pass|2FA để xem mã 6 số trực tiếp, copy nhanh, hoặc gắn vào hồ sơ.",
            style="Muted.TLabel",
            wraplength=730,
        ).pack(anchor="w", pady=(4, 10))

        quick_card = ttk.Frame(shell, style="Card.TFrame", padding=12)
        quick_card.pack(fill="x", pady=(0, 10))
        quick_card.columnconfigure(1, weight=1)

        ttk.Label(quick_card, text="Secret / otpauth / UID|Pass|2FA:", style="Card.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 8), pady=4
        )
        self.input_var = tk.StringVar()
        self.input_entry = ttk.Entry(quick_card, textvariable=self.input_var)
        self.input_entry.grid(row=0, column=1, columnspan=2, sticky="ew", pady=4)

        self.live_otp_var = tk.StringVar(value="— — — — — —")
        self.live_rem_var = tk.StringVar(value="Nhập secret để xem mã OTP trực tiếp")
        ttk.Label(quick_card, text="Mã OTP trực tiếp:", style="CardMuted.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=4
        )
        ttk.Label(
            quick_card,
            textvariable=self.live_otp_var,
            style="Card.TLabel",
            font=("Consolas", 18, "bold"),
        ).grid(row=1, column=1, sticky="w", pady=4)
        ttk.Button(quick_card, text="Copy OTP", style="Primary.TButton", command=self._copy_quick_otp).grid(
            row=1, column=2, sticky="e", padx=(8, 0), pady=4
        )
        ttk.Label(quick_card, textvariable=self.live_rem_var, style="CardMuted.TLabel").grid(
            row=2, column=1, columnspan=2, sticky="w", pady=(0, 6)
        )

        bind_row = ttk.Frame(quick_card, style="Surface.TFrame")
        bind_row.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        ttk.Label(bind_row, text="Gắn vào hồ sơ:", style="Card.TLabel").pack(side="left")
        self.target_profile_var = tk.StringVar()
        self.target_profile_box = ttk.Combobox(
            bind_row, textvariable=self.target_profile_var, state="readonly", width=34
        )
        self.target_profile_box.pack(side="left", padx=(8, 8), fill="x", expand=True)
        ttk.Button(bind_row, text="Lưu 2FA vào Profile", command=self._save_to_profile).pack(side="left")

        list_frame = ttk.Frame(shell)
        list_frame.pack(fill="both", expand=True, pady=(0, 8))
        cols = ("profile", "account", "otp", "remaining")
        self.tree = ttk.Treeview(list_frame, columns=cols, show="headings", selectmode="browse", height=10)
        for cid, label, width in (
            ("profile", "Hồ sơ", 190),
            ("account", "Tài khoản / Platform", 260),
            ("otp", "Mã OTP", 120),
            ("remaining", "Hết hạn", 90),
        ):
            self.tree.heading(cid, text=label)
            self.tree.column(cid, width=width, anchor="w")
        sb = ttk.Scrollbar(list_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda _e: self._copy_selected_row())

        footer = ttk.Frame(shell)
        footer.pack(fill="x")
        self.status_var = tk.StringVar(value="")
        ttk.Label(footer, textvariable=self.status_var, style="Muted.TLabel").pack(side="left")
        ttk.Button(footer, text="Đóng", command=self.destroy).pack(side="right")
        ttk.Button(footer, text="Copy OTP dòng đang chọn", style="Accent.TButton", command=self._copy_selected_row).pack(
            side="right", padx=(0, 8)
        )

        self._populate_profile_choices()
        self.input_var.trace_add("write", lambda *_args: self._update_quick_preview())
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.bind("<Escape>", lambda _e: self.destroy())
        self._tick()
        _theme_dialog(self)

    def _on_destroy(self, _event=None) -> None:
        if self._after_id:
            with contextlib.suppress(Exception):
                self.after_cancel(self._after_id)
            self._after_id = None

    def _populate_profile_choices(self) -> None:
        self._profile_choices.clear()
        labels: list[str] = []
        for p in sorted(self.store.profiles, key=_default_profile_sort_key):
            lbl = f"{p.get('name', 'Chưa đặt tên')} ({p.get('platform', 'Khác')})"
            self._profile_choices[lbl] = str(p["id"])
            labels.append(lbl)
        self.target_profile_box.configure(values=labels)
        if labels and self.target_profile_var.get() not in self._profile_choices:
            self.target_profile_var.set(labels[0])

    def select_profile_id(self, profile_id: str) -> None:
        for lbl, pid in self._profile_choices.items():
            if pid == profile_id:
                self.target_profile_var.set(lbl)
                break

    def _update_quick_preview(self) -> None:
        raw = self.input_var.get().strip()
        if not raw:
            self.live_otp_var.set("— — — — — —")
            self.live_rem_var.set("Nhập secret Base32, link otpauth:// hoặc UID|Pass|2FA")
            return
        try:
            if "|" in raw or "\t" in raw or (raw.count(":") >= 2 and "://" not in raw):
                parsed = account_vault.parse_account_bundle(raw)
                secret = parsed.get("account_2fa_secret", "")
            else:
                secret = raw
            otp, remaining = account_vault.generate_totp(secret)
        except ValueError as exc:
            self.live_otp_var.set("Không hợp lệ")
            self.live_rem_var.set(str(exc))
            return
        self.live_otp_var.set(f"{otp[:3]} {otp[3:]}" if len(otp) == 6 else otp)
        bar_fill = max(1, int(round((remaining / 30.0) * 15)))
        bar = "█" * bar_fill + "░" * (15 - bar_fill)
        self.live_rem_var.set(f"Còn {remaining}s / 30s  [{bar}]")

    def _copy_quick_otp(self) -> None:
        raw = self.input_var.get().strip()
        if not raw:
            messagebox.showwarning("Chưa nhập secret", "Hãy nhập 2FA secret hoặc otpauth:// trước.", parent=self)
            return
        try:
            if "|" in raw or "\t" in raw or (raw.count(":") >= 2 and "://" not in raw):
                secret = account_vault.parse_account_bundle(raw).get("account_2fa_secret", "")
            else:
                secret = raw
            otp, remaining = account_vault.generate_totp(secret)
        except ValueError as exc:
            messagebox.showerror("2FA Secret không hợp lệ", str(exc), parent=self)
            return
        self.clipboard_clear()
        self.clipboard_append(otp)
        self.update_idletasks()
        self.status_var.set(f"Đã copy OTP {otp} (còn {remaining}s)")

    def _save_to_profile(self) -> None:
        pid = self._profile_choices.get(self.target_profile_var.get(), "")
        profile = self.store.get(pid) if pid else None
        if not profile:
            messagebox.showwarning("Chưa chọn hồ sơ", "Hãy chọn 1 hồ sơ đích.", parent=self)
            return
        if callable(self.authorize_fn) and not self.authorize_fn(profile, "cập nhật 2FA"):
            return
        raw = self.input_var.get().strip()
        if not raw:
            messagebox.showwarning("Thiếu secret 2FA", "Hãy nhập secret 2FA / otpauth:// / UID|Pass|2FA.", parent=self)
            return
        try:
            if raw.lower().startswith("otpauth://") or "|" in raw or "\t" in raw or (raw.count(":") >= 2 and "://" not in raw):
                bundle = account_vault.parse_account_bundle(raw)
                secret = account_vault.normalize_totp_secret(bundle.get("account_2fa_secret", ""))
            else:
                bundle = {}
                secret = account_vault.normalize_totp_secret(raw)
        except ValueError as exc:
            messagebox.showerror("2FA Secret không hợp lệ", str(exc), parent=self)
            return

        patch = {"account_2fa_secret": secret}
        for key in ("account_username", "account_email", "account_password", "account_recovery_email"):
            if bundle.get(key) and not str(profile.get(key) or "").strip():
                patch[key] = bundle[key]
        account_vault.apply_account_fields(profile, patch, encrypt_fn=core.protect_secret, partial=True)
        self.store.upsert(profile)
        core.audit("account.save_2fa", profile_id=pid, profile_name=profile.get("name", ""))
        self.status_var.set(f"Đã lưu 2FA bảo mật cho “{profile.get('name', '')}”")
        self._refresh_table()
        if callable(self.on_updated):
            self.on_updated(pid)

    def _refresh_table(self) -> None:
        rows: list[tuple[str, tuple[str, str, str, str]]] = []
        for p in sorted(self.store.profiles, key=_default_profile_sort_key):
            if not str(p.get("account_2fa_secret") or "").strip():
                continue
            if p.get("pin_hash"):
                otp_txt, rem_txt = "PIN khóa", "—"
            else:
                secrets = account_vault.read_account_secrets(p, decrypt_fn=_safe_unprotect_secret)
                sec = secrets.get("account_2fa_secret", "").strip()
                try:
                    otp, rem = account_vault.generate_totp(sec)
                    otp_txt, rem_txt = f"{otp[:3]} {otp[3:]}", f"{rem}s"
                except ValueError:
                    otp_txt, rem_txt = "Lỗi secret", "—"
            acc = (
                str(p.get("account_email") or "").strip()
                or str(p.get("account_username") or "").strip()
                or str(p.get("detected_summary") or "").strip()
                or p.get("platform", "Khác")
            )
            rows.append((str(p["id"]), (p.get("name", ""), acc, otp_txt, rem_txt)))

        target_ids = [r[0] for r in rows]
        existing_ids = list(self.tree.get_children())
        if existing_ids == target_ids:
            for pid, vals in rows:
                self.tree.item(pid, values=vals)
        else:
            selected = self.tree.selection()[0] if self.tree.selection() else None
            for iid in existing_ids:
                self.tree.delete(iid)
            for pid, vals in rows:
                self.tree.insert("", "end", iid=pid, values=vals)
            if selected and self.tree.exists(selected):
                self.tree.selection_set(selected)
        if not self.status_var.get():
            self.status_var.set(f"Đang theo dõi {len(rows)} hồ sơ có 2FA")

    def _copy_selected_row(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Chưa chọn dòng", "Hãy chọn 1 hồ sơ trong bảng bên trên.", parent=self)
            return
        pid = sel[0]
        profile = self.store.get(pid)
        if not profile:
            return
        if callable(self.authorize_fn) and not self.authorize_fn(profile, "lấy mã 2FA"):
            return
        secrets = account_vault.read_account_secrets(profile, decrypt_fn=_safe_unprotect_secret)
        sec = secrets.get("account_2fa_secret", "").strip()
        try:
            otp, rem = account_vault.generate_totp(sec)
        except ValueError as exc:
            messagebox.showerror("2FA Secret không hợp lệ", str(exc), parent=self)
            return
        self.clipboard_clear()
        self.clipboard_append(otp)
        self.update_idletasks()
        self.status_var.set(f"Đã copy OTP {otp} (còn {rem}s) — {profile.get('name', '')}")

    def _tick(self) -> None:
        with contextlib.suppress(Exception):
            if not self.winfo_exists():
                return
            self._update_quick_preview()
            self._refresh_table()
            self._after_id = self.after(1000, self._tick)


from dialogs_integrations import ExtensionLibraryDialog


from dialogs_creator import ContentAffiliateDialog, WarmupQueueDialog
from dialogs_social import SocialHubDialog


class FingerprintReportDialog(tk.Toplevel):
    def __init__(self, parent, report: dict):
        super().__init__(parent)
        self.title("Báo cáo nhất quán danh tính")
        self.geometry("980x560")
        self.transient(parent)
        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Báo cáo nhất quán danh tính", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=f"Đạt {report['ok']}/{report['total']} hồ sơ · Cần xem {report['warnings']}",
            foreground=_status_fg("ready" if not report["warnings"] else "warning", self),
        ).pack(anchor="w", pady=(4, 2))
        ttk.Label(shell, text=report["note"], style="Muted.TLabel", wraplength=920).pack(anchor="w")
        columns = ("name", "seed", "folder", "proxy", "geo", "status")
        tree = ttk.Treeview(shell, columns=columns, show="headings", height=15)
        for column, label, width in (
            ("name", "Hồ sơ", 190),
            ("seed", "Seed cố định", 120),
            ("folder", "Dữ liệu riêng", 110),
            ("proxy", "Proxy / IP", 180),
            ("geo", "Múi giờ / tọa độ", 240),
            ("status", "Kết quả", 100),
        ):
            tree.heading(column, text=label)
            tree.column(column, width=width, anchor="w")
        for item in report["items"]:
            seed_state = str(item.get("seed", ""))
            if not item.get("seed_unique"):
                seed_state += " · trùng"
            geo = item.get("timezone", "")
            if item.get("coordinates"):
                geo = f"{geo} · {item['coordinates']}".strip(" ·")
            tree.insert(
                "",
                "end",
                values=(
                    item.get("name", ""),
                    seed_state,
                    "Sẵn sàng" if item.get("folder_ready") else "Thiếu thư mục",
                    " · ".join(value for value in (item.get("proxy_name", ""), item.get("proxy_ip", "")) if value) or "Không proxy",
                    geo or ("Tự động khi mở" if item.get("geo_ready") else "Chưa kiểm tra"),
                    "Đạt" if item.get("ok") else "Cần xem",
                ),
            )
        tree.pack(fill="both", expand=True, pady=(12, 0))
        ttk.Button(shell, text="Đóng", command=self.destroy).pack(anchor="e", pady=(12, 0))
        _theme_dialog(self)


class RunningDialog(tk.Toplevel):
    def __init__(self, parent, profiles_getter, state_getter, close_callback, tile_callback):
        super().__init__(parent)
        self.profiles_getter = profiles_getter
        self.state_getter = state_getter
        self.close_callback = close_callback
        self.tile_callback = tile_callback
        self.closing = False
        self._destroyed = False
        self._refresh_after_id: str | None = None
        self.title("Hồ sơ đang chạy")
        self.geometry("650x420")
        self.transient(parent)
        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Hồ sơ đang chạy", style="Section.TLabel").pack(anchor="w")
        columns = ("name", "platform", "opened", "state")
        self.tree = ttk.Treeview(shell, columns=columns, show="headings", height=10)
        for column, label, width in (
            ("name", "Hồ sơ", 220),
            ("platform", "Nền tảng", 120),
            ("opened", "Bắt đầu", 150),
            ("state", "Trạng thái", 110),
        ):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width)
        self.tree.pack(fill="both", expand=True, pady=(12, 0))
        buttons = ttk.Frame(shell)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="Đóng hồ sơ đã chọn", command=self._close_selected).pack(side="left")
        ttk.Button(buttons, text="Xếp lưới cửa sổ", command=self._tile).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Đóng", command=self.destroy).pack(side="right")
        _theme_dialog(self)
        self._refresh()

    def _refresh(self) -> None:
        self._refresh_after_id = None
        if self.closing or getattr(self.master, "closing", False):
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        selected = self.tree.selection()
        for item in self.tree.get_children():
            self.tree.delete(item)
        for profile in self.profiles_getter():
            self.tree.insert(
                "",
                "end",
                iid=profile["id"],
                values=(
                    profile.get("name", ""),
                    profile.get("platform", ""),
                    friendly_time(profile.get("last_opened_at", "")),
                    self.state_getter(profile["id"]),
                ),
            )
        if selected and self.tree.exists(selected[0]):
            self.tree.selection_set(selected[0])
        if not self.closing and not getattr(self.master, "closing", False):
            try:
                if self.winfo_exists():
                    self._refresh_after_id = self.after(700, self._refresh)
            except tk.TclError:
                pass

    def destroy(self) -> None:
        if getattr(self, "_destroyed", False):
            return
        self.closing = True
        if getattr(self, "_refresh_after_id", None) is not None:
            with contextlib.suppress(tk.TclError, RuntimeError):
                self.after_cancel(self._refresh_after_id)
            self._refresh_after_id = None
        self._destroyed = True
        super().destroy()

    def _close_selected(self) -> None:
        selection = self.tree.selection()
        if selection:
            self.close_callback(selection[0])

    def _tile(self) -> None:
        result = self.tile_callback()
        if result.get("error"):
            messagebox.showwarning("Không thể xếp lưới", result["error"], parent=self)
        else:
            messagebox.showinfo(
                "Đã xếp lưới",
                f"Đã xếp {result['count']} cửa sổ theo lưới {result['columns']} × {result['rows']}.",
                parent=self,
            )


NO_CONTROL_PORT = (
    "Hồ sơ đang mở ở chế độ thường (không có cổng điều khiển). "
    "Hãy đóng rồi mở lại bằng “Mở kèm tự động hóa” hoặc qua API/MCP."
)


class BrowserWorker(threading.Thread):
    def __init__(self, profile: dict, proxy_item: dict, events: queue.Queue, debug_port: int | None = None):
        super().__init__(daemon=True, name=f"browser-{profile['id']}")
        self.profile = json.loads(json.dumps(profile))
        self.proxy_item = json.loads(json.dumps(proxy_item))
        self.events = events
        self.debug_port: int | None = int(debug_port) if debug_port else None
        self.ws_endpoint: str | None = None
        self.process_pid: int | None = None
        self.start_error: str | None = None
        self.ready_event = threading.Event()
        self.stop_event = threading.Event()
        self.workflow_queue: queue.Queue = queue.Queue()

    @property
    def can_automate(self) -> bool:
        """Workflows need a control port, or the Playwright session used for proxied profiles."""
        return bool(self.debug_port or core.build_proxy(self.proxy_item))

    @staticmethod
    def _probe_ws_endpoint(port: int | None, timeout: float = 4.0) -> str | None:
        if not port:
            return None
        deadline = time.time() + timeout
        url = f"http://127.0.0.1:{port}/json/version"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while time.time() < deadline:
            try:
                with opener.open(url, timeout=0.6) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    ws = data.get("webSocketDebuggerUrl")
                    if ws:
                        return str(ws)
            except Exception:
                time.sleep(0.15)
        return None

    def stop(self) -> None:
        self.stop_event.set()

    def submit_workflow(
        self,
        steps: list[dict],
        variables: dict[str, Any] | None = None,
        *,
        done_event: threading.Event | None = None,
        result_box: dict[str, Any] | None = None,
    ) -> None:
        self.workflow_queue.put({
            "steps": json.loads(json.dumps(steps)),
            "variables": json.loads(json.dumps(variables)) if variables else None,
            "done_event": done_event,
            "result_box": result_box,
        })

    def submit_workflow_sync(
        self,
        steps: list[dict],
        variables: dict[str, Any] | None = None,
        *,
        timeout: float = 60.0,
    ) -> dict[str, Any]:
        done = threading.Event()
        result_box: dict[str, Any] = {}
        self.submit_workflow(steps, variables=variables, done_event=done, result_box=result_box)
        if not done.wait(timeout=max(1.0, float(timeout))):
            raise TimeoutError(f"Workflow execution timed out after {timeout}s")
        return result_box

    @staticmethod
    def _close_standalone_browser(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        if os.name == "nt":
            user32 = ctypes.windll.user32
            target_pid = process.pid

            @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            def close_window(hwnd, _lparam):
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value == target_pid and user32.IsWindowVisible(hwnd):
                    user32.PostMessageW(hwnd, 0x0010, 0, 0)
                return True

            user32.EnumWindows(close_window, 0)
        try:
            process.wait(timeout=10)
            return
        except subprocess.TimeoutExpired:
            process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)

    @staticmethod
    def _normalize_ws_endpoint(ws: str | None, port: int | None) -> str | None:
        if not ws or not port:
            return ws
        parsed = urllib.parse.urlparse(str(ws))
        return f"ws://127.0.0.1:{int(port)}{parsed.path or ''}"

    def _run_standalone(self, profile_id: str, folder: Path) -> None:
        import duzk_engine

        info = core.resolve_browser_binary()
        binary = Path(info.get("binary_path") or "")
        if not binary.is_file():
            raise RuntimeError("Không tìm thấy lõi Chromium để mở hồ sơ.")
        core.sync_profile_bookmarks(folder, self.profile.get("bookmarks") or None)
        locale = self.profile.get("locale") or "vi-VN"
        timezone = self.profile.get("timezone") or "Asia/Ho_Chi_Minh"
        urls = core.safe_launch_urls(
            [self.profile.get("home_url"), *(self.profile.get("start_pages") or [])]
        )
        active_kind = str(info.get("kind") or duzk_engine.DEFAULT_ENGINE_KIND)
        adapter = duzk_engine.get_adapter(active_kind)
        command = [
            str(binary),
            f"--user-data-dir={folder}",
            "--no-first-run",
            "--no-default-browser-check",
            "--new-window",
            *core.secure_browser_args(self.profile["fingerprint_seed"], self.profile),
            *adapter.build_locale_timezone_args(locale, timezone),
        ]
        if os.name == "nt":
            command.extend([
                "--ignore-gpu-blocklist",
                "--disable-features=AutoDeElevate",
                "--edge-skip-compat-layer-relaunch",
            ])
        if self.debug_port:
            command.extend([
                f"--remote-debugging-port={self.debug_port}",
                "--remote-debugging-address=127.0.0.1",
            ])
        extension_paths = core.launch_extension_paths(self.profile)
        bridge_dir = duzk_engine.ensure_runtime_bridge_extension(
            folder,
            int(self.profile["fingerprint_seed"]),
            self.profile,
            engine_kind=active_kind,
        )
        if bridge_dir is not None:
            extension_paths = [str(bridge_dir), *extension_paths]
        if extension_paths:
            joined = ",".join(extension_paths)
            command.extend([f"--disable-extensions-except={joined}", f"--load-extension={joined}"])
        command.extend(urls)
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = subprocess.Popen(command, creationflags=creationflags)
        self.process_pid = int(process.pid)
        if self.debug_port:
            self.ws_endpoint = self._normalize_ws_endpoint(
                self._probe_ws_endpoint(self.debug_port), self.debug_port
            )
        self.ready_event.set()
        self.events.put(
            (
                "started",
                profile_id,
                {
                    "opened_at": datetime.now().isoformat(timespec="seconds"),
                    "debug_port": self.debug_port,
                    "ws_endpoint": self.ws_endpoint,
                },
            )
        )
        self.events.put(("log", profile_id, "Chế độ trình duyệt độc lập: tab mới chạy trực tiếp trong Chromium."))
        try:
            while not self.stop_event.wait(0.6):
                if process.poll() is not None:
                    break
                try:
                    payload = self.workflow_queue.get_nowait()
                except queue.Empty:
                    payload = None
                if not payload:
                    continue
                wf_steps = payload["steps"] if isinstance(payload, dict) else payload
                wf_vars = core.profile_workflow_variables(
                    self.profile, payload.get("variables") if isinstance(payload, dict) else None
                )
                done_event = payload.get("done_event") if isinstance(payload, dict) else None
                result_box = payload.get("result_box") if isinstance(payload, dict) else None
                wf_logs: list[str] = []

                def _log_step(msg: str) -> None:
                    wf_logs.append(msg)
                    self.events.put(("log", profile_id, msg))

                if self.debug_port:
                    try:
                        from playwright.sync_api import sync_playwright
                        import duzk_engine

                        with sync_playwright() as pw:
                            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{self.debug_port}")
                            try:
                                h_mode = str(self.profile.get("humanize_mode") or "default").strip().lower()
                                if h_mode in ("default", "careful"):
                                    with suppress(Exception):
                                        duzk_engine.humanize_browser(browser, human_preset=h_mode)
                                ctx = browser.contexts[0] if browser.contexts else browser.new_context()
                                active = ctx.pages[-1] if ctx.pages else ctx.new_page()
                                result = workflow_core.execute_playwright_workflow(
                                    active,
                                    wf_steps,
                                    on_log=_log_step,
                                    stop_event=self.stop_event,
                                    screenshot_dir=core.DATA_ROOT / "screenshots" / profile_id,
                                    variables=wf_vars,
                                )
                                if result.get("ok"):
                                    self.events.put(("log", profile_id, f"Đã hoàn tất quy trình {result.get('completed', len(wf_steps))} bước (CDP)"))
                                else:
                                    self.events.put(("log", profile_id, f"Quy trình dừng/lỗi: {result.get('error', '')}"))
                                if result_box is not None:
                                    result_box.update(result)
                                    result_box["logs"] = wf_logs
                            finally:
                                with suppress(Exception):
                                    browser.close()
                                if done_event is not None:
                                    done_event.set()
                        continue
                    except Exception as exc:
                        self.events.put(("log", profile_id, f"CDP workflow fallback ({exc})"))
                completed = 0
                skipped: list[str] = []
                for step in wf_steps:
                    if self.stop_event.is_set():
                        break
                    action = step.get("action")
                    if action in ("goto", "open_url"):
                        try:
                            url = core.normalize_url(
                                workflow_core.substitute_variables(step["url"], wf_vars)
                            )
                        except ValueError as exc:
                            skipped.append(str(action))
                            self.events.put(("log", profile_id, f"Bỏ qua URL không hợp lệ: {exc}"))
                            continue
                        subprocess.run(
                            [str(binary), f"--user-data-dir={folder}", url],
                            creationflags=creationflags,
                            timeout=15,
                            check=False,
                        )
                        completed += 1
                    elif action == "wait":
                        self.stop_event.wait(min(60.0, float(step.get("seconds", 3))))
                        completed += 1
                    else:
                        skipped.append(str(action))
                        self.events.put(
                            ("log", profile_id, f"Bỏ qua bước '{action}' (cần debug_port CDP hoặc Playwright).")
                        )
                if result_box is not None:
                    all_done = completed == len(wf_steps)
                    result_box.setdefault("ok", all_done)
                    result_box.setdefault("completed", completed)
                    if not all_done:
                        result_box.setdefault(
                            "error",
                            "Không chạy được bước: " + ", ".join(skipped) if skipped else "Quy trình bị dừng",
                        )
                    result_box.setdefault("total", len(wf_steps))
                    result_box["logs"] = wf_logs
                if done_event is not None:
                    done_event.set()
        finally:
            self._close_standalone_browser(process)

    def run(self) -> None:
        profile_id = self.profile["id"]
        context = None
        lock = core.ProfileLock(core.profile_folder(profile_id))
        try:
            self.events.put(("state", profile_id, {"state": "Kiểm tra"}))
            proxy = core.build_proxy(self.proxy_item)
            health = self.proxy_item.get("health", {})
            if proxy and (
                not health.get("ok")
                or not health.get("checked_at")
                or time.time()
                - datetime.fromisoformat(health["checked_at"]).timestamp()
                > 1800
            ):
                health = core.test_proxy(self.proxy_item)
                self.events.put(("health", profile_id, health))

            warnings = core.geo_warnings(self.profile, health) if proxy else []
            if warnings:
                self.events.put(("warning", profile_id, "\n".join(warnings)))

            lock.acquire()
            self.events.put(("state", profile_id, {"state": "Đang mở"}))
            if not proxy:
                self._run_standalone(profile_id, core.profile_folder(profile_id))
                return
            from duzk_engine import launch_persistent_context, pump_session

            folder = core.profile_folder(profile_id)
            core.sync_profile_bookmarks(folder, self.profile.get("bookmarks") or None)
            context = launch_persistent_context(
                folder,
                **core.build_profile_launch_kwargs(
                    self.profile, proxy, headless=False, debug_port=self.debug_port
                ),
            )
            page = context.pages[0] if context.pages else context.new_page()
            if self.debug_port:
                self.ws_endpoint = self._normalize_ws_endpoint(
                    self._probe_ws_endpoint(self.debug_port), self.debug_port
                )
            self.ready_event.set()
            self.events.put(
                (
                    "started",
                    profile_id,
                    {
                        "opened_at": datetime.now().isoformat(timespec="seconds"),
                        "debug_port": self.debug_port,
                        "ws_endpoint": self.ws_endpoint,
                    },
                )
            )
            urls = core.safe_launch_urls(
                [self.profile.get("home_url"), *(self.profile.get("start_pages") or [])]
            )
            for index, url in enumerate(urls):
                target = page if index == 0 else context.new_page()
                try:
                    target.goto(url, wait_until="domcontentloaded", timeout=30_000)
                except Exception as exc:
                    self.events.put(("log", profile_id, f"Không tải được {url}: {exc}"))

            while pump_session(context, self.stop_event, 0.6):
                try:
                    payload = self.workflow_queue.get_nowait()
                except queue.Empty:
                    payload = None
                if payload:
                    wf_steps = payload["steps"] if isinstance(payload, dict) else payload
                    wf_vars = core.profile_workflow_variables(
                        self.profile, payload.get("variables") if isinstance(payload, dict) else None
                    )
                    done_event = payload.get("done_event") if isinstance(payload, dict) else None
                    result_box = payload.get("result_box") if isinstance(payload, dict) else None
                    wf_logs: list[str] = []

                    def _log_ctx_step(msg: str) -> None:
                        wf_logs.append(msg)
                        self.events.put(("log", profile_id, msg))

                    try:
                        active = context.pages[-1]
                        result = workflow_core.execute_playwright_workflow(
                            active,
                            wf_steps,
                            on_log=_log_ctx_step,
                            stop_event=self.stop_event,
                            screenshot_dir=core.DATA_ROOT / "screenshots" / profile_id,
                            variables=wf_vars,
                        )
                        if result.get("ok"):
                            self.events.put(("log", profile_id, f"Đã hoàn tất quy trình {result.get('completed', len(wf_steps))} bước"))
                        else:
                            self.events.put(("log", profile_id, f"Quy trình dừng/lỗi: {result.get('error', '')}"))
                        if result_box is not None:
                            result_box.update(result)
                            result_box["logs"] = wf_logs
                    except Exception as exc:
                        self.events.put(("log", profile_id, f"Quy trình cục bộ gặp lỗi: {exc}"))
                        if result_box is not None:
                            result_box.update({"ok": False, "error": str(exc), "logs": wf_logs})
                    finally:
                        if done_event is not None:
                            done_event.set()
        except Exception as exc:
            self.start_error = str(exc)
            self.ready_event.set()
            core.audit(
                "browser.worker_traceback",
                profile_id=profile_id,
                profile_name=self.profile.get("name", ""),
                detail=traceback.format_exc()[-6000:],
                status="error",
            )
            self.events.put(("error", profile_id, str(exc)))
        finally:
            self.ready_event.set()
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
            lock.release()
            self.events.put(
                (
                    "stopped",
                    profile_id,
                    {"closed_at": datetime.now().isoformat(timespec="seconds")},
                )
            )


from dialogs_integrations import CloudSyncDialog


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
        global _ACTIVE_THEME_MANAGER
        _ACTIVE_THEME_MANAGER = self.theme_manager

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


def run_smoke_test() -> int:
    core.ensure_dirs()
    import geoip2.database
    import socksio

    assert geoip2.database is not None and socksio is not None
    with tempfile.TemporaryDirectory(prefix="cbm-core-smoke-") as temp_name:
        temp = Path(temp_name)
        store = core.ProfileStore(temp / "profiles.json")
        profile = store.upsert(
            {
                "name": "Kiểm tra",
                "platform": "Google",
                "group": "Test",
                "tags": ["smoke"],
                "home_url": core.normalize_url("example.com"),
            }
        )
        first_seed = profile["fingerprint_seed"]
        store.upsert({"id": profile["id"], "name": "Kiểm tra 2"})
        assert store.get(profile["id"])["fingerprint_seed"] == first_seed
        cloned = store.clone_config(profile["id"])
        assert cloned["fingerprint_seed"] != first_seed
        encrypted = core.protect_secret("secret")
        assert core.unprotect_secret(encrypted) == "secret"
        pin_hash = core.hash_profile_pin("123456")
        assert core.verify_profile_pin("123456", pin_hash)
        assert not core.verify_profile_pin("654321", pin_hash)
        proxy = {
            "proxy_server": core.normalize_proxy_server("127.0.0.1:8080"),
            "proxy_username": "demo",
            "proxy_password": encrypted,
        }
        assert core.build_proxy(proxy) == "http://demo:secret@127.0.0.1:8080"
        lock_folder = temp / "lock"
        with core.ProfileLock(lock_folder):
            try:
                with core.ProfileLock(lock_folder):
                    raise AssertionError("Lock thứ hai không được phép thành công")
            except RuntimeError:
                pass
    print(
        f"SMOKE TEST OK: {APP_NAME} {core.APP_VERSION}; "
        f"fixed-seed=OK; clone-seed=OK; DPAPI=OK; PIN=OK; lock=OK; geoip=OK; data={core.DATA_ROOT}"
    )
    return 0


def run_backup_smoke_test() -> int:
    core.ensure_dirs()
    with tempfile.TemporaryDirectory(prefix="cbm-backup-smoke-") as temp_name:
        temp = Path(temp_name)
        original_profile_root = core.PROFILE_ROOT
        original_backup_root = core.BACKUP_ROOT
        original_data_root = core.DATA_ROOT
        try:
            core.PROFILE_ROOT = temp / "profiles"
            core.BACKUP_ROOT = temp / "backups"
            core.DATA_ROOT = temp
            core.ensure_dirs()
            store = core.ProfileStore(temp / "profiles.json")
            profile = store.upsert({"name": "Backup Test"})
            folder = core.profile_folder(profile["id"])
            folder.mkdir(parents=True)
            (folder / "cookie-test.txt").write_text("session", encoding="utf-8")
            backup = core.backup_profile(profile, "abcdef-1234")
            batch = core.backup_profiles_batch([profile], "abcdef-1234")
            assert batch["ok"] == 1 and batch["failed"] == 0
            records = core.backup_records(backup_root=core.BACKUP_ROOT)
            assert len(records) == 2
            backup_record = next(record for record in records if record["file"] == backup.name)
            assert backup_record["profile_id"] == profile["id"]
            assert core.verify_backup_record(backup_record)["verified"] is True
            coverage = core.backup_coverage([profile], records)
            assert coverage[0]["status"] == "Đã sao lưu" and coverage[0]["count"] == 2
            store.remove(profile["id"])
            shutil.rmtree(folder)
            restored = core.restore_profile_backup(backup, "abcdef-1234", store)
            assert restored["fingerprint_seed"] == profile["fingerprint_seed"]
            assert (core.profile_folder(restored["id"]) / "cookie-test.txt").read_text() == "session"
            backup.write_bytes(backup.read_bytes() + b"tampered")
            assert core.verify_backup_record(backup_record)["status"] == "mismatch"
        finally:
            core.PROFILE_ROOT = original_profile_root
            core.BACKUP_ROOT = original_backup_root
            core.DATA_ROOT = original_data_root
    print(
        "BACKUP SMOKE TEST OK: AES-GCM=OK; restore=OK; fixed-seed=OK; "
        "batch=OK; index=OK; SHA256=OK; tamper-detected=OK; coverage=OK"
    )
    return 0


def run_safety_smoke_test() -> int:
    original_values = {
        "DATA_ROOT": core.DATA_ROOT,
        "PROFILE_ROOT": core.PROFILE_ROOT,
        "TRASH_ROOT": core.TRASH_ROOT,
        "BACKUP_ROOT": core.BACKUP_ROOT,
        "AUTO_BACKUP_ROOT": core.AUTO_BACKUP_ROOT,
        "CONFIG_FILE": core.CONFIG_FILE,
        "PROXY_FILE": core.PROXY_FILE,
        "AUDIT_FILE": core.AUDIT_FILE,
    }
    with tempfile.TemporaryDirectory(prefix="cbm-safety-smoke-") as temp_name:
        temp = Path(temp_name)
        try:
            core.DATA_ROOT = temp
            core.PROFILE_ROOT = temp / "profiles"
            core.TRASH_ROOT = temp / "trash"
            core.BACKUP_ROOT = temp / "backups"
            core.AUTO_BACKUP_ROOT = core.BACKUP_ROOT / "config-snapshots"
            core.CONFIG_FILE = temp / "profiles.json"
            core.PROXY_FILE = temp / "proxies.json"
            core.AUDIT_FILE = temp / "activity.jsonl"
            core.ensure_dirs()
            store = core.ProfileStore(core.CONFIG_FILE)
            profile = store.upsert({"name": "Safety Test", "pin_hash": core.hash_profile_pin("1234")})
            folder = core.profile_folder(profile["id"])
            folder.mkdir(parents=True)
            (folder / "session.txt").write_text("preserved", encoding="utf-8")
            trash_folder = core.move_profile_to_trash(profile)
            store.remove(profile["id"])
            assert len(core.list_trash()) == 1
            restored = core.restore_from_trash(str(trash_folder), store)
            assert core.verify_profile_pin("1234", restored["pin_hash"])
            assert (core.profile_folder(restored["id"]) / "session.txt").read_text() == "preserved"
            core.audit("safety.test", profile_id=restored["id"], profile_name=restored["name"])
            assert core.read_audit(10)[0]["action"] == "safety.test"
            snapshot = core.create_config_snapshot(force=True)
            assert snapshot and snapshot.exists()
        finally:
            for key, value in original_values.items():
                setattr(core, key, value)
    print("SAFETY SMOKE TEST OK: trash-restore=OK; PIN=OK; audit=OK; snapshot=OK")
    return 0


def run_browser_smoke_test() -> int:
    core.ensure_dirs()
    from duzk_engine import launch_persistent_context

    with tempfile.TemporaryDirectory(prefix="browser-smoke-", dir=core.DATA_ROOT) as temp:
        seed = core.new_seed()
        context = launch_persistent_context(
            temp,
            headless=True,
            stealth_args=False,
            chromium_sandbox=True,
            locale="vi-VN",
            timezone="Asia/Ho_Chi_Minh",
            args=core.secure_browser_args(seed),
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            response = page.goto("https://example.com", wait_until="domcontentloaded", timeout=30_000)
            assert response is not None and response.status == 200
            assert page.title() == "Example Domain"
            assert page.evaluate("navigator.webdriver") is False
            version_page = context.new_page()
            version_page.goto("chrome://version", wait_until="domcontentloaded", timeout=15_000)
            command_info = version_page.locator("body").inner_text()
            assert "--no-sandbox" not in command_info
            assert f"--fingerprint={seed}" in command_info
            assert "--disable-quic" in command_info
        finally:
            context.close()
    print(f"BROWSER SMOKE TEST OK: HTTP 200; webdriver=False; sandbox=True; quic=False; fixed-seed={seed}")
    return 0


def run_team_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="cbm-team-smoke-") as temp_name:
        store = team.TeamStore(Path(temp_name) / "team.db")
        secret = team.generate_totp_secret()
        recovery_codes = team.generate_recovery_codes()
        admin = store.create_user(
            username="admin",
            display_name="Administrator",
            password="StrongPass123",
            role="admin",
            totp_secret=secret,
            totp_enabled=True,
            recovery_codes=recovery_codes,
        )
        assert admin["role"] == "admin"
        try:
            store.authenticate("admin", "StrongPass123")
            raise AssertionError("Admin phải cần mã 2FA")
        except team.NeedsTOTP:
            pass
        authenticated = store.authenticate(
            "admin",
            "StrongPass123",
            team.totp_code(secret),
        )
        assert store.can(authenticated, "users.manage")
        recovery_login = store.authenticate("admin", "StrongPass123", recovery_codes[0])
        assert recovery_login["used_recovery_code"]
        assert store.recovery_code_count(admin["id"]) == len(recovery_codes) - 1
        try:
            store.authenticate("admin", "StrongPass123", recovery_codes[0])
            raise AssertionError("Mã khôi phục không được dùng lại")
        except team.AuthError:
            pass
        operator = store.create_user(
            username="operator1",
            display_name="Operator",
            password="OperatorPass123",
            role="operator",
            must_change_password=True,
        )
        assert operator["must_change_password"]
        store.change_password(operator["id"], "OperatorPass123", "NewOperatorPass456")
        operator = store.authenticate("operator1", "NewOperatorPass456")
        assert not operator["must_change_password"]
        assert store.can(operator, "profile.open")
        assert not store.can(operator, "profile.delete")
        store.set_assignments(operator["id"], ["profile-a", "profile-b"])
        assert store.assignments_for(operator["id"]) == {"profile-a", "profile-b"}
        for _index in range(team.MAX_FAILED_ATTEMPTS):
            try:
                store.authenticate("operator1", "WrongPassword1")
            except team.AuthError:
                pass
        try:
            store.authenticate("operator1", "NewOperatorPass456")
            raise AssertionError("Tài khoản phải bị khóa sau nhiều lần sai")
        except team.AuthError as exc:
            assert "tạm khóa" in str(exc)
    print(
        "TEAM SMOKE TEST OK: scrypt=OK; TOTP=OK; recovery-once=OK; "
        "forced-password-change=OK; lockout=OK; RBAC=OK; assignments=OK"
    )
    return 0


def run_bulk_profile_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="cbm-bulk-smoke-") as temp_name:
        temp = Path(temp_name)
        proxy_store = core.ProxyStore(temp / "proxies.json")
        proxy = proxy_store.upsert(
            {
                "name": "Proxy VN 01",
                "proxy_server": "http://127.0.0.1:8080",
                "proxy_username": "demo",
                "proxy_password": core.protect_secret("do-not-export"),
            }
        )
        csv_path = temp / "profiles.csv"
        csv_path.write_text(
            "name,platform,group,tags,home_url,start_pages,proxy_name,pinned,notes\n"
            'Facebook A,Facebook,Shop,"social,shop",facebook.com,'
            "business.facebook.com,Proxy VN 01,yes,Primary\n"
            "Broken,,,,,not a url,Missing Proxy,,\n",
            encoding="utf-8-sig",
        )
        valid, errors = core.parse_profile_csv(csv_path, proxy_store.proxies, set())
        assert len(valid) == 1 and len(errors) == 1
        assert valid[0]["data"]["proxy_id"] == proxy["id"]
        profile_store = core.ProfileStore(temp / "profiles.json")
        created = profile_store.create_many([entry["data"] for entry in valid])
        assert len(created) == 1 and created[0]["fingerprint_seed"]
        export_path = temp / "inventory.csv"
        assert core.export_profile_inventory(
            export_path,
            profile_store.profiles,
            proxy_store.proxies,
        ) == 1
        exported = export_path.read_text(encoding="utf-8-sig")
        assert "Facebook A" in exported
        assert "do-not-export" not in exported
        assert "fingerprint_seed" not in exported
    print("BULK PROFILE SMOKE TEST OK: preview=OK; validation=OK; import=OK; safe-export=OK")
    return 0


def run_proxy_batch_smoke_test() -> int:
    active = 0
    peak = 0
    lock = threading.Lock()
    reports: list[tuple[str, bool]] = []
    items = [
        {
            "id": f"proxy-{index}",
            "name": f"Proxy {index}",
            "proxy_server": f"http://127.0.0.1:{8000 + index}",
        }
        for index in range(6)
    ]

    def fake_tester(item: dict) -> dict:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.02)
            index = int(item["id"].split("-")[-1])
            if index % 2:
                raise RuntimeError("offline")
            return {
                "ok": True,
                "checked_at": datetime.now().isoformat(timespec="seconds"),
                "ip": f"203.0.113.{index + 1}",
                "country_code": "VN",
                "latency_ms": 50 + index,
                "error": "",
            }
        finally:
            with lock:
                active -= 1

    summary = core.test_proxies_batch(
        items,
        max_workers=2,
        tester=fake_tester,
        on_result=lambda item_id, result, _summary: reports.append(
            (item_id, bool(result.get("ok")))
        ),
    )
    assert summary == {"total": 6, "ok": 3, "failed": 3}
    assert len(reports) == 6 and peak <= 2
    print("PROXY BATCH SMOKE TEST OK: concurrency<=2; progress=6; good=3; failed=3")
    return 0


def run_bulk_organizer_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="cbm-organizer-smoke-") as temp_name:
        store = core.ProfileStore(Path(temp_name) / "profiles.json")
        first = store.upsert(
            {"name": "Account A", "group": "Cũ", "tags": ["shop"], "pinned": False}
        )
        second = store.upsert(
            {"name": "Account B", "group": "Cũ", "tags": ["email"], "pinned": False}
        )
        seeds = {
            first["id"]: first["fingerprint_seed"],
            second["id"]: second["fingerprint_seed"],
        }
        updated = store.bulk_update_metadata(
            [first["id"], second["id"]],
            group="Khách hàng",
            add_tags=["Ưu tiên", "shop"],
            apply_proxy=True,
            proxy_id="proxy-demo",
            pinned=True,
        )
        assert len(updated) == 2
        for profile in updated:
            assert profile["fingerprint_seed"] == seeds[profile["id"]]
            assert profile["group"] == "Khách hàng"
            assert profile["proxy_id"] == "proxy-demo"
            assert profile["pinned"] is True
            assert "Ưu tiên" in profile["tags"]
            assert len({tag.casefold() for tag in profile["tags"]}) == len(profile["tags"])
    print("BULK ORGANIZER SMOKE TEST OK: metadata=OK; tags-dedup=OK; fixed-seed=OK")
    return 0


def run_preflight_smoke_test() -> int:
    checked_now = datetime(2026, 7, 28, 12, 0, 0)
    proxies = [
        {
            "id": "proxy-ready",
            "name": "Proxy Ready",
            "proxy_server": "http://127.0.0.1:8101",
            "health": {
                "ok": True,
                "checked_at": "2026-07-28T11:30:00",
                "ip": "203.0.113.10",
                "country_code": "VN",
                "timezone": "Asia/Ho_Chi_Minh",
                "suggested_locale": "vi-VN",
                "error": "",
            },
        },
        {
            "id": "proxy-stale",
            "name": "Proxy Stale",
            "proxy_server": "http://127.0.0.1:8102",
            "health": {
                "ok": True,
                "checked_at": "2026-07-26T08:00:00",
                "ip": "203.0.113.11",
                "country_code": "US",
                "timezone": "America/New_York",
                "suggested_locale": "en-US",
                "error": "",
            },
        },
        {
            "id": "proxy-shared",
            "name": "Proxy Shared",
            "proxy_server": "http://127.0.0.1:8103",
            "health": {
                "ok": True,
                "checked_at": "2026-07-28T11:40:00",
                "ip": "203.0.113.12",
                "country_code": "SG",
                "timezone": "Asia/Singapore",
                "suggested_locale": "en-SG",
                "error": "",
            },
        },
    ]
    profiles = [
        {
            **core.default_profile(),
            "id": "profile-ready",
            "name": "Ready",
            "proxy_id": "proxy-ready",
        },
        {
            **core.default_profile(),
            "id": "profile-stale",
            "name": "Stale",
            "proxy_id": "proxy-stale",
        },
        {
            **core.default_profile(),
            "id": "profile-missing",
            "name": "Missing",
            "proxy_id": "proxy-missing",
        },
        {
            **core.default_profile(),
            "id": "profile-shared-a",
            "name": "Shared A",
            "proxy_id": "proxy-shared",
        },
        {
            **core.default_profile(),
            "id": "profile-shared-b",
            "name": "Shared B",
            "proxy_id": "proxy-shared",
        },
    ]
    seeds = {profile["id"]: profile["fingerprint_seed"] for profile in profiles}
    info = {"binary": {"installed": True}, "disk_free_gb": 20}
    result = core.preflight_profiles(profiles, proxies, system_info=info, now=checked_now)
    reports = {report["profile_id"]: report for report in result["reports"]}
    assert {
        key: result[key]
        for key in ("total", "ready", "attention", "blocked")
    } == {"total": 5, "ready": 1, "attention": 3, "blocked": 1}
    assert reports["profile-ready"]["status"] == "Sẵn sàng"
    assert reports["profile-missing"]["status"] == "Không nên mở"
    assert any(
        issue["code"] == "proxy_stale"
        for issue in reports["profile-stale"]["issues"]
    )
    assert all(
        any(issue["code"] == "proxy_shared" for issue in reports[profile_id]["issues"])
        for profile_id in ("profile-shared-a", "profile-shared-b")
    )
    assert seeds == {profile["id"]: profile["fingerprint_seed"] for profile in profiles}
    print(
        "PREFLIGHT SMOKE TEST OK: ready=1; attention=3; blocked=1; "
        "stale-proxy=OK; shared-proxy=OK; read-only=OK"
    )
    return 0


def run_resource_guard_smoke_test() -> int:
    ready = core.resource_guard(
        1,
        {
            "total_gb": 32.0,
            "available_gb": 12.0,
            "used_percent": 62.0,
            "cpu_count": 16,
        },
    )
    warning = core.resource_guard(
        1,
        {
            "total_gb": 8.0,
            "available_gb": 3.0,
            "used_percent": 63.0,
            "cpu_count": 8,
        },
    )
    blocked = core.resource_guard(
        0,
        {
            "total_gb": 8.0,
            "available_gb": 0.5,
            "used_percent": 97.0,
            "cpu_count": 8,
        },
    )
    assert ready["level"] == "ready" and ready["recommended_profiles"] == 8
    assert warning["level"] == "warning" and warning["recommended_profiles"] == 1
    assert blocked["level"] == "blocked"

    profile = {**core.default_profile(), "id": "memory-test", "name": "Memory Test"}
    report = core.preflight_profile(
        profile,
        [],
        [profile],
        system_info={
            "binary": {"installed": True},
            "disk_free_gb": 10,
            "resources": blocked,
        },
    )
    assert report["status"] == "Không nên mở"
    assert any(issue["code"] == "memory_critical" for issue in report["issues"])
    print(
        "RESOURCE GUARD SMOKE TEST OK: ready=OK; concurrency-warning=OK; "
        "low-memory-block=OK; preflight-integration=OK"
    )
    return 0


def run_data_health_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="cbm-data-health-") as temp_name:
        temp = Path(temp_name)
        profile_root = temp / "profiles"
        snapshot_root = temp / "snapshots"
        profile_root.mkdir()
        snapshot_root.mkdir()
        first_id = str(uuid.uuid4())
        second_id = str(uuid.uuid4())
        orphan_id = str(uuid.uuid4())
        (profile_root / first_id).mkdir()
        (profile_root / orphan_id).mkdir()

        class FakeStore:
            def __init__(self):
                self.saved = 0
                self.profiles = [
                    {
                        **core.default_profile(),
                        "id": first_id,
                        "name": "Tài khoản A",
                        "proxy_id": "proxy-missing",
                        "fingerprint_seed": 22222,
                    },
                    {
                        **core.default_profile(),
                        "id": second_id,
                        "name": "Tài khoản A",
                        "fingerprint_seed": 22222,
                    },
                ]

            def get(self, profile_id):
                return next(
                    (profile for profile in self.profiles if profile["id"] == profile_id),
                    None,
                )

            def save(self):
                self.saved += 1

        class FakeProxyStore:
            proxies = []

        store = FakeStore()
        report = core.data_health_report(
            store,
            FakeProxyStore(),
            profile_root=profile_root,
            snapshot_root=snapshot_root,
            data_root=temp,
            now=datetime(2026, 7, 28, 12, 0, 0),
        )
        codes = {issue["code"] for issue in report["issues"]}
        assert {
            "missing_profile_folder",
            "missing_proxy_reference",
            "duplicate_profile_name",
            "duplicate_fingerprint_seed",
            "orphan_profile_folder",
            "missing_config_snapshot",
        }.issubset(codes)
        assert report["critical"] == 1
        assert report["repairable"] == 3
        snapshot = snapshot_root / "config-test.zip"

        def create_snapshot():
            snapshot.write_bytes(b"snapshot")
            return snapshot

        repaired = core.repair_data_health(
            report,
            store,
            profile_root=profile_root,
            snapshot_creator=create_snapshot,
        )
        assert repaired["count"] == 3
        assert (profile_root / second_id).is_dir()
        assert store.get(first_id)["proxy_id"] == ""
        assert store.get(first_id)["fingerprint_seed"] == 22222
        assert store.get(second_id)["fingerprint_seed"] == 22222
        assert (profile_root / orphan_id).is_dir()
        assert snapshot.exists() and store.saved == 1
    print(
        "DATA HEALTH SMOKE TEST OK: scan=OK; snapshot-first=OK; "
        "safe-repair=OK; fingerprint-untouched=OK; orphan-preserved=OK"
    )
    return 0


def run_reliability_smoke_test() -> int:
    original_values = {
        "DATA_ROOT": core.DATA_ROOT,
        "PROFILE_ROOT": core.PROFILE_ROOT,
        "BACKUP_ROOT": core.BACKUP_ROOT,
        "AUTO_BACKUP_ROOT": core.AUTO_BACKUP_ROOT,
        "BROWSER_UPDATE_ROOT": core.BROWSER_UPDATE_ROOT,
        "EXPORT_ROOT": core.EXPORT_ROOT,
        "CONFIG_FILE": core.CONFIG_FILE,
        "PROXY_FILE": core.PROXY_FILE,
        "AUDIT_FILE": core.AUDIT_FILE,
    }
    with tempfile.TemporaryDirectory(prefix="cbm-reliability-") as temp_name:
        temp = Path(temp_name)
        try:
            core.DATA_ROOT = temp
            core.PROFILE_ROOT = temp / "profiles"
            core.BACKUP_ROOT = temp / "backups"
            core.AUTO_BACKUP_ROOT = core.BACKUP_ROOT / "config-snapshots"
            core.BROWSER_UPDATE_ROOT = core.BACKUP_ROOT / "browser-updates"
            core.EXPORT_ROOT = temp / "exports"
            core.CONFIG_FILE = temp / "profiles.json"
            core.PROXY_FILE = temp / "proxies.json"
            core.AUDIT_FILE = temp / "activity.jsonl"
            core.ensure_dirs()

            resilient_path = temp / "resilient.json"
            resilient = core.JsonStore(resilient_path, "items")
            resilient.items = [{"id": "first"}]
            resilient.save()
            resilient.items = [{"id": "second"}]
            resilient.save()
            resilient_path.write_text("{broken", encoding="utf-8")
            recovered = core.JsonStore(resilient_path, "items")
            assert recovered.items == [{"id": "first"}]
            assert recovered.recovery_event["status"] == "restored"
            assert list(temp.glob("resilient.corrupt-*.json"))

            unrecoverable_path = temp / "unrecoverable.json"
            unrecoverable_path.write_text("{broken", encoding="utf-8")
            unrecoverable = core.JsonStore(unrecoverable_path, "items")
            assert unrecoverable.items == []
            assert unrecoverable.recovery_event["status"] == "empty"

            lock_path = temp / "instance.lock"
            first_lock = core.AppInstanceLock(lock_path)
            second_lock = core.AppInstanceLock(lock_path)
            first_lock.acquire()
            try:
                try:
                    second_lock.acquire()
                    raise AssertionError("Phiên app thứ hai không được phép lấy khóa.")
                except RuntimeError:
                    pass
            finally:
                first_lock.release()
            second_lock.acquire()
            second_lock.release()

            store = core.ProfileStore(core.CONFIG_FILE)
            profile = store.upsert(
                {
                    "name": "SECRET_PROFILE_NAME",
                    "notes": "SECRET_COOKIE_VALUE",
                }
            )
            core.profile_folder(profile["id"]).mkdir(parents=True)
            proxy_store = core.ProxyStore(core.PROXY_FILE)
            proxy_store.upsert(
                {
                    "name": "SECRET_PROXY_NAME",
                    "proxy_server": "http://secret-proxy.invalid:8080",
                }
            )
            core.create_config_snapshot(force=True)
            core.audit(
                "reliability.test",
                profile_name="SECRET_PROFILE_NAME",
                detail="SECRET_COOKIE_VALUE",
            )
            readiness = core.startup_readiness(store, proxy_store)
            assert readiness["total"] == 6
            bundle = core.create_support_bundle(
                store,
                proxy_store,
                export_root=core.EXPORT_ROOT,
            )
            with zipfile.ZipFile(bundle) as archive:
                diagnostic_text = archive.read("diagnostics.json").decode("utf-8")
                assert "README.txt" in archive.namelist()
            for secret in (
                "SECRET_PROFILE_NAME",
                "SECRET_COOKIE_VALUE",
                "SECRET_PROXY_NAME",
                "secret-proxy.invalid",
            ):
                assert secret not in diagnostic_text
        finally:
            for key, value in original_values.items():
                setattr(core, key, value)
    print(
        "RELIABILITY SMOKE TEST OK: single-instance=OK; json-backup=OK; "
        "auto-recovery=OK; readiness=OK; support-bundle-redaction=OK"
    )
    return 0


def run_safe_update_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="cbm-safe-update-") as temp_name:
        temp = Path(temp_name)
        cache = temp / "cache"
        records = temp / "records"
        platform_tag = "windows-x64"
        base_version = "146.0.0.0"
        new_version = "147.0.0.0"

        def make_binary(version: str, payload: bytes) -> Path:
            folder = cache / f"chromium-{version}"
            folder.mkdir(parents=True, exist_ok=True)
            binary = folder / "chrome.exe"
            binary.write_bytes(payload)
            return binary

        make_binary(base_version, b"old-engine")
        marker = cache / f"latest_version_{platform_tag}"

        def info_getter() -> dict:
            version = marker.read_text(encoding="utf-8").strip() if marker.exists() else base_version
            return {
                "version": version,
                "tier": "free",
                "bundled_version": base_version,
                "platform": platform_tag,
                "binary_path": str(cache / f"chromium-{version}" / "chrome.exe"),
                "installed": True,
                "cache_dir": str(cache / f"chromium-{version}"),
            }

        def updater() -> str:
            make_binary(new_version, b"new-engine")
            marker.write_text(new_version, encoding="utf-8")
            return new_version

        verified = core.safe_browser_update(
            updater=updater,
            validator=lambda version: {"ok": version == new_version, "webdriver": False},
            info_getter=info_getter,
            cache_root=cache,
            record_root=records,
        )
        assert verified["status"] == "verified"
        assert verified["after"]["version"] == new_version
        assert verified["before"]["sha256"] == core.sha256_file(
            cache / f"chromium-{base_version}" / "chrome.exe"
        )
        assert marker.read_text(encoding="utf-8") == new_version

        rolled = core.rollback_browser_update(
            verified,
            validator=lambda version: {"ok": version == base_version},
            cache_root=cache,
        )
        assert rolled["status"] == "manual_rollback"
        assert not marker.exists()
        assert info_getter()["version"] == base_version

        def failing_updater() -> str:
            make_binary(new_version, b"new-engine-2")
            marker.write_text(new_version, encoding="utf-8")
            return new_version

        failed = core.safe_browser_update(
            updater=failing_updater,
            validator=lambda _version: (_ for _ in ()).throw(RuntimeError("launch failed")),
            info_getter=info_getter,
            cache_root=cache,
            record_root=records,
        )
        assert failed["status"] == "rolled_back"
        assert "launch failed" in failed["error"]
        assert not marker.exists()
        assert len(core.browser_update_records(records)) == 2
    print(
        "SAFE UPDATE SMOKE TEST OK: snapshot=OK; hash=OK; launch-check=OK; "
        "auto-rollback=OK; manual-rollback=OK; profiles-untouched=OK"
    )
    return 0


def run_session_recovery_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="cbm-session-recovery-") as temp_name:
        path = Path(temp_name) / "runtime-session.json"
        first = core.RuntimeJournal(path)
        assert first.begin_session() == []
        first.mark_active("profile-a")
        first.mark_active("profile-b")
        first.mark_active("profile-a")

        after_crash = core.RuntimeJournal(path)
        assert after_crash.begin_session() == ["profile-a", "profile-b"]
        assert after_crash.state["clean_shutdown"] is False
        assert after_crash.state["active_profile_ids"] == []
        after_crash.mark_active("profile-a")
        after_crash.mark_inactive("profile-a")
        after_crash.mark_clean()

        clean_restart = core.RuntimeJournal(path)
        assert clean_restart.begin_session() == []
        clean_restart.mark_clean()
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["clean_shutdown"] is True
        assert payload["active_profile_ids"] == []
    print(
        "SESSION RECOVERY SMOKE TEST OK: crash-detected=OK; dedupe=OK; "
        "inactive=OK; clean-shutdown=OK; atomic-json=OK"
    )
    return 0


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


def run_v6_smoke_test() -> int:
    with tempfile.TemporaryDirectory(prefix="duzk-v6-") as temp_dir:
        temp = Path(temp_dir)
        template = temp / "template.xlsx"
        core.create_profile_template_xlsx(template)
        valid, errors = core.parse_profile_file(template, [], set())
        assert len(valid) == 1 and not errors
        assert valid[0]["data"]["name"] == "Gmail cá nhân"

        inventory = temp / "inventory.xlsx"
        profile = core.default_profile()
        profile.update({"name": "Hồ sơ kiểm thử", "notes": "Tiếng Việt"})
        assert core.export_profile_inventory(inventory, [profile], []) == 1
        exported = core.read_xlsx_dicts(inventory)
        assert exported[0]["name"] == "Hồ sơ kiểm thử"
        assert "fingerprint_seed" not in exported[0]

        steps, workflow_errors = core.parse_safe_workflow(
            "mở https://example.com\nchờ 2 giây\ncuộn xuống 800\nquay lại"
        )
        assert len(steps) == 4 and not workflow_errors
        blocked, blocked_errors = core.parse_safe_workflow("like và follow hàng loạt")
        assert not blocked and blocked_errors

        duplicate = json.loads(json.dumps(profile))
        duplicate["id"] = str(uuid.uuid4())
        duplicate["name"] = "Hồ sơ trùng seed"
        report = core.fingerprint_consistency_report([profile, duplicate], [])
        assert report["warnings"] == 2
        assert all(not item["seed_unique"] for item in report["items"])
    print("V6 SMOKE TEST OK: xlsx=OK; workflow-safe=OK; fingerprint-report=OK")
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
