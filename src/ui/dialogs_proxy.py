"""Proxy dialogs: list, edit and sticky proxy builder."""

from __future__ import annotations

import contextlib
import queue
import threading
import tkinter as tk
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import manager_core as core
from ui_shared import _theme_dialog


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
