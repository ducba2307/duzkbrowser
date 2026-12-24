"""Unit & integration tests for cloak_mcp_server.py."""

from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import account_vault
import analytics_core
import api_server
import cloak_mcp_server as mcp
import creator_ops
import manager_core as core


class TestMcpProtocolAndFraming(unittest.TestCase):
    def _make_server(self) -> mcp.McpStdioServer:
        backend = MagicMock(spec=mcp.HybridBackend)
        backend.mode.return_value = "standalone"
        backend.find_profiles.return_value = {
            "ok": True,
            "mode": "standalone",
            "count": 1,
            "total": 1,
            "profiles": [{"id": "p1", "name": "Profile 01"}],
        }
        return mcp.McpStdioServer(backend=backend)

    def test_ndjson_stdio_roundtrip(self) -> None:
        srv = self._make_server()
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "find_profiles", "arguments": {"query": "Profile"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "resources/list"},
            {"jsonrpc": "2.0", "id": 6, "method": "resources/read", "params": {"uri": "cloak://agent-guide"}},
            {"jsonrpc": "2.0", "id": 7, "method": "prompts/get", "params": {"name": "open-account-profile", "arguments": {"account": "demo@gmail.com"}}},
            {"jsonrpc": "2.0", "id": 8, "method": "unknown/method"},
        ]
        in_buf = io.BytesIO(("\n".join(json.dumps(r) for r in requests) + "\n").encode("utf-8"))
        out_buf = io.BytesIO()
        rc = srv.serve_stdio(stdin=in_buf, stdout=out_buf)
        self.assertEqual(rc, 0)

        lines = [json.loads(line) for line in out_buf.getvalue().decode("utf-8").splitlines() if line.strip()]
        # 8 responses (notification id=None skipped)
        self.assertEqual([x["id"] for x in lines], [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "cloakbrowser-manager")
        tool_names = {t["name"] for t in lines[2]["result"]["tools"]}
        self.assertIn("browser_snapshot", tool_names)
        self.assertIn("find_profiles", tool_names)
        self.assertIn("run_campaign", tool_names)
        self.assertIn("collect_channel_metrics", tool_names)
        self.assertIn("get_channel_analytics", tool_names)
        self.assertFalse(lines[3]["result"]["isError"])
        self.assertIn("Profile 01", lines[3]["result"]["content"][0]["text"])
        self.assertIn("demo@gmail.com", lines[6]["result"]["messages"][0]["content"]["text"])
        self.assertEqual(lines[7]["error"]["code"], -32601)

    def test_content_length_framing_supported(self) -> None:
        srv = self._make_server()
        body = json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"}).encode("utf-8")
        frame = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
        out_buf = io.BytesIO()
        srv.serve_stdio(stdin=io.BytesIO(frame), stdout=out_buf)
        raw = out_buf.getvalue().decode("utf-8")
        self.assertTrue(raw.startswith("Content-Length:"))
        payload = json.loads(raw.split("\r\n\r\n", 1)[1])
        self.assertEqual(payload["id"], 99)
        self.assertEqual(payload["result"], {})

    def test_screenshot_returns_text_and_mcp_image_block(self) -> None:
        backend = MagicMock(spec=mcp.HybridBackend)
        backend.browser_screenshot.return_value = {
            "ok": True,
            "path": "D:/shot.png",
            "url": "https://example.com",
            "title": "Example",
            "bytes": 12,
            "base64_png": "AAAA",
        }
        srv = mcp.McpStdioServer(backend=backend)
        res = srv._call_tool("browser_screenshot", {"profile": "p1"})
        self.assertFalse(res["isError"])
        self.assertEqual(res["content"][0]["type"], "text")
        self.assertEqual(res["content"][1]["type"], "image")
        self.assertEqual(res["content"][1]["mimeType"], "image/png")
        self.assertEqual(res["content"][1]["data"], "AAAA")


class TestStandaloneAndHybridBackend(unittest.TestCase):
    def test_standalone_crud_otp_content_affiliate_and_resolve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "profiles.json"
            px_path = root / "proxies.json"
            api_cfg = {"port": 59999, "token": "none"}

            backend = mcp.HybridBackend(
                api_config_loader=lambda: api_cfg,
                profile_store_factory=lambda: core.ProfileStore(cfg_path),
                proxy_store_factory=lambda: core.ProxyStore(px_path),
                data_root=root,
            )

            created = backend.create_profile(
                {
                    "name": "Creator 01",
                    "platform": "TikTok",
                    "account_username": "@creator_vn",
                    "account_2fa_secret": "JBSWY3DPEHPK3PXP",
                }
            )
            pid = created["profile"]["id"]
            self.assertEqual(created["mode"], "standalone")

            # Resolve by @username
            self.assertEqual(backend.resolve_profile_id("@creator_vn"), pid)

            # OTP calculation
            otp_res = backend.get_2fa_otp("@creator_vn")
            self.assertEqual(len(otp_res["otp"]), 6)
            self.assertTrue(otp_res["otp"].isdigit())

            # Update & Clone
            upd = backend.update_profile("Creator 01", {"notes": "verified"})
            self.assertEqual(upd["profile"]["notes"], "verified")

            cloned = backend.clone_profile(pid, new_name="Creator 02")
            self.assertEqual(cloned["profile"]["name"], "Creator 02")
            self.assertNotEqual(cloned["profile"]["fingerprint_seed"], created["profile"]["fingerprint_seed"])

            # Content & Affiliate tools
            c_res = backend.content_library(action="render_spintax", text="{Hello|Hi} {{name}}", variables={"name": "VN"})
            self.assertIn(c_res["rendered"], ("Hello VN", "Hi VN"))
            a_res = backend.affiliate_links(
                action="build_url",
                base_url="https://shop.example.com/item",
                profile_ref=pid,
                source="tiktok",
            )
            self.assertIn("utm_source=tiktok", a_res["tracked_url"])

            # Proxy store
            px = backend.create_proxy({"name": "P1", "proxy_server": "http://10.0.0.1:8080"})
            self.assertTrue(px["ok"])
            self.assertEqual(backend.list_proxies()["count"], 1)

            # Permanent delete cleans from store
            dl = backend.delete_profile(cloned["profile"]["id"], permanent=True)
            self.assertTrue(dl["ok"])
            self.assertEqual(backend.find_profiles()["total"], 1)

    def test_hybrid_prefers_gui_api_when_available(self) -> None:
        profiles = [
            {
                "id": "uuid-1",
                "name": "Live GUI Profile",
                "platform": "Facebook",
                "status": "running",
                "detected_summary": "FB: Page X (1000999)",
                "detected_searchable": "page x 1000999",
                "debug_port": 9555,
                "debug_address": "127.0.0.1:9555",
                "ws_endpoint": "ws://127.0.0.1:9555/devtools/browser/abc",
            }
        ]
        srv = api_server.LocalAPIServer(
            host=api_server.DEFAULT_HOST,
            port=0,
            auth_token="gui-tok",
            on_list=lambda: list(profiles),
            on_get_profile=lambda pid: {"ok": True, "profile": profiles[0], "running": True, "debug_port": 9555},
            on_get_otp=lambda pid: {"ok": True, "otp": "654321", "seconds_remaining": 20},
            on_health_details=lambda: {"app_version": "6.1.0", "running_profiles": 1},
        )
        port = srv.start()
        try:
            mock_cdp = MagicMock(spec=mcp.CdpPageController)
            mock_cdp.snapshot.return_value = {"ok": True, "url": "https://fb.com", "title": "FB", "visible_text": "hello", "links": [], "interactive": []}
            backend = mcp.HybridBackend(
                api_config_loader=lambda: {"port": port, "token": "gui-tok"},
                cdp=mock_cdp,
            )
            self.assertEqual(backend.mode(), "gui_api")
            found = backend.find_profiles(account="1000999")
            self.assertEqual(found["mode"], "gui_api")
            self.assertEqual(found["count"], 1)

            otp = backend.get_2fa_otp("Live GUI Profile")
            self.assertEqual(otp["otp"], "654321")

            # Verify CdpPageController called with debug_port from GUI status (if status callback wired)
            srv.on_status = lambda pid: {"ok": True, "running": True, "debug_port": 9555, "ws_endpoint": "ws://127.0.0.1:9555/devtools/browser/abc"}
            snap = backend.browser_snapshot("Live GUI Profile")
            self.assertEqual(snap["title"], "FB")
            mock_cdp.snapshot.assert_called_once()
        finally:
            srv.stop()

    def test_build_mcp_client_config_formats(self) -> None:
        py_cfg = mcp.build_mcp_client_config(python_exe="C:/Py/python.exe", app_dir="D:/App")
        self.assertEqual(py_cfg["mcpServers"]["cloakbrowser"]["command"], "C:/Py/python.exe")
        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "CloakBrowserManager.exe"
            fake_exe.write_bytes(b"MZ")
            exe_cfg = mcp.build_mcp_client_config(exe_path=str(fake_exe))
            self.assertEqual(exe_cfg["mcpServers"]["cloakbrowser"]["args"], ["--mcp"])


class TestCampaignRunnerAndChannelAnalyticsTools(unittest.TestCase):
    def _make_standalone_backend(self, root: Path) -> mcp.HybridBackend:
        cfg_path = root / "profiles.json"
        px_path = root / "proxies.json"
        api_cfg = {"port": 59998, "token": "none"}
        return mcp.HybridBackend(
            api_config_loader=lambda: api_cfg,
            profile_store_factory=lambda: core.ProfileStore(cfg_path),
            proxy_store_factory=lambda: core.ProxyStore(px_path),
            data_root=root,
        )

    def test_new_tool_schemas(self) -> None:
        tools = {t["name"]: t for t in mcp._tool_definitions()}
        for name in ("run_campaign", "collect_channel_metrics", "get_channel_analytics"):
            self.assertIn(name, tools)

        rc_schema = tools["run_campaign"]["inputSchema"]
        self.assertEqual(rc_schema["required"], ["campaign_id"])
        self.assertEqual(rc_schema["properties"]["auto_submit"]["default"], False)
        self.assertEqual(rc_schema["properties"]["max_concurrent"]["default"], 2)
        self.assertEqual(rc_schema["properties"]["auto_start"]["default"], True)

        cm_schema = tools["collect_channel_metrics"]["inputSchema"]
        self.assertEqual(cm_schema["required"], ["profile"])
        self.assertEqual(
            cm_schema["properties"]["platform"]["enum"],
            ["TikTok Studio", "YouTube Studio", "Facebook"],
        )
        self.assertEqual(cm_schema["properties"]["platform"]["default"], "TikTok Studio")
        self.assertEqual(cm_schema["properties"]["auto_start"]["default"], True)

        ga_schema = tools["get_channel_analytics"]["inputSchema"]
        self.assertEqual(ga_schema["properties"]["action"]["enum"], ["summary", "history", "export"])
        self.assertEqual(ga_schema["properties"]["action"]["default"], "summary")
        self.assertEqual(ga_schema["properties"]["fmt"]["enum"], ["csv", "xlsx"])
        self.assertEqual(ga_schema["properties"]["limit"]["default"], 100)

    def test_collect_channel_metrics_and_get_channel_analytics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backend = self._make_standalone_backend(root)
            created = backend.create_profile(
                {"name": "TikTok Channel 01", "platform": "TikTok", "account_username": "@tt_chan01"}
            )
            pid = created["profile"]["id"]

            collected_snapshots = [
                {
                    "ok": True,
                    "timestamp": "2026-12-18T10:00:00",
                    "profile_id": pid,
                    "profile_name": "TikTok Channel 01",
                    "platform": "TikTok",
                    "url": "https://www.tiktok.com/tiktokstudio",
                    "followers": 1000,
                    "views": 50000,
                    "likes": 4200,
                    "videos": 12,
                    "health_status": "Live",
                    "raw_metrics": {"text_length": 120},
                },
                {
                    "ok": True,
                    "timestamp": "2026-12-19T10:00:00",
                    "profile_id": pid,
                    "profile_name": "TikTok Channel 01",
                    "platform": "TikTok",
                    "url": "https://www.tiktok.com/tiktokstudio",
                    "followers": 1250,
                    "views": 65000,
                    "likes": 5000,
                    "videos": 14,
                    "health_status": "Live",
                    "raw_metrics": {"text_length": 140},
                },
            ]

            srv = mcp.McpStdioServer(backend=backend)
            with (
                patch.object(backend, "_running_cdp_endpoint", return_value=(pid, 9222, None)) as mock_ep,
                patch.object(analytics_core, "collect_channel_metrics_via_cdp", side_effect=collected_snapshots) as mock_collect,
            ):
                res1 = srv._call_tool(
                    "collect_channel_metrics",
                    {"profile": "@tt_chan01", "platform": "TikTok Studio", "auto_start": True},
                )
                self.assertFalse(res1["isError"])
                snap1 = json.loads(res1["content"][0]["text"])
                self.assertTrue(snap1["ok"])
                self.assertEqual(snap1["followers"], 1000)

                snap2 = backend.collect_channel_metrics("TikTok Channel 01", platform="TikTok Studio")
                self.assertEqual(snap2["followers"], 1250)
                self.assertEqual(mock_ep.call_count, 2)
                self.assertEqual(mock_collect.call_count, 2)

            # Summary with deltas
            summary_res = srv._call_tool(
                "get_channel_analytics",
                {"action": "summary", "profile": "@tt_chan01", "platform": "TikTok"},
            )
            self.assertFalse(summary_res["isError"])
            summary = json.loads(summary_res["content"][0]["text"])
            self.assertEqual(summary["count"], 1)
            ch = summary["channels"][0]
            self.assertEqual(ch["followers"], 1250)
            self.assertEqual(ch["delta_followers"], 250)
            self.assertEqual(ch["delta_views"], 15000)

            # History
            hist = backend.get_channel_analytics(action="history", profile_ref=pid, limit=10)
            self.assertEqual(hist["count"], 2)

            # Export CSV & XLSX
            csv_path = root / "out" / "metrics.csv"
            exp_csv = backend.get_channel_analytics(action="export", fmt="csv", output_path=str(csv_path))
            self.assertTrue(exp_csv["ok"])
            self.assertTrue(csv_path.is_file())
            self.assertEqual(exp_csv["rows"], 1)

            exp_xlsx_res = srv._call_tool("get_channel_analytics", {"action": "export", "fmt": "xlsx"})
            self.assertFalse(exp_xlsx_res["isError"])
            exp_xlsx = json.loads(exp_xlsx_res["content"][0]["text"])
            self.assertTrue(exp_xlsx["ok"])
            self.assertTrue(Path(exp_xlsx["path"]).is_file())
            self.assertTrue(exp_xlsx["path"].endswith(".xlsx"))

    def test_run_campaign_with_mocked_cdp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backend = self._make_standalone_backend(root)
            p1 = backend.create_profile({"name": "Seeder 01", "platform": "Facebook"})["profile"]
            pid = p1["id"]

            camp = backend.manage_campaigns(
                action="upsert",
                campaign={
                    "name": "Affiliate Wave 1",
                    "platform": "Facebook",
                    "target_urls": ["https://fb.com/post/1", "https://fb.com/post/2"],
                    "caption_template": "Deal hot {{affiliate_url}}",
                    "affiliate_base_url": "https://shop.example.com/p1",
                    "profile_ids": [pid],
                    "delay_min_sec": 1,
                    "delay_max_sec": 1,
                },
            )["campaign"]
            cid = camp["id"]

            srv = mcp.McpStdioServer(backend=backend)
            with (
                patch.object(backend, "_running_cdp_endpoint", return_value=(pid, 9333, None)) as mock_ep,
                patch.object(
                    creator_ops,
                    "execute_seeding_task_cdp",
                    return_value={
                        "ok": True,
                        "url": "https://fb.com/post/1",
                        "comment_filled": True,
                        "submitted": True,
                        "health": {"status": "Live"},
                    },
                ) as mock_exec,
                patch.object(creator_ops.time, "sleep", return_value=None),
            ):
                res = srv._call_tool(
                    "run_campaign",
                    {"campaign_id": cid, "auto_submit": True, "max_concurrent": 2, "auto_start": True},
                )
                self.assertFalse(res["isError"])
                summary = json.loads(res["content"][0]["text"])
                self.assertTrue(summary["ok"])
                self.assertEqual(summary["campaign_id"], cid)
                self.assertEqual(summary["total"], 2)
                self.assertEqual(summary["ok_count"], 2)
                self.assertEqual(summary["failed_count"], 0)
                self.assertEqual(mock_ep.call_count, 2)
                self.assertEqual(mock_exec.call_count, 2)
                for call in mock_exec.call_args_list:
                    self.assertEqual(call.kwargs["debug_port"], 9333)
                    self.assertTrue(call.kwargs["auto_submit"])

                # Second run skips already-completed tasks via anti-duplicate ledger
                summary2 = backend.run_campaign(cid)
                self.assertEqual(summary2["total"], 0)
                self.assertEqual(summary2["skipped_duplicates"], 2)


if __name__ == "__main__":
    unittest.main()
