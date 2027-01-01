"""Automation dialogs: workflow editor, window synchroniser and 2FA codes."""

from __future__ import annotations

import contextlib
import json
import threading
import time
import tkinter as tk
import uuid
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from ui_shared import (
    _default_profile_sort_key,
    _safe_unprotect_secret,
    _status_fg,
    _theme_dialog,
)
import account_vault
import automation_scheduler
import manager_core as core
import synchronizer
import workflow_core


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
        ttk.Button(btn_row, text="Nhân bản", command=self._duplicate_selected).pack(side="left", padx=(6, 0))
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
