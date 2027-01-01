"""WP3 Agent UX tests:
- ARIA compact_aria_snapshot, diff_aria_snapshots, highlight_aria_refs, clear_aria_highlights
- mcp_config_writer: client path resolution, stdio/http entries, atomic merge + .bak + dry_run
- LocalAPIDialog: 1-click MCP client installer UI & 6-digit Clipper Pairing + JSON fallback
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import tkinter as tk
import unittest
from unittest.mock import MagicMock, patch

import dialogs_integrations
from duzk_engine import aria_snapshot as aria
import manager_core as core
import mcp_config_writer


class TestAriaCompactDiffAndHighlight(unittest.TestCase):
    def test_compact_aria_snapshot_keeps_headings_landmarks_and_refs(self) -> None:
        raw_yaml = "\n".join(
            [
                "- document:",
                "  - banner:",
                '    - img "Brand Logo"',
                "    - generic:",
                '      - text: Welcome back creator',
                '    - navigation "Primary":',
                '      - link "Home"',
                '      - link "Analytics"',
                "  - main:",
                '    - heading "Creator Studio" [level=1]',
                "    - generic:",
                "      - paragraph: Long decorative paragraph that should be stripped out.",
                "      - separator",
                '      - button "DatePicker"',
                '      - textbox "Search campaigns"',
                '      - button "Publish"',
                '      - \'link "Followers: 42,500"\':',
                "        - /url: https://example.com/followers",
                "        - text: 42,500 followers",
                "  - contentinfo:",
                "    - text: Copyright 2026",
            ]
        )
        annotated, refs = aria.annotate_aria_snapshot(raw_yaml)
        self.assertGreaterEqual(len(refs), 5)

        compact = aria.compact_aria_snapshot(annotated)
        self.assertIn("- banner:", compact)
        self.assertIn('- navigation "Primary":', compact)
        self.assertIn("- main:", compact)
        self.assertIn('- heading "Creator Studio" [level=1]', compact)
        self.assertIn("- contentinfo:", compact)
        self.assertIn("[e1]", compact)
        self.assertIn("[e2]", compact)
        self.assertIn("[e3]", compact)
        self.assertIn("[e4]", compact)
        self.assertIn("[e5]", compact)

        # Boilerplate and non-interactive nodes are stripped
        self.assertNotIn("Brand Logo", compact)
        self.assertNotIn("Welcome back creator", compact)
        self.assertNotIn("Long decorative paragraph", compact)
        self.assertNotIn("separator", compact)
        self.assertNotIn("DatePicker", compact)
        self.assertNotIn("/url:", compact)
        self.assertNotIn("Copyright 2026", compact)
        self.assertNotIn("- document:", compact)
        self.assertLess(len(compact), len(annotated))

        # Empty or boilerplate-only snapshots return empty string
        self.assertEqual(aria.compact_aria_snapshot(""), "")
        self.assertEqual(aria.compact_aria_snapshot("- generic:\n  - text: Just noise"), "")

    def test_diff_aria_snapshots_identical_and_changed(self) -> None:
        snap1 = "\n".join(
            [
                "- main:",
                '  - heading "Dashboard" [level=1]',
                '  - button "Refresh" [e1]',
                '  - button "Old Action" [e2]',
            ]
        )
        same = aria.diff_aria_snapshots(snap1, snap1.replace("\n", "\r\n") + "\n")
        self.assertTrue(same["unchanged"])
        self.assertEqual(same["diff"], "")
        self.assertEqual(same["added"], [])
        self.assertEqual(same["removed"], [])
        self.assertGreater(same["saved_chars"], 0)

        snap2 = "\n".join(
            [
                "- main:",
                '  - heading "Dashboard" [level=1]',
                '  - button "Refresh" [e1]',
                '  - button "Publish Now" [e2]',
                '  - link "View Report" [e3]',
            ]
        )
        changed = aria.diff_aria_snapshots(snap1, snap2)
        self.assertFalse(changed["unchanged"])
        self.assertIn('- button "Old Action" [e2]', changed["removed"])
        self.assertIn('- button "Publish Now" [e2]', changed["added"])
        self.assertIn('- link "View Report" [e3]', changed["added"])
        self.assertIn("Publish Now", changed["diff"])
        self.assertIn("Old Action", changed["diff"])
        self.assertIsInstance(changed["saved_chars"], int)
        self.assertGreaterEqual(changed["saved_chars"], 0)

        initial = aria.diff_aria_snapshots("", snap2)
        self.assertFalse(initial["unchanged"])
        self.assertEqual(initial["removed"], [])
        self.assertEqual(len(initial["added"]), 5)

    def test_highlight_and_clear_aria_refs(self) -> None:
        class _FakeLocator:
            def __init__(self, box: dict | None, *, visible: bool = True, count: int = 1, reject_timeout: bool = False):
                self._box = box
                self._visible = visible
                self._count = count
                self._reject_timeout = reject_timeout

            def nth(self, _idx: int):
                return self

            def count(self) -> int:
                return self._count

            def is_visible(self) -> bool:
                return self._visible

            def bounding_box(self, **kwargs):
                if self._reject_timeout and kwargs:
                    raise TypeError("no kwargs supported")
                return self._box

        class _FakePage:
            def __init__(self) -> None:
                self.eval_calls: list[tuple[str, object]] = []
                self._locators = {
                    ("button", "Publish"): _FakeLocator({"x": 12.0, "y": 40.0, "width": 110.0, "height": 34.0}),
                    ("link", "Analytics"): _FakeLocator(
                        {"x": 200.0, "y": 15.0, "width": 80.0, "height": 22.0},
                        reject_timeout=True,
                    ),
                    ("textbox", "Hidden"): _FakeLocator({"x": 0, "y": 0, "width": 50, "height": 20}, visible=False),
                }

            def get_by_role(self, role: str, name: str | None = None, exact: bool = False):
                return self._locators.get((role, name or ""), _FakeLocator(None, count=0))

            def evaluate(self, script: str, arg: object = None):
                self.eval_calls.append((script, arg))
                return {"count": len(arg) if isinstance(arg, list) else 0}

        page = _FakePage()
        refs = {
            "e1": {"role": "button", "name": "Publish", "nth": 0},
            "e2": {"role": "link", "name": "Analytics", "nth": 0},
            "e3": {"role": "textbox", "name": "Hidden", "nth": 0},
            "e4": {"role": "", "name": "Invalid", "nth": 0},
        }
        res = aria.highlight_aria_refs(page, refs)
        self.assertTrue(res["ok"])
        self.assertEqual(res["total"], 4)
        self.assertEqual(res["highlighted"], 2)
        self.assertEqual(res["skipped"], 2)
        self.assertEqual(res["refs"], ["e1", "e2"])

        self.assertEqual(len(page.eval_calls), 1)
        js_script, payload = page.eval_calls[0]
        self.assertIn(aria.ARIA_HIGHLIGHT_ROOT_ID, js_script)
        self.assertIn('aria-hidden', js_script)
        self.assertEqual([item["ref"] for item in payload], ["e1", "e2"])  # type: ignore[index]

        # Empty refs clears highlights
        res_empty = aria.highlight_aria_refs(page, {})
        self.assertEqual(res_empty["highlighted"], 0)
        self.assertTrue(aria.clear_aria_highlights(page))
        self.assertFalse(aria.clear_aria_highlights(None))

        broken_page = MagicMock()
        broken_page.evaluate.side_effect = RuntimeError("page closed")
        self.assertFalse(aria.clear_aria_highlights(broken_page))


class TestMcpConfigWriter(unittest.TestCase):
    def test_supported_clients_and_path_resolution(self) -> None:
        self.assertEqual(
            mcp_config_writer.SUPPORTED_CLIENTS,
            ("antigravity", "cursor", "claude_desktop", "claude_code"),
        )
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            ws = Path(tmp) / "project"
            appdata = Path(tmp) / "AppDataRoaming"

            self.assertEqual(
                mcp_config_writer.resolve_client_config_path("antigravity", home_dir=home),
                home / ".gemini" / "antigravity" / "mcp_config.json",
            )
            # When ~/.gemini/config exists (modern Antigravity), prefer ~/.gemini/config/mcp_config.json
            (home / ".gemini" / "config").mkdir(parents=True, exist_ok=True)
            self.assertEqual(
                mcp_config_writer.resolve_client_config_path("antigravity", home_dir=home),
                home / ".gemini" / "config" / "mcp_config.json",
            )
            self.assertEqual(
                mcp_config_writer.resolve_client_config_path("cursor", home_dir=home),
                home / ".cursor" / "mcp.json",
            )
            self.assertEqual(
                mcp_config_writer.resolve_client_config_path("cursor", workspace_dir=ws, home_dir=home),
                ws / ".cursor" / "mcp.json",
            )
            self.assertEqual(
                mcp_config_writer.resolve_client_config_path("claude_code", workspace_dir=ws, home_dir=home),
                ws / ".mcp.json",
            )
            with patch.dict(os.environ, {"APPDATA": str(appdata)}):
                cd_path = mcp_config_writer.resolve_client_config_path("claude_desktop", home_dir=home)
                if os.name == "nt":
                    self.assertEqual(cd_path, appdata / "Claude" / "claude_desktop_config.json")
                else:
                    self.assertEqual(cd_path.name, "claude_desktop_config.json")

        with self.assertRaises(ValueError):
            mcp_config_writer.resolve_client_config_path("unknown_client")

    def test_build_mcp_entry_stdio_and_http(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stdio_entry = mcp_config_writer.build_mcp_entry(
                "stdio",
                python_exe="C:/Python/python.exe",
                app_dir=tmp,
            )
            self.assertEqual(stdio_entry["command"], "C:/Python/python.exe")
            self.assertEqual(stdio_entry["args"], [str((Path(tmp) / "src" / "server" / "duzk_mcp_server.py").resolve())])

            exe_entry = mcp_config_writer.build_mcp_entry(
                "stdio",
                exe_path=str(Path(tmp) / "DuzkBrowserManager.exe"),
            )
            self.assertEqual(exe_entry["args"], ["--mcp"])

            http_entry = mcp_config_writer.build_mcp_entry(
                "http",
                port=19995,
                token="tok-123",
            )
            self.assertEqual(
                http_entry,
                {
                    "type": "http",
                    "url": "http://127.0.0.1:19995/mcp",
                    "headers": {"Authorization": "Bearer tok-123"},
                },
            )

        with self.assertRaises(ValueError):
            mcp_config_writer.build_mcp_entry("websocket")

    def test_write_mcp_client_config_merges_creates_bak_and_respects_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            target = tmp_root / ".gemini" / "antigravity" / "mcp_config.json"

            # Dry run creates nothing
            dry_res = mcp_config_writer.write_mcp_client_config(
                "antigravity",
                transport="stdio",
                target_path=target,
                dry_run=True,
                python_exe="python",
                app_dir=tmp,
            )
            self.assertTrue(dry_res["ok"])
            self.assertTrue(dry_res["dry_run"])
            self.assertFalse(target.exists())
            self.assertIn("duzkbrowser", dry_res["config"]["mcpServers"])

            # Existing config with extra top-level keys & other MCP servers
            target.parent.mkdir(parents=True, exist_ok=True)
            original_obj = {
                "theme": "dark",
                "mcpServers": {
                    "filesystem": {"command": "npx", "args": ["-y", "fs-server"]},
                },
            }
            original_text = json.dumps(original_obj, indent=2)
            target.write_text(original_text, encoding="utf-8")

            res = mcp_config_writer.write_mcp_client_config(
                "antigravity",
                transport="stdio",
                target_path=target,
                python_exe="python",
                app_dir=tmp,
            )
            self.assertTrue(res["ok"])
            self.assertFalse(res["dry_run"])
            self.assertEqual(res["server_name"], "duzkbrowser")
            bak_path = target.with_name("mcp_config.json.bak")
            self.assertEqual(res["backup_path"], str(bak_path))
            self.assertTrue(bak_path.is_file())
            self.assertEqual(bak_path.read_text(encoding="utf-8"), original_text)

            written = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(written["theme"], "dark")
            self.assertIn("filesystem", written["mcpServers"])
            self.assertIn("duzkbrowser", written["mcpServers"])

            # Also write Streamable HTTP entry alongside stdio without clobbering
            res_http = mcp_config_writer.write_mcp_client_config(
                "antigravity",
                transport="http",
                target_path=target,
                url="http://127.0.0.1:19995/mcp",
                token="secret-tok",
            )
            self.assertEqual(res_http["server_name"], "duzkbrowser-http")
            written_both = json.loads(target.read_text(encoding="utf-8"))
            self.assertIn("filesystem", written_both["mcpServers"])
            self.assertIn("duzkbrowser", written_both["mcpServers"])
            self.assertEqual(written_both["mcpServers"]["duzkbrowser-http"]["type"], "http")
            self.assertEqual(
                written_both["mcpServers"]["duzkbrowser-http"]["headers"]["Authorization"],
                "Bearer secret-tok",
            )

            # Corrupted JSON raises ValueError instead of destroying file
            bad_target = tmp_root / "broken.json"
            bad_target.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(ValueError):
                mcp_config_writer.write_mcp_client_config("cursor", target_path=bad_target)
            self.assertEqual(bad_target.read_text(encoding="utf-8"), "{not valid json")


class TestLocalApiDialogAgentUx(unittest.TestCase):
    def setUp(self) -> None:
        try:
            self.root = tk.Tk()
            self.root.withdraw()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")

    def tearDown(self) -> None:
        if getattr(self, "root", None) is not None:
            try:
                self.root.destroy()
            except tk.TclError:
                pass

    def test_1click_mcp_install_and_offline_clipper_pairing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            data_dir = tmp_dir / "data"
            with patch.object(core, "DATA_ROOT", data_dir):
                dlg = dialogs_integrations.LocalAPIDialog(
                    self.root,
                    lambda: None,
                    lambda _port: 19995,
                    lambda: None,
                )
                try:
                    # Preserved attributes from Wave 4
                    self.assertTrue(dlg.mcp_http_url_var.get().endswith("/mcp"))
                    self.assertEqual(
                        dlg._build_mcp_http_config()["mcpServers"]["duzkbrowser-http"]["type"],
                        "http",
                    )

                    # Offline Clipper Pairing stays safe & offers JSON fallback
                    res_code = dlg._generate_clipper_pair_code()
                    self.assertIsNone(res_code)
                    self.assertEqual(dlg.pair_code_var.get(), "------")
                    self.assertIn("Local API", dlg.pair_status_var.get())

                    dlg._copy_clipper_pairing_json()
                    clip_json = json.loads(self.root.clipboard_get())
                    self.assertTrue(clip_json["hubUrl"].startswith("http://127.0.0.1:"))
                    self.assertEqual(
                        clip_json["extensionToken"], dialogs_integrations.api_server.clipper_token(dlg.token_var.get())
                    )

                    # 1-click install Antigravity stdio into temp file
                    ag_target = tmp_dir / "antigravity.json"
                    dlg.mcp_client_var.set("Antigravity")
                    dlg.mcp_transport_var.set("stdio")
                    res1 = dlg._install_mcp_to_client(target_path=ag_target, show_dialog=False)
                    self.assertIsNotNone(res1)
                    ag_data = json.loads(ag_target.read_text(encoding="utf-8"))
                    self.assertIn("duzkbrowser", ag_data["mcpServers"])

                    # 1-click install Project .mcp.json with HTTP transport
                    proj_dir = tmp_dir / "proj"
                    proj_dir.mkdir()
                    dlg.mcp_client_var.set("Project .mcp.json")
                    dlg.mcp_transport_var.set("http")
                    res2 = dlg._install_mcp_to_client(workspace_dir=proj_dir, show_dialog=False)
                    self.assertIsNotNone(res2)
                    proj_mcp = json.loads((proj_dir / ".mcp.json").read_text(encoding="utf-8"))
                    self.assertEqual(proj_mcp["mcpServers"]["duzkbrowser-http"]["type"], "http")
                    self.assertTrue(proj_mcp["mcpServers"]["duzkbrowser-http"]["url"].endswith("/mcp"))
                finally:
                    dlg.destroy()

    def test_clipper_pairing_calls_pair_code_endpoint_when_server_running(self) -> None:
        observed_auth: list[str] = []

        class _PairHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                # Unread request data makes Windows reset the connection on close.
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path == "/api/v2/affiliate/pair-code":
                    observed_auth.append(self.headers.get("Authorization", ""))
                    body = json.dumps({"ok": True, "code": "482913", "expires_in": 120}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

        httpd = HTTPServer(("127.0.0.1", 0), _PairHandler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        class _FakeSrv:
            def __init__(self, p: int) -> None:
                self.port = p
                self.base_url = f"http://127.0.0.1:{p}"

            def is_running(self) -> bool:
                return True

            def set_auth_token(self, _tok: str) -> None:
                pass

        fake_srv = _FakeSrv(port)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with patch.object(core, "DATA_ROOT", Path(tmp)):
                    dlg = dialogs_integrations.LocalAPIDialog(
                        self.root,
                        lambda: fake_srv,
                        lambda _p: port,
                        lambda: None,
                    )
                    try:
                        code = dlg._generate_clipper_pair_code()
                        self.assertEqual(code, "482913")
                        self.assertEqual(dlg.pair_code_var.get(), "482913")
                        self.assertIn("482913", dlg.pair_status_var.get())
                        self.assertEqual(observed_auth, [f"Bearer {dlg.token_var.get()}"])
                        dlg._copy_pair_code()
                        self.assertEqual(self.root.clipboard_get(), "482913")
                    finally:
                        dlg.destroy()
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_dialog_states_the_real_number_of_tools(self) -> None:
        import duzk_mcp_server

        source = Path(dialogs_integrations.__file__).read_text(encoding="utf-8")
        self.assertIn(f"MCP Tools ({len(duzk_mcp_server._tool_definitions())} tools)", source)

    def test_clipper_pairing_handles_404_endpoint_gracefully(self) -> None:
        class _NotFoundHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_POST(self):
                # Unread request data makes Windows reset the connection on close.
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(404)
                self.end_headers()

        httpd = HTTPServer(("127.0.0.1", 0), _NotFoundHandler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()

        class _FakeSrv:
            def __init__(self, p: int) -> None:
                self.port = p
                self.base_url = f"http://127.0.0.1:{p}"

            def is_running(self) -> bool:
                return True

        try:
            with tempfile.TemporaryDirectory() as tmp:
                with patch.object(core, "DATA_ROOT", Path(tmp)):
                    dlg = dialogs_integrations.LocalAPIDialog(
                        self.root,
                        lambda: _FakeSrv(port),
                        lambda _p: port,
                        lambda: None,
                    )
                    try:
                        code = dlg._generate_clipper_pair_code()
                        self.assertIsNone(code)
                        self.assertEqual(dlg.pair_code_var.get(), "------")
                        self.assertIn("Sao chép JSON ghép đôi", dlg.pair_status_var.get())
                    finally:
                        dlg.destroy()
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    unittest.main()
