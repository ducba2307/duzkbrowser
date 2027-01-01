"""Dialogs for checks, backup, recovery, updates, trash and activity."""

from __future__ import annotations

import contextlib
import os
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk

from ui_shared import _status_fg, _theme_dialog, _theme_palette, friendly_time
import manager_core as core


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
