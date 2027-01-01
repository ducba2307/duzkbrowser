"""Sign-in, password, 2FA enrolment and team member dialogs."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from ui_shared import _status_fg, _theme_dialog
import manager_core as core
import team_core as team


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
