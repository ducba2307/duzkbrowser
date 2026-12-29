"""Integration dialogs extracted from app.py: LocalAPIDialog, ExtensionLibraryDialog & CloudSyncDialog."""

from __future__ import annotations

import contextlib
from contextlib import suppress
from datetime import datetime
import json
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
import urllib.error
import urllib.request

import api_server
import duzk_mcp_server
import extensions_core
import manager_core as core
import mcp_config_writer
import sync_core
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


class LocalAPIDialog(tk.Toplevel):
    _MCP_CLIENT_OPTIONS: tuple[tuple[str, str], ...] = (
        ("Antigravity", "antigravity"),
        ("Cursor", "cursor"),
        ("Claude Desktop", "claude_desktop"),
        ("Project .mcp.json", "claude_code"),
    )

    def __init__(self, parent, get_server_fn, start_fn, stop_fn):
        super().__init__(parent)
        self.get_server_fn = get_server_fn
        self.start_fn = start_fn
        self.stop_fn = stop_fn
        self.api_cfg = core.load_api_config()
        self.title("Local REST API & AI Agent (MCP)")
        self.geometry("740x780")
        self.minsize(680, 680)
        self.resizable(True, True)
        self.transient(parent)

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)

        # Pack bottom footer BEFORE expandable endpoints box so action buttons never clip
        footer = ttk.Frame(shell)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Button(footer, text="Đóng", command=self.destroy).pack(side="right")

        ttk.Label(shell, text="Local REST API & AI Agent (MCP)", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Kết nối AI Agents (Antigravity, Claude, Cursor, Playwright, n8n) qua MCP Server hoặc HTTP Bearer Token.",
            style="Muted.TLabel",
            wraplength=680,
        ).pack(anchor="w", pady=(4, 10))

        form = ttk.Frame(shell)
        form.pack(fill="x", pady=(0, 8))
        ttk.Label(form, text="Port (127.0.0.1):").pack(side="left")
        srv = self.get_server_fn()
        default_port = srv.port if srv else self.api_cfg.get("port", api_server.DEFAULT_PORT)
        self.port_var = tk.StringVar(value=str(default_port))
        self.port_entry = ttk.Entry(form, textvariable=self.port_var, width=10)
        self.port_entry.pack(side="left", padx=(8, 12))
        self.toggle_btn = ttk.Button(form, text="Bật API", style="Accent.TButton", command=self._toggle)
        self.toggle_btn.pack(side="left")

        self.status_var = tk.StringVar()
        ttk.Label(shell, textvariable=self.status_var, font=("Segoe UI Semibold", 10)).pack(anchor="w", pady=(4, 6))

        url_row = ttk.Frame(shell)
        url_row.pack(fill="x", pady=(0, 8))
        self.url_var = tk.StringVar()
        ttk.Entry(url_row, textvariable=self.url_var, state="readonly").pack(side="left", fill="x", expand=True)
        ttk.Button(url_row, text="Sao chép URL", command=self._copy_url).pack(side="left", padx=(8, 0))

        tok_row = ttk.Frame(shell)
        tok_row.pack(fill="x", pady=(0, 8))
        ttk.Label(tok_row, text="Bearer Token:").pack(side="left")
        self.token_var = tk.StringVar(value=self.api_cfg.get("token", ""))
        ttk.Entry(tok_row, textvariable=self.token_var, state="readonly").pack(side="left", fill="x", expand=True, padx=(8, 8))
        ttk.Button(tok_row, text="Sao chép Token", command=self._copy_token).pack(side="left")
        ttk.Button(tok_row, text="Tạo lại Token", command=self._rotate_token).pack(side="left", padx=(6, 0))

        self.auto_start_var = tk.BooleanVar(value=bool(self.api_cfg.get("auto_start", False)))
        ttk.Checkbutton(
            shell,
            text="Tự động bật Local API khi mở ứng dụng",
            variable=self.auto_start_var,
            command=self._save_prefs,
        ).pack(anchor="w", pady=(2, 2))

        self.allow_pin_var = tk.BooleanVar(value=bool(self.api_cfg.get("allow_pin_locked", False)))
        ttk.Checkbutton(
            shell,
            text="Cho phép API mở các hồ sơ đang khóa PIN (không khuyến nghị)",
            variable=self.allow_pin_var,
            command=self._save_prefs,
        ).pack(anchor="w", pady=(0, 8))

        mcp_box = ttk.LabelFrame(shell, text="AI Agent — MCP Server (stdio & Streamable HTTP 2026)", padding=10)
        mcp_box.pack(fill="x", pady=(0, 8))
        mcp_cfg = self._build_mcp_config()
        srv_cfg = mcp_cfg["mcpServers"]["duzkbrowser"]
        mcp_cmd_text = f"{srv_cfg['command']} {' '.join(srv_cfg['args'])}"
        self.mcp_cmd_var = tk.StringVar(value=mcp_cmd_text)
        mcp_row = ttk.Frame(mcp_box)
        mcp_row.pack(fill="x")
        ttk.Entry(mcp_row, textvariable=self.mcp_cmd_var, state="readonly").pack(side="left", fill="x", expand=True)
        ttk.Button(
            mcp_row,
            text="Sao chép MCP stdio (JSON)",
            style="Accent.TButton",
            command=self._copy_mcp_config,
        ).pack(side="left", padx=(8, 0))

        self.mcp_http_url_var = tk.StringVar()
        http_row = ttk.Frame(mcp_box)
        http_row.pack(fill="x", pady=(6, 0))
        ttk.Label(http_row, text="Streamable HTTP:").pack(side="left")
        ttk.Entry(http_row, textvariable=self.mcp_http_url_var, state="readonly").pack(side="left", fill="x", expand=True, padx=(6, 0))
        ttk.Button(
            http_row,
            text="Sao chép MCP HTTP (JSON)",
            command=self._copy_mcp_http_config,
        ).pack(side="left", padx=(8, 0))

        install_row = ttk.Frame(mcp_box)
        install_row.pack(fill="x", pady=(8, 0))
        ttk.Label(install_row, text="Client:").pack(side="left")
        self.mcp_client_var = tk.StringVar(value=self._MCP_CLIENT_OPTIONS[0][0])
        self.mcp_client_combo = ttk.Combobox(
            install_row,
            textvariable=self.mcp_client_var,
            values=[lbl for lbl, _ in self._MCP_CLIENT_OPTIONS],
            state="readonly",
            width=18,
        )
        self.mcp_client_combo.pack(side="left", padx=(6, 8))
        ttk.Label(install_row, text="Transport:").pack(side="left")
        self.mcp_transport_var = tk.StringVar(value="stdio")
        self.mcp_transport_combo = ttk.Combobox(
            install_row,
            textvariable=self.mcp_transport_var,
            values=["stdio", "http"],
            state="readonly",
            width=8,
        )
        self.mcp_transport_combo.pack(side="left", padx=(6, 8))
        self.install_mcp_btn = ttk.Button(
            install_row,
            text="Cài đặt MCP vào Client",
            style="Primary.TButton",
            command=self._install_mcp_to_client,
        )
        self.install_mcp_btn.pack(side="left")

        self.mcp_target_path_var = tk.StringVar()
        ttk.Label(mcp_box, textvariable=self.mcp_target_path_var, style="Muted.TLabel").pack(anchor="w", pady=(4, 0))
        self.mcp_client_var.trace_add("write", lambda *_args: self._update_mcp_target_preview())
        self.mcp_transport_var.trace_add("write", lambda *_args: self._update_mcp_target_preview())
        self._update_mcp_target_preview()

        ttk.Label(
            mcp_box,
            text="Hỗ trợ MCP 2026-07-28 (ARIA [eN], x-ref, Tasks bất đồng bộ, outputSchema) qua stdio hoặc POST/GET /mcp.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(4, 0))

        pair_box = ttk.LabelFrame(shell, text="Ghép đôi Affiliate Clipper Extension (6 số)", padding=10)
        pair_box.pack(fill="x", pady=(0, 8))
        pair_row = ttk.Frame(pair_box)
        pair_row.pack(fill="x")
        self.pair_btn = ttk.Button(
            pair_row,
            text="Tạo mã ghép đôi Clipper (6 số)",
            style="Accent.TButton",
            command=self._generate_clipper_pair_code,
        )
        self.pair_btn.pack(side="left")
        self.pair_code_var = tk.StringVar(value="------")
        ttk.Entry(
            pair_row,
            textvariable=self.pair_code_var,
            state="readonly",
            width=10,
            justify="center",
            font=("Consolas", 11, "bold"),
        ).pack(side="left", padx=(8, 6))
        ttk.Button(pair_row, text="Sao chép mã", command=self._copy_pair_code).pack(side="left")
        ttk.Button(
            pair_row,
            text="Sao chép JSON ghép đôi",
            command=self._copy_clipper_pairing_json,
        ).pack(side="left", padx=(6, 0))
        self.pair_status_var = tk.StringVar()
        ttk.Label(
            pair_box,
            textvariable=self.pair_status_var,
            style="Muted.TLabel",
            wraplength=670,
        ).pack(anchor="w", pady=(6, 0))

        endpoints_text = (
            "Header bắt buộc: Authorization: Bearer <token>\n"
            "MCP Streamable HTTP: POST/GET http://127.0.0.1:<port>/mcp (batch, notification 202, tasks/*)\n"
            "MCP Tools (46 tools): find_profiles, start/stop_profile, browser_snapshot [eN], browser_click_ref,\n"
            "  browser_type_ref, browser_extract_schema, browser_wait_for_network_idle, browser_macros,\n"
            "  browser_downloads, build_sticky_proxy, media_intake_ytdlp, run_campaign, get_async_task\n"
            "REST API Endpoints:\n"
            "  GET  /api/v1/health | /api/v2/health | /api/v2/schema | GET/POST /mcp\n"
            "  GET  /api/v1/profiles  |  GET/POST /api/v2/profiles  (?q=&platform=&group=&account=)\n"
            "  GET/PATCH/DELETE /api/v2/profiles/<id>  |  POST /api/v2/profiles/<id>/clone\n"
            "  POST /api/v2/profiles/scan-accounts     |  GET  /api/v2/profiles/<id>/otp\n"
            "  POST /api/v1/profiles/<id>/start        |  POST /api/v1/profiles/<id>/stop\n"
            "  POST /api/v2/profiles/<id>/workflow-sync |  POST /api/v2/affiliate/clip | /pair-code\n"
            "  GET/POST /api/v1/profiles/<id>/cookies  |  GET/POST /api/v2/proxies"
        )
        box = tk.Text(shell, height=6, font=("Consolas", 9), wrap="word")
        box.pack(fill="both", expand=True)
        box.insert("1.0", endpoints_text)
        box.configure(state="disabled")

        _theme_dialog(self)
        self._refresh()

    def _save_prefs(self) -> None:
        cfg = core.load_api_config()
        cfg["auto_start"] = bool(self.auto_start_var.get())
        cfg["allow_pin_locked"] = bool(self.allow_pin_var.get())
        try:
            port = int(self.port_var.get().strip())
            if 1 <= port <= 65535:
                cfg["port"] = port
        except ValueError:
            pass
        self.api_cfg = core.save_api_config(cfg)

    def _copy_token(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.token_var.get())

    def _rotate_token(self) -> None:
        if not messagebox.askyesno("Tạo lại Token", "Token cũ sẽ ngừng hoạt động ngay. Extension Clipper phải ghép đôi lại và cấu hình MCP dạng HTTP phải cài lại. Tiếp tục?", parent=self):
            return
        self.api_cfg = core.rotate_api_token()
        self.token_var.set(self.api_cfg["token"])
        srv = self.get_server_fn()
        if srv is not None:
            srv.set_auth_token(self.api_cfg["token"])

    def _refresh(self) -> None:
        srv = self.get_server_fn()
        running = bool(srv and srv.is_running())
        if running:
            self.status_var.set(f"Trạng thái: Đang chạy tại {srv.base_url}")
            self.url_var.set(srv.base_url)
            self.mcp_http_url_var.set(f"{srv.base_url}/mcp")
            self.toggle_btn.configure(text="Tắt API")
            self.port_entry.configure(state="disabled")
            if self.pair_code_var.get() == "------":
                self.pair_status_var.set(
                    "Local API đang chạy — bấm 'Tạo mã ghép đôi Clipper (6 số)' hoặc dùng 'Sao chép JSON ghép đôi'."
                )
        else:
            port_text = self.port_var.get().strip() or str(api_server.DEFAULT_PORT)
            base_u = f"http://{api_server.DEFAULT_HOST}:{port_text}"
            self.status_var.set("Trạng thái: Đã dừng")
            self.url_var.set(base_u)
            self.mcp_http_url_var.set(f"{base_u}/mcp")
            self.toggle_btn.configure(text="Bật API")
            self.port_entry.configure(state="normal")
            self.pair_code_var.set("------")
            self.pair_status_var.set(
                "Local API đang tắt — hãy bấm 'Bật API' để tạo mã ghép đôi 6 số, hoặc dùng 'Sao chép JSON ghép đôi'."
            )

    def _toggle(self) -> None:
        srv = self.get_server_fn()
        if srv and srv.is_running():
            self.stop_fn()
        else:
            try:
                port = int(self.port_var.get().strip())
                if not (1 <= port <= 65535):
                    raise ValueError("Port phải nằm trong khoảng 1..65535")
            except ValueError as exc:
                messagebox.showerror("Port không hợp lệ", str(exc), parent=self)
                return
            try:
                self.start_fn(port)
            except Exception as exc:
                messagebox.showerror("Không thể bật Local API", str(exc), parent=self)
                return
        self._refresh()

    def _copy_url(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.url_var.get())

    @staticmethod
    def _build_mcp_config() -> dict:
        if getattr(sys, "frozen", False):
            return duzk_mcp_server.build_mcp_client_config(exe_path=sys.executable)
        return duzk_mcp_server.build_mcp_client_config(
            python_exe=sys.executable,
            app_dir=str(core.APP_ROOT),
        )

    def _build_mcp_http_config(self) -> dict:
        mcp_url = self.mcp_http_url_var.get().strip() or f"http://{api_server.DEFAULT_HOST}:{api_server.DEFAULT_PORT}/mcp"
        token = self.token_var.get().strip()
        return {
            "mcpServers": {
                "duzkbrowser-http": {
                    "type": "http",
                    "url": mcp_url,
                    "headers": {"Authorization": f"Bearer {token}"} if token else {},
                }
            }
        }

    def _copy_mcp_config(self) -> None:
        payload = json.dumps(self._build_mcp_config(), ensure_ascii=False, indent=2)
        self.clipboard_clear()
        self.clipboard_append(payload)
        self.update_idletasks()
        self.status_var.set("Đã sao chép cấu hình MCP stdio (JSON) vào clipboard!")

    def _copy_mcp_http_config(self) -> None:
        payload = json.dumps(self._build_mcp_http_config(), ensure_ascii=False, indent=2)
        self.clipboard_clear()
        self.clipboard_append(payload)
        self.update_idletasks()
        self.status_var.set("Đã sao chép cấu hình MCP Streamable HTTP (JSON) vào clipboard!")

    def _selected_mcp_client_id(self) -> tuple[str, str]:
        raw = self.mcp_client_var.get().strip()
        label_map = {lbl.lower(): (lbl, cid) for lbl, cid in self._MCP_CLIENT_OPTIONS}
        if raw.lower() in label_map:
            return label_map[raw.lower()]
        cid = mcp_config_writer.normalize_client_name(raw)
        rev_map = {c: lbl for lbl, c in self._MCP_CLIENT_OPTIONS}
        return rev_map.get(cid, cid), cid

    def _update_mcp_target_preview(self) -> None:
        try:
            _label, cid = self._selected_mcp_client_id()
            transport = mcp_config_writer.normalize_transport(self.mcp_transport_var.get())
            target = mcp_config_writer.resolve_client_config_path(cid)
            srv_name = mcp_config_writer.default_server_name(transport)
            self.mcp_target_path_var.set(f"Đích ghi: {target}  (mcpServers.{srv_name})")
        except Exception as exc:
            self.mcp_target_path_var.set(f"Đích ghi: {exc}")

    def _install_mcp_to_client(
        self,
        *,
        workspace_dir=None,
        target_path=None,
        dry_run: bool = False,
        show_dialog: bool = True,
    ) -> dict | None:
        try:
            label, client_id = self._selected_mcp_client_id()
            transport = mcp_config_writer.normalize_transport(self.mcp_transport_var.get())
            kwargs: dict = {
                "transport": transport,
                "target_path": target_path,
                "workspace_dir": workspace_dir,
                "dry_run": dry_run,
            }
            if transport == "stdio":
                if getattr(sys, "frozen", False):
                    kwargs["exe_path"] = sys.executable
                else:
                    kwargs["python_exe"] = sys.executable
                    kwargs["app_dir"] = str(core.APP_ROOT)
            else:
                kwargs["url"] = self.mcp_http_url_var.get().strip()
                kwargs["token"] = self.token_var.get().strip()
            res = mcp_config_writer.write_mcp_client_config(client_id, **kwargs)
        except Exception as exc:
            if show_dialog:
                messagebox.showerror("Cài đặt MCP thất bại", str(exc), parent=self)
            self.status_var.set(f"Lỗi cài MCP: {exc}")
            return None

        bak_msg = f"\nBackup cũ: {res['backup_path']}" if res.get("backup_path") else ""
        self.status_var.set(f"Đã cài MCP ({res['transport']}) cho {label}: {res['path']}")
        if show_dialog:
            messagebox.showinfo(
                "Đã cài đặt MCP vào Client",
                f"Client: {label} ({res['transport']})\n"
                f"Server key: mcpServers.{res['server_name']}\n"
                f"File: {res['path']}{bak_msg}",
                parent=self,
            )
        return res

    def _build_clipper_pairing_json(self) -> dict[str, str]:
        base_url = self.url_var.get().strip() or f"http://{api_server.DEFAULT_HOST}:{api_server.DEFAULT_PORT}"
        return {
            "hubUrl": base_url.rstrip("/"),
            "extensionToken": api_server.clipper_token(self.token_var.get().strip()),
        }

    def _copy_pair_code(self) -> None:
        code = self.pair_code_var.get().strip()
        if not code or set(code) == {"-"}:
            self.pair_status_var.set("Chưa có mã ghép đôi 6 số — hãy bật Local API và bấm 'Tạo mã ghép đôi Clipper (6 số)'.")
            return
        self.clipboard_clear()
        self.clipboard_append(code)
        self.update_idletasks()
        self.status_var.set(f"Đã sao chép mã ghép đôi {code} vào clipboard!")

    def _copy_clipper_pairing_json(self) -> None:
        payload = json.dumps(self._build_clipper_pairing_json(), ensure_ascii=False, indent=2)
        self.clipboard_clear()
        self.clipboard_append(payload)
        self.update_idletasks()
        self.pair_status_var.set("Đã sao chép JSON ghép đôi (hubUrl + extensionToken) — dán vào Extension Affiliate Clipper.")
        self.status_var.set("Đã sao chép JSON ghép đôi Affiliate Clipper vào clipboard!")

    def _generate_clipper_pair_code(self) -> str | None:
        srv = self.get_server_fn()
        if not (srv and srv.is_running()):
            self.pair_code_var.set("------")
            msg = "Local API đang tắt — hãy bấm 'Bật API' để tạo mã ghép đôi 6 số, hoặc dùng 'Sao chép JSON ghép đôi'."
            self.pair_status_var.set(msg)
            self.status_var.set(msg)
            return None

        base_url = str(getattr(srv, "base_url", "") or self.url_var.get()).rstrip("/")
        token = self.token_var.get().strip()
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(
            f"{base_url}/api/v2/affiliate/pair-code",
            data=b"{}",
            headers=headers,
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=2.5) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                data = json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            self.pair_code_var.set("------")
            if exc.code in (404, 405, 501):
                msg = "Endpoint /api/v2/affiliate/pair-code chưa sẵn sàng trên server hiện tại — dùng 'Sao chép JSON ghép đôi' thay thế."
            else:
                msg = f"Không tạo được mã ghép đôi (HTTP {exc.code}) — dùng 'Sao chép JSON ghép đôi' thay thế."
            self.pair_status_var.set(msg)
            self.status_var.set(msg)
            return None
        except Exception as exc:
            self.pair_code_var.set("------")
            msg = f"Không kết nối được /api/v2/affiliate/pair-code ({exc}) — dùng 'Sao chép JSON ghép đôi' thay thế."
            self.pair_status_var.set(msg)
            self.status_var.set(msg)
            return None

        code = str(data.get("code") or data.get("pin") or data.get("pair_code") or "").strip()
        if not code:
            self.pair_code_var.set("------")
            msg = "Server không trả về mã ghép đôi hợp lệ — dùng 'Sao chép JSON ghép đôi' thay thế."
            self.pair_status_var.set(msg)
            return None
        try:
            ttl = int(data.get("expires_in") or data.get("ttl_seconds") or 120)
        except (TypeError, ValueError):
            ttl = 120
        self.pair_code_var.set(code)
        self.pair_status_var.set(f"Mã ghép đôi Clipper: {code} (hết hạn sau {ttl}s) — nhập vào popup Extension.")
        self.status_var.set(f"Đã tạo mã ghép đôi Clipper: {code}")
        return code




class ExtensionLibraryDialog(tk.Toplevel):
    def __init__(self, parent, store: core.ProfileStore, on_assigned=None):
        super().__init__(parent)
        self.store = store
        self.on_assigned = on_assigned
        self.extensions: list[dict] = []
        self.title("Thư viện Extensions & Gán hàng loạt")
        self.geometry("1040x660")
        self.minsize(900, 540)
        self.transient(parent)

        shell = ttk.Frame(self, padding=16)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Thư viện Extensions", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=f"Thư mục thư viện: {core.EXTENSIONS_ROOT}",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 8))

        # Chrome Web Store download bar
        cws_card = ttk.Frame(shell, style="Card.TFrame", padding=(10, 8))
        cws_card.pack(fill="x", pady=(0, 10))
        ttk.Label(
            cws_card,
            text="Tải từ Chrome Web Store (URL hoặc ID 32 ký tự):",
            style="Card.TLabel",
            font=("Segoe UI Semibold", 9),
        ).pack(side="left", padx=(0, 8))
        self.cws_var = tk.StringVar()
        self.cws_entry = ttk.Entry(cws_card, textvariable=self.cws_var)
        self.cws_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.cws_button = ttk.Button(
            cws_card,
            text="⬇ Tải từ Chrome Store",
            style="Primary.TButton",
            command=self._install_from_webstore,
        )
        self.cws_button.pack(side="left")

        # Pack bottom footer BEFORE panes so buttons never get clipped
        footer = ttk.Frame(shell)
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.status_var = tk.StringVar(
            value="Hỗ trợ thêm thư mục giải nén, upload file .zip/.crx hoặc tải trực tiếp từ Chrome Web Store."
        )
        ttk.Label(footer, textvariable=self.status_var, style="Muted.TLabel").pack(side="left")
        ttk.Button(footer, text="Đóng", command=self.destroy).pack(side="right")

        panes = ttk.Frame(shell)
        panes.pack(fill="both", expand=True)

        # Left: Extensions list
        left = ttk.LabelFrame(panes, text="Extensions trong thư viện", padding=10)
        left.pack(side="left", fill="both", expand=True, padx=(0, 8))

        left_btns = ttk.Frame(left, style="Surface.TFrame")
        left_btns.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(left_btns, text="Upload .zip / .crx", style="Accent.TButton", command=self._install_archive).pack(
            side="left"
        )
        ttk.Button(left_btns, text="＋ Thêm thư mục", command=self._install_folder).pack(side="left", padx=(6, 0))
        ttk.Button(left_btns, text="Xóa đã chọn", style="Danger.TButton", command=self._remove_selected).pack(
            side="right"
        )

        ext_wrap = ttk.Frame(left, style="Surface.TFrame")
        ext_wrap.pack(fill="both", expand=True)
        self.ext_tree = ttk.Treeview(
            ext_wrap, columns=("name", "version", "slug", "valid"), show="headings", selectmode="extended", height=8
        )
        for col, lbl, w in (
            ("name", "Tên", 190),
            ("version", "Phiên bản", 75),
            ("slug", "Thư mục", 130),
            ("valid", "Trạng thái", 80),
        ):
            self.ext_tree.heading(col, text=lbl)
            self.ext_tree.column(col, width=w, anchor="w")
        ext_scroll = ttk.Scrollbar(ext_wrap, orient="vertical", command=self.ext_tree.yview)
        self.ext_tree.configure(yscrollcommand=ext_scroll.set)
        self.ext_tree.pack(side="left", fill="both", expand=True)
        ext_scroll.pack(side="right", fill="y")

        # Right: Profiles list + bulk assign
        right = ttk.LabelFrame(panes, text="Hồ sơ mục tiêu", padding=10)
        right.pack(side="left", fill="both", expand=True)

        right_btns = ttk.Frame(right, style="Surface.TFrame")
        right_btns.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(right_btns, text="Chọn tất cả hồ sơ", command=self._select_all_profiles).pack(side="left")
        self.mode_var = tk.StringVar(value="add")
        ttk.Combobox(
            right_btns,
            textvariable=self.mode_var,
            values=["add", "replace", "remove"],
            state="readonly",
            width=10,
        ).pack(side="left", padx=(8, 0))
        ttk.Button(right_btns, text="Gán cho hồ sơ", style="Accent.TButton", command=self._bulk_assign).pack(
            side="right"
        )

        prof_wrap = ttk.Frame(right, style="Surface.TFrame")
        prof_wrap.pack(fill="both", expand=True)
        self.prof_tree = ttk.Treeview(
            prof_wrap, columns=("name", "count"), show="headings", selectmode="extended", height=8
        )
        self.prof_tree.heading("name", text="Tên hồ sơ")
        self.prof_tree.column("name", width=220, anchor="w")
        self.prof_tree.heading("count", text="Số ext")
        self.prof_tree.column("count", width=70, anchor="center")
        prof_scroll = ttk.Scrollbar(prof_wrap, orient="vertical", command=self.prof_tree.yview)
        self.prof_tree.configure(yscrollcommand=prof_scroll.set)
        self.prof_tree.pack(side="left", fill="both", expand=True)
        prof_scroll.pack(side="right", fill="y")

        self._refresh_extensions()
        self._refresh_profiles()
        _theme_dialog(self)

    def _refresh_extensions(self) -> None:
        self.extensions = extensions_core.list_extensions(core.EXTENSIONS_ROOT)
        for iid in self.ext_tree.get_children():
            self.ext_tree.delete(iid)
        for ext in self.extensions:
            self.ext_tree.insert(
                "",
                "end",
                iid=ext["slug"],
                values=(
                    ext["name"],
                    ext["version"],
                    ext["slug"],
                    "Hợp lệ" if ext["valid"] else "Lỗi",
                ),
            )

    def _refresh_profiles(self) -> None:
        for iid in self.prof_tree.get_children():
            self.prof_tree.delete(iid)
        for p in self.store.profiles:
            self.prof_tree.insert(
                "",
                "end",
                iid=p["id"],
                values=(p.get("name", ""), len(p.get("extensions") or [])),
            )

    def _install_folder(self) -> None:
        src = filedialog.askdirectory(title="Chọn thư mục extension (có manifest.json)", parent=self)
        if not src:
            return
        try:
            entry = extensions_core.install_extension_folder(src, core.EXTENSIONS_ROOT)
            self._refresh_extensions()
            self.status_var.set(f"Đã cài đặt “{entry['name']}”.")
            messagebox.showinfo("Đã thêm extension", f"Đã cài đặt “{entry['name']}”.", parent=self)
        except Exception as exc:
            messagebox.showerror("Không thể thêm extension", str(exc), parent=self)

    def _install_archive(self) -> None:
        file_path = filedialog.askopenfilename(
            title="Chọn file extension (.zip hoặc .crx)",
            filetypes=[("Extension packages", "*.zip *.crx"), ("ZIP archives", "*.zip"), ("CRX files", "*.crx")],
            parent=self,
        )
        if not file_path:
            return
        try:
            entry = extensions_core.install_extension_archive(file_path, core.EXTENSIONS_ROOT)
            self._refresh_extensions()
            self.status_var.set(f"Đã upload & giải nén “{entry['name']}”.")
            messagebox.showinfo("Đã thêm extension", f"Đã cài đặt “{entry['name']}” (v{entry['version']}).", parent=self)
        except Exception as exc:
            messagebox.showerror("Không thể cài từ file", str(exc), parent=self)

    def _install_from_webstore(self) -> None:
        raw = self.cws_var.get().strip()
        if not raw:
            messagebox.showwarning(
                "Thiếu thông tin",
                "Hãy dán link Chrome Web Store hoặc nhập Extension ID (32 ký tự).",
                parent=self,
            )
            return
        self.cws_button.configure(state="disabled")
        self.status_var.set("Đang tải extension từ Chrome Web Store…")

        def work():
            try:
                entry = extensions_core.install_extension_from_webstore(raw, core.EXTENSIONS_ROOT)
                self.after(0, lambda: self._on_webstore_done(entry, None))
            except Exception as exc:
                self.after(0, lambda e=exc: self._on_webstore_done(None, str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _on_webstore_done(self, entry: dict | None, error: str | None) -> None:
        if not self.winfo_exists():
            return
        self.cws_button.configure(state="normal")
        if error:
            self.status_var.set("Tải từ Chrome Web Store thất bại.")
            messagebox.showerror("Lỗi Chrome Web Store", error, parent=self)
            return
        self.cws_var.set("")
        self._refresh_extensions()
        self.status_var.set(f"Đã tải xong “{entry['name']}” từ Chrome Web Store.")
        messagebox.showinfo(
            "Cài đặt thành công",
            f"Đã tải và cài đặt “{entry['name']}” (v{entry['version']}).",
            parent=self,
        )

    def _remove_selected(self) -> None:
        selected = list(self.ext_tree.selection())
        if not selected:
            return
        if not messagebox.askyesno("Xóa extension", f"Xóa {len(selected)} extension khỏi thư viện?", parent=self):
            return
        for slug in selected:
            extensions_core.remove_extension(slug, core.EXTENSIONS_ROOT)
        self._refresh_extensions()

    def _select_all_profiles(self) -> None:
        all_items = self.prof_tree.get_children()
        if all_items:
            self.prof_tree.selection_set(all_items)

    def _bulk_assign(self) -> None:
        ext_slugs = set(self.ext_tree.selection())
        profile_ids = list(self.prof_tree.selection())
        mode = self.mode_var.get()
        if not profile_ids:
            messagebox.showwarning("Chưa chọn hồ sơ", "Hãy chọn ít nhất 1 hồ sơ.", parent=self)
            return
        ext_paths = [e["path"] for e in self.extensions if e["slug"] in ext_slugs]
        if mode in ("add", "remove") and not ext_paths:
            messagebox.showwarning("Chưa chọn extension", "Hãy chọn ít nhất 1 extension.", parent=self)
            return
        updated = extensions_core.bulk_assign_extensions(self.store, profile_ids, ext_paths, mode=mode)
        self._refresh_profiles()
        if self.on_assigned:
            self.on_assigned()
        messagebox.showinfo("Hoàn tất", f"Đã cập nhật {updated} hồ sơ (chế độ: {mode}).", parent=self)




class CloudSyncDialog(tk.Toplevel):
    """End-to-End AES-256-GCM encrypted sync across machines via a cloud/local folder."""

    def __init__(self, parent, store: core.ProfileStore, proxy_store: core.ProxyStore, on_synced=None):
        super().__init__(parent)
        self.store = store
        self.proxy_store = proxy_store
        self.on_synced = on_synced
        self.title("Đồng bộ đám mây E2E (Mã hóa AES-256-GCM)")
        self.geometry("680x460")
        self.minsize(620, 420)
        self.transient(parent)
        self.grab_set()

        cfg = sync_core.load_sync_config(core.DATA_ROOT)
        self.folder_var = tk.StringVar(value=cfg.get("sync_folder", ""))
        self.bundle_name_var = tk.StringVar(value=cfg.get("bundle_name", sync_core.DEFAULT_BUNDLE_NAME))
        self.passphrase_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="merge")
        self.status_var = tk.StringVar(
            value=f"Đẩy gần nhất: {cfg.get('last_pushed_at') or '—'}  |  Nhận gần nhất: {cfg.get('last_pulled_at') or '—'}"
        )

        shell = ttk.Frame(self, padding=18)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="Đồng bộ E2E giữa nhiều máy", style="Section.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text=(
                "Gói đồng bộ chứa hồ sơ, proxy, mật khẩu/2FA, workflow và kho Content/Affiliate "
                "được giải mã khỏi DPAPI máy này và mã hóa đầu cuối bằng mật khẩu riêng (AES-256-GCM)."
            ),
            style="Muted.TLabel",
            wraplength=630,
        ).pack(anchor="w", pady=(4, 12))

        form = ttk.Frame(shell, style="Card.TFrame", padding=14)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="Thư mục Sync (Drive/OneDrive/Syncthing):", style="Card.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 8), pady=6
        )
        ttk.Entry(form, textvariable=self.folder_var).grid(row=0, column=1, sticky="ew", padx=(0, 8), pady=6)
        ttk.Button(form, text="Chọn thư mục", command=self._browse_folder).grid(row=0, column=2, pady=6)

        ttk.Label(form, text="Tên file gói Sync:", style="Card.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=6
        )
        ttk.Entry(form, textvariable=self.bundle_name_var).grid(row=1, column=1, columnspan=2, sticky="ew", pady=6)

        ttk.Label(form, text="Mật khẩu mã hóa E2E (≥ 10 ký tự):", style="Card.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 8), pady=6
        )
        ttk.Entry(form, textvariable=self.passphrase_var, show="•").grid(
            row=2, column=1, columnspan=2, sticky="ew", pady=6
        )

        ttk.Label(form, text="Chế độ khi nhận về:", style="Card.TLabel").grid(
            row=3, column=0, sticky="w", padx=(0, 8), pady=6
        )
        ttk.Combobox(
            form,
            textvariable=self.mode_var,
            values=["merge", "replace"],
            state="readonly",
            width=16,
        ).grid(row=3, column=1, sticky="w", pady=6)

        ttk.Label(shell, textvariable=self.status_var, style="Muted.TLabel").pack(anchor="w", pady=(12, 8))

        btns = ttk.Frame(shell)
        btns.pack(side="bottom", fill="x", pady=(12, 0))
        ttk.Button(btns, text="⬆ Đẩy Sync (Mã hóa E2E)", style="Accent.TButton", command=self._push_sync).pack(
            side="left"
        )
        ttk.Button(btns, text="⬇ Nhận Sync (Giải mã về máy)", style="Primary.TButton", command=self._pull_sync).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(btns, text="Đóng", command=self.destroy).pack(side="right")

        _theme_dialog(self)

    def _browse_folder(self) -> None:
        chosen = filedialog.askdirectory(title="Chọn thư mục đồng bộ (Google Drive / OneDrive / Local)", parent=self)
        if chosen:
            self.folder_var.set(chosen)

    def _bundle_path(self) -> Path:
        folder = self.folder_var.get().strip()
        if not folder:
            raise ValueError("Hãy chọn thư mục đồng bộ trước.")
        name = self.bundle_name_var.get().strip() or sync_core.DEFAULT_BUNDLE_NAME
        return Path(folder) / name

    def _push_sync(self) -> None:
        try:
            target = self._bundle_path()
            passphrase = self.passphrase_var.get()
            res = sync_core.export_e2e_sync_bundle(
                target,
                passphrase,
                data_root=core.DATA_ROOT,
                decrypt_fn=core.unprotect_secret,
            )
            cfg = sync_core.load_sync_config(core.DATA_ROOT)
            cfg.update(
                {
                    "sync_folder": str(target.parent),
                    "bundle_name": target.name,
                    "last_pushed_at": res["exported_at"],
                }
            )
            sync_core.save_sync_config(core.DATA_ROOT, cfg)
            self.status_var.set(
                f"Đã đẩy E2E: {res['profiles']} hồ sơ, {res['proxies']} proxy, {res['workflows']} workflow."
            )
            core.audit("sync.push", detail=f"profiles={res['profiles']}; proxies={res['proxies']}")
            messagebox.showinfo(
                "Đẩy Sync E2E thành công",
                f"Đã mã hóa và lưu tại:\n{res['path']}\n\n"
                f"• Hồ sơ: {res['profiles']}\n• Proxy: {res['proxies']}\n"
                f"• Workflow: {res['workflows']}\n• Content/Links: {res['contents']}/{res['links']}",
                parent=self,
            )
        except Exception as exc:
            messagebox.showerror("Lỗi đẩy Sync", str(exc), parent=self)

    def _pull_sync(self) -> None:
        try:
            src = self._bundle_path()
            passphrase = self.passphrase_var.get()
            mode = self.mode_var.get()
            if mode == "replace" and not messagebox.askyesno(
                "Xác nhận ghi đè",
                "Chế độ 'replace' sẽ thay thế danh sách hồ sơ & proxy hiện tại. Tiếp tục?",
                parent=self,
            ):
                return
            with contextlib.suppress(Exception):
                core.create_config_snapshot(force=True)
            res = sync_core.import_e2e_sync_bundle(
                src,
                passphrase,
                data_root=core.DATA_ROOT,
                encrypt_fn=core.protect_secret,
                mode=mode,
            )
            self.store.load()
            self.proxy_store.load()
            cfg = sync_core.load_sync_config(core.DATA_ROOT)
            cfg.update(
                {
                    "sync_folder": str(src.parent),
                    "bundle_name": src.name,
                    "last_pulled_at": res["imported_at"],
                }
            )
            sync_core.save_sync_config(core.DATA_ROOT, cfg)
            self.status_var.set(
                f"Đã nhận E2E ({mode}): {res['profiles']} hồ sơ, {res['proxies']} proxy."
            )
            core.audit("sync.pull", detail=f"mode={mode}; profiles={res['profiles']}")
            if self.on_synced:
                self.on_synced()
            messagebox.showinfo(
                "Nhận Sync E2E thành công",
                f"Đã giải mã và nạp vào máy:\n• Hồ sơ: {res['profiles']}\n• Proxy: {res['proxies']}"
                + (
                    f"\n\n{res['proxies_missing_password']} proxy từ gói cũ cần nhập lại mật khẩu."
                    if res["proxies_missing_password"]
                    else ""
                ),
                parent=self,
            )
        except Exception as exc:
            messagebox.showerror("Lỗi nhận Sync", str(exc), parent=self)


